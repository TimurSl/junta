"""Сезоны, цели победы и общемировые кризисы.

Сезон длится cfg.season_days ходов. В начале выбирается цель победы, в конце подводятся
итоги, лучшие попадают в «Зал славы», игроки получают титулы, и мир создаётся заново.
"""

import json
import math
import random
import time

from . import mapgen
from .db import current_day, get_meta, set_meta

GOALS = {
    "wonder": {
        "name": "🗿 Чудо света",
        "text": "Где-то на карте стоит Чудо света. Побеждает страна, которая продержит его 10 ходов подряд, "
                "а если никто не успеет, то та, что держит его в конце сезона.",
    },
    "winter": {
        "name": "❄️ Великая зима",
        "text": "Со второй трети сезона приходит Великая зима: земля даёт вдвое меньше еды. "
                "Побеждает страна, где к концу сезона больше всего живых людей.",
    },
    "coalition": {
        "name": "🤝 Великая коалиция",
        "text": "Побеждает союзный блок, который первым займёт половину всей освоенной земли. "
                "Если никто не успеет, то самый большой блок к концу сезона.",
    },
}
WONDER_HOLD = 10
WONDERS = ["Чёрный обелиск", "Колосс из ржавчины", "Висячие огороды", "Последний маяк", "Башня до неба",
           "Великий сундук", "Каменный голубь"]

CRISES = {
    "plague": {
        "name": "🐀 Чёрная чума",
        "start": "🐀 По миру пошла Чёрная чума. Каждый ход умирает каждый двадцатый крестьянин. "
                 "Если правители вместе соберут золото на лекарей, чума отступит.",
        "res": "gold", "per_country": 30,
        "win": "💉 Лекари на общие деньги победили чуму. Мир выдохнул, щедрые страны радуются.",
        "fail": "⚰️ Чума ушла сама, забрав с собой многих. Страны, что не дали ни монеты, потеряли пятую часть крестьян.",
    },
    "barbarians": {
        "name": "🐗 Орда варваров",
        "start": "🐗 С края карты пришла Орда варваров. Каждый ход она грабит одну страну. "
                 "Если правители вместе выставят солдат, орду разобьют.",
        "res": "soldiers", "per_country": 15,
        "win": "🗡 Объединённое войско разбило Орду варваров. Барды уже сочиняют, правда, без рифмы.",
        "fail": "🐗 Орда награбилась и ушла за горизонт. Обещала вернуться.",
    },
    "flood": {
        "name": "🌊 Великий потоп",
        "start": "🌊 Океан поднимается быстрее обычного: начался Великий потоп. "
                 "Если правители вместе соберут дерево на дамбы, вода отступит.",
        "res": "wood", "per_country": 20,
        "win": "🧱 Общие дамбы выдержали. Океан ворчит, но отступает.",
        "fail": "🌊 Дамбы так никто и не построил. Последняя волна смыла ещё несколько берегов.",
    },
    "ash": {
        "name": "🌋 Пепельное небо",
        "start": "🌋 Где-то проснулся вулкан, небо затянуло пеплом, урожаи упали почти вдвое. "
                 "Если правители вместе соберут железо на огромные мехи, пепел разгонят.",
        "res": "iron", "per_country": 6,
        "win": "🌬 Огромные мехи разогнали пепел. Солнце вернулось и сделало вид, что никуда не уходило.",
        "fail": "🌫 Пепел осел сам. Урожай этого года запомнят надолго.",
    },
}
CRISIS_DAYS = 6
CRISIS_CHANCE = 0.12
CRISIS_GAP = 6
RES_NAMES = {"gold": "золото", "soldiers": "солдаты", "wood": "дерево", "iron": "железо", "food": "еда"}


# ---------------------------------------------------------------- состояние сезона

def info(conn):
    n = int(get_meta(conn, "season", "1"))
    start = int(get_meta(conn, "season_start", "1"))
    end = int(get_meta(conn, "season_end", str(start + 45)))
    goal = get_meta(conn, "season_goal", "wonder")
    return {"number": n, "start": start, "end": end, "goal": goal,
            "goal_name": GOALS[goal]["name"], "goal_text": GOALS[goal]["text"],
            "winter_from": winter_from(start, end),
            "wonder_holder": int(get_meta(conn, "wonder_holder", "0") or 0),
            "wonder_days": int(get_meta(conn, "wonder_days", "0") or 0)}


def winter_from(start, end):
    return start + (end - start) // 3


def winter(conn, day):
    s = info(conn)
    return s["goal"] == "winter" and day >= s["winter_from"]


