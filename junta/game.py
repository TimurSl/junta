"""Правила игры: поселение, страны, выборы, войны и ежедневный ход."""

import random
import re
import time

from . import auth, mapgen, terraform
from .db import current_day, get_meta, set_meta, tx

DUTIES = {
    "work": "🛠 Работать",
    "army": "🪖 Служить",
    "propaganda": "📣 Агитировать",
}
TAX_OPTIONS = (10, 25, 50)
MILITARY_OPTIONS = (0, 25, 50, 75)
TERRAIN_INCOME = {
    "plain": 4, "forest": 3, "savanna": 3, "jungle": 2, "taiga": 2, "hills": 2,
    "swamp": 1, "tundra": 1, "desert": 1, "mountains": 1, "ice": 0, "ocean": 0,
}
# шанс, что наступление застрянет на этой местности
TERRAIN_DEFENCE = {"hills": 0.3, "mountains": 0.5, "jungle": 0.2, "swamp": 0.2}
SOLDIER_PRICE = 5
SLOGAN_MAX = 80
DECREE_MAX = 140
MOTTO_MAX = 60
NAME_MAX = 30
MOVE_COOLDOWN = 3 * 86400
START_EXTRA_CELLS = 2


class GameError(Exception):
    pass


def news(conn, day, kind, text):
    conn.execute("INSERT INTO news(day,created_at,kind,text) VALUES(?,?,?,?)",
                 (day, time.time(), kind, text))


def _clean_text(text, limit):
    if not isinstance(text, str):
        raise GameError("Нужен текст")
    text = " ".join(text.split())
    text = "".join(ch for ch in text if ch.isprintable())
    if not text:
        raise GameError("Пустой текст")
    if len(text) > limit:
        raise GameError(f"Слишком длинно, максимум {limit} символов")
    return text


def country(conn, cid):
    if cid is None:
        return None
    return conn.execute("SELECT * FROM countries WHERE id=?", (cid,)).fetchone()


def cname(conn, cid):
    c = country(conn, cid)
    return f"{c['emoji']} {c['name']}" if c else "?"


def username(conn, uid):
    row = conn.execute("SELECT name FROM users WHERE id=?", (uid,)).fetchone()
    return row["name"] if row else "???"


def ruler_name(conn, c):
    return username(conn, c["ruler_id"]) if c["ruler_id"] else "никто (безвластие)"


def open_election(conn, cid):
    return conn.execute("SELECT * FROM elections WHERE country_id=? AND closed=0", (cid,)).fetchone()


def citizens(conn, cid):
    return conn.execute("SELECT COUNT(*) FROM users WHERE country_id=?", (cid,)).fetchone()[0]


def provinces_of(conn, cid):
    return conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id=?", (cid,)).fetchone()[0]


def _require_country(user):
    if not user["country_id"]:
        raise GameError("Ты пока ни в какой стране. Основай свою или вступи в чужую")


# ---------------------------------------------------------------- география

def _cells(conn):
    return {(p["col"], p["row"]): p for p in conn.execute("SELECT * FROM provinces")}


def neighbour_map(cells):
    """Соседи всех стран разом: {страна: {соседи}}."""
    out = {}
    for (c, r), p in cells.items():
        cid = p["owner_id"]
        if cid is None:
            continue
        mine = out.setdefault(cid, set())
        for n in mapgen.neighbors(c, r):
            q = cells.get(n)
            if q is not None and q["owner_id"] not in (None, cid):
                mine.add(q["owner_id"])
    return out


def neighbours_of(conn, cid):
    return neighbour_map(_cells(conn)).get(cid, set())


def border_provinces(conn, loser, winner):
    cells = _cells(conn)
    return [p for p in cells.values() if p["owner_id"] == loser and any(
        cells.get(n) is not None and cells[n]["owner_id"] == winner
        for n in mapgen.neighbors(p["col"], p["row"]))]


def free_spots(conn, distance):
    """Свободная суша, где до любой страны не меньше distance гексов."""
    cells = _cells(conn)
    blocked = {k for k, p in cells.items() if p["owner_id"] is not None}
    frontier = set(blocked)
    for _ in range(max(0, distance - 1)):
        nxt = set()
        for k in frontier:
            nxt.update(mapgen.neighbors(*k))
        nxt -= blocked
        blocked |= nxt
        frontier = nxt
    return [p for k, p in cells.items()
            if p["owner_id"] is None and k not in blocked and p["terrain"] in mapgen.SETTLEABLE]


def at_war(conn, a, b):
    return conn.execute(
        "SELECT 1 FROM wars WHERE (attacker=? AND defender=?) OR (attacker=? AND defender=?)",
        (a, b, b, a)).fetchone() is not None


def allied(conn, a, b):
    a, b = min(a, b), max(a, b)
    return conn.execute("SELECT 1 FROM alliances WHERE a=? AND b=?", (a, b)).fetchone() is not None


def allies_of(conn, cid):
    return [r["b"] if r["a"] == cid else r["a"]
            for r in conn.execute("SELECT a,b FROM alliances WHERE a=? OR b=?", (cid, cid))]


# ---------------------------------------------------------------- аккаунты через Telegram

def _display_name(info):
    name = " ".join(str(info.get("first_name") or "").split())[:32]
    name = "".join(ch for ch in name if ch.isprintable())
    return name or (info.get("username") or f"id{info['id']}")[:32]


