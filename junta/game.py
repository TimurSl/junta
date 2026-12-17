"""Правила игры: действия игроков и ежедневный ход."""

import random
import time

from . import auth, mapgen
from .db import current_day, get_meta, set_meta, tx

DUTIES = {
    "work": "🛠 Работать",
    "army": "🪖 Служить",
    "propaganda": "📣 Агитировать",
}
TAX_OPTIONS = (10, 25, 50)
MILITARY_OPTIONS = (0, 25, 50, 75)
NPC_RULER = "Голубь Геннадий"
SOLDIER_PRICE = 5
SLOGAN_MAX = 80
DECREE_MAX = 140
MOTTO_MAX = 60


class GameError(Exception):
    pass


def news(conn, day, kind, text):
    conn.execute(
        "INSERT INTO news(day,created_at,kind,text) VALUES(?,?,?,?)",
        (day, time.time(), kind, text),
    )


def _clean_text(text, limit):
    if not isinstance(text, str):
        raise GameError("Нужен текст")
    text = " ".join(text.split())
    if not text:
        raise GameError("Пустой текст")
    if len(text) > limit:
        raise GameError(f"Слишком длинно, максимум {limit} символов")
    return text


def country(conn, cid):
    return conn.execute("SELECT * FROM countries WHERE id=?", (cid,)).fetchone()


def cname(conn, cid):
    c = country(conn, cid)
    return f"{c['emoji']} {c['name']}"


def username(conn, uid):
    row = conn.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
    return row["username"] if row else "???"


def ruler_name(conn, c):
    return username(conn, c["ruler_id"]) if c["ruler_id"] else NPC_RULER


def open_election(conn, cid):
    return conn.execute(
        "SELECT * FROM elections WHERE country_id=? AND closed=0", (cid,)
    ).fetchone()


# ---------------------------------------------------------------- география

def _adjacency(conn):
    cells = {(p["col"], p["row"]): p["owner_id"]
             for p in conn.execute("SELECT col,row,owner_id FROM provinces")}
    return cells


def neighbours_of(conn, cid):
    cells = _adjacency(conn)
    out = set()
    for (c, r), owner in cells.items():
        if owner != cid:
            continue
        for n in mapgen.neighbors(c, r):
            o = cells.get(n)
            if o is not None and o != cid:
                out.add(o)
    return out


def border_provinces(conn, loser, winner):
    """Провинции проигравшего, которые граничат с победителем."""
    cells = _adjacency(conn)
    res = []
    for p in conn.execute("SELECT * FROM provinces WHERE owner_id=?", (loser,)):
        if any(cells.get(n) == winner for n in mapgen.neighbors(p["col"], p["row"])):
            res.append(p)
    return res


def at_war(conn, a, b):
    return conn.execute(
        "SELECT 1 FROM wars WHERE (attacker=? AND defender=?) OR (attacker=? AND defender=?)",
        (a, b, b, a),
    ).fetchone() is not None


def allied(conn, a, b):
    a, b = min(a, b), max(a, b)
    return conn.execute("SELECT 1 FROM alliances WHERE a=? AND b=?", (a, b)).fetchone() is not None


def allies_of(conn, cid):
    return [r["b"] if r["a"] == cid else r["a"]
            for r in conn.execute("SELECT a,b FROM alliances WHERE a=? OR b=?", (cid, cid))]


# ---------------------------------------------------------------- регистрация

def pick_country(conn):
    """Страна с наименьшим числом граждан среди живых."""
    row = conn.execute(
        "SELECT c.id, COUNT(u.id) n FROM countries c LEFT JOIN users u ON u.country_id=c.id "
        "WHERE c.alive=1 GROUP BY c.id ORDER BY n, RANDOM() LIMIT 1"
    ).fetchone()
    return row["id"]


