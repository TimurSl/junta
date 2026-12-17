import hashlib
import hmac
import json
import os
import random
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock

from junta import auth, bot, game, mapgen, resources, telegram
from junta.config import Config
from junta.db import connect, current_day, init, tx


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(db=os.path.join(self.tmp.name, "t.sqlite3"), vote_min_age_hours=0)
        self.conn = connect(self.cfg.db)
        init(self.conn, self.cfg)
        self.rng = random.Random(7)
        self.next_tg = 1000

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def user(self, name="Вася"):
        self.next_tg += 1
        with tx(self.conn):
            uid = game.user_by_tg(self.conn, self.cfg, {"id": self.next_tg, "first_name": name})
        return game.get_user(self.conn, uid)

    def fresh(self, u):
        return game.get_user(self.conn, u["id"])

    def found(self, u, name, **kw):
        return game.found_country(self.conn, self.cfg, u, name, rng=self.rng, **kw)

    def unlock_move(self, u):
        with tx(self.conn):
            self.conn.execute("UPDATE users SET moved_at=0 WHERE id=?", (u["id"],))


class MapTest(unittest.TestCase):
    def test_world_is_reproducible(self):
        a, b, c = mapgen.generate(1), mapgen.generate(1), mapgen.generate(2)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertEqual(len(a), mapgen.WIDTH * mapgen.HEIGHT)
        self.assertLessEqual({p["terrain"] for p in a}, set(mapgen.TERRAIN))
        for p in a:  # имена есть ровно у суши
            self.assertEqual(bool(p["name"]), p["terrain"] != "ocean")

    def test_earth_has_continents(self):
        cells = {(p["col"], p["row"]): p for p in mapgen.generate(1, "earth")}
        land = sum(p["terrain"] != "ocean" for p in cells.values())
        self.assertTrue(0.25 < land / len(cells) < 0.4)
        # грубые проверки формы: центр Африки — суша, середина Тихого океана — море
        def at(lon, lat):
            return min(cells.values(), key=lambda p: abs(mapgen.longitude(p["col"], p["row"]) - lon)
                       + abs(mapgen.latitude(p["row"]) - lat))
        self.assertNotEqual(at(20, 5)["terrain"], "ocean")
        self.assertEqual(at(-150, 0)["terrain"], "ocean")
        self.assertEqual(at(0, -80)["terrain"], "ice")
        self.assertIn(at(25, 25)["terrain"], ("desert", "savanna", "plain"))

    def test_random_world(self):
        a = mapgen.generate(5, "random")
        land = sum(p["terrain"] != "ocean" for p in a)
        self.assertTrue(0.2 < land / len(a) < 0.5)
        with self.assertRaises(ValueError):
            mapgen.generate(5, "mars")

    def test_hex_distance_and_wrap(self):
        self.assertEqual(mapgen.hex_distance((0, 0), (0, 0)), 0)
        for n in mapgen.neighbors(5, 5):
            self.assertEqual(mapgen.hex_distance((5, 5), n), 1)
        for n in mapgen.neighbors(4, 4):
            self.assertEqual(mapgen.hex_distance((4, 4), n), 1)
        # карта замкнута: правый край граничит с левым
        last = mapgen.WIDTH - 1
        self.assertIn((0, 10), set(mapgen.neighbors(last, 10)))
        self.assertIn((last, 10), set(mapgen.neighbors(0, 10)))
        self.assertEqual(mapgen.hex_distance((0, 10), (last, 10)), 1)
        self.assertEqual(len(list(mapgen.neighbors(3, 0))), 4)  # у полюса соседей меньше

    def test_climate(self):
        self.assertEqual(mapgen.terrain_for(36, -0.1, 0.5), "ocean")
        self.assertEqual(mapgen.terrain_for(0, 0.1, 0.5), "ice")
        self.assertEqual(mapgen.terrain_for(36, 0.1, 0.1), "desert")
        self.assertEqual(mapgen.terrain_for(36, 0.1, 0.9), "jungle")
        self.assertEqual(mapgen.terrain_for(36, 0.9, 0.5), "mountains")
        # сильное похолодание превращает тундру в ледник
        row = next(r for r in range(mapgen.HEIGHT) if mapgen.terrain_for(r, 0.1, 0.5) == "tundra")
        self.assertEqual(mapgen.terrain_for(row, 0.1, 0.5, climate=-0.15), "ice")


