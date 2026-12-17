"""HTTP-сервер: JSON API + статика. Только стандартная библиотека."""

import json
import mimetypes
import os
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gzip
import hashlib
import threading
import urllib.parse

from . import auth, game, telegram
from .db import connect, tx

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
STATIC_FILES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
COOKIE = "junta_session"
MAX_BODY = 8 * 1024

SECURITY_HEADERS = {
    # telegram.org нужен для кнопки входа через Telegram и для запуска внутри Telegram
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: https://t.me https://telegram.org; "
                               "style-src 'self'; script-src 'self' https://telegram.org; "
                               "frame-src https://oauth.telegram.org; "
                               "frame-ancestors 'self' https://web.telegram.org; base-uri 'none'",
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
            body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
            h = {"Cache-Control": "no-store"}
            h.update(extra or {})
            if len(body) > 2048 and "gzip" in self.headers.get("Accept-Encoding", ""):
                body = gzip.compress(body, 6)
                h["Content-Encoding"] = "gzip"
                h["Vary"] = "Accept-Encoding"
            self._send(code, body, "application/json; charset=utf-8", h)

        def map_json(self, conn):
            """Карта отдельно от состояния: большая, а меняется редко. Браузер переспрашивает по ETag."""
            body = json.dumps(game.map_state(conn), ensure_ascii=False, separators=(",", ":")).encode()
            etag = '"' + hashlib.sha256(body).hexdigest()[:20] + '"'
            h = {"Cache-Control": "no-cache", "ETag": etag, "Vary": "Accept-Encoding"}
            if self.headers.get("If-None-Match") == etag:
                return self._send(304, b"", "application/json; charset=utf-8", h)
            if "gzip" in self.headers.get("Accept-Encoding", ""):
                body = gzip.compress(body, 6)
                h["Content-Encoding"] = "gzip"
            self._send(200, body, "application/json; charset=utf-8", h)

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
            if path == "/auth/telegram":
                return self.widget_login()
            conn = connect(cfg.db)
            try:
                if path == "/api/state":
                    user = auth.session_user(conn, self.token())
                    return self.json(200, game.public_state(conn, cfg, user))
                if path == "/api/map":
                    return self.map_json(conn)
                if path == "/healthz":
                    return self.json(200, {"ok": True, "day": game.current_day(conn)})
            finally:
                conn.close()
            self.json(404, {"error": "Не найдено"})

        def redirect(self, location, extra=None):
            h = {"Location": location, "Cache-Control": "no-store"}
            h.update(extra or {})
            self._send(302, b"", "text/plain", h)

        def widget_login(self):
            """Кнопка Telegram Login Widget перенаправляет сюда с подписанными данными."""
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            data = dict(urllib.parse.parse_qsl(query[:2048]))
            conn = connect(cfg.db)
            try:
                info = telegram.verify_login_widget(data, cfg.telegram_token())
                with tx(conn):
                    if auth.rate_limited(conn, f"login:{self.client_ip()}", cfg.login_per_ip_15min, 900):
                        raise game.GameError("Слишком много попыток входа")
                    uid = game.user_by_tg(conn, cfg, info)
                    token = auth.create_session(conn, uid)
                return self.redirect("/", self.set_cookie(token, auth.SESSION_TTL))
            except (telegram.TelegramError, game.GameError, OSError) as e:
                return self.redirect("/?error=" + urllib.parse.quote(str(e)[:120]))
            finally:
                conn.close()

        def login_with(self, conn, uid):
            with tx(conn):
                token = auth.create_session(conn, uid)
            return self.json(200, {"ok": True}, self.set_cookie(token, auth.SESSION_TTL))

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
            if path == "/api/auth/code":
                with tx(conn):
                    if auth.rate_limited(conn, f"code:{ip}", cfg.code_attempts_per_ip_15min, 900):
                        raise game.GameError("Слишком много попыток. Подожди 15 минут")
                    uid = auth.redeem_code(conn, data.get("code"))
                if uid is None:
                    raise game.GameError("Код не подошёл или устарел. Попроси новый у бота: /login")
                return self.login_with(conn, uid)
            if path == "/api/auth/webapp":
                try:
                    info = telegram.verify_webapp(data.get("init_data"), cfg.telegram_token())
                except telegram.TelegramError as e:
                    raise game.GameError(str(e))
                with tx(conn):
                    if auth.rate_limited(conn, f"login:{ip}", cfg.login_per_ip_15min, 900):
                        raise game.GameError("Слишком много попыток входа")
                    uid = game.user_by_tg(conn, cfg, info)
                return self.login_with(conn, uid)
            if path == "/api/auth/dev" and cfg.dev_login:
                name = data.get("name")
                if not isinstance(name, str) or not name.strip():
                    raise game.GameError("Нужно имя")
                # отрицательный id никогда не совпадёт с настоящим Telegram
                fake = -int(hashlib.sha256(name.strip().encode()).hexdigest()[:12], 16)
                with tx(conn):
                    uid = game.user_by_tg(conn, cfg, {"id": fake, "first_name": name.strip()})
                return self.login_with(conn, uid)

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

            def opt_int(key, label):
                return None if data.get(key) is None else _int(data.get(key), label)

            actions = {
                "/api/found": lambda: game.found_country(
                    conn, cfg, user, data.get("name"), data.get("emoji"),
                    opt_int("col", "колонка"), opt_int("row", "строка")),
                "/api/join": lambda: game.join_country(conn, user, _int(target, "страна")),
                "/api/leave": lambda: game.leave_country(conn, user),
                "/api/checkin": lambda: game.checkin(conn, user, data.get("duty")),
                "/api/run": lambda: game.run_for_office(conn, cfg, user, data.get("slogan")),
                "/api/withdraw": lambda: game.withdraw(conn, user),
                "/api/vote": lambda: game.vote(conn, cfg, user, _int(data.get("candidate"), "кандидат")),
                "/api/petition": lambda: game.sign_petition(conn, cfg, user),
                "/api/role": lambda: game.set_role(conn, user, data.get("role")),
                "/api/ruler/settle": lambda: game.settle(
                    conn, cfg, user, _int(data.get("col"), "колонка"), _int(data.get("row"), "строка")),
                "/api/ruler/policy": lambda: game.set_policy(
                    conn, user, tax=opt_int("tax", "налог"), military=opt_int("military", "бюджет"),
                    motto=data.get("motto"),
                    open_borders=None if data.get("open_borders") is None else bool(data.get("open_borders"))),
                "/api/ruler/decree": lambda: game.decree(conn, user, data.get("text")),
                "/api/ruler/war": lambda: game.declare_war(conn, user, _int(target, "страна")),
                "/api/ruler/peace": lambda: game.offer_peace(conn, user, _int(target, "страна")),
                "/api/ruler/alliance": lambda: game.offer_alliance(conn, user, _int(target, "страна")),
                "/api/ruler/break": lambda: game.break_alliance(conn, user, _int(target, "страна")),
                "/api/ruler/appoint": lambda: game.appoint(
                    conn, user, _int(target, "гражданин"), officer=bool(data.get("officer", True))),
                "/api/ruler/market": lambda: game.market(
                    conn, user, data.get("item"), _int(data.get("qty"), "количество"), data.get("side")),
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
    token = cfg.telegram_token()
    if token:
        from .bot import BotWorker
        worker = BotWorker(cfg, telegram.Bot(token))
        threading.Thread(target=worker.run, name="telegram-bot", daemon=True).start()
        print("Telegram-бот запущен", flush=True)
    else:
        print("Telegram не настроен: вход через Telegram и бот выключены", flush=True)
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