def register(conn, cfg, username_, password, ip, country_id=None):
    auth.validate_credentials(username_, password)
    pw_hash = auth.hash_password(password)  # вне транзакции, это медленно
    with tx(conn):
        if auth.rate_limited(conn, "reg-global", cfg.reg_per_hour_global, 3600):
            raise GameError("Слишком много регистраций за час, попробуй позже")
        if auth.rate_limited(conn, f"reg-ip:{ip}", cfg.reg_per_ip_per_day, 86400):
            raise GameError("С твоего адреса сегодня уже регистрировались. Один человек — один гражданин")
        if conn.execute("SELECT 1 FROM users WHERE name_key=?", (auth.name_key(username_),)).fetchone():
            raise GameError("Такой ник уже занят")
        if country_id is not None:
            c = country(conn, country_id)
            if c is None or not c["alive"]:
                raise GameError("Нет такой страны")
        else:
            country_id = pick_country(conn)
        now = time.time()
        cur = conn.execute(
            "INSERT INTO users(username,name_key,pw_hash,created_at,reg_ip,country_id,citizen_since) "
            "VALUES(?,?,?,?,?,?,?)",
            (username_, auth.name_key(username_), pw_hash, now, ip, country_id, now),
        )
        uid = cur.lastrowid
        token = auth.create_session(conn, uid)
        news(conn, current_day(conn), "citizen",
             f"👶 В стране {cname(conn, country_id)} родился новый гражданин {username_}.")
    return uid, token


def login(conn, cfg, username_, password, ip):
    with tx(conn):
        if auth.rate_limited(conn, f"login-ip:{ip}", cfg.login_per_ip_15min, 900):
            raise GameError("Слишком много попыток входа, подожди 15 минут")
    if not isinstance(username_, str) or not isinstance(password, str):
        raise GameError("Неверный ник или пароль")
    user = auth.check_login(conn, username_, password)
    if user is None:
        raise GameError("Неверный ник или пароль")
    with tx(conn):
        token = auth.create_session(conn, user["id"])
    return user["id"], token


# ---------------------------------------------------------------- гражданин

def can_vote(cfg, user, now=None):
    now = time.time() if now is None else now
    age = cfg.vote_min_age_hours * 3600
    return user["created_at"] <= now - age and user["citizen_since"] <= now - age


def checkin(conn, user, duty):
    if duty not in DUTIES:
        raise GameError("Нет такой работы")
    with tx(conn):
        day = current_day(conn)
        if conn.execute("SELECT 1 FROM checkins WHERE user_id=? AND day=?",
                        (user["id"], day)).fetchone():
            raise GameError("Сегодня ты уже отметился. Приходи после ежедневного хода")
        conn.execute("INSERT INTO checkins(user_id,day,duty,country_id) VALUES(?,?,?,?)",
                     (user["id"], day, duty, user["country_id"]))


def run_for_office(conn, cfg, user, slogan):
    slogan = _clean_text(slogan, SLOGAN_MAX)
    if not can_vote(cfg, user):
        raise GameError(f"Баллотироваться можно через {cfg.vote_min_age_hours} ч после получения гражданства")
    with tx(conn):
        el = open_election(conn, user["country_id"])
        conn.execute(
            "INSERT INTO candidates(election_id,user_id,slogan) VALUES(?,?,?) "
            "ON CONFLICT(election_id,user_id) DO UPDATE SET slogan=excluded.slogan",
            (el["id"], user["id"], slogan),
        )
        news(conn, current_day(conn), "election",
             f"🎤 {user['username']} идёт в правители страны {cname(conn, user['country_id'])} "
             f"с лозунгом «{slogan}».")


def withdraw(conn, user):
    with tx(conn):
        el = open_election(conn, user["country_id"])
        conn.execute("DELETE FROM candidates WHERE election_id=? AND user_id=?", (el["id"], user["id"]))
        conn.execute("DELETE FROM votes WHERE election_id=? AND candidate_id=?", (el["id"], user["id"]))


def vote(conn, cfg, user, candidate_id):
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
            (el["id"], user["id"], candidate_id),
        )


def sign_petition(conn, cfg, user):
    if not can_vote(cfg, user):
        raise GameError("Подписывать петиции можно только опытным гражданам")
    with tx(conn):
        c = country(conn, user["country_id"])
        if not c["ruler_id"]:
            raise GameError("Свергать некого, правит голубь")
        if c["ruler_id"] == user["id"]:
            raise GameError("Нельзя свергнуть самого себя. Хотя попытка смешная")
        conn.execute("INSERT OR IGNORE INTO petitions(country_id,ruler_since_day,user_id) VALUES(?,?,?)",
                     (c["id"], c["ruler_since_day"], user["id"]))


EMIGRATE_COOLDOWN = 7 * 86400


