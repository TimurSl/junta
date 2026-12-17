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
    founder_id INTEGER,
    founded_day INTEGER NOT NULL,
    gold INTEGER NOT NULL DEFAULT 60,
    soldiers INTEGER NOT NULL DEFAULT 10,
    happiness INTEGER NOT NULL DEFAULT 60,
    food INTEGER NOT NULL DEFAULT 30,
    wood INTEGER NOT NULL DEFAULT 20,
    iron INTEGER NOT NULL DEFAULT 5,
    hungry_days INTEGER NOT NULL DEFAULT 0,
    peasants INTEGER NOT NULL DEFAULT 10,
    tax INTEGER NOT NULL DEFAULT 25,
    military INTEGER NOT NULL DEFAULT 25,
    open_borders INTEGER NOT NULL DEFAULT 1,
    ruler_id INTEGER,
    ruler_since_day INTEGER NOT NULL DEFAULT 0,
    motto TEXT NOT NULL DEFAULT '',
    last_decree_day INTEGER NOT NULL DEFAULT -1,
    settle_day INTEGER NOT NULL DEFAULT -1,
    settled_today INTEGER NOT NULL DEFAULT 0,
    alive INTEGER NOT NULL DEFAULT 1,
    season INTEGER NOT NULL DEFAULT 1,
    science INTEGER NOT NULL DEFAULT 0,
    research TEXT NOT NULL DEFAULT '',
    anthem TEXT NOT NULL DEFAULT '',
    flag TEXT NOT NULL DEFAULT '',
    culture_day INTEGER NOT NULL DEFAULT -1,
    betrayals INTEGER NOT NULL DEFAULT 0,
    surprise INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS provinces (
    id INTEGER PRIMARY KEY,
    col INTEGER NOT NULL,
    row INTEGER NOT NULL,
    name TEXT NOT NULL,
    terrain TEXT NOT NULL,
    elevation REAL NOT NULL DEFAULT 0,
    moisture REAL NOT NULL DEFAULT 0.5,
    deposit TEXT NOT NULL DEFAULT '',
    wonder INTEGER NOT NULL DEFAULT 0,
    owner_id INTEGER REFERENCES countries(id),
    capital INTEGER NOT NULL DEFAULT 0,
    UNIQUE (col, row)
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    tg_id INTEGER NOT NULL UNIQUE,
    tg_username TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    created_at REAL NOT NULL,
    country_id INTEGER REFERENCES countries(id),
    citizen_since REAL NOT NULL DEFAULT 0,
    moved_at REAL NOT NULL DEFAULT 0,
    bot_chat INTEGER NOT NULL DEFAULT 0,
    role TEXT NOT NULL DEFAULT 'worker',
    role_day INTEGER NOT NULL DEFAULT -1,
    exile_day INTEGER NOT NULL DEFAULT -1,
    banned INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS login_codes (
    code_hash TEXT PRIMARY KEY,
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

-- сезоны: зал славы и награды игроков
CREATE TABLE IF NOT EXISTS hall_of_fame (
    id INTEGER PRIMARY KEY,
    season INTEGER NOT NULL,
    place INTEGER NOT NULL,
    goal TEXT NOT NULL,
    country TEXT NOT NULL,
    emoji TEXT NOT NULL,
    ruler TEXT NOT NULL DEFAULT '',
    score INTEGER NOT NULL,
    day INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS awards (
    id INTEGER PRIMARY KEY,
    season INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL
);
-- общемировые кризисы и вклад стран в их решение
CREATE TABLE IF NOT EXISTS crises (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    started_day INTEGER NOT NULL,
    ends_day INTEGER NOT NULL,
    target INTEGER NOT NULL,
    pool INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS crisis_aid (
    crisis_id INTEGER NOT NULL,
    country_id INTEGER NOT NULL,
    amount INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (crisis_id, country_id)
);
-- технологии
CREATE TABLE IF NOT EXISTS techs (
    country_id INTEGER NOT NULL,
    tech TEXT NOT NULL,
    day INTEGER NOT NULL,
    PRIMARY KEY (country_id, tech)
);
-- договоры: пакт о ненападении и торговля, со сроком
CREATE TABLE IF NOT EXISTS treaties (
    kind TEXT NOT NULL,
    a INTEGER NOT NULL,
    b INTEGER NOT NULL,
    since_day INTEGER NOT NULL,
    until_day INTEGER NOT NULL,
    PRIMARY KEY (kind, a, b)
);
-- переписка правителей
CREATE TABLE IF NOT EXISTS letters (
    id INTEGER PRIMARY KEY,
    from_cid INTEGER NOT NULL,
    to_cid INTEGER NOT NULL,
    from_uid INTEGER NOT NULL,
    text TEXT NOT NULL,
    day INTEGER NOT NULL,
    created_at REAL NOT NULL,
    hidden INTEGER NOT NULL DEFAULT 0
);
-- донесения разведки: видит только заказчик
CREATE TABLE IF NOT EXISTS intel (
    id INTEGER PRIMARY KEY,
    country_id INTEGER NOT NULL,
    target INTEGER NOT NULL,
    day INTEGER NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spy_missions (
    country_id INTEGER NOT NULL,
    day INTEGER NOT NULL,
    PRIMARY KEY (country_id, day)
);
-- пропаганда игроков для вестника
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY,
    country_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    day INTEGER NOT NULL,
    created_at REAL NOT NULL,
    official INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS post_likes (
    post_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (post_id, user_id)
);
-- суды над офицерами
CREATE TABLE IF NOT EXISTS trials (
    id INTEGER PRIMARY KEY,
    country_id INTEGER NOT NULL,
    accused_id INTEGER NOT NULL,
    judge_id INTEGER NOT NULL,
    charge TEXT NOT NULL,
    day INTEGER NOT NULL,
    verdict TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS trial_votes (
    trial_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    guilty INTEGER NOT NULL,
    PRIMARY KEY (trial_id, user_id)
);
-- жалобы на тексты игроков
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    reporter_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0,
    UNIQUE (kind, item_id, reporter_id)
);
-- бот ждёт от игрока текст следующим сообщением
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    keyboard TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS bot_pending (
    tg_id INTEGER PRIMARY KEY,
    action TEXT NOT NULL,
    arg TEXT NOT NULL DEFAULT '',
    expires_at REAL NOT NULL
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


# столбцы, которые появились после 0.3: (таблица, столбец, определение)
MIGRATIONS = [
    ("countries", "food", "INTEGER NOT NULL DEFAULT 30"),
    ("countries", "wood", "INTEGER NOT NULL DEFAULT 20"),
    ("countries", "iron", "INTEGER NOT NULL DEFAULT 5"),
    ("countries", "hungry_days", "INTEGER NOT NULL DEFAULT 0"),
    ("provinces", "deposit", "TEXT NOT NULL DEFAULT ''"),
    ("countries", "peasants", "INTEGER NOT NULL DEFAULT 10"),
    ("users", "role", "TEXT NOT NULL DEFAULT 'worker'"),
    ("users", "role_day", "INTEGER NOT NULL DEFAULT -1"),
    ("users", "exile_day", "INTEGER NOT NULL DEFAULT -1"),
    ("provinces", "wonder", "INTEGER NOT NULL DEFAULT 0"),
    ("countries", "season", "INTEGER NOT NULL DEFAULT 1"),
    ("countries", "science", "INTEGER NOT NULL DEFAULT 0"),
    ("countries", "research", "TEXT NOT NULL DEFAULT ''"),
    ("countries", "anthem", "TEXT NOT NULL DEFAULT ''"),
    ("countries", "flag", "TEXT NOT NULL DEFAULT ''"),
    ("countries", "culture_day", "INTEGER NOT NULL DEFAULT -1"),
    ("countries", "betrayals", "INTEGER NOT NULL DEFAULT 0"),
    ("countries", "surprise", "INTEGER NOT NULL DEFAULT 0"),
]


def _migrate(conn):
    for table, col, decl in MIGRATIONS:
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    if get_meta(conn, "initialized") == "1" and get_meta(conn, "deposits") is None:
        # старый мир без руды: раскладываем её по той же формуле, что и генератор
        cells = [dict(r) for r in conn.execute("SELECT id, col, row, terrain FROM provinces")]
        import random
        rng = random.Random(f"{get_meta(conn, 'seed', '0')}:deposits")
        with tx(conn):
            for c in cells:
                if mapgen.roll_deposit(rng, c["terrain"]):
                    conn.execute("UPDATE provinces SET deposit='iron' WHERE id=?", (c["id"],))
            set_meta(conn, "deposits", 1)


def init(conn, cfg):
    """Создаёт схему и мир, если его ещё нет. Повторный вызов безопасен."""
    conn.executescript(SCHEMA)
    _migrate(conn)
    if get_meta(conn, "initialized") == "1":
        if get_meta(conn, "world") is None:
            raise RuntimeError("База от старой версии с маленькой картой. Удали её, мир создастся заново")
        if get_meta(conn, "season") is None:  # мир до сезонов: текущий становится первым сезоном
            from . import season
            with tx(conn):
                season.start(conn, cfg, 1, current_day(conn), announce=False)
        return False
    with tx(conn):
        conn.executemany(
            "INSERT INTO provinces(col,row,name,terrain,elevation,moisture,deposit) VALUES(?,?,?,?,?,?,?)",
            [(p["col"], p["row"], p["name"], p["terrain"], p["elevation"], p["moisture"], p["deposit"])
             for p in mapgen.generate(cfg.seed, cfg.world)],
        )
        set_meta(conn, "deposits", 1)
        set_meta(conn, "day", 1)
        set_meta(conn, "seed", cfg.seed)
        set_meta(conn, "world", cfg.world)
        set_meta(conn, "climate", 0)
        set_meta(conn, "initialized", "1")
        from . import season
        season.start(conn, cfg, 1, 1, announce=False)
        text = ("🕯 Из тумана проступили знакомые материки. Земля ничья, и это ненадолго. Заселяйтесь, пока можно."
                if cfg.world == "earth" else
                "🕯 Из чёрной воды поднялся новый мир. Земля ничья, и это ненадолго. Заселяйтесь, пока можно.")
        conn.execute(
            "INSERT INTO news(day,created_at,kind,text) VALUES(1,?,?,?)",
            (time.time(), "system", text),
        )
    return True
