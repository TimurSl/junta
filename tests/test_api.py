"""Сквозной тест: настоящий HTTP-сервер на случайном порту."""

import hashlib
import hmac
import http.cookiejar
import json
import time
import urllib.parse
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from junta import auth, game, server
from junta.config import Config
from junta.db import connect, init, tx

TOKEN = "42:api-test-token"


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cfg = Config(db=os.path.join(cls.tmp.name, "a.sqlite3"), port=0, vote_min_age_hours=0,
                         dev_login=True)
        os.environ["JUNTA_TELEGRAM_TOKEN"] = TOKEN
        conn = connect(cls.cfg.db)
        init(conn, cls.cfg)
        conn.close()
        cls.httpd = server.started(cls.cfg)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()
        os.environ.pop("JUNTA_TELEGRAM_TOKEN", None)

    def client(self):
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        self.opener = opener

        def call(path, body=None, headers=None):
            hdrs = {"Content-Type": "application/json", "X-Junta": "1"}
            hdrs.update(headers or {})
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(self.base + path, data=data,
                                         headers=hdrs if data is not None else {})
            try:
                with opener.open(req) as r:
                    return r.status, json.loads(r.read() or b"null"), r.headers
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read() or b"null"), e.headers

        return call

    def test_static_and_state(self):
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn("Хунта", r.read().decode())
            csp = r.headers["Content-Security-Policy"]
            self.assertIn("default-src 'self'", csp)
            self.assertNotIn("unsafe", csp)
        call = self.client()
        code, state, _ = call("/api/state")
        self.assertEqual(code, 200)
        self.assertIsNone(state["me"])
        self.assertNotIn("provinces", state)
        code, m, _ = call("/api/map")
        self.assertEqual(code, 200)
        self.assertEqual(len(m["t"]), m["w"] * m["h"])
        self.assertEqual(len(m["o"]), m["w"] * m["h"])
        # тот же ответ по ETag не пересылается
        with urllib.request.urlopen(self.base + "/api/map") as r:
            etag = r.headers["ETag"]
        req = urllib.request.Request(self.base + "/api/map", headers={"If-None-Match": etag})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        self.assertEqual(e.exception.code, 304)

    def test_login_with_bot_code_and_play(self):
        conn = connect(self.cfg.db)
        with tx(conn):
            uid = game.user_by_tg(conn, self.cfg, {"id": 9001, "first_name": "Голубь"}, from_bot=True)
            code = auth.issue_code(conn, uid)
        conn.close()
        call = self.client()
        self.assertEqual(call("/api/checkin", {"duty": "work"})[0], 401)
        self.assertEqual(call("/api/auth/code", {"code": "12"})[0], 400)
        status, body, headers = call("/api/auth/code", {"code": code})
        self.assertEqual(status, 200, body)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertEqual(call("/api/auth/code", {"code": code})[0], 400)  # одноразовый
        _, state, _ = call("/api/state")
        self.assertEqual(state["me"]["name"], "Голубь")
        self.assertIsNone(state["me"]["country"])
        status, body, _ = call("/api/found", {"name": "Голубятня", "emoji": "🐓"})
        self.assertEqual(status, 200, body)
        _, state, _ = call("/api/state")
        self.assertTrue(state["me"]["is_ruler"])
        self.assertEqual(call("/api/checkin", {"duty": "army"})[0], 400)  # житель не служит
        self.assertEqual(call("/api/role", {"role": "soldier"})[0], 200)
        self.assertEqual(call("/api/role", {"role": "worker"})[0], 400)  # раз в ход
        self.assertEqual(call("/api/checkin", {"duty": "army"})[0], 200)
        self.assertEqual(call("/api/checkin", {"duty": "army"})[0], 400)
        self.assertEqual(call("/api/ruler/appoint", {"target": uid})[0], 200)
        _, state, _ = call("/api/state")
        self.assertEqual(state["me"]["role"], "officer")
        self.assertEqual(state["me"]["roster"][0]["role"], "officer")
        self.assertEqual(call("/api/run", {"slogan": "Крошки всем"})[0], 200)
        self.assertEqual(call("/api/vote", {"candidate": uid})[0], 200)
        self.assertEqual(call("/api/ruler/policy", {"tax": 10, "open_borders": False})[0], 200)
        status, body, _ = call("/api/ruler/settle", {"col": -5, "row": 0})
        self.assertEqual(status, 400)
        status, body, _ = call("/api/ruler/market", {"item": "food", "qty": 5, "side": "sell"})
        self.assertEqual(status, 200, body)
        self.assertEqual(call("/api/ruler/market", {"item": "gold", "qty": 5, "side": "buy"})[0], 400)
        _, state, _ = call("/api/state")
        mine = next(c for c in state["countries"] if c["id"] == state["me"]["country"])
        self.assertEqual(mine["food"], 25)
        self.assertIn("food_net", mine["balance"])
        self.assertEqual(call("/api/logout", {})[0], 200)
        self.assertEqual(call("/api/checkin", {"duty": "work"})[0], 401)

    def test_widget_redirect_login(self):
        data = {"id": "9100", "first_name": "Виджет", "auth_date": str(int(time.time()))}
        check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        data["hash"] = hmac.new(hashlib.sha256(TOKEN.encode()).digest(), check.encode(),
                                hashlib.sha256).hexdigest()
        call = self.client()
        with self.opener.open(self.base + "/auth/telegram?" + urllib.parse.urlencode(data)) as r:
            self.assertEqual(r.status, 200)  # редирект на главную
        _, state, _ = call("/api/state")
        self.assertEqual(state["me"]["name"], "Виджет")
        data["first_name"] = "Хакер"
        with self.opener.open(self.base + "/auth/telegram?" + urllib.parse.urlencode(data)) as r:
            self.assertIn("error=", r.url)

    def test_code_bruteforce_limited(self):
        call = self.client()
        codes = [call("/api/auth/code", {"code": f"{i:06d}"})[1]["error"] for i in range(12)]
        self.assertIn("Слишком много", codes[-1])
        conn = connect(self.cfg.db)
        with tx(conn):
            conn.execute("DELETE FROM ratelimit")
        conn.close()

    def test_csrf_and_junk(self):
        call = self.client()
        self.assertEqual(call("/api/auth/dev", {"name": "x"}, {"X-Junta": ""})[0], 403)
        self.assertEqual(call("/api/auth/dev", {"name": "x"},
                              {"Content-Type": "application/x-www-form-urlencoded"})[0], 403)
        self.assertEqual(call("/api/vote", {"candidate": "1; DROP TABLE"})[0], 401)
        self.assertEqual(call("/api/auth/dev", {"name": "Тестер"})[0], 200)
        self.assertEqual(call("/api/vote", {"candidate": "1; DROP TABLE"})[0], 400)
        self.assertEqual(call("/api/nope", {})[0], 404)

    def test_v6_features(self):
        a, b = self.client(), self.client()
        self.assertEqual(a("/api/auth/dev", {"name": "Правитель А"})[0], 200)
        self.assertEqual(b("/api/auth/dev", {"name": "Правитель Б"})[0], 200)
        self.assertEqual(a("/api/found", {"name": "Апи-Север"})[0], 200)
        self.assertEqual(b("/api/found", {"name": "Апи-Юг"})[0], 200)
        st = a("/api/state")[1]
        self.assertIn("season", st)
        self.assertIn("tools", st["techs"])
        me = st["me"]
        self.assertIn("tech", me)
        self.assertEqual(me["letters"], [])
        cb = b("/api/state")[1]["me"]["country"]
        self.assertEqual(a("/api/ruler/research", {"tech": "tools"})[0], 200)
        self.assertEqual(a("/api/ruler/settle_best", {})[0], 200)
        self.assertEqual(a("/api/ruler/flag", {"pattern": "h3", "colors": ["red", "white", "blue"]})[0], 200)
        self.assertEqual(a("/api/ruler/flag", {"pattern": "h3", "colors": [["x"], "white", "blue"]})[0], 400)
        self.assertEqual(a("/api/ruler/anthem", {"text": "Ой, картошка"})[0], 200)
        self.assertEqual(a("/api/ruler/letter", {"target": cb, "text": "Мир?"})[0], 200)
        letters = b("/api/state")[1]["me"]["letters"]
        self.assertEqual(letters[0]["text"], "Мир?")
        self.assertEqual(b("/api/report", {"kind": "letter", "id": letters[0]["id"]})[0], 200)
        self.assertEqual(b("/api/report", {"kind": ["letter"], "id": 1})[0], 400)
        code, res, _ = a("/api/ruler/treaty", {"target": cb, "kind": "pact"})
        self.assertEqual((code, res["signed"]), (200, False))
        self.assertTrue(b("/api/ruler/treaty", {"target": me["country"], "kind": "pact"})[1]["signed"])
        self.assertEqual(a("/api/post", {"text": "Слава картошке"})[0], 200)
        pid = b("/api/state")[1]["posts"][0]["id"]
        self.assertEqual(b("/api/post/like", {"id": pid})[0], 200)
        self.assertTrue(a("/api/state")[1]["posts"][0]["likes"] == 1)
        self.assertEqual(a("/api/season/aid", {"amount": 5})[0], 400)  # кризиса нет
        self.assertEqual(a("/api/mod", {"kind": "post", "id": pid, "action": "ban"})[0], 400)

    def test_dev_login_off_by_default(self):
        self.assertFalse(Config().dev_login)


if __name__ == "__main__":
    unittest.main()
