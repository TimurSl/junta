"""Мир-планета на гексагональной сетке.

Сетка в координатах «odd-r»: каждая нечётная строка сдвинута вправо на полгекса.
По долготе карта замкнута: правый край переходит в левый, как на глобусе.
Сверху и снизу полюса.

У каждой клетки есть высота (ниже 0 — море) и влажность. Тип местности не
хранится как задача сам по себе, он вычисляется из высоты, влажности, широты и
текущего климата. Поэтому, когда меняется рельеф или климат, меняется и карта:
наступает море, растут острова, ползут ледники и пустыни.

Два вида мира:
* earth — очертания материков Земли (маска из data/earth-128x72.txt), рельеф и
  климат поверх неё генерируются из seed;
* random — случайная планета: материки из шума.
"""

import math
import random
from importlib import resources

WIDTH = 128
HEIGHT = 72
LAT_TOP = 84.0  # широта верхней строки, нижняя — минус столько же

TERRAIN = {
    "ocean": "море",
    "ice": "ледник",
    "tundra": "тундра",
    "taiga": "тайга",
    "plain": "степь",
    "forest": "лес",
    "swamp": "болото",
    "desert": "пустыня",
    "savanna": "саванна",
    "jungle": "джунгли",
    "hills": "холмы",
    "mountains": "горы",
}
# Один символ на клетку в сжатой карте для сайта.
CODE = {
    "ocean": "o", "ice": "i", "tundra": "t", "taiga": "g", "plain": "p", "forest": "f",
    "swamp": "w", "desert": "d", "savanna": "s", "jungle": "j", "hills": "h", "mountains": "m",
}
SETTLEABLE = set(TERRAIN) - {"ocean", "ice"}

_PREFIXES = ["", "", "", "Ново", "Старо", "Верхне", "Нижне", "Мало", "Велико", "Криво", "Южно", "Северо"]
_ROOTS = [
    "пельмен", "тапк", "гус", "огурц", "батон", "кринж", "мем", "борщ", "сырник",
    "котлет", "шаурм", "вайф", "кот", "голуб", "пирожк", "хрущ", "кефир", "чебурек",
    "квас", "пряник", "блин", "вареник", "кабачк", "сал", "морков", "крендел", "бублик",
    "пончик", "самовар", "валенк", "тазик", "бобр", "ёж", "енот", "хомяк", "карп", "лещ",
    "пингвин", "утк", "жаб", "тюлен", "морж", "кальмар", "лис", "барсук", "крот",
    "сугроб", "лопух", "репк", "редис", "чесночн", "грибн", "носк", "шарф", "чайник",
]
_SUFFIXES = [
    "ово", "ск", "град", "поль", "инск", "еевка", "бург", "ополь", "ино", "овка",
    "ань", "ец", "ия", "стан", "ленд", "ов", "енск", "ичи",
]

# приглушённые «геральдические» цвета: на тёмной карте читаются, но не кричат
COLORS = [
    "#a3333d", "#b0823a", "#c8bfa8", "#6f8443", "#5d7a8c", "#a5532e", "#7d4a6e",
    "#3f7f74", "#8d8d82", "#b8a246", "#6a2430", "#7a8796", "#8f8b45", "#c07a45",
    "#93a585", "#4e5c94", "#9d6a72", "#9a7a4a", "#d4c08a", "#5a3f7a",
]
# шанс, что в клетке лежит железная руда
DEPOSIT_CHANCE = {"mountains": 0.35, "hills": 0.25, "ocean": 0.02, "ice": 0.0}
EMOJIS = [
    "🥔", "🥟", "🐈", "🦢", "👡", "🏚", "📶", "😬", "🐸", "🦫", "🍉", "🥒", "🧀", "🐟",
    "🦆", "🐧", "🌭", "🍄", "🧦", "🦔", "🐌", "🥨", "🍩", "🐓", "🦝", "🐹", "🌶", "👑",
]