def user_by_tg(conn, cfg, info, from_bot=False):
    """Находит или заводит игрока по Telegram-аккаунту. Один Telegram — один игрок.

    Вызывать внутри транзакции.
    """
    tg_id = int(info["id"])
    row = conn.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
    uname = re.sub(r"[^A-Za-z0-9_]", "", str(info.get("username") or ""))[:32]
    if row is not None:
        conn.execute("UPDATE users SET tg_username=?, bot_chat=MAX(bot_chat,?) WHERE id=?",
                     (uname, int(from_bot), row["id"]))
        return row["id"]
    if auth.rate_limited(conn, "new-accounts", cfg.new_accounts_per_hour, 3600):
        raise GameError("Сейчас слишком много новых игроков, попробуй через час")
    cur = conn.execute(
        "INSERT INTO users(tg_id,tg_username,name,created_at,bot_chat) VALUES(?,?,?,?,?)",
        (tg_id, uname, _display_name(info), time.time(), int(from_bot)))
    return cur.lastrowid


def get_user(conn, uid):
    return conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def can_vote(cfg, user, now=None):
    now = time.time() if now is None else now
    age = cfg.vote_min_age_hours * 3600
    return (user["country_id"] is not None and user["created_at"] <= now - age
            and user["citizen_since"] <= now - age)


def _check_move(user):
    if user["country_id"] and user["moved_at"] and user["moved_at"] > time.time() - MOVE_COOLDOWN:
        raise GameError("Менять страну можно раз в 3 дня")


def _leave(conn, user, day, reason="уезжает"):
    """Убрать игрока из его страны (внутри транзакции)."""
    old = user["country_id"]
    if not old:
        return
    c = country(conn, old)
    el = open_election(conn, old)
    if el:
        conn.execute("DELETE FROM candidates WHERE election_id=? AND user_id=?", (el["id"], user["id"]))
        conn.execute("DELETE FROM votes WHERE election_id=? AND (voter_id=? OR candidate_id=?)",
                     (el["id"], user["id"], user["id"]))
    conn.execute("UPDATE users SET country_id=NULL WHERE id=?", (user["id"],))
    if citizens(conn, old) == 0:
        _collapse(conn, old, day, f"🏚 Последний житель страны {cname(conn, old)} {reason}. Страна опустела и исчезла.")
        return
    if c["ruler_id"] == user["id"]:
        conn.execute("UPDATE countries SET ruler_id=NULL WHERE id=?", (old,))
        conn.execute("UPDATE elections SET closes_day=MIN(closes_day, ?) WHERE country_id=? AND closed=0",
                     (day + 1, old))
        news(conn, day, "ruler", f"🏃 Правитель {user['name']} покидает страну {cname(conn, old)}. "
                                 f"Выборы пройдут на ближайшем ходу.")


def _collapse(conn, cid, day, text):
    conn.execute("UPDATE provinces SET owner_id=NULL, capital=0 WHERE owner_id=?", (cid,))
    conn.execute("UPDATE countries SET alive=0, ruler_id=NULL WHERE id=?", (cid,))
    conn.execute("UPDATE users SET country_id=NULL WHERE country_id=?", (cid,))
    conn.execute("DELETE FROM wars WHERE attacker=? OR defender=?", (cid, cid))
    conn.execute("DELETE FROM alliances WHERE a=? OR b=?", (cid, cid))
    conn.execute("DELETE FROM proposals WHERE from_id=? OR to_id=?", (cid, cid))
    conn.execute("UPDATE elections SET closed=1 WHERE country_id=? AND closed=0", (cid,))
    news(conn, day, "collapse", text)


def found_country(conn, cfg, user, name, emoji=None, col=None, row=None, rng=None):
    """Поселиться на свободной земле и основать страну. Без координат — случайное место."""
    rng = rng or random.Random()
    name = _clean_text(name, NAME_MAX)
    if emoji is not None and emoji not in mapgen.EMOJIS:
        raise GameError("Выбери герб из списка")
    with tx(conn):
        user = get_user(conn, user["id"])
        _check_move(user)
        day = current_day(conn)
        for c in conn.execute("SELECT name FROM countries WHERE alive=1"):
            if c["name"].casefold() == name.casefold():
                raise GameError("Страна с таким названием уже есть")
        spots = free_spots(conn, cfg.settle_distance)
        if col is not None or row is not None:
            spot = next((p for p in spots if p["col"] == col and p["row"] == row), None)
            if spot is None:
                raise GameError(f"Здесь селиться нельзя: нужна свободная суша не ближе "
                                f"{cfg.settle_distance} клеток от других стран")
        else:
            if not spots:
                raise GameError("Свободной земли не осталось. Вступи в одну из стран")
            spot = rng.choice(spots)
        _leave(conn, user, day, "уезжает основывать новую страну")
        used = {r["color"] for r in conn.execute("SELECT color FROM countries WHERE alive=1")}
        color = next((c for c in mapgen.COLORS if c not in used), rng.choice(mapgen.COLORS))
        emoji = emoji or rng.choice(mapgen.EMOJIS)
        now = time.time()
        cur = conn.execute(
            "INSERT INTO countries(name,emoji,color,founder_id,founded_day,ruler_id,ruler_since_day) "
            "VALUES(?,?,?,?,?,?,?)", (name, emoji, color, user["id"], day, user["id"], day))
        cid = cur.lastrowid
        conn.execute("UPDATE provinces SET owner_id=?, capital=1 WHERE id=?", (cid, spot["id"]))
        cells = _cells(conn)
        extra = [cells[n] for n in mapgen.neighbors(spot["col"], spot["row"])
                 if n in cells and cells[n]["owner_id"] is None and cells[n]["terrain"] in mapgen.SETTLEABLE]
        rng.shuffle(extra)
        for p in extra[:START_EXTRA_CELLS]:
            conn.execute("UPDATE provinces SET owner_id=? WHERE id=?", (cid, p["id"]))
        conn.execute("UPDATE users SET country_id=?, citizen_since=?, moved_at=? WHERE id=?",
                     (cid, now, now, user["id"]))
        conn.execute("INSERT INTO elections(country_id,opened_day,closes_day) VALUES(?,?,?)",
                     (cid, day, day + cfg.term_days))
        news(conn, day, "found", f"🏳️ Новая страна {emoji} {name}: основатель {user['name']}, "
                                 f"столица — {spot['name']}.")
    return cid


