"""Терраформирование: каждый ход планета немного меняется.

* У берегов земля поднимается или опускается небольшими пятнами: море наступает,
  появляются отмели и острова.
* Пятнами меняется влажность: пустыня ползёт, леса и болота разрастаются.
* Климат медленно гуляет: в похолодание ледники и тундра сползают к экватору,
  в тёплые годы отступают.
* Иногда из моря поднимается вулканический остров.

Занятая земля держится в три раза крепче ничьей, а столица никогда не уходит под воду.
"""

import random

from . import mapgen
from .db import get_meta, set_meta

CLIMATE_LIMIT = 0.15
OWNED_RESIST = 0.35
CAPITAL_MIN = 0.04


def _patch(cells, centre, radius):
    """Клетки в радиусе radius вокруг centre: [(клетка, расстояние)]."""
    seen = {centre: 0}
    frontier = [centre]
    for d in range(1, radius + 1):
        nxt = []
        for k in frontier:
            for n in mapgen.neighbors(*k):
                if n not in seen and n in cells:
                    seen[n] = d
                    nxt.append(n)
        frontier = nxt
    return seen.items()


def _coast(cells):
    out = []
    for k, p in cells.items():
        sea = p["elevation"] < 0
        if any((cells[n]["elevation"] < 0) != sea for n in mapgen.neighbors(*k) if n in cells):
            out.append(k)
    return out


def step(conn, cfg, day, rng=None):
    """Один шаг изменений. Возвращает словарь с итогами для новостей.

    sunk: [(страна, имя клетки)] — занятые клетки, которые ушли под воду;
    frozen: [(страна, имя)] — занятые клетки, накрытые ледником;
    counts: сколько клеток ушло под воду, поднялось, сменило местность;
    events: строки про особые события (вулкан, похолодание).
    """
    rng = rng or random.Random()
    cells = {(p["col"], p["row"]): dict(p) for p in conn.execute(
        "SELECT id,col,row,name,terrain,elevation,moisture,owner_id,capital,wonder FROM provinces")}
    before = {k: (p["terrain"], p["elevation"], p["moisture"], p["name"], p["owner_id"])
              for k, p in cells.items()}
    events = []

    # климат: медленное блуждание с возвратом к норме и редкие резкие скачки
    climate = float(get_meta(conn, "climate", "0"))
    climate += rng.uniform(-0.004, 0.004) - climate * 0.05
    if rng.random() < 0.04:
        if rng.random() < 0.5:
            climate -= 0.04
            events.append("❄️ Похолодание: ледники ползут к экватору.")
        else:
            climate += 0.04
            events.append("🔥 Аномальная жара: ледники тают, тундра отступает.")
    climate = round(max(-CLIMATE_LIMIT, min(CLIMATE_LIMIT, climate)), 4)
    set_meta(conn, "climate", climate)

    def resist(p):
        return OWNED_RESIST if p["owner_id"] else 1.0

    coast = _coast(cells)
    for _ in range(cfg.terraform_patches if coast else 0):
        centre = rng.choice(coast)
        kind = rng.choice(("rise", "sink", "rise", "sink", "dry", "wet"))
        radius = rng.choice((1, 1, 2))
        power = rng.uniform(0.07, 0.16)
        for k, d in _patch(cells, centre, radius):
            p = cells[k]
            f = power * (1 - d / (radius + 1)) * resist(p)
            if kind == "rise":  # море у берегов глубже, чем суша высокая, поэтому толчок сильнее
                p["elevation"] = min(1.0, p["elevation"] + 1.8 * f)
            elif kind == "sink":
                p["elevation"] = max(-1.0, p["elevation"] - f)
            elif kind == "dry":
                p["moisture"] = max(0.0, p["moisture"] - 1.5 * f)
            else:
                p["moisture"] = min(1.0, p["moisture"] + 1.5 * f)

    # вулкан: мелкое море рядом с сушей вспучивается островом
    if rng.random() < 0.12:
        spots = [k for k, p in cells.items() if -0.45 < p["elevation"] < 0 and 6 <= k[1] < mapgen.HEIGHT - 8]
        if spots:
            centre = rng.choice(spots)
            for k, d in _patch(cells, centre, 1):
                p = cells[k]
                p["elevation"] = max(p["elevation"], 0.3 if d == 0 else p["elevation"] + 0.12)
            events.append(("volcano", centre))

    used = {p["name"] for p in cells.values() if p["name"]}
    sunk, frozen, counts = [], [], {"sunk": 0, "rose": 0, "changed": 0}
    for k, p in cells.items():
        if p["capital"] or p["wonder"]:  # столицы и чудо света не тонут
            p["elevation"] = max(p["elevation"], CAPITAL_MIN)
        p["elevation"] = round(p["elevation"], 3)
        p["moisture"] = round(p["moisture"], 3)
        old = before[k][0]
        new = mapgen.terrain_for(k[1], p["elevation"], p["moisture"], climate)
        p["terrain"] = new
        if new != old:
            if new == "ocean":
                counts["sunk"] += 1
                if p["owner_id"]:
                    sunk.append((p["owner_id"], p["name"]))
                    p["owner_id"] = None
            elif old == "ocean":
                counts["rose"] += 1
                if not p["name"]:
                    p["name"] = mapgen.make_name(rng, used)
            else:
                counts["changed"] += 1
                if new == "ice" and p["owner_id"]:
                    frozen.append((p["owner_id"], p["name"]))
        if (p["terrain"], p["elevation"], p["moisture"], p["name"], p["owner_id"]) != before[k]:
            conn.execute(
                "UPDATE provinces SET terrain=?, elevation=?, moisture=?, name=?, owner_id=?, "
                "capital=CASE WHEN ? IS NULL THEN 0 ELSE capital END WHERE id=?",
                (p["terrain"], p["elevation"], p["moisture"], p["name"], p["owner_id"], p["owner_id"], p["id"]))

    out_events = []
    for e in events:
        if isinstance(e, tuple):
            p = cells[e[1]]
            if p["terrain"] != "ocean":
                out_events.append(f"🌋 Из моря поднялся вулканический остров {p['name']}. Земля ничья.")
        else:
            out_events.append(e)
    return {"sunk": sunk, "frozen": frozen, "counts": counts, "events": out_events, "climate": climate}