def start(conn, cfg, number, day, announce=True, rng=None):
    """Начинает сезон: цель, чудо света. Мир к этому моменту уже создан."""
    rng = rng or random.Random(f"{cfg.seed}:season:{number}")
    goal = rng.choice(sorted(GOALS))
    set_meta(conn, "season", number)
    set_meta(conn, "season_start", day)
    set_meta(conn, "season_end", day + cfg.season_days)
    set_meta(conn, "season_goal", goal)
    set_meta(conn, "wonder_holder", 0)
    set_meta(conn, "wonder_days", 0)
    conn.execute("UPDATE provinces SET wonder=0")
    if goal == "wonder":
        land = [r["id"] for r in conn.execute(
            "SELECT id FROM provinces WHERE terrain IN ({}) AND owner_id IS NULL".format(
                ",".join("?" * len(mapgen.SETTLEABLE))), sorted(mapgen.SETTLEABLE))]
        if land:
            pid = rng.choice(land)
            conn.execute("UPDATE provinces SET wonder=1 WHERE id=?", (pid,))
            set_meta(conn, "wonder_name", rng.choice(WONDERS))
    if announce:
        s = info(conn)
        _news(conn, day, f"🏁 Начался сезон {number}. Цель: {s['goal_name']}. {s['goal_text']}")


def _news(conn, day, text):
    conn.execute("INSERT INTO news(day,created_at,kind,text) VALUES(?,?,?,?)", (day, time.time(), "season", text))


def wonder_province(conn):
    return conn.execute("SELECT * FROM provinces WHERE wonder=1").fetchone()


# ---------------------------------------------------------------- очки

def people(c, citizens):
    return citizens * 10 + c["peasants"] + c["soldiers"] // 2


def blocs(conn):
    """Союзные блоки: связные компоненты союзов. Каждая страна в одном блоке."""
    alive = [r["id"] for r in conn.execute("SELECT id FROM countries WHERE alive=1")]
    parent = {c: c for c in alive}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for r in conn.execute("SELECT a, b FROM alliances"):
        if r["a"] in parent and r["b"] in parent:
            parent[find(r["a"])] = find(r["b"])
    out = {}
    for c in alive:
        out.setdefault(find(c), []).append(c)
    return list(out.values())


def standings(conn):
    """Таблица сезона: [(страна, очки цели, общий счёт)], лучший первый."""
    from . import game
    s = info(conn)
    rows = conn.execute("SELECT * FROM countries WHERE alive=1").fetchall()
    land = {r["owner_id"]: r["n"] for r in conn.execute(
        "SELECT owner_id, COUNT(*) n FROM provinces WHERE owner_id IS NOT NULL GROUP BY owner_id")}
    general = {}
    for c in rows:
        general[c["id"]] = land.get(c["id"], 0) * 3 + people(c, game.citizens(conn, c["id"])) + c["gold"] // 50
    goal = {}
    if s["goal"] == "wonder":
        holder = s["wonder_holder"]
        for c in rows:
            goal[c["id"]] = s["wonder_days"] * 100 if c["id"] == holder else 0
    elif s["goal"] == "winter":
        for c in rows:
            goal[c["id"]] = people(c, game.citizens(conn, c["id"]))
    else:
        total = max(1, sum(land.values()))
        for bloc in blocs(conn):
            share = round(100 * sum(land.get(c, 0) for c in bloc) / total)
            for c in bloc:
                goal[c] = share
    table = [(c, goal.get(c["id"], 0), general[c["id"]]) for c in rows]
    table.sort(key=lambda t: (t[1], t[2]), reverse=True)
    return table


def public(conn):
    """Для сайта и бота: сезон, цель, таблица, кризис, зал славы."""
    s = info(conn)
    day = current_day(conn)
    wp = wonder_province(conn)
    s["wonder"] = None
    if wp is not None:
        s["wonder"] = {"col": wp["col"], "row": wp["row"], "name": get_meta(conn, "wonder_name", "Чудо света"),
                       "province": wp["name"], "owner": wp["owner_id"], "hold": WONDER_HOLD}
    s["day"] = day
    s["left"] = max(0, s["end"] - day)
    s["table"] = [{"id": c["id"], "name": c["name"], "emoji": c["emoji"], "goal": g, "score": sc}
                  for c, g, sc in standings(conn)[:10]]
    s["crisis"] = crisis_public(conn)
    s["hall"] = [dict(r) for r in conn.execute("SELECT * FROM hall_of_fame ORDER BY season DESC, place LIMIT 30")]
    s["winter"] = winter(conn, day)
    return s