class AccountTest(Base):
    def test_one_player_per_telegram_account(self):
        with tx(self.conn):
            a = game.user_by_tg(self.conn, self.cfg, {"id": 42, "first_name": "Пётр", "username": "petr"})
            b = game.user_by_tg(self.conn, self.cfg, {"id": 42, "first_name": "Пётр2"})
        self.assertEqual(a, b)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)

    def test_new_account_limit(self):
        self.cfg.new_accounts_per_hour = 2
        self.user()
        self.user()
        with self.assertRaises(game.GameError):
            self.user()

    def test_login_code_is_one_time_and_expires(self):
        u = self.user()
        with tx(self.conn):
            code = auth.issue_code(self.conn, u["id"])
        self.assertEqual(len(code), 6)
        with tx(self.conn):
            self.assertIsNone(auth.redeem_code(self.conn, "000000" if code != "000000" else "111111"))
            self.assertEqual(auth.redeem_code(self.conn, f" {code[:3]} {code[3:]} "), u["id"])
            self.assertIsNone(auth.redeem_code(self.conn, code))
            code2 = auth.issue_code(self.conn, u["id"])
            self.conn.execute("UPDATE login_codes SET expires_at=0")
            self.assertIsNone(auth.redeem_code(self.conn, code2))

    def test_new_code_burns_old(self):
        u = self.user()
        with tx(self.conn):
            c1 = auth.issue_code(self.conn, u["id"])
            c2 = auth.issue_code(self.conn, u["id"])
            if c1 != c2:
                self.assertIsNone(auth.redeem_code(self.conn, c1))
            self.assertEqual(auth.redeem_code(self.conn, c2), u["id"])


