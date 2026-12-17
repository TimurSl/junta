"""Случайный мир на гексагональной сетке.

Сетка в координатах «odd-r»: каждая нечётная строка сдвинута вправо на полгекса.
Суша получается из сглаженного шума: несколько материков и островов. Каждая клетка
суши — провинция без хозяина, пока там никто не поселился.
"""

import random

WIDTH = 36
HEIGHT = 22

TERRAIN = {
    "plain": "равнина",
    "forest": "лес",
    "hills": "холмы",
    "swamp": "болото",
}

_ROOTS = [
    "Пельмен", "Тапк", "Гус", "Огурц", "Батон", "Кринж", "Мем", "Борщ",
    "Сырник", "Котлет", "Шаурм", "Вайфа", "Кот", "Голуб", "Пирожк", "Хрущ",
    "Кефир", "Чебурек", "Квас", "Пряник", "Блин", "Вареник", "Кабачк", "Сал",
    "Морков", "Крендел", "Бублик", "Пончик", "Самовар", "Валенк", "Тазик",
    "Бобр", "Ёж", "Енот", "Хомяк", "Карп", "Лещ", "Пингвин", "Утк", "Жаб",
]
_SUFFIXES = ["ово", "ск", "град", "поль", "инск", "еевка", "бург", "ополь", "ино", "овка"]

COLORS = [
    "#e63946", "#f4a261", "#e9c46a", "#2a9d8f", "#7fb069", "#577590", "#a06cd5",
    "#4cc9f0", "#f7b2c4", "#ff7f50", "#c9a227", "#90e0ef", "#b5838d", "#ffb703",
    "#06d6a0", "#ef476f", "#8338ec", "#3a86ff", "#fb5607", "#80b918",
]
EMOJIS = [
    "🥔", "🥟", "🐈", "🦢", "👡", "🏚", "📶", "😬", "🐸", "🦫", "🍉", "🥒", "🧀", "🐟",
    "🦆", "🐧", "🌭", "🍄", "🧦", "🦔", "🐌", "🥨", "🍩", "🐓", "🦝", "🐹", "🌶", "👑",
]


def neighbors(col, row):
    if row % 2 == 0:
        deltas = [(1, 0), (-1, 0), (0, -1), (-1, -1), (0, 1), (-1, 1)]
    else:
        deltas = [(1, 0), (-1, 0), (1, -1), (0, -1), (1, 1), (0, 1)]
    for dc, dr in deltas:
        c, r = col + dc, row + dr
        if 0 <= c < WIDTH and 0 <= r < HEIGHT:
            yield c, r


def hex_distance(a, b):
    def cube(p):
        q = p[0] - (p[1] - (p[1] & 1)) // 2
        return q, p[1]
    (q1, r1), (q2, r2) = cube(a), cube(b)
    return max(abs(q1 - q2), abs(r1 - r2), abs((q1 + r1) - (q2 + r2)))


def _noise(rng, w, h, scale):
    """Случайные значения в узлах грубой решётки, сглаженно интерполированные."""
    gw, gh = w // scale + 2, h // scale + 2
    grid = [[rng.random() for _ in range(gw)] for _ in range(gh)]
    out = {}
    for r in range(h):
        for c in range(w):
            x, y = c / scale, r / scale
            x0, y0 = int(x), int(y)
            fx, fy = x - x0, y - y0
            fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
            a = grid[y0][x0] * (1 - fx) + grid[y0][x0 + 1] * fx
            b = grid[y0 + 1][x0] * (1 - fx) + grid[y0 + 1][x0 + 1] * fx
            out[(c, r)] = a * (1 - fy) + b * fy
    return out


def generate(seed, land_share=0.5):
    """Возвращает список провинций: dict(col,row,name,terrain)."""
    rng = random.Random(seed)
    big, small = _noise(rng, WIDTH, HEIGHT, 6), _noise(rng, WIDTH, HEIGHT, 3)
    height = {}
    for (c, r), v in big.items():
        edge = min(c, r, WIDTH - 1 - c, HEIGHT - 1 - r)
        fade = min(1.0, edge / 3)  # края карты уходят в океан
        height[(c, r)] = (0.7 * v + 0.3 * small[(c, r)]) * fade
    cut = sorted(height.values())[int(len(height) * (1 - land_share))]
    land = {p for p, v in height.items() if v >= cut}
    land = {p for p in land if any(n in land for n in neighbors(*p))}

    wet = _noise(rng, WIDTH, HEIGHT, 4)
    names = set()
    provinces = []
    for c, r in sorted(land, key=lambda p: (p[1], p[0])):
        for _ in range(50):
            name = rng.choice(_ROOTS) + rng.choice(_SUFFIXES)
            if name not in names:
                break
        else:
            name = f"{name}-{len(names)}"
        names.add(name)
        h, w = height[(c, r)], wet[(c, r)]
        if h > cut + 0.18:
            terrain = "hills"
        elif w > 0.68:
            terrain = "swamp"
        elif w > 0.45:
            terrain = "forest"
        else:
            terrain = "plain"
        provinces.append({"col": c, "row": r, "name": name, "terrain": terrain})
    return provinces
