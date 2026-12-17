"""Что делают сами игроки: гимны, флаги, пропаганда, суды над офицерами и жалобы на тексты."""

import time

from . import auth
from .db import current_day, tx

ANTHEM_MAX = 400
POST_MAX = 200
CHARGE_MAX = 120
HIDE_AFTER_REPORTS = 3
HERALD_POSTS = 3
EXILE_DAYS = 3

PALETTE = {
    "red": ("#9e2a2f", "🟥"), "orange": ("#b8641f", "🟧"), "yellow": ("#c9a45c", "🟨"),
    "green": ("#3f6b3a", "🟩"), "blue": ("#2c4a7a", "🟦"), "purple": ("#5b3a6e", "🟪"),
    "brown": ("#6b4a2e", "🟫"), "black": ("#141414", "⬛"), "white": ("#d9d2c3", "⬜"),
}
PATTERNS = {"h3": "три полосы", "v3": "три столба", "cross": "крест", "diag": "диагональ", "solid": "одно поле"}


# ---------------------------------------------------------------- флаг и гимн

def parse_flag(flag):
    parts = (flag or "").split(":")
    if len(parts) != 4 or parts[0] not in PATTERNS or any(p not in PALETTE for p in parts[1:]):
        return None
    return parts[0], parts[1:]


def flag_text(flag):
    """Флаг из цветных квадратиков для Telegram."""
    f = parse_flag(flag)
    if f is None:
        return ""
    pat, (a, b, c) = f
    q = {k: v[1] for k, v in PALETTE.items()}
    if pat == "h3":
        rows = [q[a] * 6, q[b] * 6, q[c] * 6]
    elif pat == "v3":
        rows = [(q[a] * 2 + q[b] * 2 + q[c] * 2)] * 3
    elif pat == "cross":
        rows = [q[a] + q[b] + q[a] * 4, q[b] * 6, q[a] + q[b] + q[a] * 4]
    elif pat == "diag":
        rows = [q[a] * 5 + q[b], q[a] * 3 + q[b] * 3, q[a] + q[b] * 5]
    else:
        rows = [q[a] * 6, q[a] * 2 + q[b] * 2 + q[a] * 2, q[a] * 6]
    return "\n".join(rows)


def set_flag(conn, user, pattern, colors):
    from . import game
    if pattern not in PATTERNS:
        raise game.GameError("Такого узора нет")
    if not isinstance(colors, (list, tuple)) or len(colors) != 3 or any(not isinstance(c, str) or c not in PALETTE for c in colors):
        raise game.GameError("Нужно три цвета из палитры")
    flag = ":".join([pattern, *colors])
    with tx(conn):
        c = game._require_ruler(conn, user)
        if auth.rate_limited(conn, f"flag:{c['id']}", 3, 86400):
            raise game.GameError("Флаг можно перешивать не чаще трёх раз в день")
        conn.execute("UPDATE countries SET flag=? WHERE id=?", (flag, c["id"]))
        game.news(conn, current_day(conn), "culture", f"🏳️ Страна {game.cname(conn, c['id'])} подняла новый флаг: "
                                                      f"{PATTERNS[pattern]}.")


def set_anthem(conn, user, text):
    from . import diplomacy, game
    text = diplomacy.clean_long(text, ANTHEM_MAX)
    with tx(conn):
        c = game._require_ruler(conn, user)
        if auth.rate_limited(conn, f"anthem:{c['id']}", 3, 86400):
            raise game.GameError("Гимн можно переписывать не чаще трёх раз в день")
        conn.execute("UPDATE countries SET anthem=? WHERE id=?", (text, c["id"]))
        first = text.splitlines()[0][:80]
        game.news(conn, current_day(conn), "culture", f"🎺 У страны {game.cname(conn, c['id'])} новый гимн. "
                                                      f"Начинается так: «{first}»")


# ---------------------------------------------------------------- пропаганда