WORLDS = ("earth", "random")


# ---------------------------------------------------------------- сетка

def wrap(col):
    return col % WIDTH


def neighbors(col, row):
    if row % 2 == 0:
        deltas = ((1, 0), (-1, 0), (0, -1), (-1, -1), (0, 1), (-1, 1))
    else:
        deltas = ((1, 0), (-1, 0), (1, -1), (0, -1), (1, 1), (0, 1))
    for dc, dr in deltas:
        r = row + dr
        if 0 <= r < HEIGHT:
            yield (col + dc) % WIDTH, r


def hex_distance(a, b):
    def axial(c, r):
        return c - (r - (r & 1)) // 2, r
    q2, r2 = axial(*b)
    best = None
    for shift in (-WIDTH, 0, WIDTH):
        q1, r1 = axial(a[0] + shift, a[1])
        d = max(abs(q1 - q2), abs(r1 - r2), abs((q1 + r1) - (q2 + r2)))
        best = d if best is None else min(best, d)
    return best


def latitude(row):
    return LAT_TOP - 2 * LAT_TOP * (row + 0.5) / HEIGHT


def longitude(col, row):
    return -180 + 360 * (col + 0.5 + 0.5 * (row % 2)) / WIDTH


# ---------------------------------------------------------------- шум

def _noise(rng, cells_x, cells_y):
    """Гладкий шум 0..1, замкнутый по долготе. cells_* — размер грубой решётки."""
    lattice = [[rng.random() for _ in range(cells_x)] for _ in range(cells_y + 1)]
    out = {}
    for r in range(HEIGHT):
        fy = r / (HEIGHT - 1) * cells_y
        y0 = min(int(fy), cells_y - 1)
        ty = fy - y0
        ty = ty * ty * (3 - 2 * ty)
        for c in range(WIDTH):
            fx = (c + 0.5 * (r % 2)) / WIDTH * cells_x
            x0 = int(fx) % cells_x
            x1 = (x0 + 1) % cells_x
            tx = fx - int(fx)
            tx = tx * tx * (3 - 2 * tx)
            a = lattice[y0][x0] * (1 - tx) + lattice[y0][x1] * tx
            b = lattice[y0 + 1][x0] * (1 - tx) + lattice[y0 + 1][x1] * tx
            out[(c, r)] = a * (1 - ty) + b * ty
    return out


