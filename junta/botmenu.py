"""Меню бота на инлайн-кнопках: вся игра без сайта.

Экраны рисуются чистыми функциями (текст + клавиатура), поэтому их легко
тестировать без Telegram. Данные кнопок:
  m:<экран>[:арг]       — показать экран (сообщение редактируется на месте)
  a:<действие>:<арги>   — сделать что-то и показать экран заново
  t:<действие>[:арг]    — попросить текст (следующее сообщение игрока)
"""

import html
import time

from . import culture, diplomacy, game, notify, resources, season, tech
from .db import current_day, tx

PENDING_SECONDS = 600

# что можно ввести текстом: (подсказка, нужен ли правитель)
TEXT_INPUTS = {
    "decree": ("📜 Напиши указ одной строкой. Его прочитает вся страна.", True),
    "motto": ("🪧 Напиши новый девиз страны.", True),
    "anthem": ("🎺 Напиши гимн, до 8 строк и 400 знаков.", True),
    "letter": ("✉️ Напиши письмо правителю, до 500 знаков.", True),
    "post": ("📣 Напиши плакат, до 200 знаков. Один плакат в ход.", False),
    "trial": ("⚖️ В чём обвиняется офицер? Одной строкой.", True),
    "run": ("🎤 Напиши предвыборный лозунг.", False),
    "found": ("🏳️ Как назовём страну?", False),
}


def esc(s):
    return html.escape(str(s), quote=False)


def b(text, data):
    return {"text": text[:60], "callback_data": data[:64]}


def rows(btns, n=2):
    return [btns[i:i + n] for i in range(0, len(btns), n)]


def back(to="main"):
    return [b("⬅️ Назад", f"m:{to}")]


def is_ruler(conn, user):
    if not user["country_id"]:
        return False
    c = game.country(conn, user["country_id"])
    return c is not None and c["ruler_id"] == user["id"]


def app_button(cfg, path=""):
    url = cfg.public_url
    if not url.startswith("https://"):
        return None
    return {"text": "🌍 Открыть приложение", "web_app": {"url": url.rstrip("/") + "/" + path}}


# ---------------------------------------------------------------- экраны

def screen(conn, cfg, user, name, arg=""):
    fn = SCREENS.get(name, main)
    return fn(conn, cfg, user, arg)


def main(conn, cfg, user, arg=""):
    s = season.info(conn)
    day = current_day(conn)
    lines = [f"🌑 <b>Хунта</b> · день {day} · сезон {s['number']} ({esc(s['goal_name'])}, "
             f"до конца {max(0, s['end'] - day)} х.)"]
    cr = season.crisis_public(conn)
    if cr:
        lines.append(f"⚠️ {esc(cr['name'])}: собрано {cr['pool']}/{cr['target']}")
    lines += ["", game.country_summary(conn, cfg, user)]
    kb = []
    if user["country_id"]:
        kb.append([b("🛠 Смена на сегодня", "m:duty"), b("🏛 Моя страна", "m:country")])
        if is_ruler(conn, user):
            kb.append([b("👑 Правитель", "m:ruler"), b("🤝 Дипломатия", "m:diplo")])
        kb.append([b("📣 Плакаты", "m:posts"), b("⚖️ Суды", "m:trials")])
        kb.append([b("🗳 Выборы", "m:vote"), b("🏆 Сезон", "m:season")])
    else:
        kb.append([b("🏳️ Основать страну", "t:found"), b("🧳 Вступить в страну", "m:countries")])
        kb.append([b("📣 Плакаты", "m:posts"), b("🏆 Сезон", "m:season")])
    if cr:
        kb.append([b(f"⚠️ {cr['name']}", "m:crisis")])
    kb.append([b("📰 Новости", "m:news"), b("🌍 Все страны", "m:countries")])
    if culture.is_admin(cfg, user):
        kb.append([b(f"🚩 Жалобы ({len(culture.open_reports(conn))})", "m:mod")])
    app = app_button(cfg)
    if app:
        kb.append([app])
    return "\n".join(lines), kb


