"""Личные уведомления в Telegram через очередь outbox.

Сайт и бот только кладут сообщение в очередь, а поток бота его отправляет.
Так сайт не ждёт Telegram, а без токена очередь просто копится и чистится.
"""

import html
import json
import time

from . import game
from .db import tx

KEEP_SECONDS = 2 * 86400


def esc(s):
    return html.escape(str(s), quote=False)


def queue(conn, uid, text, keyboard=None):
    """Положить сообщение игроку, если он писал боту. Вызывать вне транзакции."""
    u = game.get_user(conn, uid) if uid else None
    if u is None or not u["bot_chat"] or u["banned"]:
        return False
    with tx(conn):
        conn.execute("INSERT INTO outbox(chat_id,text,keyboard,created_at) VALUES(?,?,?,?)",
                     (u["tg_id"], text, json.dumps(keyboard) if keyboard else "", time.time()))
    return True


def take(conn, limit=20):
    """Забрать пачку из очереди (для потока бота). Старое выкидывается."""
    with tx(conn):
        conn.execute("DELETE FROM outbox WHERE created_at<?", (time.time() - KEEP_SECONDS,))
        rows = conn.execute("SELECT * FROM outbox ORDER BY id LIMIT ?", (limit,)).fetchall()
        if rows:
            conn.execute("DELETE FROM outbox WHERE id<=?", (rows[-1]["id"],))
    return [(r["chat_id"], r["text"], json.loads(r["keyboard"]) if r["keyboard"] else None) for r in rows]


def letter(conn, letter_id):
    r = conn.execute("SELECT * FROM letters WHERE id=?", (letter_id,)).fetchone()
    to = game.country(conn, r["to_cid"])
    text = (f"✉️ <b>Письмо от страны {esc(game.cname(conn, r['from_cid']))}</b>\n"
            f"Пишет {esc(game.username(conn, r['from_uid']))}:\n\n{esc(r['text'])}")
    kb = [[{"text": "↩️ Ответить", "callback_data": f"t:letter:{r['from_cid']}"},
           {"text": "🚩 Пожаловаться", "callback_data": f"a:rep:letter:{r['id']}"}]]
    return queue(conn, to["ruler_id"], text, kb)


def reported(conn, cfg, info):
    """Жалоба: модераторам и правителю страны, где висит плакат."""
    kinds = {"post": "плакат", "letter": "письмо", "anthem": "гимн"}
    head = f"🚩 Жалоба на {kinds[info['kind']]} ({info['count']})"
    body = f"{head}\nАвтор: {esc(info['author'])}\n\n«{esc(info['text'][:300])}»"
    admins = cfg.admin_ids()
    for r in conn.execute("SELECT id, tg_id FROM users WHERE tg_id IN ({})".format(
            ",".join("?" * len(admins)) or "NULL"), tuple(admins)).fetchall():
        queue(conn, r["id"], body, [[
            {"text": "🙈 Скрыть", "callback_data": f"a:mod:{info['kind']}:{info['item_id']}:hide"},
            {"text": "👌 Оставить", "callback_data": f"a:mod:{info['kind']}:{info['item_id']}:keep"},
            {"text": "⛔ Бан", "callback_data": f"a:mod:{info['kind']}:{info['item_id']}:ban"}]])
    if info.get("ruler") and info["count"] == 1:
        queue(conn, info["ruler"], body + "\n\nПлакат висит в твоей стране, его можно снять.",
              [[{"text": "🧹 Снять плакат", "callback_data": f"a:unpost:{info['item_id']}"}]])


def trial(conn, trial_id):
    t = conn.execute("SELECT * FROM trials WHERE id=?", (trial_id,)).fetchone()
    c = game.country(conn, t["country_id"])
    queue(conn, t["accused_id"], f"⚖️ Тебя судят в стране {esc(c['name'])}. Обвинение: «{esc(t['charge'])}». "
                                 f"Приговор вынесут граждане на ходу.")
    for u in conn.execute("SELECT id FROM users WHERE country_id=? AND id!=? LIMIT 200", (c["id"], t["accused_id"])):
        queue(conn, u["id"], f"⚖️ Суд над офицером {esc(game.username(conn, t['accused_id']))}: "
                             f"«{esc(t['charge'])}». Виновен?",
              [[{"text": "Виновен", "callback_data": f"a:tv:{t['id']}:1"},
                {"text": "Невиновен", "callback_data": f"a:tv:{t['id']}:0"}]])
