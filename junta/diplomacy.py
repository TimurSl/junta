"""Дипломатия: договоры, переписка правителей, шпионаж и предательства."""

import random
import time

from . import auth, mapgen, tech
from .db import current_day, tx

TREATIES = {
    "pact": ("📜 Пакт о ненападении", 10, "напасть можно только ударом в спину"),
    "trade": ("⚖️ Торговый договор", 10, "каждой стороне +4 золота за ход, с флотом вдвое больше"),
}
TRADE_GOLD = 4
NAVAL_REACH = 4
LETTER_MAX = 500
LETTERS_PER_HOUR = 20

MISSIONS = {
    "recon": ("🔭 Разведка", 15, 0.75, "узнать казну, армию, запасы и технологии"),
    "sabotage": ("🧨 Диверсия", 40, 0.55, "сжечь пятую часть еды и дерева"),
    "steal": ("📂 Кража чертежей", 60, 0.45, "украсть половину очков на технологию, которую они знают, а вы нет"),
    "smear": ("🗞 Компромат", 35, 0.6, "уронить счастье у них на 10"),
}


def _pair(a, b):
    return min(a, b), max(a, b)


def treaty(conn, kind, a, b):
    x, y = _pair(a, b)
    return conn.execute("SELECT * FROM treaties WHERE kind=? AND a=? AND b=?", (kind, x, y)).fetchone()


def treaties_of(conn, cid):
    out = []
    for r in conn.execute("SELECT * FROM treaties WHERE a=? OR b=?", (cid, cid)):
        out.append({"kind": r["kind"], "with": r["b"] if r["a"] == cid else r["a"], "until": r["until_day"]})
    return out


def reach(conn, cid, target):
    """Можно ли дотянуться войной: сосед по суше или, с флотом, через море."""
    from . import game
    if target in game.neighbours_of(conn, cid):
        return True
    if not tech.has(conn, cid, "fleet"):
        return False
    mine = [(r["col"], r["row"]) for r in conn.execute("SELECT col,row FROM provinces WHERE owner_id=?", (cid,))]
    theirs = [(r["col"], r["row"]) for r in conn.execute("SELECT col,row FROM provinces WHERE owner_id=?",
                                                         (target,))]
    return any(mapgen.hex_distance(a, b) <= NAVAL_REACH for a in mine for b in theirs)


def offer_treaty(conn, user, target, kind):
    from . import game
    if kind not in TREATIES:
        raise game.GameError("Нет такого договора")
    with tx(conn):
        c = game._require_ruler(conn, user)
        if game.at_war(conn, c["id"], target):
            raise game.GameError("Сначала помиритесь")
        if treaty(conn, kind, c["id"], target):
            raise game.GameError("Такой договор уже действует")
        if game._propose(conn, kind, c["id"], target, user["name"]):
            day = current_day(conn)
            a, b = _pair(c["id"], target)
            conn.execute("INSERT OR REPLACE INTO treaties(kind,a,b,since_day,until_day) VALUES(?,?,?,?,?)",
                         (kind, a, b, day, day + TREATIES[kind][1]))
            game.news(conn, day, "diplomacy", f"✍️ {game.cname(conn, a)} и {game.cname(conn, b)} подписали: "
                                              f"{TREATIES[kind][0]} на {TREATIES[kind][1]} ходов.")
            return True
        return False