def post(conn, user, text):
    """Плакат для вестника. Один в ход на игрока. Лучшие по лайкам попадают в хронику."""
    from . import game
    text = game._clean_text(text, POST_MAX)
    with tx(conn):
        game._require_country(user)
        day = current_day(conn)
        if conn.execute("SELECT 1 FROM posts WHERE user_id=? AND day=?", (user["id"], day)).fetchone():
            raise game.GameError("Один плакат в ход. Следующий после хода")
        c = game.country(conn, user["country_id"])
        cur = conn.execute("INSERT INTO posts(country_id,user_id,text,day,created_at,official) VALUES(?,?,?,?,?,?)",
                           (c["id"], user["id"], text, day, time.time(), int(c["ruler_id"] == user["id"])))
        return cur.lastrowid


def like(conn, user, post_id):
    from . import game
    with tx(conn):
        p = conn.execute("SELECT * FROM posts WHERE id=? AND hidden=0", (post_id,)).fetchone()
        if p is None:
            raise game.GameError("Плакат сорвали")
        if p["user_id"] == user["id"]:
            raise game.GameError("Свой плакат не лайкают, это неприлично")
        if conn.execute("SELECT 1 FROM post_likes WHERE post_id=? AND user_id=?", (post_id, user["id"])).fetchone():
            raise game.GameError("Ты уже поддержал")
        conn.execute("INSERT INTO post_likes(post_id,user_id) VALUES(?,?)", (post_id, user["id"]))


def remove_post(conn, user, post_id):
    """Правитель срывает плакат своей страны."""
    from . import game
    with tx(conn):
        c = game._require_ruler(conn, user)
        if not conn.execute("UPDATE posts SET hidden=1 WHERE id=? AND country_id=?", (post_id, c["id"])).rowcount:
            raise game.GameError("Это не плакат твоей страны")


def posts(conn, day, user_id=None, limit=30):
    from . import game
    out = []
    for r in conn.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM post_likes l WHERE l.post_id=p.id) likes "
            "FROM posts p WHERE p.day>=? AND p.hidden=0 ORDER BY p.day DESC, likes DESC, p.id DESC LIMIT ?",
            (day - 1, limit)):
        liked = user_id is not None and conn.execute(
            "SELECT 1 FROM post_likes WHERE post_id=? AND user_id=?", (r["id"], user_id)).fetchone() is not None
        out.append({"id": r["id"], "country": r["country_id"], "author": game.username(conn, r["user_id"]),
                    "author_id": r["user_id"], "text": r["text"], "day": r["day"], "likes": r["likes"],
                    "official": bool(r["official"]), "liked": liked})
    return out


# ---------------------------------------------------------------- суды

def open_trial(conn, user, accused_id, charge):
    from . import game
    charge = game._clean_text(charge, CHARGE_MAX)
    with tx(conn):
        c = game._require_ruler(conn, user)
        a = game.get_user(conn, accused_id)
        if a is None or a["country_id"] != c["id"]:
            raise game.GameError("Судить можно только своих граждан")
        if a["role"] != "officer":
            raise game.GameError("Судилище устраивают только над офицерами")
        day = current_day(conn)
        if conn.execute("SELECT 1 FROM trials WHERE country_id=? AND verdict=''", (c["id"],)).fetchone():
            raise game.GameError("Один суд за раз. Дождитесь приговора")
        cur = conn.execute("INSERT INTO trials(country_id,accused_id,judge_id,charge,day) VALUES(?,?,?,?,?)",
                           (c["id"], accused_id, user["id"], charge, day))
        game.news(conn, day, "trial", f"⚖️ В стране {game.cname(conn, c['id'])} судят офицера {a['name']}. "
                                      f"Обвинение: «{charge}». Приговор вынесут граждане на ходу.")
        return cur.lastrowid, a["tg_id"] if a["bot_chat"] else None


