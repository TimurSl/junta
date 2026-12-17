import os
import random
import tempfile
import time
import unittest

from junta import auth, game, mapgen, telegram
from junta.config import Config
from junta.db import connect, current_day, init, tx

PW = "secret123"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(db=os.path.join(self.tmp.name, "t.sqlite3"), vote_min_age_hours=0,
                          reg_per_ip_per_day=100, reg_per_hour_global=1000)
        self.conn = connect(self.cfg.db)
        init(self.conn, self.cfg)
        self.n = 0

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def user(self, country=1, name=None):
        self.n += 1
        uid, _ = game.register(self.conn, self.cfg, name or f"user{self.n}", PW, f"10.0.0.{self.n}", country)
        return uid

    def u(self, uid):
        return self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

    def c(self, cid):
        return game.country(self.conn, cid)

    def make_ruler(self, uid, cid):
        with tx(self.conn):
            self.conn.execute("UPDATE countries SET ruler_id=?, ruler_since_day=? WHERE id=?",
                              (uid, current_day(self.conn), cid))

    def tick(self, seed=0):
        return game.tick(self.conn, self.cfg, rng=random.Random(seed), force=True)


class MapTest(unittest.TestCase):
    def test_every_country_has_land_and_is_connected(self):
        countries, provinces = mapgen.generate(1337)
        cells = {(p["col"], p["row"]): p["owner"] for p in provinces}
        for i in range(len(countries)):
            mine = [k for k, o in cells.items() if o == i]
            self.assertGreaterEqual(len(mine), 5)
            seen, stack = set(), [mine[0]]
            while stack:
                q = stack.pop()
                if q in seen:
                    continue
                seen.add(q)
                stack += [n for n in mapgen.neighbors(*q) if cells.get(n) == i]
            self.assertEqual(len(seen), len(mine), f"страна {i} разорвана")
        self.assertEqual(sum(p["capital"] for p in provinces), len(countries))
        self.assertEqual(len({p["name"] for p in provinces}), len(provinces))


class AuthTest(Base):
    def test_password_is_hashed(self):
        uid = self.user()
        stored = self.u(uid)["pw_hash"]
        self.assertNotIn(PW, stored)
        self.assertTrue(auth.verify_password(PW, stored))
        self.assertFalse(auth.verify_password("nope", stored))

    def test_login_and_bad_password(self):
        self.user(name="Тимур_1")
        uid, token = game.login(self.conn, self.cfg, "тимур_1", PW, "1.1.1.1")
        self.assertEqual(auth.session_user(self.conn, token)["id"], uid)
        with self.assertRaises(game.GameError):
            game.login(self.conn, self.cfg, "Тимур_1", "wrong", "1.1.1.1")

    def test_duplicate_and_bad_names(self):
        self.user(name="gus")
        with self.assertRaises(game.GameError):
            game.register(self.conn, self.cfg, "GUS", PW, "9.9.9.9")
        with self.assertRaises(auth.AuthError):
            game.register(self.conn, self.cfg, "<script>", PW, "9.9.9.9")
        with self.assertRaises(auth.AuthError):
            game.register(self.conn, self.cfg, "okname", "123", "9.9.9.9")

    def test_registration_limit_per_ip(self):
        self.cfg.reg_per_ip_per_day = 2
        game.register(self.conn, self.cfg, "aaa", PW, "5.5.5.5")
        game.register(self.conn, self.cfg, "bbb", PW, "5.5.5.5")
        with self.assertRaises(game.GameError):
            game.register(self.conn, self.cfg, "ccc", PW, "5.5.5.5")
        game.register(self.conn, self.cfg, "ddd", PW, "6.6.6.6")

    def test_login_rate_limit(self):
        self.cfg.login_per_ip_15min = 3
        self.user(name="zzz")
        for _ in range(3):
            with self.assertRaises(game.GameError):
                game.login(self.conn, self.cfg, "zzz", "bad", "7.7.7.7")
        with self.assertRaisesRegex(game.GameError, "15 минут"):
            game.login(self.conn, self.cfg, "zzz", PW, "7.7.7.7")

    def test_new_country_goes_to_smallest(self):
        for _ in range(8):
            self.user(country=None)
        counts = [r[0] for r in self.conn.execute(
            "SELECT COUNT(*) FROM users GROUP BY country_id")]
        self.assertEqual(sorted(counts), [1] * 8)


