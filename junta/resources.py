"""Ресурсы: еда, дерево и железо.

* Еда растёт в степи и саванне, немного в лесу и тайге. Клетка у моря даёт ещё рыбу.
  Еду едят граждане и солдаты, без неё начинается голод.
* Дерево даёт лес, тайга, джунгли и болото. Из него строят: освоение новой клетки
  стоит золото и дерево, а недостающее дерево покупается за золото.
* Железо копают в холмах и горах, а больше всего в клетках с рудой (⛏).
  Солдат с оружием сражается почти вдвое лучше безоружного, и каждый бой съедает железо.

Ресурсы считаются по клеткам, поэтому меняющаяся карта меняет и экономику:
утонул берег — пропала рыба, пришла пустыня — пропал хлеб.
"""

import math

from . import mapgen

#            золото еда дерево железо
YIELD = {
    "plain":     (4, 3, 0, 0),
    "savanna":   (3, 2, 0, 0),
    "forest":    (3, 1, 2, 0),
    "taiga":     (2, 1, 2, 0),
    "jungle":    (2, 1, 1, 0),
    "swamp":     (1, 1, 1, 0),
    "hills":     (2, 1, 0, 1),
    "mountains": (1, 0, 0, 2),
    "tundra":    (1, 0, 0, 0),
    "desert":    (1, 0, 0, 0),
    "ice":       (0, 0, 0, 0),
    "ocean":     (0, 0, 0, 0),
}
NAMES = {"gold": "золото", "food": "еда", "wood": "дерево", "iron": "железо"}
ICONS = {"gold": "💰", "food": "🌾", "wood": "🪵", "iron": "⛏"}
FISH = 1             # еды с клетки у моря
ORE_IRON = 3         # железа с клетки с рудой
FARM_FOOD = 4        # еды за смену «пахать»
CITIZEN_EATS = 1     # еды на гражданина в день
SOLDIERS_PER_FOOD = 10
ARMED_PER_IRON = 10  # железо на складе вооружает десяток солдат
SOLDIERS_PER_IRON_SPENT = 40
WOOD_PRICE = 5       # золото за недостающее дерево при стройке
START = {"food": 30, "wood": 20, "iron": 5}

# мировой рынок: правитель может купить или продать по твёрдой цене
MARKET = {"food": (3, 1), "wood": (5, 2), "iron": (10, 4)}  # (купить, продать) за штуку
MARKET_MAX = 200


def cell_yield(cell, coastal=False, ore=False):
    gold, food, wood, iron = YIELD.get(cell["terrain"], (0, 0, 0, 0))
    if cell["terrain"] not in mapgen.SETTLEABLE:
        return {"gold": gold, "food": 0, "wood": 0, "iron": 0}
    if coastal:
        food += FISH
    if ore:
        iron += ORE_IRON
    return {"gold": gold, "food": food, "wood": wood, "iron": iron}


def is_coastal(cells, col, row):
    return any(cells[n]["terrain"] == "ocean" for n in mapgen.neighbors(col, row) if n in cells)


def production(cells):
    """Доход всех стран с земли за ход: {страна: {gold, food, wood, iron}}."""
    out = {}
    for (c, r), p in cells.items():
        cid = p["owner_id"]
        if cid is None:
            continue
        y = cell_yield(p, is_coastal(cells, c, r), p["deposit"] == "iron")
        tot = out.setdefault(cid, {"gold": 0, "food": 0, "wood": 0, "iron": 0})
        for k, v in y.items():
            tot[k] += v
    return out


PEASANTS_PER_FOOD = 5     # пятеро крестьян съедают одну еду
PEASANTS_PER_CELL = 2     # столько рук нужно клетке, чтобы она давала всё
HOUSING_BASE, HOUSING_PER_CELL = 10, 6
PEASANT_GROWTH = 0.10
PEASANT_TAX = 0.4         # золота с крестьянина при налоге 100%
MIN_PEASANTS = 3
LABOUR_FLOOR = 0.3   # даже без крестьян игроки и их родня что-то ковыряют на земле
GROWTH_STOCK = 3     # крестьяне плодятся, только если еды в амбаре на 3 хода вперёд          # последних в армию не забирают


def food_need(citizens, soldiers, peasants=0):
    return (citizens * CITIZEN_EATS + math.ceil(soldiers / SOLDIERS_PER_FOOD)
            + math.ceil(peasants / PEASANTS_PER_FOOD))


def housing(ncells):
    return HOUSING_BASE + HOUSING_PER_CELL * ncells


def labour(peasants, ncells):
    """Какую долю урожая земля отдаёт: без рук она не родит."""
    if ncells <= 0:
        return 1.0
    return max(LABOUR_FLOOR, min(1.0, peasants / (PEASANTS_PER_CELL * ncells)))


def worked(y, share):
    """Доход с земли с поправкой на рабочие руки. Золото и железо тоже добывают люди."""
    return {k: round(v * share) if share < 1 else v for k, v in y.items()}


def caps(ncells):
    """Сколько влезает в склады: больше земли — больше амбаров."""
    return {"food": 40 + 25 * ncells, "wood": 30 + 10 * ncells, "iron": 20 + 5 * ncells}


def armed_share(soldiers, iron):
    if soldiers <= 0:
        return 0.0
    return min(1.0, iron * ARMED_PER_IRON / soldiers)


def iron_spent(soldiers, iron):
    armed = min(soldiers, iron * ARMED_PER_IRON)
    return min(iron, math.ceil(armed / SOLDIERS_PER_IRON_SPENT)) if armed else 0


def settle_wood(nprov):
    return 3 + nprov // 4
