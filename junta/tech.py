"""Дерево технологий и защита от снежного кома."""

from .db import current_day, tx

# ключ: (название, стоимость в очках науки, что нужно открыть раньше, что даёт)
TECHS = {
    "agriculture": ("🌾 Севооборот", 12, (), "земля даёт на 20% больше еды"),
    "tools": ("🔨 Железные орудия", 12, (), "работа на смене приносит на 25% больше золота"),
    "masonry": ("🧱 Каменные стены", 15, (), "обороняться на 15% легче"),
    "printing": ("📜 Печатный станок", 15, (), "агитация поднимает счастье вдвое сильнее"),
    "medicine": ("⚗️ Медицина", 22, ("agriculture",), "крестьяне плодятся в полтора раза быстрее, чума косит вдвое меньше"),
    "fleet": ("⛵ Флот", 25, ("tools",), "торговые договоры приносят вдвое больше, можно воевать через море на 4 клетки"),
    "gunpowder": ("💥 Порох", 30, ("tools", "masonry"), "армия бьёт на 25% сильнее"),
    "bureaucracy": ("🗂 Бюрократия", 25, ("printing",), "содержание большой страны вдвое дешевле, бунтов меньше"),
    "espionage": ("🕵️ Тайная полиция", 22, ("printing",), "свои шпионы успешнее, чужие чаще попадаются"),
    "railroad": ("🚂 Железная дорога", 45, ("gunpowder",), "освоение земли на 30% дешевле и одна клетка в ход сверху"),
}
STUDY_SCIENCE = 2     # очков за смену «Изучать»
BASE_SCIENCE = 1      # каждый ход сам по себе
SMALL = 6             # страна до стольких клеток считается маленькой
BIG = 10              # с такого размера начинается содержание чиновников
REBEL_FROM = 16       # с такого размера окраины могут отколоться


def has(conn, cid, key):
    return conn.execute("SELECT 1 FROM techs WHERE country_id=? AND tech=?", (cid, key)).fetchone() is not None


def known(conn, cid):
    return {r["tech"] for r in conn.execute("SELECT tech FROM techs WHERE country_id=?", (cid,))}


def available(conn, cid):
    k = known(conn, cid)
    return [t for t, (_, _, req, _) in TECHS.items() if t not in k and all(r in k for r in req)]


def public(conn, cid):
    k = known(conn, cid)
    c = conn.execute("SELECT science, research FROM countries WHERE id=?", (cid,)).fetchone()
    return {"known": sorted(k), "available": available(conn, cid),
            "science": c["science"] if c else 0, "research": c["research"] if c else ""}


def catalog():
    return {k: {"name": n, "cost": cost, "requires": list(req), "effect": eff}
            for k, (n, cost, req, eff) in TECHS.items()}


def set_research(conn, user, key):
    from . import game
    with tx(conn):
        c = game._require_ruler(conn, user)
        if key not in TECHS:
            raise game.GameError("Нет такой технологии")
        if key not in available(conn, c["id"]):
            raise game.GameError("Сначала откройте то, на чём она стоит, или она уже открыта")
        conn.execute("UPDATE countries SET research=? WHERE id=?", (key, c["id"]))


def science_income(conn, c, studies, nprov, smallest=False):
    s = BASE_SCIENCE + studies * STUDY_SCIENCE + nprov // 5
    if smallest:
        s += 2  # догоняющим легче учиться у соседей
    return s


def tick(conn, day, counts, out):
    from . import game
    rows = conn.execute("SELECT * FROM countries WHERE alive=1").fetchall()
    sizes = {c["id"]: game.provinces_of(conn, c["id"]) for c in rows}
    for c in rows:
        small = sizes[c["id"]] <= SMALL
        sci = c["science"] + science_income(conn, c, counts.get(c["id"], {}).get("study", 0), sizes[c["id"]], small)
        research = c["research"]
        if research and research in available(conn, c["id"]):
            cost = TECHS[research][1]
            if sci >= cost:
                sci -= cost
                conn.execute("INSERT OR IGNORE INTO techs(country_id,tech,day) VALUES(?,?,?)", (c["id"], research, day))
                out.append(f"🔬 Страна {game.cname(conn, c['id'])} открыла: {TECHS[research][0]}. "
                           f"Теперь {TECHS[research][3]}.")
                nxt = available(conn, c["id"])
                research = nxt[0] if len(nxt) == 1 else ""
        conn.execute("UPDATE countries SET science=?, research=? WHERE id=?", (min(sci, 200), research, c["id"]))


def upkeep(conn, cid, nprov):
    """Содержание чиновников большой страны в золоте за ход."""
    if nprov <= BIG:
        return 0
    cost = (nprov - BIG) * 2
    if has(conn, cid, "bureaucracy"):
        cost //= 2
    return cost


def unrest(conn, cid, nprov):
    """Насколько большая страна теряет счастье каждый ход."""
    if nprov <= BIG:
        return 0
    u = (nprov - BIG) // 4 + 1
    if has(conn, cid, "bureaucracy"):
        u //= 2
    return u


def secession(conn, day, rng, out):
    """Огромные несчастные страны теряют окраины: те объявляют себя вольными землями."""
    from . import game
    for c in conn.execute("SELECT * FROM countries WHERE alive=1").fetchall():
        n = game.provinces_of(conn, c["id"])
        if n < REBEL_FROM or c["happiness"] >= 50:
            continue
        chance = (n - REBEL_FROM + 1) * 0.03 * (0.5 if has(conn, c["id"], "bureaucracy") else 1)
        if rng.random() >= chance:
            continue
        edge = conn.execute("SELECT * FROM provinces WHERE owner_id=? AND capital=0 ORDER BY RANDOM() LIMIT 1",
                            (c["id"],)).fetchone()
        if edge is None:
            continue
        conn.execute("UPDATE provinces SET owner_id=NULL WHERE id=?", (edge["id"],))
        out.append(f"🏴 {edge['name']} устала от столицы страны {game.cname(conn, c['id'])} и объявила себя "
                   f"вольной землёй. Большой стране трудно угодить всем.")


def state(conn, cid):
    return public(conn, cid) | {"day": current_day(conn)}