def join_country(conn, user, cid):
    with tx(conn):
        user = get_user(conn, user["id"])
        c = country(conn, cid)
        if c is None or not c["alive"]:
            raise GameError("Нет такой страны")
        if user["country_id"] == cid:
            raise GameError("Ты уже здесь живёшь")
        if not c["open_borders"]:
            raise GameError("У этой страны границы закрыты")
        _check_move(user)
        day = current_day(conn)
        _leave(conn, user, day)
        now = time.time()
        conn.execute("UPDATE users SET country_id=?, citizen_since=?, moved_at=? WHERE id=?",
                     (cid, now, now, user["id"]))
        if c["ruler_id"] is None:
            conn.execute("UPDATE elections SET closes_day=MIN(closes_day, ?) WHERE country_id=? AND closed=0",
                         (day + 1, cid))
        news(conn, day, "citizen", f"🧳 {user['name']} теперь гражданин страны {cname(conn, cid)}.")


def leave_country(conn, user):
    with tx(conn):
        user = get_user(conn, user["id"])
        _require_country(user)
        _check_move(user)
        conn.execute("UPDATE users SET moved_at=? WHERE id=?", (time.time(), user["id"]))
        _leave(conn, user, current_day(conn))


# ---------------------------------------------------------------- гражданин

def checkin(conn, user, duty):
    if duty not in DUTIES:
        raise GameError("Нет такой работы")
    _require_country(user)
    with tx(conn):
        day = current_day(conn)
        if conn.execute("SELECT 1 FROM checkins WHERE user_id=? AND day=?", (user["id"], day)).fetchone():
            raise GameError("Сегодня ты уже отметился. Приходи после ежедневного хода")
        conn.execute("INSERT INTO checkins(user_id,day,duty,country_id) VALUES(?,?,?,?)",
                     (user["id"], day, duty, user["country_id"]))


def run_for_office(conn, cfg, user, slogan):
    slogan = _clean_text(slogan, SLOGAN_MAX)
    _require_country(user)
    if not can_vote(cfg, user):
        raise GameError(f"Баллотироваться можно через {cfg.vote_min_age_hours} ч после получения гражданства")
    with tx(conn):
        el = open_election(conn, user["country_id"])
        conn.execute(
            "INSERT INTO candidates(election_id,user_id,slogan) VALUES(?,?,?) "
            "ON CONFLICT(election_id,user_id) DO UPDATE SET slogan=excluded.slogan",
            (el["id"], user["id"], slogan))
        news(conn, current_day(conn), "election",
             f"🎤 {user['name']} идёт в правители страны {cname(conn, user['country_id'])} "
             f"с лозунгом «{slogan}».")


def withdraw(conn, user):
    _require_country(user)
    with tx(conn):
        el = open_election(conn, user["country_id"])
        conn.execute("DELETE FROM candidates WHERE election_id=? AND user_id=?", (el["id"], user["id"]))
        conn.execute("DELETE FROM votes WHERE election_id=? AND candidate_id=?", (el["id"], user["id"]))


def vote(conn, cfg, user, candidate_id):
    _require_country(user)
    if not can_vote(cfg, user):
        raise GameError(f"Голосовать можно через {cfg.vote_min_age_hours} ч после получения гражданства")
    with tx(conn):
        el = open_election(conn, user["country_id"])
        if not conn.execute("SELECT 1 FROM candidates WHERE election_id=? AND user_id=?",
                            (el["id"], candidate_id)).fetchone():
            raise GameError("Такого кандидата нет")
        conn.execute(
            "INSERT INTO votes(election_id,voter_id,candidate_id) VALUES(?,?,?) "
            "ON CONFLICT(election_id,voter_id) DO UPDATE SET candidate_id=excluded.candidate_id",
            (el["id"], user["id"], candidate_id))


def candidates(conn, cid):
    el = open_election(conn, cid)
    if el is None:
        return None, []
    rows = conn.execute(
        "SELECT c.user_id, c.slogan, u.name, "
        "(SELECT COUNT(*) FROM votes v WHERE v.election_id=c.election_id AND v.candidate_id=c.user_id) n "
        "FROM candidates c JOIN users u ON u.id=c.user_id WHERE c.election_id=? ORDER BY n DESC",
        (el["id"],)).fetchall()
    return el, [dict(id=r["user_id"], name=r["name"], slogan=r["slogan"], votes=r["n"]) for r in rows]


def sign_petition(conn, cfg, user):
    _require_country(user)
    if not can_vote(cfg, user):
        raise GameError("Подписывать петиции можно через сутки после получения гражданства")
    with tx(conn):
        c = country(conn, user["country_id"])
        if not c["ruler_id"]:
            raise GameError("Свергать некого, в стране безвластие")
        if c["ruler_id"] == user["id"]:
            raise GameError("Нельзя свергнуть самого себя. Хотя попытка смешная")
        conn.execute("INSERT OR IGNORE INTO petitions(country_id,ruler_since_day,user_id) VALUES(?,?,?)",
                     (c["id"], c["ruler_since_day"], user["id"]))


# ---------------------------------------------------------------- правитель

def _require_ruler(conn, user):
    _require_country(user)
    c = country(conn, user["country_id"])
    if c["ruler_id"] != user["id"]:
        raise GameError("Это может только правитель")
    return c


def settle_cost(nprov):
    return 20 + 6 * nprov