def emigrate(conn, user, target):
    with tx(conn):
        c = country(conn, target)
        if c is None or not c["alive"]:
            raise GameError("Нет такой страны")
        if target == user["country_id"]:
            raise GameError("Ты уже здесь живёшь")
        now = time.time()
        if user["emigrated_at"] > now - EMIGRATE_COOLDOWN:
            raise GameError("Переезжать можно раз в 7 дней")
        old = user["country_id"]
        own = country(conn, old)
        if own["ruler_id"] == user["id"]:
            conn.execute("UPDATE countries SET ruler_id=NULL WHERE id=?", (old,))
            news(conn, current_day(conn), "ruler",
                 f"🏃 Правитель {user['username']} сбежал из страны {cname(conn, old)}. "
                 f"Власть подобрал {NPC_RULER}.")
        el = open_election(conn, old)
        conn.execute("DELETE FROM candidates WHERE election_id=? AND user_id=?", (el["id"], user["id"]))
        conn.execute("DELETE FROM votes WHERE election_id=? AND (voter_id=? OR candidate_id=?)",
                     (el["id"], user["id"], user["id"]))
        conn.execute("UPDATE users SET country_id=?, citizen_since=?, emigrated_at=? WHERE id=?",
                     (target, now, now, user["id"]))
        news(conn, current_day(conn), "citizen",
             f"🧳 {user['username']} эмигрировал из {cname(conn, old)} в {cname(conn, target)}.")


# ---------------------------------------------------------------- правитель

def _require_ruler(conn, user):
    c = country(conn, user["country_id"])
    if c["ruler_id"] != user["id"]:
        raise GameError("Это может только правитель")
    return c


def set_policy(conn, user, tax=None, military=None, motto=None):
    if tax is not None and tax not in TAX_OPTIONS:
        raise GameError("Налог: 10, 25 или 50%")
    if military is not None and military not in MILITARY_OPTIONS:
        raise GameError("Армейский бюджет: 0, 25, 50 или 75%")
    if motto is not None:
        motto = _clean_text(motto, MOTTO_MAX)
    with tx(conn):
        c = _require_ruler(conn, user)
        if tax is not None and tax != c["tax"]:
            conn.execute("UPDATE countries SET tax=? WHERE id=?", (tax, c["id"]))
            news(conn, current_day(conn), "policy",
                 f"💰 {user['username']} ставит в стране {cname(conn, c['id'])} налог {tax}%.")
        if military is not None:
            conn.execute("UPDATE countries SET military=? WHERE id=?", (military, c["id"]))
        if motto is not None:
            conn.execute("UPDATE countries SET motto=? WHERE id=?", (motto, c["id"]))


def decree(conn, user, text):
    text = _clean_text(text, DECREE_MAX)
    with tx(conn):
        c = _require_ruler(conn, user)
        day = current_day(conn)
        if c["last_decree_day"] == day:
            raise GameError("Один указ в день, правитель")
        conn.execute("UPDATE countries SET last_decree_day=? WHERE id=?", (day, c["id"]))
        news(conn, day, "decree",
             f"📜 Указ правителя {user['username']} ({cname(conn, c['id'])}): «{text}»")


def declare_war(conn, user, target):
    with tx(conn):
        c = _require_ruler(conn, user)
        _declare_war(conn, c["id"], target, user["username"])


def _declare_war(conn, cid, target, who):
    t = country(conn, target)
    if t is None or not t["alive"] or target == cid:
        raise GameError("Нет такой страны")
    if target not in neighbours_of(conn, cid):
        raise GameError("Воевать можно только с соседями")
    if allied(conn, cid, target):
        raise GameError("Это твой союзник. Сначала разорви союз")
    if at_war(conn, cid, target):
        raise GameError("Вы и так воюете")
    day = current_day(conn)
    conn.execute("INSERT INTO wars(attacker,defender,started_day) VALUES(?,?,?)", (cid, target, day))
    conn.execute("DELETE FROM proposals WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)",
                 (cid, target, target, cid))
    news(conn, day, "war", f"⚔️ {who} ({cname(conn, cid)}) объявляет войну стране {cname(conn, target)}!")


def _propose(conn, kind, cid, target, who):
    t = country(conn, target)
    if t is None or not t["alive"] or target == cid:
        raise GameError("Нет такой страны")
    day = current_day(conn)
    back = conn.execute("SELECT 1 FROM proposals WHERE kind=? AND from_id=? AND to_id=?",
                        (kind, target, cid)).fetchone()
    if back:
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
        if _propose(conn, "peace", c["id"], target, user["username"]):
            _make_peace(conn, c["id"], target)


