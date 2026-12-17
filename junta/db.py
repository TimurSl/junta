import sqlite3
import threading
import time

from . import mapgen

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS countries (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    emoji TEXT NOT NULL,
    color TEXT NOT NULL,
    gold INTEGER NOT NULL DEFAULT 100,
    soldiers INTEGER NOT NULL DEFAULT 50,
    happiness INTEGER NOT NULL DEFAULT 60,
    tax INTEGER NOT NULL DEFAULT 25,
    military INTEGER NOT NULL DEFAULT 25,
    ruler_id INTEGER,
    ruler_since_day INTEGER NOT NULL DEFAULT 0,
    motto TEXT NOT NULL DEFAULT '',
    last_decree_day INTEGER NOT NULL DEFAULT -1,
    alive INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS provinces (
    id INTEGER PRIMARY KEY,
    col INTEGER NOT NULL,
    row INTEGER NOT NULL,
    name TEXT NOT NULL,
    owner_id INTEGER NOT NULL REFERENCES countries(id),
    capital INTEGER NOT NULL DEFAULT 0,
    UNIQUE (col, row)
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    pw_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    reg_ip TEXT NOT NULL DEFAULT '',
    country_id INTEGER NOT NULL REFERENCES countries(id),
    citizen_since REAL NOT NULL,
    emigrated_at REAL NOT NULL DEFAULT 0,
    banned INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS checkins (
    user_id INTEGER NOT NULL,
    day INTEGER NOT NULL,
    duty TEXT NOT NULL,
    country_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS elections (
    id INTEGER PRIMARY KEY,
    country_id INTEGER NOT NULL,
    opened_day INTEGER NOT NULL,
    closes_day INTEGER NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0,
    winner_id INTEGER
);

CREATE TABLE IF NOT EXISTS candidates (
    election_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    slogan TEXT NOT NULL,
    PRIMARY KEY (election_id, user_id)
);

CREATE TABLE IF NOT EXISTS votes (
    election_id INTEGER NOT NULL,
    voter_id INTEGER NOT NULL,
    candidate_id INTEGER NOT NULL,
    PRIMARY KEY (election_id, voter_id)
);

CREATE TABLE IF NOT EXISTS petitions (
    country_id INTEGER NOT NULL,
    ruler_since_day INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (country_id, ruler_since_day, user_id)
);

CREATE TABLE IF NOT EXISTS wars (
    attacker INTEGER NOT NULL,
    defender INTEGER NOT NULL,
    started_day INTEGER NOT NULL,
    PRIMARY KEY (attacker, defender)
);

CREATE TABLE IF NOT EXISTS alliances (
    a INTEGER NOT NULL,
    b INTEGER NOT NULL,
    since_day INTEGER NOT NULL,
    PRIMARY KEY (a, b)
);

CREATE TABLE IF NOT EXISTS proposals (
    kind TEXT NOT NULL,
    from_id INTEGER NOT NULL,
    to_id INTEGER NOT NULL,
    day INTEGER NOT NULL,
    PRIMARY KEY (kind, from_id, to_id)
);

CREATE TABLE IF NOT EXISTS news (
    id INTEGER PRIMARY KEY,
    day INTEGER NOT NULL,
    created_at REAL NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ratelimit (
    key TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ratelimit_key ON ratelimit(key, ts);
CREATE INDEX IF NOT EXISTS news_day ON news(day);
"""

# Одна блокировка на запись в пределах процесса: sqlite всё равно пишет по одному.
write_lock = threading.RLock()


def connect(path):
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


class tx:
    """BEGIN IMMEDIATE ... COMMIT / ROLLBACK, под общей блокировкой."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        write_lock.acquire()
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.conn.execute("COMMIT")
            else:
                self.conn.execute("ROLLBACK")
        finally:
            write_lock.release()
        return False


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn, key, value):
    conn.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def current_day(conn):
    return int(get_meta(conn, "day", "1"))


def init(conn, cfg):
    """Создаёт схему и мир, если его ещё нет. Повторный вызов безопасен."""
    conn.executescript(SCHEMA)
    if get_meta(conn, "initialized") == "1":
        return False
    with tx(conn):
        countries, provinces = mapgen.generate(cfg.seed)
        for i, (name, emoji, color) in enumerate(countries, start=1):
            conn.execute(
                "INSERT INTO countries(id,name,emoji,color) VALUES(?,?,?,?)",
                (i, name, emoji, color),
            )
            conn.execute(
                "INSERT INTO elections(country_id,opened_day,closes_day) VALUES(?,?,?)",
                (i, 1, 1 + cfg.term_days),
            )
        for p in provinces:
            conn.execute(
                "INSERT INTO provinces(col,row,name,owner_id,capital) VALUES(?,?,?,?,?)",
                (p["col"], p["row"], p["name"], p["owner"] + 1, int(p["capital"])),
            )
        set_meta(conn, "day", 1)
        set_meta(conn, "seed", cfg.seed)
        set_meta(conn, "initialized", "1")
        conn.execute(
            "INSERT INTO news(day,created_at,kind,text) VALUES(1,?,?,?)",
            (time.time(), "system",
             "🌍 На карте появился материк Бардакия. Восемь держав, ноль здравого смысла."),
        )
    return True