def duty(conn, cfg, user, arg=""):
    if not user["country_id"]:
        return "Сначала вступи в страну или основай свою.", [back()]
    day = current_day(conn)
    ci = conn.execute("SELECT duty FROM checkins WHERE user_id=? AND day=?", (user["id"], day)).fetchone()
    lines = [f"🎭 Ты {esc(game.ROLES[user['role']])}."]
    lines.append(f"Сегодня: {esc(game.DUTIES[ci['duty']])}." if ci else "Сегодня ты ещё не вышел на смену.")
    btns = [b(("✅ " if ci and ci["duty"] == k else "") + game.DUTIES[k], f"a:duty:{k}")
            for k in game.ROLE_DUTIES[user["role"]]]
    kb = rows(btns)
    if user["role"] == "worker":
        kb.append([b("🪖 Записаться в армию", "a:role:soldier")])
    else:
        kb.append([b("👷 Вернуться к мирной жизни", "a:role:worker")])
    kb.append([b("🧳 Уехать из страны", "a:leave")])
    kb.append(back())
    return "\n".join(lines), kb


def country(conn, cfg, user, arg=""):
    cid = int(arg) if arg else user["country_id"]
    c = game.country(conn, cid) if cid else None
    if c is None or not c["alive"]:
        return "Такой страны нет.", [back()]
    t = tech.public(conn, cid)
    lines = [f"{esc(c['emoji'])} <b>{esc(c['name'])}</b>"]
    if c["flag"]:
        lines.append(culture.flag_text(c["flag"]))
    lines.append(f"👑 {esc(game.ruler_name(conn, c))} · 👥 {game.citizens(conn, cid)} · 🗺 {game.provinces_of(conn, cid)}")
    if c["motto"]:
        lines.append(f"🪧 «{esc(c['motto'])}»")
    if c["anthem"]:
        lines.append(f"🎺 Гимн:\n<i>{esc(c['anthem'])}</i>")
    known = ", ".join(tech.TECHS[k][0] for k in t["known"]) or "пока никаких"
    lines.append(f"🔬 Технологии: {esc(known)}")
    if c["betrayals"]:
        lines.append(f"🗡 Предательств: {c['betrayals']}")
    kb = []
    if cid == user["country_id"]:
        kb.append([b("🎖 Армия и офицеры", "m:army")])
    elif is_ruler(conn, user):
        kb.append([b("🤝 Переговоры с ними", f"m:with:{cid}")])
    elif c["open_borders"] and not user["country_id"]:
        kb.append([b("🧳 Вступить", f"a:join:{cid}")])
    if c["anthem"] and cid != user["country_id"]:
        kb.append([b("🚩 Пожаловаться на гимн", f"a:rep:anthem:{cid}")])
    kb.append(back())
    return "\n".join(lines), kb


def army(conn, cfg, user, arg=""):
    if not user["country_id"]:
        return "Нет страны.", [back()]
    cid = user["country_id"]
    ruler = is_ruler(conn, user)
    r = game.roster(conn, cid)
    lines = ["🎖 <b>Армия</b>"]
    kb = []
    for u in r:
        if u["role"] not in ("soldier", "officer"):
            continue
        mark = "⭐" if u["role"] == "officer" else "🪖"
        lines.append(f"{mark} {esc(u['name'])}")
        if ruler and u["id"] != user["id"]:
            if u["role"] == "soldier":
                kb.append([b(f"⭐ Назначить: {u['name']}", f"a:appoint:{u['id']}:1")])
            else:
                kb.append([b(f"⬇️ Снять: {u['name']}", f"a:appoint:{u['id']}:0"),
                           b("⚖️ Под суд", f"t:trial:{u['id']}")])
    if len(lines) == 1:
        lines.append("Пока ни одного солдата-игрока. Рядовые-боты воюют сами.")
    kb.append(back("country"))
    return "\n".join(lines[:40]), kb[:20]