def _make_peace(conn, a, b):
    conn.execute("DELETE FROM wars WHERE (attacker=? AND defender=?) OR (attacker=? AND defender=?)",
                 (a, b, b, a))
    news(conn, current_day(conn), "diplomacy", f"🤝 {cname(conn, a)} и {cname(conn, b)} подписали мир.")


def offer_alliance(conn, user, target):
    with tx(conn):
        c = _require_ruler(conn, user)
        if at_war(conn, c["id"], target):
            raise GameError("Сначала помиритесь")
        if allied(conn, c["id"], target):
            raise GameError("Вы уже союзники")
        if _propose(conn, "alliance", c["id"], target, user["username"]):
            a, b = min(c["id"], target), max(c["id"], target)
            conn.execute("INSERT INTO alliances(a,b,since_day) VALUES(?,?,?)", (a, b, current_day(conn)))
            news(conn, current_day(conn), "diplomacy",
                 f"💞 {cname(conn, a)} и {cname(conn, b)} теперь союзники.")


def break_alliance(conn, user, target):
    with tx(conn):
        c = _require_ruler(conn, user)
        a, b = min(c["id"], target), max(c["id"], target)
        if not conn.execute("DELETE FROM alliances WHERE a=? AND b=?", (a, b)).rowcount:
            raise GameError("Вы не союзники")
        news(conn, current_day(conn), "diplomacy",
             f"💔 {user['username']} разрывает союз {cname(conn, a)} и {cname(conn, b)}.")


# ---------------------------------------------------------------- ход

FUNNY_EVENTS = [
    ("В стране {c} голуби объявили забастовку. Почта встала, казна теряет {g} золота.", -1, 0),
    ("В стране {c} нашли клад под подъездом: +{g} золота в казну.", 1, 0),
    ("Учёные страны {c} доказали, что налоги вкусные. Счастье +5.", 0, 5),
    ("В стране {c} отключили вайфай на 15 минут. Счастье −7.", 0, -7),
    ("Армия страны {c} заблудилась в трёх соснах и вернулась с грибами. +{g} золота.", 1, 0),
    ("В стране {c} прошёл фестиваль пельменей. Счастье +6.", 0, 6),
    ("Министр финансов страны {c} перепутал ноль и букву О. Казна −{g}.", -1, 0),
    ("В стране {c} кот сел на кнопку тревоги. Все побежали в армию: +10 солдат.", 0, 0),
]


def _counts(conn, day):
    res = {}
    for r in conn.execute(
        "SELECT country_id, duty, COUNT(*) n FROM checkins WHERE day=? GROUP BY country_id, duty",
        (day,),
    ):
        res.setdefault(r["country_id"], {})[r["duty"]] = r["n"]
    return res


