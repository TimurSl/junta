import base64
import hashlib
import hmac
import re
import secrets
import time

SESSION_TTL = 30 * 24 * 3600
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u0400-\u04FF]{3,20}$")

_N, _R, _P = 2 ** 14, 8, 1


class AuthError(Exception):
    pass


def hash_password(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b = base64.b64encode
    return f"scrypt${_N}${_R}${_P}${b(salt).decode()}${b(dk).decode()}"


def verify_password(password, stored):
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        salt, dk = base64.b64decode(salt), base64.b64decode(dk)
        got = hashlib.scrypt(password.encode(), salt=salt, n=int(n), r=int(r),
                             p=int(p), dklen=len(dk))
        return hmac.compare_digest(got, dk)
    except (ValueError, TypeError):
        return False


# фиктивный хэш, чтобы на несуществующего пользователя тратить столько же времени
_DUMMY = hash_password(secrets.token_hex(8))


def validate_credentials(username, password):
    if not isinstance(username, str) or not USERNAME_RE.match(username):
        raise AuthError("Ник: 3–20 символов, буквы, цифры или _")
    if not isinstance(password, str) or not (6 <= len(password) <= 200):
        raise AuthError("Пароль: от 6 до 200 символов")


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, user_id):
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
        (_token_hash(token), user_id, time.time() + SESSION_TTL),
    )
    return token


def session_user(conn, token):
    if not token or len(token) > 100:
        return None
    row = conn.execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=? AND s.expires_at>? AND u.banned=0",
        (_token_hash(token), time.time()),
    ).fetchone()
    return row


def drop_session(conn, token):
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def name_key(username):
    """Ключ для сравнения ников без учёта регистра (в том числе кириллицы)."""
    return username.casefold().replace("ё", "е")


def check_login(conn, username, password):
    row = conn.execute("SELECT * FROM users WHERE name_key=?", (name_key(username),)).fetchone()
    if row is None:
        verify_password(password, _DUMMY)
        return None
    if row["banned"] or not verify_password(password, row["pw_hash"]):
        return None
    return row


def rate_limited(conn, key, limit, window):
    """Считает событие и говорит, превышен ли лимит. Вызывать внутри транзакции."""
    now = time.time()
    conn.execute("DELETE FROM ratelimit WHERE key=? AND ts<?", (key, now - window))
    n = conn.execute("SELECT COUNT(*) FROM ratelimit WHERE key=?", (key,)).fetchone()[0]
    if n >= limit:
        return True
    conn.execute("INSERT INTO ratelimit(key,ts) VALUES(?,?)", (key, now))
    return False