def vote_trial(conn, user, trial_id, guilty):
    from . import game
    with tx(conn):
        t = conn.execute("SELECT * FROM trials WHERE id=? AND verdict=''", (trial_id,)).fetchone()
        if t is None:
            raise game.GameError("Суд уже закончился")
        if user["country_id"] != t["country_id"]:
            raise game.GameError("Это суд другой страны")
        if user["id"] == t["accused_id"]:
            raise game.GameError("Подсудимый не голосует. Он нервно курит")
        conn.execute("INSERT OR REPLACE INTO trial_votes(trial_id,user_id,guilty) VALUES(?,?,?)",
                     (trial_id, user["id"], int(bool(guilty))))


def trials(conn, cid, user_id=None):
    from . import game
    out = []
    for t in conn.execute("SELECT * FROM trials WHERE country_id=? ORDER BY id DESC LIMIT 5", (cid,)):
        g = conn.execute("SELECT COALESCE(SUM(guilty),0), COUNT(*) FROM trial_votes WHERE trial_id=?",
                         (t["id"],)).fetchone()
        mine = None
        if user_id is not None:
            r = conn.execute("SELECT guilty FROM trial_votes WHERE trial_id=? AND user_id=?",
                             (t["id"], user_id)).fetchone()
            mine = None if r is None else bool(r["guilty"])
        out.append({"id": t["id"], "accused": game.username(conn, t["accused_id"]), "accused_id": t["accused_id"],
                    "charge": t["charge"], "day": t["day"], "verdict": t["verdict"],
                    "guilty": g[0], "innocent": g[1] - g[0], "my_vote": mine})
    return out


def tick(conn, day, out):
    from . import game
    for t in conn.execute("SELECT * FROM trials WHERE verdict='' AND day<=?", (day,)).fetchall():
        g, n = conn.execute("SELECT COALESCE(SUM(guilty),0), COUNT(*) FROM trial_votes WHERE trial_id=?",
                            (t["id"],)).fetchone()
        a = game.get_user(conn, t["accused_id"])
        cname = game.cname(conn, t["country_id"])
        if a is None or a["country_id"] != t["country_id"]:
            conn.execute("UPDATE trials SET verdict='fled' WHERE id=?", (t["id"],))
            out.append(f"⚖️ Подсудимый сбежал из страны {cname} до приговора. Суд постановил считать это признанием.")
            continue
        if g * 2 > n and g >= 2:
            conn.execute("UPDATE trials SET verdict='guilty' WHERE id=?", (t["id"],))
            conn.execute("UPDATE users SET role='worker', exile_day=?, role_day=? WHERE id=?",
                         (day + EXILE_DAYS, day, a["id"]))
            out.append(f"⛓ Суд страны {cname}: {a['name']} виновен ({g} против {n - g}). Погоны сорваны, "
                       f"бывший офицер отправлен на рудники на {EXILE_DAYS} хода.")
        else:
            conn.execute("UPDATE trials SET verdict='innocent' WHERE id=?", (t["id"],))
            conn.execute("UPDATE countries SET happiness=MAX(0, happiness-5) WHERE id=?", (t["country_id"],))
            out.append(f"🕊 Суд страны {cname}: {a['name']} оправдан ({g} против {n - g}). Толпа освистала судью.")
    # лучшие плакаты дня в хронику
    seen = set()
    for r in conn.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM post_likes l WHERE l.post_id=p.id) likes FROM posts p "
            "WHERE p.day=? AND p.hidden=0 ORDER BY likes DESC, p.official DESC, p.id LIMIT 20", (day,)).fetchall():
        if r["country_id"] in seen or (r["likes"] < 1 and not r["official"]):
            continue
        seen.add(r["country_id"])
        out.append(f"📣 Пропаганда страны {game.cname(conn, r['country_id'])}: «{r['text']}»"
                   + (f" (👍 {r['likes']})" if r["likes"] else ""))
        if len(seen) >= HERALD_POSTS:
            break


# ---------------------------------------------------------------- жалобы и модерация

REPORTABLE = {"post": "плакат", "letter": "письмо", "anthem": "гимн"}