def _economy(conn, day, counts, rng, out):
    for c in conn.execute("SELECT * FROM countries WHERE alive=1").fetchall():
        cnt = counts.get(c["id"], {})
        workers, army, prop = cnt.get("work", 0), cnt.get("army", 0), cnt.get("propaganda", 0)
        nprov = conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id=?", (c["id"],)).fetchone()[0]
        gold = c["gold"] + nprov * 3 + round(workers * 40 * c["tax"] / 100)
        happy = c["happiness"] + {10: 4, 25: 0, 50: -6}.get(c["tax"], 0) + min(prop, 10)
        nwars = conn.execute("SELECT COUNT(*) FROM wars WHERE attacker=? OR defender=?",
                             (c["id"], c["id"])).fetchone()[0]
        happy -= 3 * nwars
        soldiers = c["soldiers"] + army * 2
        budget = gold * c["military"] // 100
        recruits = budget // SOLDIER_PRICE
        gold -= recruits * SOLDIER_PRICE
        soldiers += recruits
        upkeep = soldiers // 10
        gold -= upkeep
        if gold < 0:
            deserters = max(1, soldiers // 10)
            soldiers -= deserters
            gold = 0
            out.append(f"💸 В стране {cname(conn, c['id'])} кончились деньги, {deserters} солдат ушли торговать шаурмой.")
        happy = max(0, min(100, happy))
        if happy < 20 and rng.random() < 0.5:
            lost = gold // 5
            gold -= lost
            out.append(f"🔥 В стране {cname(conn, c['id'])} бунт: народ растащил {lost} золота из казны.")
        conn.execute("UPDATE countries SET gold=?, soldiers=?, happiness=? WHERE id=?",
                     (gold, max(0, soldiers), happy, c["id"]))


def _power(conn, cid, counts, defending):
    c = country(conn, cid)
    morale = 0.5 + c["happiness"] / 100
    p = c["soldiers"] * morale + 3 * counts.get(cid, {}).get("army", 0)
    if defending:
        for a in allies_of(conn, cid):
            p += 0.3 * country(conn, a)["soldiers"]
    return p


def _annex(conn, loser, winner, day, out):
    conn.execute("UPDATE countries SET alive=0, ruler_id=NULL WHERE id=?", (loser,))
    conn.execute("DELETE FROM wars WHERE attacker=? OR defender=?", (loser, loser))
    conn.execute("DELETE FROM alliances WHERE a=? OR b=?", (loser, loser))
    conn.execute("DELETE FROM proposals WHERE from_id=? OR to_id=?", (loser, loser))
    n = conn.execute("UPDATE users SET country_id=? WHERE country_id=?", (winner, loser)).rowcount
    el = open_election(conn, loser)
    if el:
        conn.execute("UPDATE elections SET closed=1 WHERE id=?", (el["id"],))
    out.append(f"☠️ Страна {cname(conn, loser)} стёрта с карты. {n} граждан теперь живут в {cname(conn, winner)}.")


def _wars(conn, day, counts, rng, out):
    for w in conn.execute("SELECT * FROM wars ORDER BY started_day").fetchall():
        a, d = w["attacker"], w["defender"]
        if not (country(conn, a)["alive"] and country(conn, d)["alive"]):
            continue
        if not at_war(conn, a, d):
            continue
        pa = _power(conn, a, counts, False) * rng.uniform(0.75, 1.25)
        pd = _power(conn, d, counts, True) * rng.uniform(0.75, 1.25)
        win, lose = (a, d) if pa > pd else (d, a)
        pw, pl = max(pa, pd), min(pa, pd)
        for cid, frac in ((win, 0.10), (lose, 0.25)):
            conn.execute("UPDATE countries SET soldiers=CAST(soldiers*? AS INTEGER) WHERE id=?",
                         (1 - frac, cid))
        grabs = 2 if pl == 0 or pw / max(pl, 1) > 2 else 1
        taken = []
        for _ in range(grabs):
            border = border_provinces(conn, lose, win)
            if not border:
                break
            border.sort(key=lambda p: (p["capital"], rng.random()))
            p = border[0]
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
        if conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id=?", (lose,)).fetchone()[0] == 0:
            _annex(conn, lose, win, day, out)


def _impeachments(conn, cfg, day, out):
    for c in conn.execute("SELECT * FROM countries WHERE alive=1 AND ruler_id IS NOT NULL").fetchall():
        sigs = conn.execute(
            "SELECT COUNT(*) FROM petitions WHERE country_id=? AND ruler_since_day=?",
            (c["id"], c["ruler_since_day"]),
        ).fetchone()[0]
        active = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM checkins WHERE country_id=? AND day>?",
            (c["id"], day - 3),
        ).fetchone()[0]
        if sigs >= 3 and sigs * 2 > max(active, 1):
            out.append(f"🏴 Революция! Граждане страны {cname(conn, c['id'])} свергли правителя "
                       f"{username(conn, c['ruler_id'])}. Досрочные выборы пройдут на следующем ходу.")
            conn.execute("UPDATE countries SET ruler_id=NULL WHERE id=?", (c["id"],))
            conn.execute("UPDATE elections SET closes_day=MIN(closes_day, ?) WHERE country_id=? AND closed=0",
                         (day + 2, c["id"]))