def settle(conn, cfg, user, col, row):
    """Освоить свободную клетку рядом со своей страной."""
    with tx(conn):
        c = _require_ruler(conn, user)
        day = current_day(conn)
        done = c["settled_today"] if c["settle_day"] == day else 0
        if done >= cfg.settle_per_day:
            raise GameError(f"За ход можно освоить не больше {cfg.settle_per_day} клеток")
        cells = _cells(conn)
        p = cells.get((col, row))
        if p is None or p["terrain"] == "ocean":
            raise GameError("Это море. Рыбы против")
        if p["terrain"] not in mapgen.SETTLEABLE:
            raise GameError("На леднике жить нельзя, только пингвинам")
        if p["owner_id"] is not None:
            raise GameError("Эта земля уже чья-то. Её можно только завоевать")
        if not any(cells.get(n) is not None and cells[n]["owner_id"] == c["id"]
                   for n in mapgen.neighbors(col, row)):
            raise GameError("Осваивать можно только землю рядом со своей страной")
        cost = settle_cost(provinces_of(conn, c["id"]))
        if c["gold"] < cost:
            raise GameError(f"Нужно {cost} золота, а в казне {c['gold']}")
        conn.execute("UPDATE provinces SET owner_id=? WHERE id=?", (c["id"], p["id"]))
        conn.execute("UPDATE countries SET gold=gold-?, settle_day=?, settled_today=? WHERE id=?",
                     (cost, day, done + 1, c["id"]))
        news(conn, day, f"settle:{c['id']}", f"🌱 {cname(conn, c['id'])} осваивает {p['name']} "
                                  f"({mapgen.TERRAIN[p['terrain']]}).")


def set_policy(conn, user, tax=None, military=None, motto=None, open_borders=None):
    if tax is not None and tax not in TAX_OPTIONS:
        raise GameError("Налог: 10, 25 или 50%")
    if military is not None and military not in MILITARY_OPTIONS:
        raise GameError("Армейский бюджет: 0, 25, 50 или 75%")
    if motto is not None:
        motto = _clean_text(motto, MOTTO_MAX)
    with tx(conn):
        c = _require_ruler(conn, user)
        day = current_day(conn)
        if tax is not None and tax != c["tax"]:
            conn.execute("UPDATE countries SET tax=? WHERE id=?", (tax, c["id"]))
            news(conn, day, "policy", f"💰 {user['name']} ставит в стране {cname(conn, c['id'])} налог {tax}%.")
        if military is not None:
            conn.execute("UPDATE countries SET military=? WHERE id=?", (military, c["id"]))
        if motto is not None:
            conn.execute("UPDATE countries SET motto=? WHERE id=?", (motto, c["id"]))
        if open_borders is not None and bool(open_borders) != bool(c["open_borders"]):
            conn.execute("UPDATE countries SET open_borders=? WHERE id=?", (int(bool(open_borders)), c["id"]))
            news(conn, day, "policy", f"🚧 {cname(conn, c['id'])} " +
                 ("открывает границы для новых граждан." if open_borders else "закрывает границы."))


def decree(conn, user, text):
    text = _clean_text(text, DECREE_MAX)
    with tx(conn):
        c = _require_ruler(conn, user)
        day = current_day(conn)
        if c["last_decree_day"] == day:
            raise GameError("Один указ в день, правитель")
        conn.execute("UPDATE countries SET last_decree_day=? WHERE id=?", (day, c["id"]))
        news(conn, day, "decree", f"📜 Указ правителя {user['name']} ({cname(conn, c['id'])}): «{text}»")


def declare_war(conn, user, target):
    with tx(conn):
        c = _require_ruler(conn, user)
        cid = c["id"]
        t = country(conn, target)
        if t is None or not t["alive"] or target == cid:
            raise GameError("Нет такой страны")
        if target not in neighbours_of(conn, cid):
            raise GameError("Воевать можно только с соседями по границе")
        if allied(conn, cid, target):
            raise GameError("Это твой союзник. Сначала разорви союз")
        if at_war(conn, cid, target):
            raise GameError("Вы и так воюете")
        day = current_day(conn)
        conn.execute("INSERT INTO wars(attacker,defender,started_day) VALUES(?,?,?)", (cid, target, day))
        conn.execute("DELETE FROM proposals WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)",
                     (cid, target, target, cid))
        news(conn, day, "war", f"⚔️ {user['name']} ({cname(conn, cid)}) объявляет войну стране {cname(conn, target)}!")


def _propose(conn, kind, cid, target, who):
    t = country(conn, target)
    if t is None or not t["alive"] or target == cid:
        raise GameError("Нет такой страны")
    day = current_day(conn)
    if conn.execute("SELECT 1 FROM proposals WHERE kind=? AND from_id=? AND to_id=?",
                    (kind, target, cid)).fetchone():
        conn.execute("DELETE FROM proposals WHERE kind=? AND from_id=? AND to_id=?", (kind, target, cid))
        return True
    conn.execute("INSERT OR REPLACE INTO proposals(kind,from_id,to_id,day) VALUES(?,?,?,?)",
                 (kind, cid, target, day))
    word = "мир" if kind == "peace" else "союз"
    news(conn, day, "diplomacy", f"🕊 {who} ({cname(conn, cid)}) предлагает {word} стране {cname(conn, target)}.")
    return False


def offer_peace(conn, user, target):
    with tx(conn):
        c = _require_ruler(conn, user)
        if not at_war(conn, c["id"], target):
            raise GameError("Вы не воюете")
        if _propose(conn, "peace", c["id"], target, user["name"]):
            conn.execute("DELETE FROM wars WHERE (attacker=? AND defender=?) OR (attacker=? AND defender=?)",
                         (c["id"], target, target, c["id"]))
            news(conn, current_day(conn), "diplomacy",
                 f"🤝 {cname(conn, c['id'])} и {cname(conn, target)} подписали мир.")