def ruler(conn, cfg, user, arg=""):
    if not is_ruler(conn, user):
        return "Это меню только для правителя.", [back()]
    c = game.country(conn, user["country_id"])
    cid = c["id"]
    t = tech.public(conn, cid)
    res = tech.TECHS[t["research"]][0] if t["research"] else "ничего"
    price, wood = game.settle_price(game.provinces_of(conn, cid), c["wood"], tech.has(conn, cid, "railroad"))
    lines = [f"👑 <b>{esc(c['name'])}</b>",
             f"💰 {c['gold']} · 🌾 {c['food']} · 🪵 {c['wood']} · ⛏ {c['iron']} · 🪖 {c['soldiers']} · 🙂 {c['happiness']}%",
             f"Налог {c['tax']}% · армия {c['military']}% · границы {'открыты' if c['open_borders'] else 'закрыты'}",
             f"🔬 Изучаем: {esc(res)} (наука {t['science']})",
             f"🌱 Новая клетка: {price} золота и {wood} дерева"]
    kb = [[b(("✅ " if c["tax"] == v else "") + f"Налог {v}%", f"a:tax:{v}") for v in game.TAX_OPTIONS],
          [b(("✅ " if c["military"] == v else "") + f"🪖{v}%", f"a:mil:{v}") for v in game.MILITARY_OPTIONS],
          [b("🌱 Освоить лучшую клетку", "a:settle"),
           b("🚪 Закрыть границы" if c["open_borders"] else "🚪 Открыть границы", "a:borders")],
          [b("🏪 Рынок", "m:market"), b("🔬 Наука", "m:tech")],
          [b("🤝 Дипломатия", "m:diplo"), b("✉️ Письма", "m:letters")],
          [b("📜 Указ", "t:decree"), b("🪧 Девиз", "t:motto")],
          [b("🎺 Гимн", "t:anthem"), b("🏳️ Флаг", "m:flag")],
          [b("🎖 Офицеры", "m:army")]]
    if season.active_crisis(conn):
        kb.append([b("⚠️ Помочь миру с кризисом", "m:crisis")])
    kb.append(back())
    return "\n".join(lines), kb


def market(conn, cfg, user, arg=""):
    if not is_ruler(conn, user):
        return "Рынок только для правителя.", [back()]
    c = game.country(conn, user["country_id"])
    lines = [f"🏪 <b>Мировой рынок</b> · 💰 {c['gold']}"]
    kb = []
    for item, (buy, sell) in resources.MARKET.items():
        icon = resources.ICONS[item]
        lines.append(f"{icon} {resources.NAMES[item]}: у тебя {c[item]}, купить по {buy}, продать по {sell}")
        kb.append([b(f"{icon} +10 за {buy * 10}", f"a:mk:{item}:buy"), b(f"{icon} −10 за {sell * 10}", f"a:mk:{item}:sell")])
    kb.append(back("ruler"))
    return "\n".join(lines), kb


def tech_screen(conn, cfg, user, arg=""):
    if not user["country_id"]:
        return "Нет страны.", [back()]
    cid = user["country_id"]
    t = tech.public(conn, cid)
    ruler = is_ruler(conn, user)
    lines = [f"🔬 <b>Наука: {t['science']}</b>. Жители-учёные дают по {tech.STUDY_SCIENCE} за смену."]
    kb = []
    for k, (name, cost, req, eff) in tech.TECHS.items():
        if k in t["known"]:
            lines.append(f"✅ {name}: {eff}")
        elif k in t["available"]:
            cur = "▶️ " if t["research"] == k else "• "
            lines.append(f"{cur}{name} ({cost}): {eff}")
            if ruler and t["research"] != k:
                kb.append(b(f"Изучать {name}", f"a:res:{k}"))
    kb = rows(kb)
    kb.append(back("ruler" if ruler else "main"))
    return "\n".join(lines), kb