def _elections(conn, cfg, day, rng, out):
    now = time.time()
    for el in conn.execute("SELECT * FROM elections WHERE closed=0 AND closes_day<=?", (day,)).fetchall():
        cid = el["country_id"]
        # голос считается, только если избиратель всё ещё гражданин и не новичок
        rows = conn.execute(
            "SELECT v.candidate_id, COUNT(*) n FROM votes v "
            "JOIN users voter ON voter.id=v.voter_id "
            "JOIN users cand ON cand.id=v.candidate_id "
            "WHERE v.election_id=? AND voter.country_id=? AND cand.country_id=? "
            "AND voter.banned=0 AND voter.citizen_since<=? AND voter.created_at<=? "
            "GROUP BY v.candidate_id ORDER BY n DESC",
            (el["id"], cid, cid, now - cfg.vote_min_age_hours * 3600,
             now - cfg.vote_min_age_hours * 3600),
        ).fetchall()
        winner = None
        if rows:
            top = rows[0]["n"]
            winner = rng.choice([r["candidate_id"] for r in rows if r["n"] == top])
            total = sum(r["n"] for r in rows)
            out.append(f"🗳 В стране {cname(conn, cid)} выборы выиграл {username(conn, winner)}: "
                       f"{top} из {total} голосов.")
        else:
            lottery = conn.execute(
                "SELECT DISTINCT c.user_id FROM checkins c JOIN users u ON u.id=c.user_id "
                "WHERE c.country_id=? AND c.day>=? AND u.country_id=? AND u.banned=0",
                (cid, day - 3, cid),
            ).fetchall()
            if lottery:
                winner = rng.choice(lottery)["user_id"]
                out.append(f"🎰 В стране {cname(conn, cid)} никто не проголосовал, поэтому правителя выбрали "
                           f"лотереей. Поздравляем, {username(conn, winner)}!")
            else:
                out.append(f"🐦 В стране {cname(conn, cid)} на выборы никто не пришёл. Правит {NPC_RULER}.")
        conn.execute("UPDATE elections SET closed=1, winner_id=? WHERE id=?", (winner, el["id"]))
        conn.execute("UPDATE countries SET ruler_id=?, ruler_since_day=? WHERE id=?", (winner, day, cid))
        conn.execute("INSERT INTO elections(country_id,opened_day,closes_day) VALUES(?,?,?)",
                     (cid, day, day + cfg.term_days))


def _npc(conn, day, rng, out):
    for c in conn.execute("SELECT * FROM countries WHERE alive=1 AND ruler_id IS NULL").fetchall():
        if rng.random() < 0.04:
            targets = [t for t in neighbours_of(conn, c["id"])
                       if not at_war(conn, c["id"], t) and not allied(conn, c["id"], t)]
            if targets:
                t = rng.choice(sorted(targets))
                conn.execute("INSERT INTO wars(attacker,defender,started_day) VALUES(?,?,?)", (c["id"], t, day))
                out.append(f"🐦 {NPC_RULER} ({cname(conn, c['id'])}) клюнул карту и случайно объявил войну "
                           f"стране {cname(conn, t)}.")


def _events(conn, rng, out):
    alive = [r["id"] for r in conn.execute("SELECT id FROM countries WHERE alive=1")]
    if not alive:
        return
    for _ in range(rng.choice((1, 1, 2))):
        cid = rng.choice(alive)
        text, gsign, hdelta = rng.choice(FUNNY_EVENTS)
        g = rng.randint(10, 60)
        c = country(conn, cid)
        gold = max(0, c["gold"] + gsign * g)
        happy = max(0, min(100, c["happiness"] + hdelta))
        soldiers = c["soldiers"] + (10 if "тревоги" in text else 0)
        conn.execute("UPDATE countries SET gold=?, happiness=?, soldiers=? WHERE id=?",
                     (gold, happy, soldiers, cid))
        out.append("🎲 " + text.format(c=cname(conn, cid), g=g))


def tick(conn, cfg, rng=None, force=False):
    """Заканчивает текущий день. Возвращает (закрытый_день, список новостей).

    Защита от двойного запуска: если ход уже был меньше 20 часов назад, без force ничего не делаем.
    """
    rng = rng or random.Random()
    with tx(conn):
        last = float(get_meta(conn, "last_tick_at", "0"))
        if not force and time.time() - last < 20 * 3600:
            return None, []
        day = current_day(conn)
        counts = _counts(conn, day)
        out = []
        _economy(conn, day, counts, rng, out)
        _wars(conn, day, counts, rng, out)
        _impeachments(conn, cfg, day, out)
        _npc(conn, day, rng, out)
        _events(conn, rng, out)
        new_day = day + 1
        _elections(conn, cfg, new_day, rng, out)
        for text in out:
            news(conn, day, "tick", text)
        set_meta(conn, "day", new_day)
        set_meta(conn, "last_tick_at", time.time())
        conn.execute("DELETE FROM sessions WHERE expires_at<?", (time.time(),))
        conn.execute("DELETE FROM ratelimit WHERE ts<?", (time.time() - 2 * 86400,))
        conn.execute("DELETE FROM proposals WHERE day<?", (day - 3,))
    return day, out