def offer_alliance(conn, user, target):
    with tx(conn):
        c = _require_ruler(conn, user)
        if at_war(conn, c["id"], target):
            raise GameError("Сначала помиритесь")
        if allied(conn, c["id"], target):
            raise GameError("Вы уже союзники")
        if _propose(conn, "alliance", c["id"], target, user["name"]):
            a, b = min(c["id"], target), max(c["id"], target)
            conn.execute("INSERT INTO alliances(a,b,since_day) VALUES(?,?,?)", (a, b, current_day(conn)))
            news(conn, current_day(conn), "diplomacy", f"💞 {cname(conn, a)} и {cname(conn, b)} теперь союзники.")


def break_alliance(conn, user, target):
    with tx(conn):
        c = _require_ruler(conn, user)
        a, b = min(c["id"], target), max(c["id"], target)
        if not conn.execute("DELETE FROM alliances WHERE a=? AND b=?", (a, b)).rowcount:
            raise GameError("Вы не союзники")
        news(conn, current_day(conn), "diplomacy",
             f"💔 {user['name']} разрывает союз {cname(conn, a)} и {cname(conn, b)}.")


# ---------------------------------------------------------------- ход

FUNNY_EVENTS = [
    ("В стране {c} голуби объявили забастовку. Почта встала, казна теряет {g} золота.", -1, 0, 0),
    ("В стране {c} нашли клад под подъездом: +{g} золота в казну.", 1, 0, 0),
    ("Учёные страны {c} доказали, что налоги вкусные. Счастье +5.", 0, 5, 0),
    ("В стране {c} отключили вайфай на 15 минут. Счастье −7.", 0, -7, 0),
    ("Армия страны {c} заблудилась в трёх соснах и вернулась с грибами. +{g} золота.", 1, 0, 0),
    ("В стране {c} прошёл фестиваль пельменей. Счастье +6.", 0, 6, 0),
    ("Министр финансов страны {c} перепутал ноль и букву О. Казна −{g}.", -1, 0, 0),
    ("В стране {c} кот сел на кнопку тревоги. Все побежали в армию: +10 солдат.", 0, 0, 10),
    ("Жители страны {c} неделю спорили, как правильно: шаурма или шаверма. Счастье −4.", 0, -4, 0),
    ("В стране {c} изобрели вечный двигатель из хомяка. +{g} золота, пока хомяк не устал.", 1, 0, 0),
]


def _counts(conn, day):
    res = {}
    for r in conn.execute(
            "SELECT country_id, duty, COUNT(*) n FROM checkins WHERE day=? GROUP BY country_id, duty", (day,)):
        res.setdefault(r["country_id"], {})[r["duty"]] = r["n"]
    return res


def _land_income(conn, cid):
    return sum(TERRAIN_INCOME.get(r["terrain"], 2)
               for r in conn.execute("SELECT terrain FROM provinces WHERE owner_id=?", (cid,)))


