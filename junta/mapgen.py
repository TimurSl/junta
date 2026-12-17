"""Генерация вымышленного материка Бардакия на гексагональной сетке.

Сетка в координатах «odd-r»: каждая нечётная строка сдвинута вправо на полгекса.
Каждая клетка суши — провинция. Страны растут из стартовых столиц волной (BFS),
поэтому получаются связными.
"""

import random

WIDTH = 16
HEIGHT = 10

COUNTRIES = [
    # name, emoji, color
    ("Картофляндия", "🥔", "#c9a227"),
    ("Республика Пельмень", "🥟", "#f7b2c4"),
    ("Кошачий Халифат", "🐈", "#f4a261"),
    ("Гусиная Федерация", "🦢", "#7fb069"),
    ("Империя Тапка", "👡", "#577590"),
    ("Соединённые Штаты Подъезда", "🏚", "#a06cd5"),
    ("Великое Герцогство Вайфай", "📶", "#4cc9f0"),
    ("Народная Республика Кринж", "😬", "#e63946"),
]

_ROOTS = [
    "Пельмен", "Тапк", "Гус", "Огурц", "Батон", "Кринж", "Мем", "Борщ",
    "Сырник", "Котлет", "Шаурм", "Вайфа", "Кот", "Голуб", "Пирожк", "Хрущ",
    "Кефир", "Чебурек", "Квас", "Пряник",
]
_SUFFIXES = ["ово", "ск", "град", "поль", "инск", "еевка", "бург", "ополь"]


def neighbors(col, row):
    if row % 2 == 0:
        deltas = [(1, 0), (-1, 0), (0, -1), (-1, -1), (0, 1), (-1, 1)]
    else:
        deltas = [(1, 0), (-1, 0), (1, -1), (0, -1), (1, 1), (0, 1)]
    for dc, dr in deltas:
        c, r = col + dc, row + dr
        if 0 <= c < WIDTH and 0 <= r < HEIGHT:
            yield c, r


def _land_mask(rng):
    """Овальный материк с рваными краями и парой озёр."""
    land = set()
    cx, cy = (WIDTH - 1) / 2, (HEIGHT - 1) / 2
    for r in range(HEIGHT):
        for c in range(WIDTH):
            x = c + (0.5 if r % 2 else 0)
            d = ((x - cx) / (WIDTH / 2)) ** 2 + ((r - cy) / (HEIGHT / 2)) ** 2
            if d < 0.78 + rng.uniform(-0.18, 0.18):
                land.add((c, r))
    # озёра внутри
    inner = [p for p in land if all(n in land for n in neighbors(*p))]
    for p in rng.sample(inner, k=min(3, len(inner))):
        land.discard(p)
    # оставляем только самый большой связный кусок
    best = set()
    seen = set()
    for p in land:
        if p in seen:
            continue
        comp, stack = set(), [p]
        while stack:
            q = stack.pop()
            if q in comp:
                continue
            comp.add(q)
            stack.extend(n for n in neighbors(*q) if n in land and n not in comp)
        seen |= comp
        if len(comp) > len(best):
            best = comp
    return best


def generate(seed):
    """Возвращает (countries, provinces).

    provinces: список dict(col,row,name,owner,capital), owner — индекс страны.
    """
    rng = random.Random(seed)
    land = _land_mask(rng)
    cells = sorted(land, key=lambda p: (p[1], p[0]))

    # столицы: жадно выбираем самые удалённые друг от друга клетки
    def dist(a, b):
        ax, bx = a[0] + (0.5 if a[1] % 2 else 0), b[0] + (0.5 if b[1] % 2 else 0)
        return (ax - bx) ** 2 + (a[1] - b[1]) ** 2

    capitals = [rng.choice(cells)]
    while len(capitals) < len(COUNTRIES):
        capitals.append(max(cells, key=lambda p: min(dist(p, c) for c in capitals)))

    # растим по одной клетке за раз, всегда самую маленькую страну, чтобы размеры были близки
    owner = {cap: i for i, cap in enumerate(capitals)}
    size = [1] * len(capitals)
    while len(owner) < len(land):
        grown = False
        for i in sorted(range(len(capitals)), key=lambda k: (size[k], rng.random())):
            options = sorted({n for p, o in owner.items() if o == i
                              for n in neighbors(*p) if n in land and n not in owner})
            if options:
                owner[rng.choice(options)] = i
                size[i] += 1
                grown = True
                break
        if not grown:
            break

    names = set()
    provinces = []
    for c, r in cells:
        while True:
            name = rng.choice(_ROOTS) + rng.choice(_SUFFIXES)
            if name not in names:
                names.add(name)
                break
        provinces.append(
            {"col": c, "row": r, "name": name, "owner": owner[(c, r)],
             "capital": (c, r) in capitals}
        )
    return COUNTRIES, provinces