class TelegramAuthTest(unittest.TestCase):
    TOKEN = "123456:TEST-token"

    def widget(self, **over):
        data = {"id": "77", "first_name": "Аня", "username": "anya", "auth_date": str(int(time.time()))}
        data.update(over)
        check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        secret = hashlib.sha256(self.TOKEN.encode()).digest()
        data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        return data

    def test_widget_ok(self):
        info = telegram.verify_login_widget(self.widget(), self.TOKEN)
        self.assertEqual(info["id"], 77)

    def test_widget_tampered_or_old(self):
        d = self.widget()
        d["id"] = "78"
        with self.assertRaises(telegram.TelegramError):
            telegram.verify_login_widget(d, self.TOKEN)
        with self.assertRaises(telegram.TelegramError):
            telegram.verify_login_widget(self.widget(auth_date=str(int(time.time()) - 3 * 86400)), self.TOKEN)
        with self.assertRaises(telegram.TelegramError):
            telegram.verify_login_widget(self.widget(), "other:token")

    def test_webapp(self):
        pairs = {"auth_date": str(int(time.time())), "query_id": "q",
                 "user": json.dumps({"id": 5, "first_name": "Бот"})}
        check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", self.TOKEN.encode(), hashlib.sha256).digest()
        pairs["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        init_data = urllib.parse.urlencode(pairs)
        self.assertEqual(telegram.verify_webapp(init_data, self.TOKEN)["id"], 5)
        with self.assertRaises(telegram.TelegramError):
            telegram.verify_webapp(init_data.replace("query_id=q", "query_id=x"), self.TOKEN)


class SettleTest(Base):
    def test_found_country_and_distance(self):
        a = self.user("Аня")
        cid = self.found(a, "Картофляндия")
        a = self.fresh(a)
        c = game.country(self.conn, cid)
        self.assertEqual(a["country_id"], cid)
        self.assertEqual(c["ruler_id"], a["id"])
        self.assertGreaterEqual(game.provinces_of(self.conn, cid), 1)
        self.assertIsNotNone(game.open_election(self.conn, cid))
        cap = self.conn.execute("SELECT * FROM provinces WHERE owner_id=? AND capital=1", (cid,)).fetchone()
        b = self.user("Боря")
        with self.assertRaises(game.GameError):  # рядом со столицей селиться нельзя
            self.found(b, "Соседия", col=cap["col"], row=cap["row"])
        cid2 = self.found(b, "Дальняя")  # случайное место всегда далеко от других
        cap2 = self.conn.execute("SELECT * FROM provinces WHERE owner_id=? AND capital=1", (cid2,)).fetchone()
        self.assertGreaterEqual(mapgen.hex_distance((cap["col"], cap["row"]), (cap2["col"], cap2["row"])),
                                self.cfg.settle_distance)

    def test_name_rules(self):
        a, b = self.user(), self.user()
        self.found(a, "Борщ")
        for bad in ("борщ", "x" * 31, "   "):
            with self.assertRaises(game.GameError):
                self.found(b, bad)

    def test_settle_neighbour_cell(self):
        a = self.user()
        cid = self.found(a, "Огурцово")
        cells = {(p["col"], p["row"]): p for p in self.conn.execute("SELECT * FROM provinces")}
        target = next(k for k, p in cells.items() if p["owner_id"] is None
                      and p["terrain"] in mapgen.SETTLEABLE and any(
            cells.get(n) is not None and cells[n]["owner_id"] == cid for n in mapgen.neighbors(*k)))
        before = game.country(self.conn, cid)["gold"]
        game.settle(self.conn, self.cfg, self.fresh(a), *target)
        self.assertLess(game.country(self.conn, cid)["gold"], before)
        self.assertEqual(self.conn.execute("SELECT owner_id FROM provinces WHERE col=? AND row=?",
                                           target).fetchone()[0], cid)
        far = next(k for k, p in cells.items() if p["owner_id"] is None
                   and p["terrain"] in mapgen.SETTLEABLE and all(
            mapgen.hex_distance(k, q) > 3 for q, pp in cells.items() if pp["owner_id"] == cid))
        with self.assertRaises(game.GameError):
            game.settle(self.conn, self.cfg, self.fresh(a), *far)

    def test_join_leave_and_cooldown(self):
        a, b = self.user("Аня"), self.user("Боря")
        cid = self.found(a, "Сырники")
        game.join_country(self.conn, b, cid)
        self.assertEqual(game.citizens(self.conn, cid), 2)
        with self.assertRaises(game.GameError):  # переезжать часто нельзя
            game.leave_country(self.conn, self.fresh(b))
        self.unlock_move(b)
        game.leave_country(self.conn, self.fresh(b))
        self.assertIsNone(self.fresh(b)["country_id"])
        game.set_policy(self.conn, self.fresh(a), open_borders=False)
        with self.assertRaises(game.GameError):
            game.join_country(self.conn, self.fresh(b), cid)

    def test_last_citizen_leaving_frees_land(self):
        a = self.user()
        cid = self.found(a, "Пустошь")
        self.unlock_move(a)
        game.leave_country(self.conn, self.fresh(a))
        self.assertEqual(game.provinces_of(self.conn, cid), 0)
        self.assertEqual(game.country(self.conn, cid)["alive"], 0)


class ElectionTest(Base):
    def test_votes_decide(self):
        a, b, c = self.user("Аня"), self.user("Боря"), self.user("Вика")
        cid = self.found(a, "Демократия")
        for u in (b, c):
            game.join_country(self.conn, u, cid)
        game.run_for_office(self.conn, self.cfg, self.fresh(b), "Пельмени каждому")
        game.vote(self.conn, self.cfg, self.fresh(a), b["id"])
        game.vote(self.conn, self.cfg, self.fresh(c), b["id"])
        for _ in range(self.cfg.term_days):
            for u in (a, b, c):
                game.checkin(self.conn, self.fresh(u), "work")
            game.tick(self.conn, self.cfg, self.rng, force=True)
        self.assertEqual(game.country(self.conn, cid)["ruler_id"], b["id"])

    def test_incumbent_stays_without_votes(self):
        a = self.user()
        cid = self.found(a, "Тишина")
        for _ in range(self.cfg.term_days + 1):
            game.checkin(self.conn, self.fresh(a), "work")
            game.tick(self.conn, self.cfg, self.rng, force=True)
        self.assertEqual(game.country(self.conn, cid)["ruler_id"], a["id"])

    def test_fresh_citizens_cannot_vote(self):
        self.cfg.vote_min_age_hours = 24
        a = self.user()
        self.found(a, "Осторожность")
        with self.assertRaises(game.GameError):
            game.run_for_office(self.conn, self.cfg, self.fresh(a), "Я")

    def test_revolution(self):
        users = [self.user(f"u{i}") for i in range(4)]
        cid = self.found(users[0], "Тирания")
        for u in users[1:]:
            game.join_country(self.conn, u, cid)
            game.sign_petition(self.conn, self.cfg, self.fresh(u))
        game.tick(self.conn, self.cfg, self.rng, force=True)
        self.assertIsNone(game.country(self.conn, cid)["ruler_id"])


class WarTest(Base):
    def neighbours(self):
        a, b = self.user("Аня"), self.user("Боря")
        ca = self.found(a, "Север")
        cb = self.found(b, "Юг")
        # делаем границу: отдаём Югу клетку рядом с Севером
        cells = {(p["col"], p["row"]): p for p in self.conn.execute("SELECT * FROM provinces")}
        k = next(k for k, p in cells.items() if p["owner_id"] is None and any(
            cells.get(n) is not None and cells[n]["owner_id"] == ca for n in mapgen.neighbors(*k)))
        with tx(self.conn):
            self.conn.execute("UPDATE provinces SET owner_id=? WHERE col=? AND row=?", (cb, *k))
        return a, b, ca, cb

    def test_war_takes_land(self):
        a, b, ca, cb = self.neighbours()
        self.assertIn(cb, game.neighbours_of(self.conn, ca))
        with tx(self.conn):
            self.conn.execute("UPDATE countries SET soldiers=500 WHERE id=?", (ca,))
            self.conn.execute("UPDATE countries SET soldiers=1 WHERE id=?", (cb,))
        before = game.provinces_of(self.conn, ca)
        game.declare_war(self.conn, self.fresh(a), cb)
        for _ in range(3):
            game.tick(self.conn, self.cfg, self.rng, force=True)
        self.assertGreater(game.provinces_of(self.conn, ca), before)

    def test_only_neighbours_and_peace(self):
        a, b, ca, cb = self.neighbours()
        c = self.user("Вика")
        cc = self.found(c, "Далёкая")
        if cc not in game.neighbours_of(self.conn, ca):
            with self.assertRaises(game.GameError):
                game.declare_war(self.conn, self.fresh(a), cc)
        game.declare_war(self.conn, self.fresh(a), cb)
        game.offer_peace(self.conn, self.fresh(a), cb)
        self.assertTrue(game.at_war(self.conn, ca, cb))
        game.offer_peace(self.conn, self.fresh(b), ca)
        self.assertFalse(game.at_war(self.conn, ca, cb))

    def test_conquered_citizens_move(self):
        a, b, ca, cb = self.neighbours()
        with tx(self.conn):  # отнимаем у Юга всё, кроме одной клетки на границе (ниже)
            self.conn.execute("UPDATE provinces SET owner_id=NULL, capital=0 WHERE owner_id=?", (cb,))
            self.conn.execute("UPDATE countries SET soldiers=900 WHERE id=?", (ca,))
            self.conn.execute("UPDATE countries SET soldiers=0 WHERE id=?", (cb,))
        # возвращаем Югу одну пограничную клетку
        cells = {(p["col"], p["row"]): p for p in self.conn.execute("SELECT * FROM provinces")}
        k = next(k for k, p in cells.items() if p["owner_id"] is None and p["terrain"] != "hills" and any(
            cells.get(n) is not None and cells[n]["owner_id"] == ca for n in mapgen.neighbors(*k)))
        with tx(self.conn):
            self.conn.execute("UPDATE provinces SET owner_id=?, capital=1 WHERE col=? AND row=?", (cb, *k))
        game.declare_war(self.conn, self.fresh(a), cb)
        for _ in range(3):
            game.tick(self.conn, self.cfg, random.Random(1), force=True)
            if not game.country(self.conn, cb)["alive"]:
                break
        self.assertEqual(game.country(self.conn, cb)["alive"], 0)
        self.assertEqual(self.fresh(b)["country_id"], ca)


class TerraformTest(Base):
    def cells(self):
        return {(p["col"], p["row"]): dict(p) for p in self.conn.execute("SELECT * FROM provinces")}

    def test_land_changes_over_time(self):
        before = self.cells()
        rng = random.Random(11)
        for day in range(30):
            with tx(self.conn):
                game.terraform.step(self.conn, self.cfg, day, rng)
        after = self.cells()
        changed = [k for k in before if before[k]["terrain"] != after[k]["terrain"]]
        self.assertGreater(len(changed), 20)
        self.assertLess(len(changed), len(before) // 4)  # меняется понемногу, а не всё сразу
        for k, p in after.items():
            self.assertEqual(p["terrain"], mapgen.terrain_for(k[1], p["elevation"], p["moisture"],
                                                              float(game.get_meta(self.conn, "climate"))))
            if p["terrain"] != "ocean":
                self.assertTrue(p["name"])  # поднявшаяся из моря земля получает имя

    def test_flooded_land_is_lost_but_capital_stays(self):
        a = self.user()
        cid = self.found(a, "Атлантида")
        with tx(self.conn):  # топим всю страну
            self.conn.execute("UPDATE provinces SET elevation=-0.5 WHERE owner_id=?", (cid,))
        with tx(self.conn):
            res = game.terraform.step(self.conn, self.cfg, 1, random.Random(1))
        rows = self.conn.execute("SELECT * FROM provinces WHERE owner_id=?", (cid,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["capital"])
        self.assertNotEqual(rows[0]["terrain"], "ocean")
        self.assertTrue(res["sunk"])
        self.assertTrue(all(c == cid for c, _ in res["sunk"]))

    def test_tick_reports_land_news(self):
        a = self.user()
        cid = self.found(a, "Венеция")
        with tx(self.conn):
            self.conn.execute("UPDATE provinces SET elevation=-0.5 WHERE owner_id=? AND capital=0", (cid,))
        _, items = game.tick(self.conn, self.cfg, random.Random(2), force=True)
        text = "\n".join(items)
        self.assertIn("Море поглотило", text)
        self.assertIn("Планета меняется", text)
        self.assertTrue(game.country(self.conn, cid)["alive"])


class TickTest(Base):
    def test_economy_and_guard(self):
        a = self.user()
        cid = self.found(a, "Казна")
        game.checkin(self.conn, self.fresh(a), "work")
        with self.assertRaises(game.GameError):
            game.checkin(self.conn, self.fresh(a), "army")
        with tx(self.conn):
            self.conn.execute("UPDATE countries SET military=0 WHERE id=?", (cid,))
        before = game.country(self.conn, cid)["gold"]
        day, items = game.tick(self.conn, self.cfg, random.Random(3), force=True)
        self.assertEqual(current_day(self.conn), day + 1)
        self.assertTrue(items)
        self.assertGreater(game.country(self.conn, cid)["gold"], before)
        self.assertEqual(game.tick(self.conn, self.cfg, self.rng), (None, []))

    def test_idle_country_ruins(self):
        a = self.user()
        cid = self.found(a, "Лень")
        for _ in range(self.cfg.ruin_after_days + 1):
            game.tick(self.conn, self.cfg, self.rng, force=True)
        self.assertEqual(game.country(self.conn, cid)["alive"], 0)
        self.assertIsNone(self.fresh(a)["country_id"])

    def test_state_json(self):
        a = self.user()
        self.found(a, "Сайт")
        s = game.public_state(self.conn, self.cfg, self.fresh(a))
        json.dumps(s, ensure_ascii=False)
        self.assertTrue(s["me"]["is_ruler"])
        self.assertEqual(len(s["countries"]), 1)
        self.assertIsNone(game.public_state(self.conn, self.cfg)["me"])


class ResourceTest(Base):
    def setc(self, cid, **kw):
        with tx(self.conn):
            self.conn.execute(f"UPDATE countries SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), cid))

    def test_deposits_and_yields(self):
        cells = mapgen.generate(1)
        ore = [p for p in cells if p["deposit"] == "iron"]
        self.assertTrue(ore)
        share = {t: sum(p["deposit"] == "iron" for p in cells if p["terrain"] == t) /
                 max(1, sum(p["terrain"] == t for p in cells)) for t in ("mountains", "plain")}
        self.assertGreater(share["mountains"], share["plain"])
        # руда не сдвинула рельеф: без неё карта та же, что и раньше
        self.assertEqual([p["terrain"] for p in cells], [p["terrain"] for p in mapgen.generate(1)])
        plain = {"terrain": "plain"}
        self.assertEqual(resources.cell_yield(plain), {"gold": 4, "food": 3, "wood": 0, "iron": 0})
        self.assertEqual(resources.cell_yield(plain, coastal=True)["food"], 3 + resources.FISH)
        self.assertEqual(resources.cell_yield({"terrain": "mountains"}, ore=True)["iron"], 2 + resources.ORE_IRON)
        self.assertEqual(resources.cell_yield({"terrain": "ice"}, coastal=True, ore=True)["iron"], 0)

    @mock.patch.object(game, "FUNNY_EVENTS", [("В стране {c} ничего не случилось.", {})])
    def test_farming_feeds_and_hunger_hurts(self):
        a = self.user()
        cid = self.found(a, "Репа")
        game.checkin(self.conn, self.fresh(a), "farm")
        self.setc(cid, food=0, military=0)
        game.tick(self.conn, self.cfg, random.Random(1), force=True)
        c = game.country(self.conn, cid)
        self.assertGreater(c["food"], 0)
        self.assertEqual(c["hungry_days"], 0)
        # огромная армия на пустых амбарах: голод
        self.setc(cid, food=0, soldiers=2000, gold=5000, happiness=60)
        with tx(self.conn):
            self.conn.execute("UPDATE provinces SET terrain='desert' WHERE owner_id=?", (cid,))
        day, items = game.tick(self.conn, self.cfg, random.Random(1), force=True)
        c = game.country(self.conn, cid)
        self.assertEqual(c["food"], 0)
        self.assertEqual(c["hungry_days"], 1)
        self.assertLess(c["soldiers"], 2000 * 0.9)
        self.assertLess(c["happiness"], 60)
        self.assertTrue(any("Голод" in t for t in items))

    def test_stocks_are_capped(self):
        a = self.user()
        cid = self.found(a, "Склад")
        self.setc(cid, food=10_000, wood=10_000)
        game.tick(self.conn, self.cfg, random.Random(1), force=True)
        c = game.country(self.conn, cid)
        caps = resources.caps(game.provinces_of(self.conn, cid))
        self.assertLessEqual(c["food"], caps["food"])
        self.assertEqual(c["wood"], 10_000)  # дерево сверх склада не отнимаем, просто не копим

    def test_settle_spends_wood_or_extra_gold(self):
        a = self.user()
        cid = self.found(a, "Лесная")
        cells = game._cells(self.conn)
        k = next(k for k, p in cells.items() if p["owner_id"] is None and p["terrain"] in mapgen.SETTLEABLE
                 and any(cells.get(n) is not None and cells[n]["owner_id"] == cid for n in mapgen.neighbors(*k)))
        n = game.provinces_of(self.conn, cid)
        need = resources.settle_wood(n)
        self.setc(cid, gold=1000, wood=0)
        game.settle(self.conn, self.cfg, self.fresh(a), *k)
        c = game.country(self.conn, cid)
        self.assertEqual(c["gold"], 1000 - game.settle_cost(n) - need * resources.WOOD_PRICE)
        self.assertEqual(game.settle_price(n + 1, 100), (game.settle_cost(n + 1), resources.settle_wood(n + 1)))

    def test_market(self):
        a, b = self.user("Аня"), self.user("Боря")
        cid = self.found(a, "Базар")
        self.setc(cid, gold=100, iron=0)
        game.market(self.conn, self.fresh(a), "iron", 5, "buy")
        c = game.country(self.conn, cid)
        self.assertEqual((c["gold"], c["iron"]), (100 - 5 * resources.MARKET["iron"][0], 5))
        game.market(self.conn, self.fresh(a), "iron", 5, "sell")
        self.assertEqual(game.country(self.conn, cid)["gold"], 100 - 50 + 20)
        for bad in (("iron", 1, "sell"), ("gold", 1, "buy"), ("food", 0, "buy"), ("food", 10_000, "buy"),
                    ("food", 1, "steal"), ("iron", 9, "buy")):
            with self.assertRaises(game.GameError, msg=bad):
                game.market(self.conn, self.fresh(a), *bad)
        game.join_country(self.conn, self.fresh(b), cid)
        with self.assertRaises(game.GameError):
            game.market(self.conn, self.fresh(b), "food", 1, "buy")

    def test_iron_wins_wars(self):
        a, b, ca, cb = WarTest.neighbours(self)
        self.assertGreater(resources.armed_share(100, 10), resources.armed_share(100, 0))
        self.setc(ca, soldiers=100, iron=10, happiness=50)
        self.setc(cb, soldiers=100, iron=0, happiness=50)
        armed = game._power(self.conn, ca, {}, False)
        unarmed = game._power(self.conn, cb, {}, False)
        self.assertAlmostEqual(armed / unarmed, 1.3 / 0.7)
        game.declare_war(self.conn, self.fresh(a), cb)
        day, items = game.tick(self.conn, self.cfg, random.Random(2), force=True)
        self.assertLess(game.country(self.conn, ca)["iron"], 10 + 5)
        self.assertTrue(any("вилами" in t for t in items))

    def test_events_change_resources(self):
        a = self.user()
        cid = self.found(a, "Сказка")
        out = []
        for seed in range(40):
            game._events(self.conn, random.Random(seed), out)
        c = game.country(self.conn, cid)
        self.assertTrue(out)
        for k in ("gold", "food", "wood", "iron", "soldiers"):
            self.assertGreaterEqual(c[k], 0)
        self.assertLessEqual(c["happiness"], 100)

    def test_old_database_gets_resources(self):
        # база 0.3: без столбцов ресурсов и без руды
        with tx(self.conn):
            self.conn.execute("DELETE FROM meta WHERE key='deposits'")
            self.conn.execute("UPDATE provinces SET deposit=''")
        self.conn.execute("ALTER TABLE countries DROP COLUMN iron")
        init(self.conn, self.cfg)
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(countries)")}
        self.assertIn("iron", cols)
        n = self.conn.execute("SELECT COUNT(*) FROM provinces WHERE deposit='iron'").fetchone()[0]
        self.assertGreater(n, 0)


class RoleTest(Base):
    def setc(self, cid, **kw):
        ResourceTest.setc(self, cid, **kw)

    def test_roles_and_duties(self):
        a, b = self.user("Аня"), self.user("Боря")
        cid = self.found(a, "Казарма")
        game.join_country(self.conn, self.fresh(b), cid)
        self.assertEqual(self.fresh(b)["role"], "worker")
        with self.assertRaises(game.GameError):
            game.checkin(self.conn, self.fresh(b), "army")
        with self.assertRaises(game.GameError):
            game.set_role(self.conn, self.fresh(b), "officer")
        game.set_role(self.conn, self.fresh(b), "soldier")
        with self.assertRaises(game.GameError):  # раз в ход
            game.set_role(self.conn, self.fresh(b), "worker")
        with self.assertRaises(game.GameError):  # не правитель
            game.appoint(self.conn, self.fresh(b), b["id"])
        game.appoint(self.conn, self.fresh(a), b["id"])
        self.assertEqual(self.fresh(b)["role"], "officer")
        with self.assertRaises(game.GameError):  # офицер не пашет
            game.checkin(self.conn, self.fresh(b), "farm")
        game.checkin(self.conn, self.fresh(b), "command")
        game.appoint(self.conn, self.fresh(a), b["id"], officer=False)
        self.assertEqual(self.fresh(b)["role"], "soldier")
        self.unlock_move(b)
        game.leave_country(self.conn, self.fresh(b))
        self.assertEqual(self.fresh(b)["role"], "worker")

    def test_officer_slots(self):
        users = [self.user(f"u{i}") for i in range(3)]
        cid = self.found(users[0], "Штаб")
        for u in users[1:]:
            game.join_country(self.conn, self.fresh(u), cid)
            game.set_role(self.conn, self.fresh(u), "soldier")
        self.setc(cid, soldiers=10)
        self.assertEqual(game.officer_slots(10), 1)
        game.appoint(self.conn, self.fresh(users[0]), users[1]["id"])
        with self.assertRaises(game.GameError):
            game.appoint(self.conn, self.fresh(users[0]), users[2]["id"])
        self.setc(cid, soldiers=60)
        game.appoint(self.conn, self.fresh(users[0]), users[2]["id"])

    @mock.patch.object(game, "FUNNY_EVENTS", [("В стране {c} ничего не случилось.", {})])
    def test_peasants_grow_feed_and_become_soldiers(self):
        a = self.user()
        cid = self.found(a, "Деревня")
        self.setc(cid, military=0, food=50)
        before = game.country(self.conn, cid)["peasants"]
        game.tick(self.conn, self.cfg, random.Random(1), force=True)
        c = game.country(self.conn, cid)
        self.assertGreater(c["peasants"], before)
        # солдат на смене обучает крестьян в рядовые
        game.set_role(self.conn, self.fresh(a), "soldier")
        game.checkin(self.conn, self.fresh(a), "army")
        p0, s0 = c["peasants"], c["soldiers"]
        game.tick(self.conn, self.cfg, random.Random(1), force=True)
        c = game.country(self.conn, cid)
        self.assertGreaterEqual(c["soldiers"], s0 + game.DRILL["army"] - 2)  # минус содержание
        # набор в армию не забирает последних крестьян
        self.setc(cid, gold=100_000, military=75, peasants=5, food=100)
        game.tick(self.conn, self.cfg, random.Random(1), force=True)
        self.assertGreaterEqual(game.country(self.conn, cid)["peasants"], resources.MIN_PEASANTS)

    def test_land_without_hands(self):
        self.assertEqual(resources.labour(0, 5), resources.LABOUR_FLOOR)
        self.assertEqual(resources.labour(5, 5), 0.5)
        self.assertEqual(resources.labour(100, 5), 1)
        self.assertEqual(resources.worked({"gold": 4, "food": 3}, 0.5), {"gold": 2, "food": 2})

    def test_empty_country_recovers(self):
        # страна без крестьян и без еды не застревает навсегда: приходят бродяги, земля чуть родит
        u = self.user("Ира")
        cid = game.found_country(self.conn, self.cfg, u, "Пустошь", rng=random.Random(2))
        self.setc(cid, peasants=0, food=0, soldiers=0)
        with mock.patch.object(game, "FUNNY_EVENTS", [("В стране {c} ничего не случилось.", {})]):
            for _ in range(3):
                game.tick(self.conn, self.cfg, random.Random(1), force=True)
        self.assertGreaterEqual(game.country(self.conn, cid)["peasants"], 2)

    def test_command_bonus_and_officer_petition_weight(self):
        a, b, ca, cb = WarTest.neighbours(self)
        self.setc(ca, soldiers=100, iron=10)
        base = game._power(self.conn, ca, {}, False)
        self.assertAlmostEqual(game._power(self.conn, ca, {ca: {"command": 5}}, False), base * 1.3)
        # хунта: две подписи офицеров весят как четыре
        c, d = self.user("Вера"), self.user("Гена")
        for u in (c, d):
            game.join_country(self.conn, self.fresh(u), ca)
            game.set_role(self.conn, self.fresh(u), "soldier")
            self.setc(ca, soldiers=200)
            game.appoint(self.conn, self.fresh(a), u["id"])
            game.sign_petition(self.conn, self.cfg, self.fresh(u))
        out = []
        game._impeachments(self.conn, current_day(self.conn), out)
        self.assertIsNone(game.country(self.conn, ca)["ruler_id"])


class FakeBot:
    def __init__(self):
        self.sent = []
        self.calls = []

    def send(self, chat_id, text, keyboard=None):
        self.sent.append((chat_id, text, keyboard))

    def call(self, method, **kw):
        self.calls.append((method, kw))
        return {}


class BotTest(Base):
    def msg(self, text, tg_id=500, name="Гоша"):
        return {"update_id": 1, "message": {"chat": {"id": tg_id, "type": "private"},
                                            "from": {"id": tg_id, "first_name": name}, "text": text}}

    def test_login_code_and_commands(self):
        fb = FakeBot()
        w = bot.BotWorker(self.cfg, fb)
        w.handle(self.conn, self.msg("/start login"))
        code = fb.sent[-1][1].split("<code>")[1].split("</code>")[0]
        with tx(self.conn):
            uid = auth.redeem_code(self.conn, code)
        self.assertEqual(game.get_user(self.conn, uid)["tg_id"], 500)
        w.handle(self.conn, self.msg("/found Бот-страна"))
        self.assertIn("основана", fb.sent[-1][1])
        w.handle(self.conn, self.msg("/work"))
        self.assertIn("записал", fb.sent[-1][1])
        w.handle(self.conn, self.msg("/me"))
        self.assertIn("Бот-страна", fb.sent[-1][1])
        self.assertIn("🌾", fb.sent[-1][1])
        w.handle(self.conn, self.msg("/farm"))
        self.assertIn("⚠️", fb.sent[-1][1])  # смена на сегодня уже есть
        w.handle(self.conn, self.msg("/enlist"))
        self.assertIn("Солдат", fb.sent[-1][1])

    def test_group_messages_ignored_and_callbacks(self):
        fb = FakeBot()
        w = bot.BotWorker(self.cfg, fb)
        w.handle(self.conn, {"update_id": 2, "message": {"chat": {"id": -5, "type": "group"},
                                                         "from": {"id": 9, "first_name": "x"}, "text": "/me"}})
        self.assertEqual(fb.sent, [])
        a = self.user("Аня")
        cid = self.found(a, "Колбасия")
        w.handle(self.conn, {"update_id": 3, "callback_query": {"id": "c1", "data": f"join:{cid}",
                                                                "from": {"id": 600, "first_name": "Миша"}}})
        self.assertEqual(game.citizens(self.conn, cid), 2)
        self.assertEqual(fb.calls[-1][0], "answerCallbackQuery")

    def test_broadcast(self):
        self.cfg.telegram_chat_id = "@news"
        fb = FakeBot()
        w = bot.BotWorker(self.cfg, fb)
        w.handle(self.conn, self.msg("/found Вестия"))
        day, items = game.tick(self.conn, self.cfg, self.rng, force=True)
        fb.sent.clear()
        n = bot.broadcast(self.conn, self.cfg, fb, day, items, pause=0)
        self.assertEqual(n, 2)
        self.assertEqual(fb.sent[0][0], "@news")
        self.assertIn("ХРОНИКА УПАДКА", fb.sent[0][1])
        self.assertEqual(fb.sent[1][0], 500)
        self.assertIn("Вестия", fb.sent[1][1])


if __name__ == "__main__":
    unittest.main()
