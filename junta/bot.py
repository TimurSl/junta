"""Telegram-бот игры: вход по коду, команды, рассылки.

Работает через long polling (getUpdates) в отдельном потоке рядом с веб-сервером,
поэтому не нужен ни вебхук, ни открытый порт.
"""

import html
import sys
import threading
import time

from . import auth, botmenu, game, notify, telegram
from .db import connect, current_day, get_meta, set_meta, tx

HELP = (
    "<b>Хунта</b> — общий мрачный мир, где каждый может основать страну и довести её до ручки.\n\n"
    "/menu — вся игра на кнопках: смены, правитель, дипломатия, плакаты, суды, сезон\n"
    "/login — код для входа на сайт\n"
    "/me — моя страна\n"
    "/found Название — поселиться на свободной земле и основать страну\n"
    "/countries — все страны, можно вступить\n"
    "/leave — уехать из страны\n"
    "/work /farm /agitate /study — смена жителя, /army — солдата, /command — офицера\n"
    "/enlist — уйти в солдаты, /discharge — вернуться в жители\n"
    "/run Лозунг — пойти в правители\n"
    "/vote — проголосовать\n"
    "/news — новости прошлого дня\n\n"
    "Еда, дерево и железо копятся с земли. Без еды голод, без железа армия воюет вилами.\n"
    "Крестьяне и рядовые — боты, офицеров назначает правитель из солдат-игроков.\n"
    "Карта — в приложении: кнопка «Играть» слева от поля ввода."
)

COMMANDS = [
    ("menu", "вся игра на кнопках"),
    ("login", "код для входа на сайт"),
    ("me", "моя страна"),
    ("found", "основать страну"),
    ("countries", "список стран"),
    ("work", "работать сегодня"),
    ("farm", "пахать сегодня"),
    ("army", "служить сегодня (солдат)"),
    ("command", "командовать сегодня (офицер)"),
    ("enlist", "записаться в армию"),
    ("discharge", "вернуться к мирной жизни"),
    ("agitate", "агитировать сегодня"),
    ("study", "изучать науку сегодня"),
    ("season", "сезон и зал славы"),
    ("posts", "плакаты"),
    ("vote", "голосовать"),
    ("news", "новости"),
    ("help", "что умеет бот"),
]

DUTY_CMD = {"work": "work", "farm": "farm", "army": "army", "agitate": "propaganda", "command": "command",
            "study": "study"}
SCREEN_CMD = {"menu": "main", "season": "season", "posts": "posts", "ruler": "ruler", "trials": "trials",
              "diplomacy": "diplo", "tech": "tech", "crisis": "crisis", "mod": "mod", "letters": "letters"}
ROLE_CMD = {"enlist": "soldier", "discharge": "worker"}


def esc(s):
    return html.escape(str(s), quote=False)