def _economy(conn, day, counts, rng, out):
    for c in conn.execute("SELECT * FROM countries WHERE alive=1").fetchall():
        cnt = counts.get(c["id"], {})
        workers, army, prop = cnt.get("work", 0), cnt.get("army", 0), cnt.get("propaganda", 0)
        gold = c["gold"] + _land_income(conn, c["id"]) + round(workers * 40 * c["tax"] / 100)
        happy = c["happiness"] + {10: 4, 25: 0, 50: -6}.get(c["tax"], 0) + min(prop * 2, 10)
        nwars = conn.execute("SELECT COUNT(*) FROM wars WHERE attacker=? OR defender=?",
                             (c["id"], c["id"])).fetchone()[0]
        happy -= 3 * nwars
        soldiers = c["soldiers"] + army * 2
        recruits = (gold * c["military"] // 100) // SOLDIER_PRICE
        gold -= recruits * SOLDIER_PRICE
        soldiers += recruits
        gold -= soldiers // 10
        if gold < 0:
            deserters = max(1, soldiers // 10)
            soldiers -= deserters
            gold = 0
            out.append(f"💸 В стране {cname(conn, c['id'])} кончились деньги, "
                       f"{deserters} солдат ушли торговать шаурмой.")
        happy = max(0, min(100, happy))
        if happy < 20 and rng.random() < 0.5:
            lost = gold // 5
            gold -= lost
            out.append(f"🔥 В стране {cname(conn, c['id'])} бунт: народ растащил {lost} золота из казны.")
        conn.execute("UPDATE countries SET gold=?, soldiers=?, happiness=? WHERE id=?",
                     (gold, max(0, soldiers), happy, c["id"]))


def _power(conn, cid, counts, defending):
    c = country(conn, cid)
    p = c["soldiers"] * (0.5 + c["happiness"] / 100) + 3 * counts.get(cid, {}).get("army", 0)
    if defending:
        p *= 1.1
        for a in allies_of(conn, cid):
            p += 0.3 * country(conn, a)["soldiers"]
    return p


def _wars(conn, day, counts, rng, out):
    for w in conn.execute("SELECT * FROM wars ORDER BY started_day").fetchall():
        a, d = w["attacker"], w["defender"]
        if not at_war(conn, a, d):
            continue
        pa = _power(conn, a, counts, False) * rng.uniform(0.75, 1.25)
        pd = _power(conn, d, counts, True) * rng.uniform(0.75, 1.25)
        win, lose = (a, d) if pa > pd else (d, a)
        pw, pl = max(pa, pd), min(pa, pd)
        for cid, frac in ((win, 0.10), (lose, 0.25)):
            conn.execute("UPDATE countries SET soldiers=CAST(soldiers*? AS INTEGER) WHERE id=?", (1 - frac, cid))
        grabs = 2 if pl <= 0 or pw / max(pl, 1e-9) > 2 else 1
        taken = []
        for _ in range(grabs):
            border = border_provinces(conn, lose, win)
            if not border:
                break
            # горы и холмы берутся последними, столица — самой последней
            border.sort(key=lambda p: (p["capital"], TERRAIN_DEFENCE.get(p["terrain"], 0), rng.random()))
            p = border[0]
            if rng.random() < TERRAIN_DEFENCE.get(p["terrain"], 0):
                where = mapgen.TERRAIN[p["terrain"]]
                out.append(f"⛰ Армия страны {cname(conn, win)} застряла у {p['name']} ({where}).")
                break
            conn.execute("UPDATE provinces SET owner_id=?, capital=0 WHERE id=?", (win, p["id"]))
            taken.append(p["name"])
            if p["capital"]:
                left = conn.execute("SELECT id FROM provinces WHERE owner_id=? ORDER BY RANDOM() LIMIT 1",
                                    (lose,)).fetchone()
                if left:
                    conn.execute("UPDATE provinces SET capital=1 WHERE id=?", (left["id"],))
        if taken:
            out.append(f"🗡 {cname(conn, win)} побеждает {cname(conn, lose)} и забирает {', '.join(taken)}.")
        else:
            out.append(f"🛡 {cname(conn, win)} отбился от {cname(conn, lose)}, но земли не взял.")
        if provinces_of(conn, lose) == 0:
            n = conn.execute("UPDATE users SET country_id=?, citizen_since=? WHERE country_id=?",
                             (win, time.time(), lose)).rowcount
            _collapse(conn, lose, day, f"☠️ Страна {cname(conn, lose)} стёрта с карты. "
                                       f"{n} её жителей теперь живут в {cname(conn, win)}.")


def _impeachments(conn, day, out):
    for c in conn.execute("SELECT * FROM countries WHERE alive=1 AND ruler_id IS NOT NULL").fetchall():
        sigs = conn.execute("SELECT COUNT(*) FROM petitions p JOIN users u ON u.id=p.user_id "
                            "WHERE p.country_id=? AND p.ruler_since_day=? AND u.country_id=?",
                            (c["id"], c["ruler_since_day"], c["id"])).fetchone()[0]
        active = conn.execute("SELECT COUNT(DISTINCT user_id) FROM checkins WHERE country_id=? AND day>?",
                              (c["id"], day - 3)).fetchone()[0]
        if sigs >= 3 and sigs * 2 > max(active, 1):
            out.append(f"🏴 Революция! Граждане страны {cname(conn, c['id'])} свергли правителя "
                       f"{username(conn, c['ruler_id'])}. Досрочные выборы пройдут на следующем ходу.")
            conn.execute("UPDATE countries SET ruler_id=NULL WHERE id=?", (c["id"],))
            conn.execute("UPDATE elections SET closes_day=MIN(closes_day, ?) WHERE country_id=? AND closed=0",
                         (day + 2, c["id"]))


def _elections(conn, cfg, day, rng, out):
    """day — номер наступающего дня."""
    cutoff = time.time() - cfg.vote_min_age_hours * 3600
    for el in conn.execute("SELECT * FROM elections WHERE closed=0 AND closes_day<=?", (day,)).fetchall():
        cid = el["country_id"]
        c = country(conn, cid)
        rows = conn.execute(
            "SELECT v.candidate_id, COUNT(*) n FROM votes v "
            "JOIN users voter ON voter.id=v.voter_id JOIN users cand ON cand.id=v.candidate_id "
            "WHERE v.election_id=? AND voter.country_id=? AND cand.country_id=? AND voter.banned=0 "
            "AND voter.citizen_since<=? AND voter.created_at<=? GROUP BY v.candidate_id ORDER BY n DESC",
            (el["id"], cid, cid, cutoff, cutoff)).fetchall()
        incumbent = c["ruler_id"]
        if incumbent and get_user(conn, incumbent)["country_id"] != cid:
            incumbent = None
        winner = None
        if rows:
            top = rows[0]["n"]
            winner = rng.choice([r["candidate_id"] for r in rows if r["n"] == top])
            total = sum(r["n"] for r in rows)
            word = "остаётся" if winner == incumbent else "теперь"
            if citizens(conn, cid) > 1:
                out.append(f"🗳 Выборы в стране {cname(conn, cid)}: правителем {word} {username(conn, winner)}, "
                           f"{top} из {total} голосов.")
        elif incumbent:
            winner = incumbent
        else:
            lottery = conn.execute(
                "SELECT DISTINCT c.user_id FROM checkins c JOIN users u ON u.id=c.user_id "
                "WHERE c.country_id=? AND c.day>=? AND u.country_id=? AND u.banned=0",
                (cid, day - 3, cid)).fetchall()
            if lottery:
                winner = rng.choice(lottery)["user_id"]
                out.append(f"🎰 В стране {cname(conn, cid)} никто не проголосовал, поэтому правителя выбрали "
                           f"лотереей. Поздравляем, {username(conn, winner)}!")
            else:
                out.append(f"🦗 В стране {cname(conn, cid)} на выборы никто не пришёл. Безвластие продолжается.")
        conn.execute("UPDATE elections SET closed=1, winner_id=? WHERE id=?", (winner, el["id"]))
        since = c["ruler_since_day"] if winner == c["ruler_id"] else day
        conn.execute("UPDATE countries SET ruler_id=?, ruler_since_day=? WHERE id=?", (winner, since, cid))
        conn.execute("INSERT INTO elections(country_id,opened_day,closes_day) VALUES(?,?,?)",
                     (cid, day, day + cfg.term_days))


def _ruins(conn, cfg, day, out):
    for c in conn.execute("SELECT * FROM countries WHERE alive=1").fetchall():
        if c["founded_day"] > day - cfg.ruin_after_days:
            continue
        last = conn.execute("SELECT MAX(day) FROM checkins WHERE country_id=?", (c["id"],)).fetchone()[0]
        if last is None or last <= day - cfg.ruin_after_days:
            _collapse(conn, c["id"], day, f"🏚 Страна {cname(conn, c['id'])} {cfg.ruin_after_days} дней "
                                          f"стояла без дела и развалилась. Её земли снова свободны.")


def _land(conn, cfg, day, rng, out):
    """Терраформирование и его последствия для стран."""
    res = terraform.step(conn, cfg, day, rng)
    out.extend(res["events"])
    lost = {}
    for cid, name in res["sunk"]:
        lost.setdefault(cid, []).append(name)
    for cid, names in lost.items():
        out.append(f"🌊 Море поглотило {', '.join(names)}: страна {cname(conn, cid)} "
                   f"теряет {len(names)} {_plural(len(names), 'клетку', 'клетки', 'клеток')}.")
    frozen = {}
    for cid, name in res["frozen"]:
        frozen.setdefault(cid, []).append(name)
    for cid, names in frozen.items():
        out.append(f"🧊 Ледник накрыл {', '.join(names)} в стране {cname(conn, cid)}. Дохода оттуда больше нет.")
    n = res["counts"]
    parts = []
    if n["sunk"]:
        parts.append(f"под воду {_plural(n['sunk'], 'ушла', 'ушли', 'ушли')} {n['sunk']} "
                     f"{_plural(n['sunk'], 'клетка', 'клетки', 'клеток')}")
    if n["rose"]:
        parts.append(f"из моря {_plural(n['rose'], 'поднялась', 'поднялись', 'поднялись')} {n['rose']}")
    if n["changed"]:
        parts.append(f"местность сменилась на {n['changed']}")
    if parts:
        out.append("🌍 Планета меняется: " + ", ".join(parts) + ".")
    for cid in lost:
        if country(conn, cid)["alive"] and provinces_of(conn, cid) == 0:
            _collapse(conn, cid, day, f"🌊 Страна {cname(conn, cid)} целиком ушла под воду.")


def _plural(n, one, few, many):
    n = abs(n) % 100
    if 10 < n < 20:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many


def _events(conn, rng, out):
    alive = [r["id"] for r in conn.execute("SELECT id FROM countries WHERE alive=1")]
    if not alive:
        return
    for _ in range(rng.choice((1, 1, 2))):
        cid = rng.choice(alive)
        text, gsign, hdelta, sdelta = rng.choice(FUNNY_EVENTS)
        g = rng.randint(10, 40)
        c = country(conn, cid)
        conn.execute("UPDATE countries SET gold=?, happiness=?, soldiers=? WHERE id=?",
                     (max(0, c["gold"] + gsign * g), max(0, min(100, c["happiness"] + hdelta)),
                      c["soldiers"] + sdelta, cid))
        out.append("🎲 " + text.format(c=cname(conn, cid), g=g))


def tick(conn, cfg, rng=None, force=False):
    """Заканчивает текущий день. Возвращает (закрытый_день, новости дня).

    Если ход уже был меньше 20 часов назад, без force ничего не делает.
    """
    rng = rng or random.Random()
    with tx(conn):
        if not force and time.time() - float(get_meta(conn, "last_tick_at", "0")) < 20 * 3600:
            return None, []
        day = current_day(conn)
        counts = _counts(conn, day)
        out = []
        _economy(conn, day, counts, rng, out)
        _wars(conn, day, counts, rng, out)
        _impeachments(conn, day, out)
        _ruins(conn, cfg, day, out)
        _land(conn, cfg, day, rng, out)
        _events(conn, rng, out)
        _elections(conn, cfg, day + 1, rng, out)
        for text in out:
            news(conn, day, "tick", text)
        set_meta(conn, "day", day + 1)
        set_meta(conn, "last_tick_at", time.time())
        now = time.time()
        conn.execute("DELETE FROM sessions WHERE expires_at<?", (now,))
        conn.execute("DELETE FROM login_codes WHERE expires_at<?", (now,))
        conn.execute("DELETE FROM ratelimit WHERE ts<?", (now - 2 * 86400,))
        conn.execute("DELETE FROM proposals WHERE day<?", (day - 3,))
    return day, news_for_day(conn, day)


def news_for_day(conn, day):
    """Новости дня для вестника. Освоение земель сворачивается в одну строку."""
    out, settled = [], {}
    for r in conn.execute("SELECT kind, text FROM news WHERE day=? ORDER BY id", (day,)):
        if r["kind"].startswith("settle:"):
            cid = int(r["kind"].split(":", 1)[1])
            if cid not in settled:
                settled[cid] = 0
                out.append(("settle", cid))
            settled[cid] += 1
        else:
            out.append(r["text"])
    if settled:
        line = "🌱 Освоение земель: " + ", ".join(f"{cname(conn, cid)} +{n}" for cid, n in settled.items()) + "."
        first = out.index(next(x for x in out if isinstance(x, tuple)))
        out = [x for x in out if not isinstance(x, tuple)]
        out.insert(first, line)
    return out


# ---------------------------------------------------------------- состояние для сайта и бота

def country_info(conn, c, neighbours=None):
    if neighbours is None:
        neighbours = neighbours_of(conn, c["id"])
    return {
        "id": c["id"], "name": c["name"], "emoji": c["emoji"], "color": c["color"],
        "gold": c["gold"], "soldiers": c["soldiers"], "happiness": c["happiness"],
        "tax": c["tax"], "military": c["military"], "motto": c["motto"],
        "open_borders": bool(c["open_borders"]), "founded_day": c["founded_day"],
        "ruler": ruler_name(conn, c), "ruler_id": c["ruler_id"],
        "citizens": citizens(conn, c["id"]), "provinces": provinces_of(conn, c["id"]),
        "neighbours": sorted(neighbours), "allies": allies_of(conn, c["id"]),
    }


def public_state(conn, cfg, user=None):
    day = current_day(conn)
    nmap = neighbour_map(_cells(conn))
    countries = [country_info(conn, c, nmap.get(c["id"], set())) for c in
                 conn.execute("SELECT * FROM countries WHERE alive=1 ORDER BY id").fetchall()]
    wars = [dict(attacker=w["attacker"], defender=w["defender"], since=w["started_day"])
            for w in conn.execute("SELECT * FROM wars")]
    newsrows = [dict(day=n["day"], kind=n["kind"], text=n["text"])
                for n in conn.execute("SELECT * FROM news ORDER BY id DESC LIMIT 60")]
    state = {
        "day": day, "width": mapgen.WIDTH, "height": mapgen.HEIGHT,
        "world": get_meta(conn, "world", "earth"), "climate": float(get_meta(conn, "climate", "0")),
        "countries": countries, "wars": wars, "news": newsrows,
        "duties": DUTIES, "tax_options": TAX_OPTIONS, "military_options": MILITARY_OPTIONS,
        "emojis": mapgen.EMOJIS, "terrain": mapgen.TERRAIN, "terrain_codes": mapgen.CODE,
        "income": TERRAIN_INCOME, "settleable": sorted(mapgen.SETTLEABLE), "term_days": cfg.term_days,
        "settle_distance": cfg.settle_distance,
        "bot": cfg.telegram_bot_username, "dev_login": cfg.dev_login, "me": None,
    }
    if user is not None:
        state["me"] = _me(conn, cfg, user, day)
    return state


def map_state(conn):
    """Вся карта в сжатом виде: строка местности, хозяева, столицы и имена суши."""
    rows = conn.execute("SELECT col,row,name,terrain,elevation,owner_id,capital FROM provinces "
                        "ORDER BY row, col").fetchall()
    terrain, owners, names, capitals = [], [], [], []
    for i, p in enumerate(rows):
        code = mapgen.CODE[p["terrain"]]
        if code == "o" and p["elevation"] > -0.15:
            code = "c"  # мелководье, рисуется светлее
        terrain.append(code)
        owners.append(p["owner_id"] or 0)
        names.append(p["name"])
        if p["capital"]:
            capitals.append(i)
    return {"w": mapgen.WIDTH, "h": mapgen.HEIGHT, "t": "".join(terrain), "o": owners,
            "n": names, "cap": capitals}


def _me(conn, cfg, user, day):
    cid = user["country_id"]
    me = {
        "id": user["id"], "name": user["name"], "country": cid, "is_ruler": False,
        "can_vote": can_vote(cfg, user),
        "vote_from": max(user["created_at"], user["citizen_since"]) + cfg.vote_min_age_hours * 3600,
        "move_from": (user["moved_at"] + MOVE_COOLDOWN) if (cid and user["moved_at"]) else 0,
        "checked_in": None, "election": None, "petition": None, "proposals": [], "settle_cost": None,
        "free_spots": len(free_spots(conn, cfg.settle_distance)),
    }
    if not cid:
        return me
    c = country(conn, cid)
    el, cands = candidates(conn, cid)
    myvote = conn.execute("SELECT candidate_id FROM votes WHERE election_id=? AND voter_id=?",
                          (el["id"], user["id"])).fetchone()
    ci = conn.execute("SELECT duty FROM checkins WHERE user_id=? AND day=?", (user["id"], day)).fetchone()
    sigs = conn.execute("SELECT COUNT(*) FROM petitions WHERE country_id=? AND ruler_since_day=?",
                        (cid, c["ruler_since_day"])).fetchone()[0]
    signed = conn.execute("SELECT 1 FROM petitions WHERE country_id=? AND ruler_since_day=? AND user_id=?",
                          (cid, c["ruler_since_day"], user["id"])).fetchone() is not None
    me.update({
        "is_ruler": c["ruler_id"] == user["id"],
        "checked_in": ci["duty"] if ci else None,
        "election": {"closes_day": el["closes_day"], "candidates": cands,
                     "my_vote": myvote["candidate_id"] if myvote else None},
        "petition": {"signatures": sigs, "signed": signed},
        "proposals": [dict(kind=p["kind"], from_id=p["from_id"])
                      for p in conn.execute("SELECT * FROM proposals WHERE to_id=?", (cid,))],
        "settle_cost": settle_cost(provinces_of(conn, cid)),
        "settle_left": cfg.settle_per_day - (c["settled_today"] if c["settle_day"] == day else 0),
    })
    return me


def country_summary(conn, cfg, user):
    """Короткая сводка для бота."""
    if not user["country_id"]:
        return ("Ты пока ни в какой стране.\n"
                "/found Название — поселиться на свободной земле и основать страну\n"
                "/countries — посмотреть страны и вступить в одну из них")
    c = country(conn, user["country_id"])
    info = country_info(conn, c)
    el, cands = candidates(conn, c["id"])
    day = current_day(conn)
    ci = conn.execute("SELECT duty FROM checkins WHERE user_id=? AND day=?", (user["id"], day)).fetchone()
    lines = [
        f"{c['emoji']} <b>{_esc(c['name'])}</b>" + (f" — «{_esc(c['motto'])}»" if c["motto"] else ""),
        f"👑 Правитель: {_esc(info['ruler'])}" + (" (это ты)" if c["ruler_id"] == user["id"] else ""),
        f"👥 {info['citizens']} граждан · 🗺 {info['provinces']} провинций",
        f"💰 {c['gold']} · 🪖 {c['soldiers']} · 🙂 {c['happiness']}% · налог {c['tax']}%",
    ]
    wars = [w for w in conn.execute("SELECT * FROM wars WHERE attacker=? OR defender=?", (c["id"], c["id"]))]
    for w in wars:
        other = w["defender"] if w["attacker"] == c["id"] else w["attacker"]
        lines.append(f"⚔️ Война с {_esc(cname(conn, other))}")
    lines.append(f"🗳 Выборы на ходу дня {el['closes_day']}, кандидатов: {len(cands)}")
    lines.append("✅ Сегодня ты уже на смене" if ci else "⏰ Ты ещё не отметился: /work, /army или /agitate")
    return "\n".join(lines)


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