def betray(conn, user, target):
    """Удар в спину: объявить войну союзнику или стране, с которой пакт."""
    from . import game
    with tx(conn):
        c = game._require_ruler(conn, user)
        cid = c["id"]
        t = game.country(conn, target)
        if t is None or not t["alive"] or target == cid:
            raise game.GameError("Нет такой страны")
        a, b = _pair(cid, target)
        ally = game.allied(conn, cid, target)
        pact = treaty(conn, "pact", cid, target)
        if not ally and not pact:
            raise game.GameError("Предать можно только союзника или того, с кем пакт. Остальным просто объявляют войну")
        if game.at_war(conn, cid, target):
            raise game.GameError("Вы и так воюете")
        if not reach(conn, cid, target):
            raise game.GameError("До них не дотянуться: нужна общая граница или флот")
        day = current_day(conn)
        conn.execute("DELETE FROM alliances WHERE a=? AND b=?", (a, b))
        conn.execute("DELETE FROM treaties WHERE a=? AND b=?", (a, b))
        conn.execute("INSERT INTO wars(attacker,defender,started_day) VALUES(?,?,?)", (cid, target, day))
        conn.execute("UPDATE countries SET betrayals=betrayals+1, surprise=1, happiness=MAX(0, happiness-10) "
                     "WHERE id=?", (cid,))
        what = "союзника" if ally else "соседа по пакту"
        game.news(conn, day, "war", f"🗡 Удар в спину! {user['name']} ({game.cname(conn, cid)}) нападает на своего "
                                    f"{what} {game.cname(conn, target)}. Первый бой будет внезапным, "
                                    f"но такое не забывают.")


def tick(conn, day, out):
    from . import game
    for r in conn.execute("SELECT * FROM treaties").fetchall():
        if r["until_day"] <= day:
            conn.execute("DELETE FROM treaties WHERE kind=? AND a=? AND b=?", (r["kind"], r["a"], r["b"]))
            out.append(f"⌛ Истёк договор «{TREATIES[r['kind']][0]}» между {game.cname(conn, r['a'])} "
                       f"и {game.cname(conn, r['b'])}.")
        elif r["kind"] == "trade":
            for cid in (r["a"], r["b"]):
                gold = TRADE_GOLD * (2 if tech.has(conn, cid, "fleet") else 1)
                conn.execute("UPDATE countries SET gold=gold+? WHERE id=?", (gold, cid))


# ---------------------------------------------------------------- переписка

def send_letter(conn, user, target, text):
    """Письмо от правителя правителю. Видит действующий правитель страны-получателя."""
    from . import game
    text = clean_long(text, LETTER_MAX)
    with tx(conn):
        c = game._require_ruler(conn, user)
        t = game.country(conn, target)
        if t is None or not t["alive"] or target == c["id"]:
            raise game.GameError("Нет такой страны")
        if auth.rate_limited(conn, f"letter:{user['id']}", LETTERS_PER_HOUR, 3600):
            raise game.GameError("Гонец выдохся. Не больше 20 писем в час")
        cur = conn.execute("INSERT INTO letters(from_cid,to_cid,from_uid,text,day,created_at) VALUES(?,?,?,?,?,?)",
                           (c["id"], target, user["id"], text, current_day(conn), time.time()))
        return cur.lastrowid, t["ruler_id"]


def letters_for(conn, cid, limit=40):
    from . import game
    out = []
    for r in conn.execute("SELECT * FROM letters WHERE (to_cid=? OR from_cid=?) AND hidden=0 ORDER BY id DESC LIMIT ?",
                          (cid, cid, limit)):
        out.append({"id": r["id"], "from": r["from_cid"], "to": r["to_cid"], "author": game.username(conn, r["from_uid"]),
                    "text": r["text"], "day": r["day"], "mine": r["from_cid"] == cid})
    return out