def titles_of(conn, uid):
    return [r["title"] for r in conn.execute("SELECT title FROM awards WHERE user_id=? ORDER BY id DESC", (uid,))]


# ---------------------------------------------------------------- ход: чудо, коалиция, конец сезона

def tick(conn, cfg, day, rng, out):
    """Вызывается в конце хода. Возвращает True, если сезон закончился и мир создан заново."""
    from . import game
    s = info(conn)
    winner = None
    if s["goal"] == "wonder":
        wp = wonder_province(conn)
        holder = wp["owner_id"] if wp is not None else None
        name = get_meta(conn, "wonder_name", "Чудо света")
        if holder and holder == s["wonder_holder"]:
            days = s["wonder_days"] + 1
        elif holder:
            days = 1
            out.append(f"🗿 {name} теперь в руках страны {game.cname(conn, holder)}. Счёт пошёл: 1 из {WONDER_HOLD}.")
        else:
            days = 0
        set_meta(conn, "wonder_holder", holder or 0)
        set_meta(conn, "wonder_days", days)
        if holder and days >= WONDER_HOLD:
            winner = holder
            out.append(f"🗿 Страна {game.cname(conn, holder)} удержала {name} {WONDER_HOLD} ходов подряд.")
        elif holder and days in (5, 8):
            out.append(f"🗿 {game.cname(conn, holder)} держит {name} уже {days} из {WONDER_HOLD} ходов. "
                       f"Если никто не отнимет, сезон за ней.")
    elif s["goal"] == "coalition":
        total = conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id IS NOT NULL").fetchone()[0]
        for bloc in blocs(conn):
            if len(bloc) < 2:
                continue
            have = conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id IN ({})".format(
                ",".join("?" * len(bloc))), bloc).fetchone()[0]
            if total >= 20 and have * 2 >= total:
                winner = max(bloc, key=lambda c: game.provinces_of(conn, c))
                out.append("🤝 Коалиция " + ", ".join(game.cname(conn, c) for c in bloc) +
                           " заняла половину мира.")
                break
    elif s["goal"] == "winter" and day + 1 == s["winter_from"]:
        out.append("❄️ Пришла Великая зима. До конца сезона земля даёт вдвое меньше еды. Держитесь.")
    if winner is None and day + 1 >= s["end"]:
        winner = 0  # время вышло: итоги по таблице
    if winner is None:
        left = s["end"] - day - 1
        if left in (7, 3, 1):
            out.append(f"⏳ До конца сезона {s['number']} {left} {game._plural(left, 'ход', 'хода', 'ходов')}.")
        return False
    finish(conn, cfg, day, rng, out, early_winner=winner or None)
    return True