def diplo(conn, cfg, user, arg=""):
    if not is_ruler(conn, user):
        return "Дипломатия только для правителя.", [back()]
    cid = user["country_id"]
    near = game.neighbours_of(conn, cid)
    others = conn.execute("SELECT * FROM countries WHERE alive=1 AND id!=? ORDER BY id", (cid,)).fetchall()
    others = sorted(others, key=lambda c: (c["id"] not in near, c["id"]))
    lines = ["🤝 <b>Дипломатия</b>. Соседи сверху."]
    for p in conn.execute("SELECT * FROM proposals WHERE to_id=?", (cid,)):
        lines.append(f"📨 {esc(game.cname(conn, p['from_id']))} предлагает: {esc(p['kind'])}")
    kb = []
    for c in others[:16]:
        tag = []
        if game.at_war(conn, cid, c["id"]):
            tag.append("⚔️")
        if game.allied(conn, cid, c["id"]):
            tag.append("🤝")
        if diplomacy.treaty(conn, "pact", cid, c["id"]):
            tag.append("📜")
        if diplomacy.treaty(conn, "trade", cid, c["id"]):
            tag.append("⚖️")
        kb.append(b(f"{c['emoji']} {c['name']} {''.join(tag)}", f"m:with:{c['id']}"))
    if not others:
        lines.append("Других стран пока нет.")
    kb = rows(kb)
    kb.append(back("ruler"))
    return "\n".join(lines), kb


def with_country(conn, cfg, user, arg=""):
    if not is_ruler(conn, user) or not arg:
        return "Только для правителя.", [back()]
    cid, t = user["country_id"], int(arg)
    c = game.country(conn, t)
    if c is None or not c["alive"]:
        return "Страны больше нет.", [back("diplo")]
    war, ally = game.at_war(conn, cid, t), game.allied(conn, cid, t)
    pact = diplomacy.treaty(conn, "pact", cid, t)
    lines = [f"{esc(c['emoji'])} <b>{esc(c['name'])}</b> · 🗺 {game.provinces_of(conn, t)} · 🗡 {c['betrayals']}"]
    lines.append("⚔️ Мы воюем." if war else ("🤝 Мы союзники." if ally else "Мирные отношения."))
    if pact:
        lines.append(f"📜 Пакт о ненападении до хода {pact['until_day']}.")
    kb = []
    if war:
        kb.append([b("🕊 Предложить мир", f"a:peace:{t}")])
    else:
        if ally or pact:
            kb.append([b("🗡 Удар в спину", f"a:betray:{t}")])
        else:
            kb.append([b("⚔️ Объявить войну", f"a:war:{t}")])
        if ally:
            kb.append([b("💔 Разорвать союз", f"a:break:{t}")])
        else:
            kb.append([b("🤝 Предложить союз", f"a:ally:{t}")])
        kb.append([b("📜 Пакт", f"a:treaty:{t}:pact"), b("⚖️ Торговля", f"a:treaty:{t}:trade")])
    kb.append([b("✉️ Написать", f"t:letter:{t}"), b("🕵️ Разведка", f"m:spy:{t}")])
    kb.append([b("🏛 О стране", f"m:country:{t}")])
    kb.append(back("diplo"))
    return "\n".join(lines), kb


def spy_screen(conn, cfg, user, arg=""):
    if not is_ruler(conn, user) or not arg:
        return "Только для правителя.", [back()]
    t = int(arg)
    lines = [f"🕵️ <b>Операции против страны {esc(game.cname(conn, t))}</b>. Одна в ход."]
    kb = []
    for k, (name, cost, chance, eff) in diplomacy.MISSIONS.items():
        lines.append(f"{name}: {cost} золота, шанс ~{round(chance * 100)}%: {eff}")
        kb.append([b(f"{name} ({cost}💰)", f"a:spy:{t}:{k}")])
    for i in diplomacy.intel_for(conn, user["country_id"], 3):
        if i["target"] == t:
            lines.append(f"\n📁 Донесение хода {i['day']}: {esc(i['text'])}")
    kb.append(back(f"with:{t}"))
    return "\n".join(lines), kb