def _fractal(rng, base=6):
    layers = [(_noise(rng, base, max(2, base // 2)), 0.55),
              (_noise(rng, base * 2, base), 0.3),
              (_noise(rng, base * 4, base * 2), 0.15)]
    return {k: sum(n[k] * w for n, w in layers) for k in layers[0][0]}


def _coast_distance(land):
    """Расстояние в гексах до ближайшей клетки другого типа (суша/море)."""
    dist = {}
    frontier = []
    for (c, r), is_land in land.items():
        if any(land[n] != is_land for n in neighbors(c, r)):
            dist[(c, r)] = 1
            frontier.append((c, r))
    d = 1
    while frontier:
        d += 1
        nxt = []
        for k in frontier:
            for n in neighbors(*k):
                if n not in dist and land[n] == land[k]:
                    dist[n] = d
                    nxt.append(n)
        frontier = nxt
    return dist


# ---------------------------------------------------------------- климат

def temperature(row, elevation, climate=0.0):
    t = 1 - (abs(latitude(row)) / 80) ** 1.2
    return t - max(0.0, elevation) * 0.35 + climate


def terrain_for(row, elevation, moisture, climate=0.0):
    if elevation < 0:
        return "ocean"
    t = temperature(row, elevation, climate)
    if t < 0.1:
        return "ice"
    if elevation > 0.74:
        return "mountains"
    if t < 0.22:
        return "tundra"
    if elevation > 0.55:
        return "hills"
    if t < 0.4:
        return "taiga" if moisture > 0.3 else "tundra"
    if t > 0.72:
        if moisture < 0.3:
            return "desert"
        if moisture < 0.52:
            return "savanna"
        return "jungle"
    if moisture < 0.22:
        return "desert"
    if moisture < 0.48:
        return "plain"
    if moisture > 0.74 and elevation < 0.2:
        return "swamp"
    return "forest"


# ---------------------------------------------------------------- генерация

def _earth_mask():
    text = resources.files("junta").joinpath("data/earth-128x72.txt").read_text()
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    if len(rows) != HEIGHT or any(len(r) != WIDTH for r in rows):
        raise ValueError("Маска Земли не совпадает с размером карты")
    return {(c, r): rows[r][c] == "#" for r in range(HEIGHT) for c in range(WIDTH)}


def _random_mask(rng, land_share=0.33):
    h = _fractal(rng, 5)
    cut = sorted(h.values())[int(len(h) * (1 - land_share))]
    return {k: v >= cut for k, v in h.items()}


def _percentile(sorted_values, v):
    import bisect
    return bisect.bisect_left(sorted_values, v) / max(1, len(sorted_values) - 1)


def make_name(rng, used):
    for _ in range(80):
        name = rng.choice(_PREFIXES) + rng.choice(_ROOTS) + rng.choice(_SUFFIXES)
        name = name[0].upper() + name[1:]
        if name not in used:
            used.add(name)
            return name
    name = f"{name}-{len(used)}"
    used.add(name)
    return name


def roll_deposit(rng, terrain):
    return rng.random() < DEPOSIT_CHANCE.get(terrain, 0.03)


def generate(seed, world="earth"):
    """Все клетки планеты: dict(col,row,name,terrain,elevation,moisture,deposit).

    Имя есть только у суши; клетка, которая позже поднимется из моря, получит его тогда.
    """
    if world not in WORLDS:
        raise ValueError(f"Неизвестный мир {world!r}, бывают: {', '.join(WORLDS)}")
    rng = random.Random(f"{seed}:{world}")
    land = _earth_mask() if world == "earth" else _random_mask(rng)
    dist = _coast_distance(land)
    relief = _fractal(rng, 8)
    wet = _fractal(rng, 7)

    land_relief = sorted(relief[k] for k, v in land.items() if v)
    rank = {}
    for k, v in land.items():
        if v:
            rank[k] = _percentile(land_relief, relief[k])

    used = set()
    cells = []
    for r in range(HEIGHT):
        lat = latitude(r)
        for c in range(WIDTH):
            k = (c, r)
            d = dist.get(k, 1)
            if land[k]:
                # у берега низко, вглубь материка выше, плюс горные хребты из шума
                inland = min(d / 7, 1.0)
                ridge = max(0.0, (rank[k] - 0.5) / 0.5) ** 2
                elev = round(min(0.03 + 0.25 * inland + 0.75 * ridge, 1.0), 3)
            else:
                elev = round(-0.06 - 0.6 * min(d / 5, 1.0) - 0.1 * relief[k], 3)
            # пояса влажности: экватор мокрый, ~28° сухо, умеренные широты снова мокрые
            moist = 0.52 + 0.25 * math.cos(math.radians(lat) * 7.2) - 0.18 * min(d / 14, 1.0) * land[k]
            moist = round(min(1.0, max(0.0, moist + 0.5 * (wet[k] - 0.5))), 3)
            terrain = terrain_for(r, elev, moist)
            name = make_name(rng, used) if terrain != "ocean" else ""
            cells.append(dict(col=c, row=r, name=name, terrain=terrain, elevation=elev, moisture=moist))
    # руду раскладываем отдельным генератором, чтобы не сдвинуть рельеф и имена
    ore = random.Random(f"{seed}:{world}:ore")
    for cell in cells:
        cell["deposit"] = "iron" if roll_deposit(ore, cell["terrain"]) else ""
    return cells
