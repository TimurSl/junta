"""HTTP-сервер: JSON API + статика. Только стандартная библиотека."""

import json
import mimetypes
import os
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import auth, game
from .db import connect, tx

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
STATIC_FILES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
COOKIE = "junta_session"
MAX_BODY = 8 * 1024

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                               "script-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def _int(v, name="id"):
    if isinstance(v, bool) or not isinstance(v, int):
        raise game.GameError(f"Нужно число: {name}")
    return v


def make_handler(cfg):
    class Handler(BaseHTTPRequestHandler):
        server_version = "junta"
        sys_version = ""

        def log_message(self, fmt, *args):  # без IP и куки в логах
            pass

        # ------------------------------------------------ helpers
        def client_ip(self):
            ip = self.client_address[0]
            if cfg.behind_proxy and ip in ("127.0.0.1", "::1"):
                real = self.headers.get("X-Real-IP", "").strip()
                if real:
                    return real[:64]
            return ip

        def _send(self, code, body, ctype, extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def json(self, code, obj, extra=None):
            body = json.dumps(obj, ensure_ascii=False).encode()
            h = {"Cache-Control": "no-store"}
            h.update(extra or {})
            self._send(code, body, "application/json; charset=utf-8", h)

        def token(self):
            raw = self.headers.get("Cookie", "")
            try:
                c = cookies.SimpleCookie(raw)
            except cookies.CookieError:
                return None
            m = c.get(COOKIE)
            return m.value if m else None

        def set_cookie(self, token, max_age):
            parts = [f"{COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
            if cfg.secure_cookie:
                parts.append("Secure")
            return {"Set-Cookie": "; ".join(parts)}

        # ------------------------------------------------ GET
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in STATIC_FILES:
                fn = os.path.join(STATIC_DIR, STATIC_FILES[path])
                with open(fn, "rb") as fh:
                    body = fh.read()
                ctype = mimetypes.guess_type(fn)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith("javascript"):
                    ctype += "; charset=utf-8"
                return self._send(200, body, ctype, {"Cache-Control": "no-cache"})
            conn = connect(cfg.db)
            try:
                if path == "/api/state":
                    user = auth.session_user(conn, self.token())
                    return self.json(200, game.public_state(conn, cfg, user))
                if path == "/healthz":
                    return self.json(200, {"ok": True, "day": game.current_day(conn)})
            finally:
                conn.close()
            self.json(404, {"error": "Не найдено"})

        # ------------------------------------------------ POST
        def do_POST(self):
            path = self.path.split("?", 1)[0]
            # защита от CSRF: обычная HTML-форма с чужого сайта не может поставить такой заголовок
            if self.headers.get("X-Junta") != "1" or \
                    not self.headers.get("Content-Type", "").startswith("application/json"):
                return self.json(403, {"error": "Нужен запрос из игры"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                return self.json(413, {"error": "Слишком большой запрос"})
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                return self.json(400, {"error": "Плохой JSON"})
            conn = connect(cfg.db)
            try:
                return self.route(conn, path, data)
            except (game.GameError, auth.AuthError) as e:
                return self.json(400, {"error": str(e)})
            finally:
                conn.close()

        def route(self, conn, path, data):
            ip = self.client_ip()
            if path == "/api/register":
                cid = data.get("country_id")
                if cid is not None:
                    cid = _int(cid, "страна")
                _, token = game.register(conn, cfg, data.get("username"), data.get("password"), ip, cid)
                return self.json(200, {"ok": True}, self.set_cookie(token, auth.SESSION_TTL))
            if path == "/api/login":
                _, token = game.login(conn, cfg, data.get("username"), data.get("password"), ip)
                return self.json(200, {"ok": True}, self.set_cookie(token, auth.SESSION_TTL))

            tok = self.token()
            user = auth.session_user(conn, tok)
            if user is None:
                return self.json(401, {"error": "Сначала войди"})
            if path == "/api/logout":
                with tx(conn):
                    auth.drop_session(conn, tok)
                return self.json(200, {"ok": True}, self.set_cookie("", 0))
            with tx(conn):
                if auth.rate_limited(conn, f"act:{user['id']}", cfg.actions_per_user_minute, 60):
                    raise game.GameError("Помедленнее, товарищ")

            target = data.get("target")
            actions = {
                "/api/checkin": lambda: game.checkin(conn, user, data.get("duty")),
                "/api/run": lambda: game.run_for_office(conn, cfg, user, data.get("slogan")),
                "/api/withdraw": lambda: game.withdraw(conn, user),
                "/api/vote": lambda: game.vote(conn, cfg, user, _int(data.get("candidate"), "кандидат")),
                "/api/petition": lambda: game.sign_petition(conn, cfg, user),
                "/api/emigrate": lambda: game.emigrate(conn, user, _int(target, "страна")),
                "/api/ruler/policy": lambda: game.set_policy(
                    conn, user,
                    tax=None if data.get("tax") is None else _int(data.get("tax"), "налог"),
                    military=None if data.get("military") is None else _int(data.get("military"), "бюджет"),
                    motto=data.get("motto")),
                "/api/ruler/decree": lambda: game.decree(conn, user, data.get("text")),
                "/api/ruler/war": lambda: game.declare_war(conn, user, _int(target, "страна")),
                "/api/ruler/peace": lambda: game.offer_peace(conn, user, _int(target, "страна")),
                "/api/ruler/alliance": lambda: game.offer_alliance(conn, user, _int(target, "страна")),
                "/api/ruler/break": lambda: game.break_alliance(conn, user, _int(target, "страна")),
            }
            fn = actions.get(path)
            if fn is None:
                return self.json(404, {"error": "Не найдено"})
            fn()
            return self.json(200, {"ok": True})

    return Handler


def serve(cfg):
    conn = connect(cfg.db)
    from .db import init
    init(conn, cfg)
    conn.close()
    httpd = ThreadingHTTPServer((cfg.host, cfg.port), make_handler(cfg))
    httpd.daemon_threads = True
    print(f"Хунта слушает http://{cfg.host}:{cfg.port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return httpd


def started(cfg):
    """Для тестов: создать сервер, не блокируя."""
    httpd = ThreadingHTTPServer((cfg.host, cfg.port), make_handler(cfg))
    httpd.daemon_threads = True
    return httpd