def letters(conn, cfg, user, arg=""):
    if not is_ruler(conn, user):
        return "Письма читает правитель.", [back()]
    cid = user["country_id"]
    ls = diplomacy.letters_for(conn, cid, 6)
    lines = ["✉️ <b>Переписка</b>"] if ls else ["✉️ Писем пока нет. Написать можно из «Дипломатии»."]
    kb = []
    for x in ls:
        other = x["to"] if x["mine"] else x["from"]
        arrow = "→" if x["mine"] else "←"
        lines.append(f"\n{arrow} <b>{esc(game.cname(conn, other))}</b>, ход {x['day']}:\n{esc(x['text'])}")
        if not x["mine"]:
            kb.append([b(f"↩️ {game.cname(conn, other)}", f"t:letter:{other}"),
                       b("🚩", f"a:rep:letter:{x['id']}")])
    kb.append(back("ruler"))
    return "\n".join(lines)[:3800], kb


def flag(conn, cfg, user, arg=""):
    """Флаг по шагам: узор, потом три цвета. Состояние живёт в данных кнопок."""
    if not is_ruler(conn, user):
        return "Флаг шьёт правитель.", [back()]
    parts = [p for p in arg.split(".") if p] if arg else []
    if not parts:
        kb = rows([b(name, f"m:flag:{k}") for k, name in culture.PATTERNS.items()])
        kb.append(back("ruler"))
        return "🏳️ Выбери узор флага.", kb
    pattern, colors = parts[0], parts[1:]
    if pattern not in culture.PATTERNS or any(c not in culture.PALETTE for c in colors):
        return "Что-то пошло не так.", [back("flag")]
    n = len(colors) + 1
    kb = rows([b(emoji, f"m:flag:{'.'.join(parts + [k])}" if n < 3 else f"a:flag:{'.'.join(parts + [k])}")
               for k, (_, emoji) in culture.PALETTE.items()], 3)
    kb.append(back("flag"))
    have = " ".join(culture.PALETTE[c][1] for c in colors)
    return f"🏳️ {culture.PATTERNS[pattern]}. Цвет {n} из 3. {have}", kb


def posts(conn, cfg, user, arg=""):
    day = current_day(conn)
    ps = culture.posts(conn, day, user["id"], 8)
    lines = ["📣 <b>Плакаты</b>. Лучшие попадают в утренний вестник."]
    kb = []
    for p in ps:
        star = "🏛 " if p["official"] else ""
        lines.append(f"\n{star}{esc(game.cname(conn, p['country']))}, {esc(p['author'])}: "
                     f"«{esc(p['text'])}» ❤️{p['likes']}")
        row = []
        if not p["liked"] and p["author_id"] != user["id"]:
            row.append(b(f"❤️ {p['author'][:20]}", f"a:like:{p['id']}"))
        row.append(b("🚩", f"a:rep:post:{p['id']}"))
        if is_ruler(conn, user) and p["country"] == user["country_id"]:
            row.append(b("🧹", f"a:unpost:{p['id']}"))
        kb.append(row)
    if not ps:
        lines.append("Пока пусто. Будь первым.")
    if user["country_id"]:
        kb.append([b("✍️ Написать плакат", "t:post")])
    kb.append(back())
    return "\n".join(lines)[:3800], kb


def trials(conn, cfg, user, arg=""):
    if not user["country_id"]:
        return "Суды идут в странах. Вступи в какую-нибудь.", [back()]
    ts = culture.trials(conn, user["country_id"], user["id"])
    lines = ["⚖️ <b>Суды</b>"] if ts else ["⚖️ Судов нет. Правитель может отдать под суд офицера в «Армии»."]
    kb = []
    for t in ts:
        if t["verdict"]:
            v = {"guilty": "виновен, сослан на рудники", "innocent": "оправдан"}.get(t["verdict"], t["verdict"])
            lines.append(f"• {esc(t['accused'])}: «{esc(t['charge'])}» — {v}")
            continue
        lines.append(f"• {esc(t['accused'])}: «{esc(t['charge'])}», приговор на ходу")
        if t["accused_id"] != user["id"]:
            kb.append([b(("✅ " if t["my_vote"] is True else "") + "Виновен", f"a:tv:{t['id']}:1"),
                       b(("✅ " if t["my_vote"] is False else "") + "Невиновен", f"a:tv:{t['id']}:0")])
    kb.append(back())
    return "\n".join(lines), kb