def finish(conn, cfg, day, rng, out, early_winner=None):
    from . import game, mapgen as mg
    s = info(conn)
    table = standings(conn)
    if early_winner:
        table.sort(key=lambda t: (t[0]["id"] != early_winner,))
        if s["goal"] == "coalition":
            bloc = next((b for b in blocs(conn) if early_winner in b), [early_winner])
            table.sort(key=lambda t: (t[0]["id"] not in bloc, -t[2]))
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"🏆 Сезон {s['number']} окончен. Цель была: {s['goal_name']}."]
    for place, (c, g, sc) in enumerate(table[:3], 1):
        ruler = game.username(conn, c["ruler_id"]) if c["ruler_id"] else ""
        conn.execute("INSERT INTO hall_of_fame(season,place,goal,country,emoji,ruler,score,day) "
                     "VALUES(?,?,?,?,?,?,?,?)", (s["number"], place, s["goal"], c["name"], c["emoji"], ruler,
                                                 sc, day))
        lines.append(f"{medals[place - 1]} {c['emoji']} {c['name']}" + (f", правитель {ruler}" if ruler else ""))
        title_ruler = ["👑 Владыка", "🥈 Князь", "🥉 Барон"][place - 1] + f" сезона {s['number']}"
        title_people = ["🎖 Ветеран победы", "🎗 Серебряный гражданин", "🎗 Бронзовый гражданин"][place - 1] + \
            f" сезона {s['number']}"
        for u in conn.execute("SELECT id FROM users WHERE country_id=?", (c["id"],)).fetchall():
            t = title_ruler if u["id"] == c["ruler_id"] else title_people
            conn.execute("INSERT INTO awards(season,user_id,title) VALUES(?,?,?)", (s["number"], u["id"], t))
    # личные награды: ударник (больше всех смен) и полководец (больше всех командований)
    for duty, title in ((None, "🛠 Ударник"), ("command", "⭐ Полководец"), ("propaganda", "📣 Глашатай")):
        q = "SELECT user_id, COUNT(*) n FROM checkins WHERE day>=?" + (" AND duty=?" if duty else "") + \
            " GROUP BY user_id ORDER BY n DESC LIMIT 1"
        row = conn.execute(q, (s["start"], duty) if duty else (s["start"],)).fetchone()
        if row and row["n"] >= 3:
            conn.execute("INSERT INTO awards(season,user_id,title) VALUES(?,?,?)",
                         (s["number"], row["user_id"], f"{title} сезона {s['number']}"))
            lines.append(f"{title}: {game.username(conn, row['user_id'])}, {row['n']} смен.")
    out.extend(lines)
    # новый мир
    number = s["number"] + 1
    world = cfg.world if number % 2 or cfg.world != "earth" else "random"
    seed = int(cfg.seed) + number * 7919
    conn.execute("UPDATE countries SET alive=0, ruler_id=NULL WHERE alive=1")
    conn.execute("UPDATE users SET country_id=NULL, role='worker', citizen_since=0, moved_at=0")
    for table_name in ("wars", "alliances", "proposals", "elections", "candidates", "votes", "petitions",
                       "treaties", "crisis_aid", "trials", "trial_votes", "intel", "spy_missions"):
        conn.execute(f"DELETE FROM {table_name}")
    conn.execute("UPDATE crises SET state='over' WHERE state='active'")
    conn.execute("DELETE FROM provinces")
    conn.executemany(
        "INSERT INTO provinces(col,row,name,terrain,elevation,moisture,deposit) VALUES(?,?,?,?,?,?,?)",
        [(p["col"], p["row"], p["name"], p["terrain"], p["elevation"], p["moisture"], p["deposit"])
         for p in mg.generate(seed, world)])
    set_meta(conn, "seed", seed)
    set_meta(conn, "world", world)
    set_meta(conn, "climate", 0)
    start(conn, cfg, number, day + 1, announce=False, rng=rng)
    n = info(conn)
    where = "знакомые материки" if world == "earth" else "новая, никем не виданная планета"
    out.append(f"🌑 Старый мир погас. Из тумана проступает {where}. Сезон {number}: {n['goal_name']}. "
               f"{n['goal_text']} Все снова равны: заселяйтесь.")


# ---------------------------------------------------------------- кризисы

def active_crisis(conn):
    return conn.execute("SELECT * FROM crises WHERE state='active' ORDER BY id DESC LIMIT 1").fetchone()


def crisis_public(conn):
    c = active_crisis(conn)
    if c is None:
        return None
    k = CRISES[c["kind"]]
    aid = [{"country": r["country_id"], "amount": r["amount"]} for r in conn.execute(
        "SELECT * FROM crisis_aid WHERE crisis_id=? ORDER BY amount DESC", (c["id"],))]
    return {"id": c["id"], "kind": c["kind"], "name": k["name"], "text": k["start"], "res": k["res"],
            "res_name": RES_NAMES[k["res"]], "target": c["target"], "pool": c["pool"], "ends_day": c["ends_day"],
            "aid": aid}


def food_factor(conn, day):
    """Множитель урожая с земли: зима и пепел."""
    f = 1.0
    if winter(conn, day):
        f *= 0.5
    c = active_crisis(conn)
    if c is not None and c["kind"] == "ash":
        f *= 0.6
    return f


def contribute(conn, user, amount):
    """Правитель отдаёт ресурс на борьбу с кризисом."""
    from . import game
    from .db import tx
    with tx(conn):
        c = game._require_ruler(conn, user)
        cr = active_crisis(conn)
        if cr is None:
            raise game.GameError("Сейчас миру ничего не угрожает")
        if isinstance(amount, bool) or not isinstance(amount, int) or not 1 <= amount <= 1000:
            raise game.GameError("Сколько отдать: от 1 до 1000")
        res = CRISES[cr["kind"]]["res"]
        if c[res] < amount:
            raise game.GameError(f"Не хватает: {RES_NAMES[res]} {c[res]}")
        amount = min(amount, max(0, cr["target"] - cr["pool"]))
        if amount <= 0:
            raise game.GameError("Уже собрано достаточно")
        conn.execute(f"UPDATE countries SET {res}={res}-? WHERE id=?", (amount, c["id"]))
        conn.execute("INSERT INTO crisis_aid(crisis_id,country_id,amount) VALUES(?,?,?) "
                     "ON CONFLICT(crisis_id,country_id) DO UPDATE SET amount=amount+excluded.amount",
                     (cr["id"], c["id"], amount))
        conn.execute("UPDATE crises SET pool=pool+? WHERE id=?", (amount, cr["id"]))
        day = current_day(conn)
        game.news(conn, day, "crisis", f"🤲 {game.cname(conn, c['id'])} отдаёт {amount} "
                                       f"({RES_NAMES[res]}) на борьбу с бедой «{CRISES[cr['kind']]['name']}».")
        return amount