class ElectionTest(Base):
    def test_vote_winner_becomes_ruler(self):
        a, b, v1, v2, v3 = (self.user(1) for _ in range(5))
        game.run_for_office(self.conn, self.cfg, self.u(a), "Пельмени каждому")
        game.run_for_office(self.conn, self.cfg, self.u(b), "Налоги в пельменях")
        for v in (v1, v2):
            game.vote(self.conn, self.cfg, self.u(v), a)
        game.vote(self.conn, self.cfg, self.u(v3), b)
        for _ in range(self.cfg.term_days):
            self.tick()
        self.assertEqual(self.c(1)["ruler_id"], a)
        # новый цикл выборов открыт, кандидатов нет
        el = game.open_election(self.conn, 1)
        self.assertEqual(el["closes_day"], current_day(self.conn) + self.cfg.term_days)

    def test_new_accounts_cannot_vote(self):
        self.cfg.vote_min_age_hours = 24
        a = self.user(1)
        with self.assertRaises(game.GameError):
            game.run_for_office(self.conn, self.cfg, self.u(a), "Я тут первый день")
        with tx(self.conn):
            self.conn.execute("UPDATE users SET created_at=?, citizen_since=? WHERE id=?",
                              (time.time() - 90000, time.time() - 90000, a))
        game.run_for_office(self.conn, self.cfg, self.u(a), "Теперь можно")

    def test_votes_from_emigrants_do_not_count(self):
        a, v = self.user(1), self.user(1)
        game.run_for_office(self.conn, self.cfg, self.u(a), "Голосуй")
        game.vote(self.conn, self.cfg, self.u(v), a)
        game.emigrate(self.conn, self.u(v), 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM votes").fetchone()[0], 0)

    def test_lottery_when_nobody_votes(self):
        a = self.user(1)
        game.checkin(self.conn, self.u(a), "work")
        for _ in range(self.cfg.term_days):
            self.tick()
        self.assertEqual(self.c(1)["ruler_id"], a)

    def test_pigeon_rules_empty_country(self):
        for _ in range(self.cfg.term_days):
            self.tick()
        self.assertIsNone(self.c(3)["ruler_id"])

    def test_revolution(self):
        r = self.user(1)
        self.make_ruler(r, 1)
        rebels = [self.user(1) for _ in range(3)]
        for x in rebels:
            game.checkin(self.conn, self.u(x), "propaganda")
            game.sign_petition(self.conn, self.cfg, self.u(x))
        day, items = self.tick()
        self.assertIsNone(self.c(1)["ruler_id"])
        self.assertTrue(any("Революция" in t for t in items))
        with self.assertRaises(game.GameError):
            game.sign_petition(self.conn, self.cfg, self.u(rebels[0]))


class EconomyTest(Base):
    def test_checkin_once_per_day(self):
        a = self.user(1)
        game.checkin(self.conn, self.u(a), "work")
        with self.assertRaises(game.GameError):
            game.checkin(self.conn, self.u(a), "army")
        self.tick()
        game.checkin(self.conn, self.u(a), "army")

    def test_workers_bring_gold_soldiers_from_service(self):
        w = [self.user(1) for _ in range(5)]
        s = [self.user(2) for _ in range(5)]
        for x in w:
            game.checkin(self.conn, self.u(x), "work")
        for x in s:
            game.checkin(self.conn, self.u(x), "army")
        with tx(self.conn):
            self.conn.execute("UPDATE countries SET military=0")
        g1, s2 = self.c(1)["gold"], self.c(2)["soldiers"]
        game._economy(self.conn, 1, game._counts(self.conn, 1), random.Random(1), [])
        self.assertGreater(self.c(1)["gold"] - g1, self.c(2)["gold"] - 100)
        self.assertGreaterEqual(self.c(2)["soldiers"], s2 + 10 - (s2 + 10) // 10)

    def test_high_tax_makes_people_sad(self):
        with tx(self.conn):
            self.conn.execute("UPDATE countries SET tax=50 WHERE id=1")
            self.conn.execute("UPDATE countries SET tax=10 WHERE id=2")
        game._economy(self.conn, 1, {}, random.Random(1), [])
        self.assertLess(self.c(1)["happiness"], self.c(2)["happiness"])

    def test_ruler_only_policy(self):
        a, b = self.user(1), self.user(1)
        self.make_ruler(a, 1)
        game.set_policy(self.conn, self.u(a), tax=50, military=75, motto="Больше тапок")
        self.assertEqual(self.c(1)["tax"], 50)
        with self.assertRaises(game.GameError):
            game.set_policy(self.conn, self.u(b), tax=10)
        with self.assertRaises(game.GameError):
            game.set_policy(self.conn, self.u(a), tax=99)
        game.decree(self.conn, self.u(a), "Все пьют квас")
        with self.assertRaises(game.GameError):
            game.decree(self.conn, self.u(a), "И ещё один")

    def test_tick_guard(self):
        self.tick()
        day, _ = game.tick(self.conn, self.cfg)
        self.assertIsNone(day)


class WarTest(Base):
    def pair(self):
        a = 1
        b = sorted(game.neighbours_of(self.conn, a))[0]
        far = next(c for c in range(2, 9) if c != b and c not in game.neighbours_of(self.conn, a))
        return a, b, far

    def test_war_only_with_neighbours_and_capture(self):
        a, b, far = self.pair()
        ra = self.user(a)
        self.make_ruler(ra, a)
        with self.assertRaises(game.GameError):
            game.declare_war(self.conn, self.u(ra), far)
        game.declare_war(self.conn, self.u(ra), b)
        with tx(self.conn):
            self.conn.execute("UPDATE countries SET soldiers=1000 WHERE id=?", (a,))
            self.conn.execute("UPDATE countries SET soldiers=1 WHERE id=?", (b,))
        before = self.conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id=?", (a,)).fetchone()[0]
        game._wars(self.conn, 1, {}, random.Random(3), out := [])
        after = self.conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id=?", (a,)).fetchone()[0]
        self.assertGreater(after, before)
        self.assertTrue(out)

    def test_annexation_moves_citizens(self):
        a, b, _ = self.pair()
        citizen = self.user(b)
        with tx(self.conn):
            self.conn.execute("INSERT INTO wars(attacker,defender,started_day) VALUES(?,?,1)", (a, b))
            self.conn.execute("UPDATE countries SET soldiers=100000 WHERE id=?", (a,))
            self.conn.execute("UPDATE countries SET soldiers=0 WHERE id=?", (b,))
        for i in range(40):
            if not self.c(b)["alive"]:
                break
            with tx(self.conn):
                game._wars(self.conn, 1, {}, random.Random(i), [])
                self.conn.execute("UPDATE countries SET soldiers=0 WHERE id=?", (b,))
        self.assertFalse(self.c(b)["alive"])
        self.assertEqual(self.u(citizen)["country_id"], a)
        self.assertFalse(game.at_war(self.conn, a, b))

    def test_peace_and_alliance_need_both_sides(self):
        a, b, _ = self.pair()
        ra, rb = self.user(a), self.user(b)
        self.make_ruler(ra, a)
        self.make_ruler(rb, b)
        game.declare_war(self.conn, self.u(ra), b)
        game.offer_peace(self.conn, self.u(ra), b)
        self.assertTrue(game.at_war(self.conn, a, b))
        game.offer_peace(self.conn, self.u(rb), a)
        self.assertFalse(game.at_war(self.conn, a, b))
        game.offer_alliance(self.conn, self.u(rb), a)
        game.offer_alliance(self.conn, self.u(ra), b)
        self.assertTrue(game.allied(self.conn, a, b))
        with self.assertRaises(game.GameError):
            game.declare_war(self.conn, self.u(ra), b)

    def test_full_tick_runs_with_wars(self):
        a, b, _ = self.pair()
        with tx(self.conn):
            self.conn.execute("INSERT INTO wars(attacker,defender,started_day) VALUES(?,?,1)", (a, b))
        for i in range(10):
            day, items = self.tick(seed=i)
            self.assertTrue(items)
        self.assertEqual(current_day(self.conn), 11)
        state = game.public_state(self.conn, self.cfg, self.u(self.user(None)))
        self.assertEqual(len(state["countries"]), 8)


class TelegramTest(unittest.TestCase):
    def test_digest_is_escaped(self):
        text = telegram.format_digest(5, ["<b>взлом</b>", "мир"], "https://x")
        self.assertIn("&lt;b&gt;взлом", text)
        self.assertIn("день 5", text)

    def test_send_message_payload(self):
        import io
        import json
        seen = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout):
            seen["url"] = req.full_url
            seen["body"] = json.loads(req.data)
            return Resp(b'{"ok": true}')

        self.assertTrue(telegram.send_message("TOKEN", "@chan", "привет", opener=opener))
        self.assertIn("/botTOKEN/sendMessage", seen["url"])
        self.assertEqual(seen["body"]["chat_id"], "@chan")
        self.assertFalse(telegram.send_message("", "@chan", "x"))


if __name__ == "__main__":
    unittest.main()