def clean_long(text, limit):
    """Как _clean_text, но сохраняет переносы строк (не больше 8)."""
    from . import game
    if not isinstance(text, str):
        raise game.GameError("Нужен текст")
    lines = [" ".join("".join(ch for ch in ln if ch.isprintable()).split()) for ln in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    squeezed = []
    for ln in lines:
        if ln or (squeezed and squeezed[-1]):
            squeezed.append(ln)
    out = "\n".join(squeezed[:8])
    if not out.strip():
        raise game.GameError("Пустой текст")
    if len(out) > limit:
        raise game.GameError(f"Слишком длинно, максимум {limit} символов")
    return out


# ---------------------------------------------------------------- шпионаж

def spy(conn, user, target, mission, rng=None):
    """Тайная операция против другой страны. Одна в ход. Возвращает текст донесения."""
    from . import game
    rng = rng or random.Random()
    if mission not in MISSIONS:
        raise game.GameError("Нет такой операции")
    name, cost, chance, _ = MISSIONS[mission]
    with tx(conn):
        c = game._require_ruler(conn, user)
        cid = c["id"]
        t = game.country(conn, target)
        if t is None or not t["alive"] or target == cid:
            raise game.GameError("Нет такой страны")
        day = current_day(conn)
        if conn.execute("SELECT 1 FROM spy_missions WHERE country_id=? AND day=?", (cid, day)).fetchone():
            raise game.GameError("Шпион уже на задании. Одна операция в ход")
        if c["gold"] < cost:
            raise game.GameError(f"Шпиону нужно {cost} золота, а в казне {c['gold']}")
        if mission == "steal" and not (tech.known(conn, target) - tech.known(conn, cid)):
            raise game.GameError("У них нет ничего, чего не знаете вы")
        conn.execute("INSERT INTO spy_missions(country_id,day) VALUES(?,?)", (cid, day))
        conn.execute("UPDATE countries SET gold=gold-? WHERE id=?", (cost, cid))
        if tech.has(conn, cid, "espionage"):
            chance += 0.2
        if tech.has(conn, target, "espionage"):
            chance -= 0.25
        if rng.random() >= chance:
            conn.execute("UPDATE countries SET happiness=MAX(0, happiness-5) WHERE id=?", (cid,))
            game.news(conn, day, "spy", f"🕵️ В стране {game.cname(conn, target)} поймали шпиона страны "
                                        f"{game.cname(conn, cid)}. Тот во всём сознался и попросил добавки.")
            return f"❌ {name} провалилась: шпиона поймали, все об этом знают."
        if mission == "recon":
            techs = ", ".join(tech.TECHS[k][0] for k in sorted(tech.known(conn, target))) or "никаких"
            text = (f"{t['emoji']} {t['name']}: 💰 {t['gold']}, 🪖 {t['soldiers']}, 🌾 {t['food']}, 🪵 {t['wood']}, "
                    f"⛏ {t['iron']}, 🙂 {t['happiness']}%, наука {t['science']}. Технологии: {techs}.")
        elif mission == "sabotage":
            food, wood = t["food"] // 5, t["wood"] // 5
            conn.execute("UPDATE countries SET food=food-?, wood=wood-? WHERE id=?", (food, wood, target))
            game.news(conn, day, "spy", f"🔥 В стране {game.cname(conn, target)} ночью сгорели склады. "
                                        f"Виновных не нашли, но все косятся на соседей.")
            text = f"Сожгли {food} еды и {wood} дерева."
        elif mission == "steal":
            k = sorted(tech.known(conn, target) - tech.known(conn, cid))
            key = rng.choice(k)
            pts = tech.TECHS[key][1] // 2
            conn.execute("UPDATE countries SET science=science+?, research=CASE WHEN research='' THEN ? "
                         "ELSE research END WHERE id=?", (pts, key, cid))
            text = f"Украли чертежи: {tech.TECHS[key][0]}, +{pts} очков науки."
        else:
            conn.execute("UPDATE countries SET happiness=MAX(0, happiness-10) WHERE id=?", (target,))
            game.news(conn, day, "spy", f"🗞 По стране {game.cname(conn, target)} гуляют листовки о правителе. "
                                        f"Половина выдумана, но читают все.")
            text = "Компромат разошёлся: счастье у них −10."
        conn.execute("INSERT INTO intel(country_id,target,day,text) VALUES(?,?,?,?)", (cid, target, day, text))
        return f"✅ {name}: {text}"


def intel_for(conn, cid, limit=10):
    return [{"target": r["target"], "day": r["day"], "text": r["text"]} for r in conn.execute(
        "SELECT * FROM intel WHERE country_id=? ORDER BY id DESC LIMIT ?", (cid, limit))]


def catalog():
    return {"treaties": {k: {"name": n, "days": d, "effect": e} for k, (n, d, e) in TREATIES.items()},
            "missions": {k: {"name": n, "cost": c, "chance": round(ch * 100), "effect": e}
                         for k, (n, c, ch, e) in MISSIONS.items()}}