def crisis_tick(conn, cfg, day, rng, out):
    from . import game
    cr = active_crisis(conn)
    alive = conn.execute("SELECT * FROM countries WHERE alive=1").fetchall()
    if cr is None:
        last = conn.execute("SELECT MAX(ends_day) FROM crises").fetchone()[0] or 0
        s = info(conn)
        if alive and day - s["start"] >= 5 and day - last >= CRISIS_GAP and day + CRISIS_DAYS < s["end"] \
                and rng.random() < CRISIS_CHANCE:
            kind = rng.choice(sorted(CRISES))
            target = CRISES[kind]["per_country"] * max(2, len(alive))
            conn.execute("INSERT INTO crises(kind,started_day,ends_day,target) VALUES(?,?,?,?)",
                         (kind, day, day + CRISIS_DAYS, target))
            out.append(CRISES[kind]["start"] + f" Нужно {target} ({RES_NAMES[CRISES[kind]['res']]}) "
                                               f"за {CRISIS_DAYS} ходов.")
        return
    k = CRISES[cr["kind"]]
    givers = {r["country_id"]: r["amount"] for r in conn.execute(
        "SELECT * FROM crisis_aid WHERE crisis_id=?", (cr["id"],))}
    if cr["pool"] >= cr["target"]:
        conn.execute("UPDATE crises SET state='won' WHERE id=?", (cr["id"],))
        top = sorted(givers.items(), key=lambda kv: -kv[1])
        for cid, amount in top:
            conn.execute("UPDATE countries SET happiness=MIN(100, happiness+?) WHERE id=?",
                         (5 + min(10, amount * 10 // max(1, cr["target"])), cid))
        hero = f" Больше всех дала страна {game.cname(conn, top[0][0])}." if top else ""
        out.append(k["win"] + hero)
        return
    # беда идёт своим чередом
    if cr["kind"] == "plague":
        for c in alive:
            from . import tech
            dead = math.ceil(c["peasants"] * 0.05) if c["peasants"] > 3 else 0
            if dead and tech.has(conn, c["id"], "medicine"):
                dead = (dead + 1) // 2
            if dead:
                conn.execute("UPDATE countries SET peasants=peasants-? WHERE id=?", (dead, c["id"]))
    elif cr["kind"] == "barbarians" and alive:
        victim = rng.choice(alive)
        loot = min(victim["gold"], 10 + victim["gold"] // 5)
        lost = min(victim["soldiers"], 3 + victim["soldiers"] // 10)
        conn.execute("UPDATE countries SET gold=gold-?, soldiers=soldiers-?, happiness=MAX(0,happiness-4) "
                     "WHERE id=?", (loot, lost, victim["id"]))
        out.append(f"🐗 Орда разграбила страну {game.cname(conn, victim['id'])}: −{loot} золота, −{lost} солдат.")
    elif cr["kind"] == "flood":
        from . import terraform
        res = terraform.step(conn, cfg, day, rng)
        out.extend(e for e in res["events"][:1])
    if day + 1 >= cr["ends_day"]:
        conn.execute("UPDATE crises SET state='lost' WHERE id=?", (cr["id"],))
        if cr["kind"] == "plague":
            for c in alive:
                if c["id"] not in givers:
                    conn.execute("UPDATE countries SET peasants=peasants-peasants/5 WHERE id=?", (c["id"],))
        elif cr["kind"] == "flood":
            from . import terraform
            for _ in range(2):
                terraform.step(conn, cfg, day, rng)
        out.append(k["fail"])
    elif day % 2 == 0:
        out.append(f"{k['name']}: собрано {cr['pool']} из {cr['target']}, осталось "
                   f"{cr['ends_day'] - day - 1} {game._plural(cr['ends_day'] - day - 1, 'ход', 'хода', 'ходов')}.")


def dump(obj):
    return json.dumps(obj, ensure_ascii=False)


def given(conn, cid):
    """Сколько страна уже отдала на текущий кризис."""
    cr = active_crisis(conn)
    if cr is None:
        return 0
    r = conn.execute("SELECT amount FROM crisis_aid WHERE crisis_id=? AND country_id=?", (cr["id"], cid)).fetchone()
    return r["amount"] if r else 0
