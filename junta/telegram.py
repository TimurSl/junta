"""Отправка ежедневного вестника в Telegram через Bot API (без сторонних библиотек)."""

import html
import json
import urllib.request

MAX_LEN = 4000


def format_digest(day, items, public_url=""):
    head = f"🗞 <b>Вестник Бардакии, день {day}</b>\n"
    body = "\n".join("• " + html.escape(t) for t in items) or "• День прошёл тихо. Подозрительно тихо."
    tail = f"\n\n🌍 {html.escape(public_url)}" if public_url else ""
    text = head + "\n" + body + tail
    if len(text) > MAX_LEN:
        text = text[: MAX_LEN - 20] + "\n…"
    return text


def send_message(token, chat_id, text, opener=urllib.request.urlopen):
    if not token or not chat_id:
        return False
    data = json.dumps({
        "chat_id": chat_id, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data, headers={"Content-Type": "application/json"},
    )
    with opener(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode())
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram ответил ошибкой: {payload.get('description')}")
    return True