def vote_screen(conn, cfg, user, arg=""):
    if not user["country_id"]:
        return "Голосовать можно в своей стране.", [back()]
    el, cands = game.candidates(conn, user["country_id"])
    lines = [f"🗳 Выборы на ходу дня {el['closes_day']}."]
    kb = []
    for c in cands:
        lines.append(f"• <b>{esc(c['name'])}</b> — «{esc(c['slogan'])}» ({c['votes']})")
        kb.append([b(f"За {c['name']}", f"a:vote:{c['id']}")])
    if not cands:
        lines.append("Кандидатов пока нет.")
    kb.append([b("🎤 Пойти в правители", "t:run"), b("✍️ Подписать отставку", "a:petition")])
    kb.append(back())
    return "\n".join(lines), kb


def season_screen(conn, cfg, user, arg=""):
    s = season.public(conn)
    lines = [f"🏆 <b>Сезон {s['number']}: {esc(s['goal_name'])}</b>", esc(s["goal_text"]),
             f"До конца: {s['left']} ходов."]
    if s.get("wonder"):
        w = s["wonder"]
        owner = game.cname(conn, w["owner"]) if w["owner"] else "ничьё"
        lines.append(f"🗿 {esc(w['name'])} ({esc(w['province'])}): {esc(owner)}, "
                     f"держат {s['wonder_days']} из {w['hold']}")
    if s["winter"]:
        lines.append("❄️ Великая зима: земля даёт вдвое меньше еды.")
    if s["table"]:
        lines.append("\n<b>Таблица</b>")
        for i, r in enumerate(s["table"][:8], 1):
            lines.append(f"{i}. {esc(r['emoji'])} {esc(r['name'])}: {r['score']}")
    if s["hall"]:
        lines.append("\n<b>Зал славы</b>")
        for h in s["hall"][:6]:
            lines.append(f"Сезон {h['season']}, {h['place']} место: {esc(h['country'])} ({esc(h['ruler'] or '')})")
    titles = season.titles_of(conn, user["id"])
    if titles:
        lines.append("\nТвои титулы: " + esc(", ".join(titles[:6])))
    return "\n".join(lines), [back()]


def crisis(conn, cfg, user, arg=""):
    cr = season.crisis_public(conn)
    if cr is None:
        return "Сейчас миру ничего не угрожает.", [back()]
    lines = [f"⚠️ <b>{esc(cr['name'])}</b>", esc(cr["text"]),
             f"Собрано {cr['pool']} из {cr['target']} ({esc(cr['res_name'])}), до хода {cr['ends_day']}."]
    for a in cr["aid"][:6]:
        lines.append(f"🤲 {esc(game.cname(conn, a['country']))}: {a['amount']}")
    kb = []
    if is_ruler(conn, user):
        kb.append([b(f"Отдать {n}", f"a:aid:{n}") for n in (5, 20, 50)])
    kb.append(back())
    return "\n".join(lines), kb


def countries(conn, cfg, user, arg=""):
    cs = conn.execute("SELECT * FROM countries WHERE alive=1 ORDER BY id").fetchall()
    if not cs:
        return "Стран пока нет. Стань первым.", [[b("🏳️ Основать страну", "t:found")], back()]
    lines = ["🌍 <b>Страны</b>"]
    kb = []
    for c in cs[:30]:
        lines.append(f"{esc(c['emoji'])} {esc(c['name'])} · 👥 {game.citizens(conn, c['id'])} · "
                     f"🗺 {game.provinces_of(conn, c['id'])}" + ("" if c["open_borders"] else " · 🚧"))
        kb.append(b(f"{c['emoji']} {c['name']}", f"m:country:{c['id']}"))
    kb = rows(kb[:20])
    kb.append(back())
    return "\n".join(lines), kb