# ---------------------------------------------------------------- состояние для фронта

def public_state(conn, cfg, user=None):
    day = current_day(conn)
    countries = []
    for c in conn.execute("SELECT * FROM countries ORDER BY id").fetchall():
        citizens = conn.execute("SELECT COUNT(*) FROM users WHERE country_id=?", (c["id"],)).fetchone()[0]
        nprov = conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id=?", (c["id"],)).fetchone()[0]
        countries.append({
            "id": c["id"], "name": c["name"], "emoji": c["emoji"], "color": c["color"],
            "alive": bool(c["alive"]), "gold": c["gold"], "soldiers": c["soldiers"],
            "happiness": c["happiness"], "tax": c["tax"], "military": c["military"],
            "motto": c["motto"], "ruler": ruler_name(conn, c), "ruler_is_npc": c["ruler_id"] is None,
            "citizens": citizens, "provinces": nprov,
            "neighbours": sorted(neighbours_of(conn, c["id"])) if c["alive"] else [],
            "allies": allies_of(conn, c["id"]),
        })
    provinces = [dict(id=p["id"], col=p["col"], row=p["row"], name=p["name"],
                      owner=p["owner_id"], capital=bool(p["capital"]))
                 for p in conn.execute("SELECT * FROM provinces")]
    wars = [dict(attacker=w["attacker"], defender=w["defender"], since=w["started_day"])
            for w in conn.execute("SELECT * FROM wars")]
    newsrows = [dict(day=n["day"], kind=n["kind"], text=n["text"])
                for n in conn.execute("SELECT * FROM news ORDER BY id DESC LIMIT 60")]
    state = {
        "day": day, "width": mapgen.WIDTH, "height": mapgen.HEIGHT,
        "countries": countries, "provinces": provinces, "wars": wars, "news": newsrows,
        "duties": DUTIES, "tax_options": TAX_OPTIONS, "military_options": MILITARY_OPTIONS,
        "term_days": cfg.term_days, "me": None,
    }
    if user is not None:
        state["me"] = _me(conn, cfg, user, day)
    return state


def _me(conn, cfg, user, day):
    cid = user["country_id"]
    c = country(conn, cid)
    el = open_election(conn, cid)
    cands = []
    for r in conn.execute(
        "SELECT c.user_id, c.slogan, u.username, "
        "(SELECT COUNT(*) FROM votes v WHERE v.election_id=c.election_id AND v.candidate_id=c.user_id) n "
        "FROM candidates c JOIN users u ON u.id=c.user_id WHERE c.election_id=? ORDER BY n DESC",
        (el["id"],),
    ):
        cands.append(dict(id=r["user_id"], name=r["username"], slogan=r["slogan"], votes=r["n"]))
    myvote = conn.execute("SELECT candidate_id FROM votes WHERE election_id=? AND voter_id=?",
                          (el["id"], user["id"])).fetchone()
    ci = conn.execute("SELECT duty FROM checkins WHERE user_id=? AND day=?", (user["id"], day)).fetchone()
    sigs = conn.execute("SELECT COUNT(*) FROM petitions WHERE country_id=? AND ruler_since_day=?",
                        (cid, c["ruler_since_day"])).fetchone()[0]
    signed = conn.execute(
        "SELECT 1 FROM petitions WHERE country_id=? AND ruler_since_day=? AND user_id=?",
        (cid, c["ruler_since_day"], user["id"])).fetchone() is not None
    proposals = [dict(kind=p["kind"], from_id=p["from_id"])
                 for p in conn.execute("SELECT * FROM proposals WHERE to_id=?", (cid,))]
    vote_at = max(user["created_at"], user["citizen_since"]) + cfg.vote_min_age_hours * 3600
    return {
        "id": user["id"], "name": user["username"], "country": cid,
        "is_ruler": c["ruler_id"] == user["id"],
        "can_vote": can_vote(cfg, user), "vote_from": vote_at,
        "checked_in": ci["duty"] if ci else None,
        "election": {"closes_day": el["closes_day"], "candidates": cands,
                     "my_vote": myvote["candidate_id"] if myvote else None},
        "petition": {"signatures": sigs, "signed": signed},
        "proposals": proposals,
    }


def news_for_day(conn, day):
    return [r["text"] for r in conn.execute(
        "SELECT text FROM news WHERE day=? ORDER BY id", (day,))]
