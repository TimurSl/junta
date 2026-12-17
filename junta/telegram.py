"""Всё про Telegram: проверка входа, Bot API без сторонних библиотек, вестник."""

import hashlib
import hmac
import html
import json
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_LEN = 4000
LOGIN_MAX_AGE = 24 * 3600


class TelegramError(Exception):
    pass


# ---------------------------------------------------------------- проверка входа

def verify_login_widget(data, token, now=None):
    """Telegram Login Widget: hash = HMAC_SHA256(data_check_string, SHA256(token)).

    Возвращает dict с id/first_name/username или бросает TelegramError.
    """
    if not token:
        raise TelegramError("Вход через Telegram не настроен")
    if not isinstance(data, dict) or "hash" not in data or "id" not in data:
        raise TelegramError("Нет данных от Telegram")
    fields = {k: str(v) for k, v in data.items() if k != "hash" and v is not None}
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hashlib.sha256(token.encode()).digest()
    want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, str(data["hash"])):
        raise TelegramError("Подпись Telegram не сошлась")
    now = time.time() if now is None else now
    try:
        auth_date = int(fields.get("auth_date", "0"))
    except ValueError:
        auth_date = 0
    if now - auth_date > LOGIN_MAX_AGE:
        raise TelegramError("Данные входа устарели, войди ещё раз")
    return {"id": int(fields["id"]), "first_name": fields.get("first_name", ""),
            "username": fields.get("username", "")}


def verify_webapp(init_data, token, now=None):
    """Mini App (открытие игры внутри Telegram): secret = HMAC_SHA256(token, "WebAppData")."""
    if not token:
        raise TelegramError("Вход через Telegram не настроен")
    if not isinstance(init_data, str) or len(init_data) > 4096:
        raise TelegramError("Нет данных от Telegram")
    pairs = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop("hash", "")
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not got or not hmac.compare_digest(want, got):
        raise TelegramError("Подпись Telegram не сошлась")
    now = time.time() if now is None else now
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        auth_date = 0
    if now - auth_date > LOGIN_MAX_AGE:
        raise TelegramError("Данные входа устарели, открой игру ещё раз")
    try:
        user = json.loads(pairs.get("user", "{}"))
        return {"id": int(user["id"]), "first_name": str(user.get("first_name", "")),
                "username": str(user.get("username", ""))}
    except (ValueError, KeyError, TypeError):
        raise TelegramError("Нет данных пользователя")


# ---------------------------------------------------------------- Bot API

class Bot:
    def __init__(self, token, opener=urllib.request.urlopen):
        self.token = token
        self.opener = opener

    def call(self, method, http_timeout=20, **params):
        data = json.dumps({k: v for k, v in params.items() if v is not None}).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=data, headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener(req, timeout=http_timeout) as resp:
                payload = json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read().decode())
            except ValueError:
                raise TelegramError(f"{method}: HTTP {e.code}") from None
        if not payload.get("ok"):
            raise TelegramError(f"{method}: {payload.get('description')}")
        return payload.get("result")

    def send(self, chat_id, text, keyboard=None):
        markup = {"inline_keyboard": keyboard} if keyboard else None
        return self.call("sendMessage", chat_id=chat_id, text=text[:MAX_LEN], parse_mode="HTML",
                         disable_web_page_preview=True, reply_markup=markup)


def send_message(token, chat_id, text, opener=urllib.request.urlopen):
    if not token or not chat_id:
        return False
    Bot(token, opener).send(chat_id, text)
    return True


EPIGRAPHS = [
    "Мир всё ещё стоит. Пока.",
    "Хорошие новости закончились ещё вчера.",
    "Летописец просит прибавки. Ему отказали.",
    "Над картой сгущаются тучи. Как обычно.",
    "Всё идёт по плану. Плана никто не видел.",
    "Хлеба мало, зрелищ много.",
    "Сегодня в меню: похлёбка и неопределённость.",
    "Пророки обещали конец света. Перенесли.",
    "Вороны довольны. Остальные не очень.",
    "История пишется. Карандашом, на всякий случай.",
]


def epigraph(day):
    return EPIGRAPHS[day % len(EPIGRAPHS)]


def format_digest(day, items, public_url=""):
    head = f"🕯 <b>ХРОНИКА УПАДКА · день {day}</b>\n<i>{html.escape(epigraph(day))}</i>\n"
    body = "\n".join("▪️ " + html.escape(t) for t in items) or "▪️ День прошёл тихо. Слишком тихо. Кто-то что-то замышляет."
    tail = f"\n\n🗺 {html.escape(public_url)}" if public_url else ""
    text = head + "\n" + body + tail
    if len(text) > MAX_LEN:
        text = text[: MAX_LEN - 20] + "\n…"
    return text