def news(conn, cfg, user, arg=""):
    day = max(current_day(conn) - 1, 1)
    items = game.news_for_day(conn, day)[:15]
    lines = [f"📰 <b>Вестник дня {day}</b>"] + ["• " + esc(t) for t in items]
    return "\n".join(lines)[:3800], [back()]


def mod(conn, cfg, user, arg=""):
    if not culture.is_admin(cfg, user):
        return "Только для модераторов.", [back()]
    rs = culture.open_reports(conn)
    lines = ["🚩 <b>Жалобы</b>"] if rs else ["🚩 Жалоб нет."]
    kb = []
    for r in rs[:8]:
        lines.append(f"\n{r['kind']} #{r['item_id']} ({r['count']}): «{esc(r['text'][:150])}»")
        key = f"{r['kind']}:{r['item_id']}"
        kb.append([b(f"🙈 #{r['item_id']}", f"a:mod:{key}:hide"), b("👌", f"a:mod:{key}:keep"),
                   b("⛔ Бан", f"a:mod:{key}:ban")])
    kb.append(back())
    return "\n".join(lines)[:3800], kb


SCREENS = {
    "main": main, "duty": duty, "country": country, "army": army, "ruler": ruler, "market": market,
    "tech": tech_screen, "diplo": diplo, "with": with_country, "spy": spy_screen, "letters": letters,
    "flag": flag, "posts": posts, "trials": trials, "vote": vote_screen, "season": season_screen,
    "crisis": crisis, "countries": countries, "news": news, "mod": mod,
}


# ---------------------------------------------------------------- действия

def act(conn, cfg, user, action, args):
    """Сделать действие. Возвращает (короткий ответ, экран, аргумент экрана)."""
    a = args
    if action == "duty":
        game.checkin(conn, user, a[0])
        return "Записал на смену", "duty", ""
    if action == "role":
        game.set_role(conn, user, a[0])
        return "Готово", "duty", ""
    if action == "leave":
        game.leave_country(conn, user)
        return "Ты уехал", "main", ""
    if action == "join":
        game.join_country(conn, user, int(a[0]))
        return "Добро пожаловать", "main", ""
    if action == "vote":
        game.vote(conn, cfg, user, int(a[0]))
        return "Голос учтён", "vote", ""
    if action == "petition":
        game.sign_petition(conn, cfg, user)
        return "Подпись поставлена", "vote", ""
    if action == "tax":
        game.set_policy(conn, user, tax=int(a[0]))
        return f"Налог {a[0]}%", "ruler", ""
    if action == "mil":
        game.set_policy(conn, user, military=int(a[0]))
        return f"Армии {a[0]}%", "ruler", ""
    if action == "borders":
        c = game.country(conn, user["country_id"])
        game.set_policy(conn, user, open_borders=not c["open_borders"])
        return "Готово", "ruler", ""
    if action == "settle":
        spot = game.best_settle(conn, user["country_id"]) if user["country_id"] else None
        if spot is None:
            raise game.GameError("Рядом нет свободной земли")
        game.settle(conn, cfg, user, *spot)
        return "Клетка освоена", "ruler", ""
    if action == "mk":
        game.market(conn, user, a[0], 10, a[1])
        return "Сделка", "market", ""
    if action == "res":
        tech.set_research(conn, user, a[0])
        return "Учёные взялись", "tech", ""
    if action == "appoint":
        game.appoint(conn, user, int(a[0]), officer=a[1] == "1")
        return "Готово", "army", ""
    if action in ("war", "peace", "ally", "break", "betray"):
        t = int(a[0])
        {"war": game.declare_war, "peace": game.offer_peace, "ally": game.offer_alliance,
         "break": game.break_alliance, "betray": diplomacy.betray}[action](conn, user, t)
        return "Готово", "with", str(t)
    if action == "treaty":
        signed = diplomacy.offer_treaty(conn, user, int(a[0]), a[1])
        return ("Договор подписан" if signed else "Предложение отправлено"), "with", a[0]
    if action == "spy":
        report = diplomacy.spy(conn, user, int(a[0]), a[1])
        return report[:190], "spy", a[0]
    if action == "flag":
        parts = a[0].split(".")
        culture.set_flag(conn, user, parts[0], parts[1:])
        return "Флаг поднят", "country", ""
    if action == "like":
        culture.like(conn, user, int(a[0]))
        return "❤️", "posts", ""
    if action == "unpost":
        culture.remove_post(conn, user, int(a[0]))
        return "Плакат снят", "posts", ""
    if action == "rep":
        info = culture.report(conn, user, a[0], int(a[1]))
        notify.reported(conn, cfg, info)
        return "Жалоба отправлена", None, ""
    if action == "mod":
        culture.moderate(conn, cfg, user, a[0], int(a[1]), a[2])
        return "Готово", "mod", ""
    if action == "tv":
        culture.vote_trial(conn, user, int(a[0]), a[1] == "1")
        return "Голос учтён", "trials", ""
    if action == "aid":
        n = season.contribute(conn, user, int(a[0]))
        return f"Отдано {n}", "crisis", ""
    raise game.GameError("Не понял")