def _item(conn, kind, item_id):
    if kind == "post":
        r = conn.execute("SELECT * FROM posts WHERE id=?", (item_id,)).fetchone()
        return r and {"text": r["text"], "author": r["user_id"], "country": r["country_id"]}
    if kind == "letter":
        r = conn.execute("SELECT * FROM letters WHERE id=?", (item_id,)).fetchone()
        return r and {"text": r["text"], "author": r["from_uid"], "country": r["from_cid"], "to": r["to_cid"]}
    if kind == "anthem":
        r = conn.execute("SELECT * FROM countries WHERE id=?", (item_id,)).fetchone()
        return r and r["anthem"] and {"text": r["anthem"], "author": r["ruler_id"], "country": r["id"]}
    return None


def report(conn, user, kind, item_id):
    """Жалоба. Плакат с тремя жалобами скрывается сам, остальное ждёт модератора."""
    from . import game
    if kind not in REPORTABLE:
        raise game.GameError("На это не жалуются")
    with tx(conn):
        it = _item(conn, kind, item_id)
        if not it:
            raise game.GameError("Уже не найти")
        if kind == "letter" and user["country_id"] not in (it["country"], it.get("to")):
            raise game.GameError("Это чужая переписка")
        if auth.rate_limited(conn, f"report:{user['id']}", 20, 3600):
            raise game.GameError("Слишком много жалоб за час")
        conn.execute("INSERT OR IGNORE INTO reports(kind,item_id,reporter_id,created_at) VALUES(?,?,?,?)",
                     (kind, item_id, user["id"], time.time()))
        n = conn.execute("SELECT COUNT(*) FROM reports WHERE kind=? AND item_id=? AND resolved=0",
                         (kind, item_id)).fetchone()[0]
        if kind == "post" and n >= HIDE_AFTER_REPORTS:
            conn.execute("UPDATE posts SET hidden=1 WHERE id=?", (item_id,))
        ruler = game.country(conn, it["country"])["ruler_id"] if kind == "post" else None
        return {"kind": kind, "item_id": item_id, "text": it["text"], "count": n,
                "author": game.username(conn, it["author"]) if it["author"] else "", "ruler": ruler}


def open_reports(conn, limit=20):
    out = []
    for r in conn.execute("SELECT kind, item_id, COUNT(*) n, MIN(created_at) t FROM reports WHERE resolved=0 "
                          "GROUP BY kind, item_id ORDER BY t LIMIT ?", (limit,)):
        it = _item(conn, r["kind"], r["item_id"])
        if not it:
            continue
        out.append({"kind": r["kind"], "item_id": r["item_id"], "count": r["n"], "text": it["text"],
                    "author_id": it["author"]})
    return out


def is_admin(cfg, user):
    return user is not None and user["tg_id"] in cfg.admin_ids()


def moderate(conn, cfg, user, kind, item_id, action):
    """Модератор: hide — скрыть, keep — оставить, ban — скрыть и забанить автора."""
    from . import game
    if not is_admin(cfg, user):
        raise game.GameError("Только для модераторов")
    if action not in ("hide", "keep", "ban"):
        raise game.GameError("hide, keep или ban")
    with tx(conn):
        it = _item(conn, kind, item_id)
        if not it:
            raise game.GameError("Уже не найти")
        if action in ("hide", "ban"):
            if kind == "post":
                conn.execute("UPDATE posts SET hidden=1 WHERE id=?", (item_id,))
            elif kind == "letter":
                conn.execute("UPDATE letters SET hidden=1 WHERE id=?", (item_id,))
            else:
                conn.execute("UPDATE countries SET anthem='' WHERE id=?", (item_id,))
        elif kind == "post":
            conn.execute("UPDATE posts SET hidden=0 WHERE id=?", (item_id,))
        if action == "ban" and it["author"] and it["author"] != user["id"]:
            conn.execute("UPDATE users SET banned=1 WHERE id=?", (it["author"],))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (it["author"],))
        conn.execute("UPDATE reports SET resolved=1 WHERE kind=? AND item_id=?", (kind, item_id))
