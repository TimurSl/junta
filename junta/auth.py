"""Сессии, одноразовые коды входа из бота и лимиты."""

import hashlib
import secrets
import time

SESSION_TTL = 30 * 24 * 3600
CODE_TTL = 5 * 60


class AuthError(Exception):
    pass


def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, user_id):
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
        (_h(token), user_id, time.time() + SESSION_TTL),
    )
    return token


def session_user(conn, token):
    if not token or len(token) > 100:
        return None
    return conn.execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=? AND s.expires_at>? AND u.banned=0",
        (_h(token), time.time()),
    ).fetchone()


def drop_session(conn, token):
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (_h(token),))


def normalize_code(code):
    if not isinstance(code, str):
        return ""
    return "".join(ch for ch in code if ch.isdigit())


def issue_code(conn, user_id):
    """Новый 6-значный код для входа на сайт. Старые коды пользователя сгорают."""
    conn.execute("DELETE FROM login_codes WHERE user_id=? OR expires_at<?", (user_id, time.time()))
    while True:
        code = f"{secrets.randbelow(10 ** 6):06d}"
        if not conn.execute("SELECT 1 FROM login_codes WHERE code_hash=?", (_h(code),)).fetchone():
            break
    conn.execute("INSERT INTO login_codes(code_hash,user_id,expires_at) VALUES(?,?,?)",
                 (_h(code), user_id, time.time() + CODE_TTL))
    return code


def redeem_code(conn, code):
    """Возвращает user_id и гасит код, либо None."""
    code = normalize_code(code)
    if len(code) != 6:
        return None
    row = conn.execute("SELECT user_id FROM login_codes WHERE code_hash=? AND expires_at>?",
                       (_h(code), time.time())).fetchone()
    if row is None:
        return None
    conn.execute("DELETE FROM login_codes WHERE code_hash=?", (_h(code),))
    return row["user_id"]


def rate_limited(conn, key, limit, window):
    """Считает событие и говорит, превышен ли лимит. Вызывать внутри транзакции."""
    now = time.time()
    conn.execute("DELETE FROM ratelimit WHERE key=? AND ts<?", (key, now - window))
    n = conn.execute("SELECT COUNT(*) FROM ratelimit WHERE key=?", (key,)).fetchone()[0]
    if n >= limit:
        return True
    conn.execute("INSERT INTO ratelimit(key,ts) VALUES(?,?)", (key, now))
    return False