class BotWorker:
    def __init__(self, cfg, bot):
        self.cfg = cfg
        self.bot = bot
        self.stop = threading.Event()

    # ------------------------------------------------------------ цикл

    def setup(self):
        try:
            me = self.bot.call("getMe")
            if not self.cfg.telegram_bot_username:
                self.cfg.telegram_bot_username = me.get("username", "")
            self.bot.call("setMyCommands",
                          commands=[{"command": c, "description": d} for c, d in COMMANDS])
            if self.cfg.public_url.startswith("https://"):
                # кнопка слева от поля ввода открывает сайт прямо в Telegram
                self.bot.call("setChatMenuButton", menu_button={
                    "type": "web_app", "text": "Играть", "web_app": {"url": self.cfg.public_url}})
        except Exception as e:
            print(f"Telegram: не удалось настроить бота: {e}", file=sys.stderr, flush=True)

    def run_outbox(self, pause=0.05):
        """Отдельный поток: личные уведомления из очереди (письма, жалобы, суды)."""
        conn = connect(self.cfg.db)
        while not self.stop.is_set():
            try:
                batch = notify.take(conn)
            except Exception as e:
                print(f"Telegram: очередь: {e!r}", file=sys.stderr, flush=True)
                batch = []
            for chat_id, text, kb in batch:
                try:
                    self.bot.send(chat_id, text, kb)
                except telegram.TelegramError as e:
                    print(f"Telegram: уведомление не ушло: {e}", file=sys.stderr, flush=True)
                time.sleep(pause)
            self.stop.wait(1 if batch else 3)
        conn.close()

    def run(self):
        self.setup()
        threading.Thread(target=self.run_outbox, name="telegram-outbox", daemon=True).start()
        conn = connect(self.cfg.db)
        backoff = 1
        while not self.stop.is_set():
            try:
                offset = int(get_meta(conn, "tg_offset", "0"))
                updates = self.bot.call("getUpdates", http_timeout=40, offset=offset or None,
                                        timeout=30, allowed_updates=["message", "callback_query"])
                backoff = 1
            except Exception as e:
                print(f"Telegram: getUpdates: {e}", file=sys.stderr, flush=True)
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 60)
                continue
            for upd in updates or []:
                try:
                    self.handle(conn, upd)
                except Exception as e:  # одно кривое сообщение не должно ронять бота
                    print(f"Telegram: ошибка обработки: {e!r}", file=sys.stderr, flush=True)
                with tx(conn):
                    set_meta(conn, "tg_offset", upd["update_id"] + 1)
        conn.close()

    # ------------------------------------------------------------ обработка

    def handle(self, conn, upd):
        if "callback_query" in upd:
            return self.on_callback(conn, upd["callback_query"])
        msg = upd.get("message")
        if not msg or msg.get("chat", {}).get("type") != "private" or "from" not in msg:
            return  # в группах и каналах бот молчит
        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            return self.on_text(conn, msg, text)
        cmd, _, arg = text.partition(" ")
        cmd = cmd[1:].split("@", 1)[0].lower()
        arg = arg.strip()
        tg = msg["from"]
        try:
            with tx(conn):
                if auth.rate_limited(conn, f"bot:{tg['id']}", 30, 60):
                    return None
                uid = game.user_by_tg(conn, self.cfg, tg, from_bot=True)
            user = game.get_user(conn, uid)
            if user["banned"]:
                return None
            return self.command(conn, msg, user, cmd, arg)
        except game.GameError as e:
            return self.reply(msg, "⚠️ " + esc(e))

    def user_for(self, conn, tg):
        with tx(conn):
            if auth.rate_limited(conn, f"bot:{tg['id']}", 30, 60):
                raise game.GameError("Помедленнее")
            uid = game.user_by_tg(conn, self.cfg, tg, from_bot=True)
        user = game.get_user(conn, uid)
        if user["banned"]:
            raise game.GameError("Доступ закрыт")
        return user

    def on_text(self, conn, msg, text):
        """Обычный текст: ответ на кнопку «напиши …» или подсказка про меню."""
        try:
            user = self.user_for(conn, msg["from"])
            p = botmenu.pending(conn, user)
            if p is None or not text:
                return self.reply(msg, "Вся игра в /menu. Команды: /help.")
            answer, nxt = botmenu.apply_text(conn, self.cfg, user, p[0], p[1], text)
            return self.reply(msg, answer, [[botmenu.b("➡️ Дальше", f"m:{nxt}"), botmenu.b("🏠 Меню", "m:main")]])
        except (game.GameError, ValueError) as e:
            return self.reply(msg, "⚠️ " + esc(e) + "\nПопробуй снова из /menu.")

    def show(self, conn, msg, user, name, arg=""):
        text, kb = botmenu.screen(conn, self.cfg, user, name, arg)
        return self.reply(msg, text, kb)

    def command(self, conn, msg, user, cmd, arg):
        cfg = self.cfg
        if cmd in ("start", "help"):
            if arg == "login":
                return self.send_code(conn, msg, user)
            if cmd == "start":
                self.reply(msg, HELP, self.site_button())
                return self.show(conn, msg, user, "main")
            return self.reply(msg, HELP, self.site_button())
        if cmd in SCREEN_CMD:
            return self.show(conn, msg, user, SCREEN_CMD[cmd])
        if cmd == "cancel":
            botmenu.cancel(conn, user)
            return self.reply(msg, "Ладно, отменил.", [[botmenu.b("🏠 Меню", "m:main")]])
        if cmd in ("login", "code"):
            return self.send_code(conn, msg, user)
        if cmd == "me":
            return self.reply(msg, game.country_summary(conn, cfg, user), self.duty_buttons(user))
        if cmd in DUTY_CMD:
            game.checkin(conn, user, DUTY_CMD[cmd])
            return self.reply(msg, f"✅ {esc(game.DUTIES[DUTY_CMD[cmd]])}: записал. Итоги на ежедневном ходу.")
        if cmd in ROLE_CMD:
            game.set_role(conn, user, ROLE_CMD[cmd])
            user = game.get_user(conn, user["id"])
            return self.reply(msg, f"🎭 Теперь ты {esc(game.ROLES[user['role']])}.", self.duty_buttons(user))
        if cmd == "found":
            if not arg:
                return self.reply(msg, "Напиши название: <code>/found Великая Картошка</code>")
            cid = game.found_country(conn, cfg, user, arg)
            c = game.country(conn, cid)
            return self.reply(msg, f"🏳️ Страна {esc(c['emoji'])} <b>{esc(c['name'])}</b> основана, "
                                   f"ты её правитель. Осваивай соседние земли на сайте.", self.site_button())
        if cmd == "join":
            try:
                cid = int(arg)
            except ValueError:
                return self.countries(conn, msg)
            game.join_country(conn, user, cid)
            return self.reply(msg, f"🧳 Ты теперь гражданин страны {esc(game.cname(conn, cid))}.")
        if cmd == "leave":
            game.leave_country(conn, user)
            return self.reply(msg, "🧳 Ты уехал. Можно основать свою страну: /found Название")
        if cmd == "countries":
            return self.countries(conn, msg)
        if cmd == "run":
            if not arg:
                return self.reply(msg, "Напиши лозунг: <code>/run Пельмени каждому</code>")
            game.run_for_office(conn, cfg, user, arg)
            return self.reply(msg, "🎤 Ты в списке кандидатов.")
        if cmd == "vote":
            return self.vote_menu(conn, msg, user)
        if cmd == "news":
            day = max(current_day(conn) - 1, 1)
            return self.reply(msg, telegram.format_digest(day, game.news_for_day(conn, day)))
        return self.reply(msg, "Не знаю такой команды. /help — список.")

    def send_code(self, conn, msg, user):
        with tx(conn):
            code = auth.issue_code(conn, user["id"])
        return self.reply(msg, f"🔑 Код для входа на сайт: <code>{code}</code>\n"
                               f"Действует 5 минут. Никому его не показывай.", self.site_button())

    def countries(self, conn, msg):
        rows = conn.execute("SELECT * FROM countries WHERE alive=1 ORDER BY id").fetchall()
        if not rows:
            return self.reply(msg, "Стран пока нет. Стань первым: /found Название")
        lines, kb = [], []
        for c in rows[:30]:
            lines.append(f"{esc(c['emoji'])} <b>{esc(c['name'])}</b> · 👥 {game.citizens(conn, c['id'])} "
                         f"· 🗺 {game.provinces_of(conn, c['id'])}" + ("" if c["open_borders"] else " · 🚧"))
            if c["open_borders"]:
                kb.append([{"text": f"Вступить: {c['emoji']} {c['name']}"[:60], "callback_data": f"join:{c['id']}"}])
        return self.reply(msg, "\n".join(lines), kb[:10])

    def vote_menu(self, conn, msg, user):
        if not user["country_id"]:
            return self.reply(msg, "Голосовать можно в своей стране. /countries")
        el, cands = game.candidates(conn, user["country_id"])
        if not cands:
            return self.reply(msg, f"Кандидатов пока нет. Выборы на ходу дня {el['closes_day']}. "
                                   f"Пойти самому: /run Лозунг")
        lines = [f"🗳 Выборы на ходу дня {el['closes_day']}:"]
        kb = []
        for c in cands:
            lines.append(f"• <b>{esc(c['name'])}</b> — «{esc(c['slogan'])}» ({c['votes']})")
            kb.append([{"text": f"За {c['name']}"[:60], "callback_data": f"vote:{c['id']}"}])
        return self.reply(msg, "\n".join(lines), kb[:10])

    def on_callback(self, conn, cq):
        data = str(cq.get("data", ""))
        tg = cq.get("from") or {}
        answer = "Готово"
        try:
            with tx(conn):
                if auth.rate_limited(conn, f"bot:{tg.get('id')}", 30, 60):
                    raise game.GameError("Помедленнее")
                uid = game.user_by_tg(conn, self.cfg, tg, from_bot=True)
            user = game.get_user(conn, uid)
            if user["banned"]:
                raise game.GameError("Доступ закрыт")
            kind, _, val = data.partition(":")
            if kind in ("m", "a", "t"):
                answer = self.menu_callback(conn, cq, user, kind, val)
            elif kind == "vote":
                game.vote(conn, self.cfg, user, int(val))
                answer = "Голос учтён"
            elif kind == "join":
                game.join_country(conn, user, int(val))
                answer = "Добро пожаловать!"
            elif kind == "duty" and val in game.DUTIES:
                game.checkin(conn, user, val)
                answer = "Записал"
            elif kind == "role" and val in ("worker", "soldier"):
                game.set_role(conn, user, val)
                answer = "Теперь ты " + game.ROLES[val]
            else:
                answer = "Не понял"
        except (game.GameError, ValueError) as e:
            answer = "⚠️ " + str(e)[:180]
        except Exception as e:  # кнопка не должна вешать бота
            print(f"Telegram: кнопка {data!r}: {e!r}", file=sys.stderr, flush=True)
            answer = "⚠️ Что-то сломалось, попробуй ещё раз"
        try:
            self.bot.call("answerCallbackQuery", callback_query_id=cq.get("id"), text=answer)
        except telegram.TelegramError:
            pass

    def menu_callback(self, conn, cq, user, kind, val):
        msg = cq.get("message") or {}
        if kind == "t":
            action, _, arg = val.partition(":")
            prompt = botmenu.ask(conn, user, action, arg)
            self.send_chat(msg, prompt)
            return "Жду текст"
        answer = None
        if kind == "a":
            action, *args = val.split(":")
            try:
                answer, name, arg = botmenu.act(conn, self.cfg, user, action, args)
            except IndexError:
                raise game.GameError("Не понял") from None
            if name is None:
                return answer
            user = game.get_user(conn, user["id"])
        else:
            name, _, arg = val.partition(":")
        text, kb = botmenu.screen(conn, self.cfg, user, name, arg)
        self.edit(msg, text, kb)
        return answer or " "

    def send_chat(self, msg, text, keyboard=None):
        chat = (msg.get("chat") or {}).get("id")
        if chat is None:
            return
        try:
            self.bot.send(chat, text, keyboard)
        except telegram.TelegramError as e:
            print(f"Telegram: sendMessage: {e}", file=sys.stderr, flush=True)

    def edit(self, msg, text, keyboard):
        """Перерисовать сообщение с меню. Не вышло (старое сообщение) — прислать новое."""
        chat, mid = (msg.get("chat") or {}).get("id"), msg.get("message_id")
        if chat is None:
            return
        try:
            self.bot.call("editMessageText", chat_id=chat, message_id=mid, text=text[:4000], parse_mode="HTML",
                          disable_web_page_preview=True, reply_markup={"inline_keyboard": keyboard or []})
        except telegram.TelegramError as e:
            if "not modified" in str(e):
                return
            self.send_chat(msg, text, keyboard)

    # ------------------------------------------------------------ вывод

    def site_button(self):
        url = self.cfg.public_url
        if not url.startswith("https://"):
            return None
        return [[{"text": "🌍 Открыть приложение", "web_app": {"url": url}}], [{"text": "🏠 Меню на кнопках", "callback_data": "m:main"}]]

    def duty_buttons(self, user):
        if not user["country_id"]:
            return self.site_button()
        btns = [{"text": game.DUTIES[k], "callback_data": f"duty:{k}"} for k in game.ROLE_DUTIES[user["role"]]]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        if user["role"] == "worker":
            rows.append([{"text": "🪖 Записаться в армию", "callback_data": "role:soldier"}])
        else:
            rows.append([{"text": "👷 Вернуться к мирной жизни", "callback_data": "role:worker"}])
        return rows

    def reply(self, msg, text, keyboard=None):
        try:
            self.bot.send(msg["chat"]["id"], text, keyboard)
        except telegram.TelegramError as e:
            print(f"Telegram: sendMessage: {e}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- ежедневная рассылка

def daily_messages(conn, cfg, day, items):
    """(tg_id, текст) для всех, кто писал боту. Каждому — своя страна и её новости."""
    out = []
    for u in conn.execute("SELECT * FROM users WHERE bot_chat=1 AND banned=0").fetchall():
        lines = [f"🌅 <b>Наступил день {day + 1}</b>"]
        if u["country_id"]:
            c = game.country(conn, u["country_id"])
            mine = [t for t in items if c["name"] in t][:6]
            if mine:
                lines.append("")
                lines += ["• " + esc(t) for t in mine]
        lines += ["", game.country_summary(conn, cfg, u)]
        out.append((u["tg_id"], "\n".join(lines)))
    return out


def broadcast(conn, cfg, bot, day, items, pause=0.05):
    """Вестник в канал и личные сводки. Ошибки сети не роняют ход."""
    sent = 0
    if cfg.telegram_chat_id:
        try:
            bot.send(cfg.telegram_chat_id, telegram.format_digest(day, items, cfg.public_url))
            sent += 1
        except telegram.TelegramError as e:
            print(f"Telegram: вестник в канал не ушёл: {e}", file=sys.stderr, flush=True)
    for tg_id, text in daily_messages(conn, cfg, day, items):
        try:
            bot.send(tg_id, text)
            sent += 1
        except telegram.TelegramError as e:
            if "blocked" in str(e) or "deactivated" in str(e) or "chat not found" in str(e):
                with tx(conn):
                    conn.execute("UPDATE users SET bot_chat=0 WHERE tg_id=?", (tg_id,))
        time.sleep(pause)
    return sent
