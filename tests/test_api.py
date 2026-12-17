"""Сквозной тест: настоящий HTTP-сервер на случайном порту."""

import http.cookiejar
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from junta import server
from junta.config import Config
from junta.db import connect, init


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cfg = Config(db=os.path.join(cls.tmp.name, "a.sqlite3"), port=0, vote_min_age_hours=0)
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

    def client(self):
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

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
            self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        call = self.client()
        code, state, _ = call("/api/state")
        self.assertEqual(code, 200)
        self.assertIsNone(state["me"])
        self.assertEqual(len(state["countries"]), 8)

    def test_full_flow(self):
        call = self.client()
        code, body, headers = call("/api/register", {"username": "Голубь", "password": "123456", "country_id": 2})
        self.assertEqual(code, 200, body)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        _, state, _ = call("/api/state")
        self.assertEqual(state["me"]["name"], "Голубь")
        self.assertEqual(state["me"]["country"], 2)
        self.assertEqual(call("/api/checkin", {"duty": "army"})[0], 200)
        self.assertEqual(call("/api/checkin", {"duty": "army"})[0], 400)
        self.assertEqual(call("/api/run", {"slogan": "Крошки всем"})[0], 200)
        uid = state["me"]["id"]
        self.assertEqual(call("/api/vote", {"candidate": uid})[0], 200)
        code, body, _ = call("/api/ruler/war", {"target": 1})
        self.assertEqual(code, 400)
        self.assertIn("правитель", body["error"])
        self.assertEqual(call("/api/logout", {})[0], 200)
        self.assertEqual(call("/api/checkin", {"duty": "work"})[0], 401)
        self.assertEqual(call("/api/login", {"username": "голубь", "password": "123456"})[0], 200)

    def test_csrf_and_junk(self):
        call = self.client()
        code, _, _ = call("/api/register", {"username": "x1x", "password": "123456"}, {"X-Junta": ""})
        self.assertEqual(code, 403)
        code, _, _ = call("/api/register", {"username": "x1x", "password": "123456"},
                          {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(code, 403)
        code, body, _ = call("/api/vote", {"candidate": "1; DROP TABLE"})
        self.assertEqual(code, 401)
        call("/api/register", {"username": "x2x", "password": "123456"})
        code, body, _ = call("/api/vote", {"candidate": "1; DROP TABLE"})
        self.assertEqual(code, 400)
        code, _, _ = call("/api/nope", {})
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