# ---------------------------------------------------------------- ввод текстом

def ask(conn, user, action, arg=""):
    """Запомнить, что следующее сообщение — текст для действия. Возвращает подсказку."""
    if action not in TEXT_INPUTS:
        raise game.GameError("Не понял")
    prompt, need_ruler = TEXT_INPUTS[action]
    if need_ruler and not is_ruler(conn, user):
        raise game.GameError("Это может только правитель")
    with tx(conn):
        conn.execute("INSERT INTO bot_pending(tg_id,action,arg,expires_at) VALUES(?,?,?,?) "
                     "ON CONFLICT(tg_id) DO UPDATE SET action=excluded.action, arg=excluded.arg, "
                     "expires_at=excluded.expires_at", (user["tg_id"], action, str(arg)[:32],
                                                         time.time() + PENDING_SECONDS))
    return prompt + "\n\nПросто отправь сообщение. /cancel — передумать."


def pending(conn, user):
    r = conn.execute("SELECT * FROM bot_pending WHERE tg_id=?", (user["tg_id"],)).fetchone()
    if r is None:
        return None
    with tx(conn):
        conn.execute("DELETE FROM bot_pending WHERE tg_id=?", (user["tg_id"],))
    if r["expires_at"] < time.time():
        return None
    return r["action"], r["arg"]


def cancel(conn, user):
    with tx(conn):
        conn.execute("DELETE FROM bot_pending WHERE tg_id=?", (user["tg_id"],))


def apply_text(conn, cfg, user, action, arg, text):
    """Применить введённый текст. Возвращает (ответ, экран для кнопки «дальше»)."""
    if action == "decree":
        game.decree(conn, user, text)
        return "📜 Указ оглашён.", "ruler"
    if action == "motto":
        game.set_policy(conn, user, motto=text)
        return "🪧 Девиз сменён.", "ruler"
    if action == "anthem":
        culture.set_anthem(conn, user, text)
        return "🎺 Гимн утверждён.", "country"
    if action == "letter":
        lid, _ = diplomacy.send_letter(conn, user, int(arg), text)
        notify.letter(conn, lid)
        return f"✉️ Письмо ушло в страну {esc(game.cname(conn, int(arg)))}.", "letters"
    if action == "post":
        culture.post(conn, user, text)
        return "📣 Плакат повешен.", "posts"
    if action == "trial":
        tid, _ = culture.open_trial(conn, user, int(arg), text)
        notify.trial(conn, tid)
        return "⚖️ Суд назначен. Граждане вынесут приговор на ходу.", "trials"
    if action == "run":
        game.run_for_office(conn, cfg, user, text)
        return "🎤 Ты в списке кандидатов.", "vote"
    if action == "found":
        cid = game.found_country(conn, cfg, user, text)
        return f"🏳️ Страна <b>{esc(game.cname(conn, cid))}</b> основана, ты её правитель.", "ruler"
    raise game.GameError("Не понял")
