"""Сезоны, кризисы, технологии, дипломатия и контент игроков."""

import random
import unittest
from unittest import mock

from junta import culture, diplomacy, game, mapgen, season, tech
from junta.db import current_day, get_meta, set_meta, tx

from tests.test_game import Base, WarTest

QUIET = [("В стране {c} ничего не случилось.", {})]


class WorldBase(Base):
    def setUp(self):
        super().setUp()
        self.cfg.ruin_after_days = 999

    def setc(self, cid, **kw):
        with tx(self.conn):
            self.conn.execute("UPDATE countries SET " + ", ".join(f"{k}=?" for k in kw) + " WHERE id=?",
                              (*kw.values(), cid))

    def tick(self, n=1):
        with mock.patch.object(game, "FUNNY_EVENTS", QUIET), mock.patch.object(season, "CRISIS_CHANCE", 0):
            for _ in range(n):
                game.tick(self.conn, self.cfg, random.Random(1), force=True)

    def pair(self):
        return WarTest.neighbours(self)

    def meta(self, **kw):
        with tx(self.conn):
            for k, v in kw.items():
                set_meta(self.conn, k, v)


class SeasonTest(WorldBase):
    def test_new_world_has_a_season(self):
        s = season.info(self.conn)
        self.assertEqual(s["number"], 1)
        self.assertIn(s["goal"], season.GOALS)
        self.assertEqual(s["end"] - s["start"], self.cfg.season_days)

    def test_season_ends_with_hall_of_fame_and_new_world(self):
        a, b = self.user("Аня"), self.user("Боря")
        ca = self.found(a, "Север")
        self.found(b, "Юг")
        self.setc(ca, gold=5000)
        old = [r["terrain"] for r in self.conn.execute("SELECT terrain FROM provinces ORDER BY id LIMIT 400")]
        self.meta(season_goal="winter", season_end=current_day(self.conn) + 1)
        self.tick()
        s = season.info(self.conn)
        self.assertEqual(s["number"], 2)
        hall = self.conn.execute("SELECT * FROM hall_of_fame ORDER BY place").fetchall()
        self.assertEqual(len(hall), 2)
        self.assertTrue(season.titles_of(self.conn, a["id"]) or season.titles_of(self.conn, b["id"]))
        # все снова без страны, старые страны в архиве, мир новый
        self.assertIsNone(self.fresh(a)["country_id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM countries WHERE alive=1").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM provinces WHERE owner_id IS NOT NULL")
                         .fetchone()[0], 0)
        new = [r["terrain"] for r in self.conn.execute("SELECT terrain FROM provinces ORDER BY id LIMIT 400")]
        self.assertNotEqual(old, new)
        # можно сразу основать страну заново
        cid = self.found(self.fresh(a), "Север-2")
        self.assertEqual(game.country(self.conn, cid)["season"], 2)

    def test_wonder_held_wins_early(self):
        a = self.user("Аня")
        ca = self.found(a, "Север")
        self.meta(season_goal="wonder")
        p = self.conn.execute("SELECT id FROM provinces WHERE owner_id=?", (ca,)).fetchone()
        with tx(self.conn):
            self.conn.execute("UPDATE provinces SET wonder=0")
            self.conn.execute("UPDATE provinces SET wonder=1 WHERE id=?", (p["id"],))
        self.tick(season.WONDER_HOLD - 1)
        self.assertEqual(season.info(self.conn)["wonder_days"], season.WONDER_HOLD - 1)
        self.tick()
        self.assertEqual(season.info(self.conn)["number"], 2)
        self.assertEqual(self.conn.execute("SELECT country FROM hall_of_fame WHERE place=1").fetchone()[0], "Север")

    def test_coalition_wins(self):
        a, b, ca, cb = self.pair()
        self.meta(season_goal="coalition")
        with tx(self.conn):
            self.conn.execute("INSERT INTO alliances(a,b,since_day) VALUES(?,?,1)", (min(ca, cb), max(ca, cb)))
            free = [r["id"] for r in self.conn.execute(
                "SELECT id FROM provinces WHERE owner_id IS NULL AND terrain!='ocean' LIMIT 30")]
            for i, pid in enumerate(free):
                self.conn.execute("UPDATE provinces SET owner_id=? WHERE id=?", ((ca, cb)[i % 2], pid))
        self.tick()
        self.assertEqual(season.info(self.conn)["number"], 2)

    def test_winter_halves_food(self):
        self.meta(season_goal="winter")
        s = season.info(self.conn)
        self.assertEqual(season.food_factor(self.conn, s["start"]), 1.0)
        self.assertEqual(season.food_factor(self.conn, s["winter_from"]), 0.5)

    def test_public_state(self):
        st = game.public_state(self.conn, self.cfg, None)
        self.assertIn("season", st)
        self.assertIn("techs", st)
        self.assertEqual(st["season"]["number"], 1)


class CrisisTest(WorldBase):
    def start_crisis(self, kind):
        with tx(self.conn):
            self.conn.execute("INSERT INTO crises(kind,started_day,ends_day,target) VALUES(?,?,?,?)",
                              (kind, current_day(self.conn), current_day(self.conn) + 3, 20))

    def test_contribute_and_win(self):
        a, b, ca, cb = self.pair()
        self.start_crisis("plague")
        self.setc(ca, gold=100, happiness=50)
        with self.assertRaises(game.GameError):
            season.contribute(self.conn, self.fresh(a), 500)
        self.assertEqual(season.contribute(self.conn, self.fresh(a), 50), 20)  # больше цели не берут
        self.assertEqual(game.country(self.conn, ca)["gold"], 80)
        self.tick()
        self.assertEqual(self.conn.execute("SELECT state FROM crises").fetchone()[0], "won")
        self.assertGreater(game.country(self.conn, ca)["happiness"], 50)

    def test_plague_fails_and_hurts_freeloaders(self):
        a, b, ca, cb = self.pair()
        self.start_crisis("plague")
        self.setc(ca, peasants=100)
        self.setc(cb, peasants=100, gold=100)
        season.contribute(self.conn, self.fresh(b), 5)
        self.tick(3)
        self.assertEqual(self.conn.execute("SELECT state FROM crises").fetchone()[0], "lost")
        self.assertLess(game.country(self.conn, ca)["peasants"], game.country(self.conn, cb)["peasants"])

    def test_barbarians_raid(self):
        a, b, ca, cb = self.pair()
        self.start_crisis("barbarians")
        self.setc(ca, gold=500, soldiers=50)
        self.setc(cb, gold=500, soldiers=50)
        self.tick()
        news = [r["text"] for r in self.conn.execute("SELECT text FROM news")]
        self.assertTrue(any("Орда разграбила" in t for t in news))

    def test_crisis_can_start(self):
        self.pair()
        with mock.patch.object(season, "CRISIS_CHANCE", 1.0), mock.patch.object(game, "FUNNY_EVENTS", QUIET):
            for _ in range(8):
                game.tick(self.conn, self.cfg, random.Random(3), force=True)
        self.assertTrue(self.conn.execute("SELECT COUNT(*) FROM crises").fetchone()[0] >= 1)


class TechTest(WorldBase):
    def test_research_unlocks(self):
        a = self.user("Аня")
        ca = self.found(a, "Север")
        with self.assertRaises(game.GameError):
            tech.set_research(self.conn, self.fresh(a), "railroad")
        tech.set_research(self.conn, self.fresh(a), "tools")
        self.setc(ca, science=tech.TECHS["tools"][1])
        self.tick()
        self.assertTrue(tech.has(self.conn, ca, "tools"))
        self.assertIn("gunpowder", tech.available(self.conn, ca)) if tech.has(self.conn, ca, "masonry") else None

    def test_study_duty_gives_science(self):
        a = self.user("Аня")
        ca = self.found(a, "Север")
        game.checkin(self.conn, self.fresh(a), "study")
        self.tick()
        self.assertGreaterEqual(game.country(self.conn, ca)["science"], tech.STUDY_SCIENCE + tech.BASE_SCIENCE)

    def test_railroad_and_gunpowder(self):
        a, b, ca, cb = self.pair()
        self.assertEqual(game.settle_limit(self.conn, self.cfg, ca), self.cfg.settle_per_day)
        self.setc(ca, soldiers=100, iron=10)
        base = game._power(self.conn, ca, {}, False)
        with tx(self.conn):
            for t in ("railroad", "gunpowder"):
                self.conn.execute("INSERT INTO techs(country_id,tech,day) VALUES(?,?,1)", (ca, t))
        self.assertEqual(game.settle_limit(self.conn, self.cfg, ca), self.cfg.settle_per_day + 1)
        self.assertAlmostEqual(game._power(self.conn, ca, {}, False), base * 1.25)
        self.assertLess(game.settle_price(5, 100, True)[0], game.settle_price(5, 100)[0])

    def test_big_country_pays_and_frays(self):
        a = self.user("Аня")
        ca = self.found(a, "Север")
        self.assertEqual(tech.upkeep(self.conn, ca, 5), 0)
        self.assertGreater(tech.upkeep(self.conn, ca, 20), 0)
        self.assertGreater(tech.unrest(self.conn, ca, 20), 0)
        with tx(self.conn):
            free = [r["id"] for r in self.conn.execute(
                "SELECT id FROM provinces WHERE owner_id IS NULL AND terrain!='ocean' LIMIT 25")]
            for pid in free:
                self.conn.execute("UPDATE provinces SET owner_id=? WHERE id=?", (ca, pid))
        self.setc(ca, happiness=10)
        before = game.provinces_of(self.conn, ca)
        out = []
        with tx(self.conn):
            for _ in range(30):
                tech.secession(self.conn, 1, random.Random(_), out)
        self.assertLess(game.provinces_of(self.conn, ca), before)

    def test_small_defender_bonus(self):
        a, b, ca, cb = self.pair()
        self.setc(cb, soldiers=100, iron=10)
        self.assertGreater(game._power(self.conn, cb, {}, True), game._power(self.conn, cb, {}, False) * 1.3)


class DiplomacyTest(WorldBase):
    def test_pact_blocks_war_until_betrayal(self):
        a, b, ca, cb = self.pair()
        self.assertFalse(diplomacy.offer_treaty(self.conn, self.fresh(a), cb, "pact"))
        self.assertTrue(diplomacy.offer_treaty(self.conn, self.fresh(b), ca, "pact"))
        with self.assertRaises(game.GameError):
            game.declare_war(self.conn, self.fresh(a), cb)
        diplomacy.betray(self.conn, self.fresh(a), cb)
        self.assertTrue(game.at_war(self.conn, ca, cb))
        c = game.country(self.conn, ca)
        self.assertEqual(c["betrayals"], 1)
        self.assertEqual(c["surprise"], 1)
        self.assertIsNone(diplomacy.treaty(self.conn, "pact", ca, cb))

    def test_trade_brings_gold_and_expires(self):
        a, b, ca, cb = self.pair()
        diplomacy.offer_treaty(self.conn, self.fresh(a), cb, "trade")
        diplomacy.offer_treaty(self.conn, self.fresh(b), ca, "trade")
        self.assertIsNotNone(diplomacy.treaty(self.conn, "trade", ca, cb))
        with tx(self.conn):
            self.conn.execute("UPDATE treaties SET until_day=?", (current_day(self.conn) + 1,))
        out = []
        with tx(self.conn):
            g = game.country(self.conn, ca)["gold"]
            diplomacy.tick(self.conn, current_day(self.conn), out)
            self.assertEqual(game.country(self.conn, ca)["gold"], g + diplomacy.TRADE_GOLD)
            diplomacy.tick(self.conn, current_day(self.conn) + 1, out)
        self.assertIsNone(diplomacy.treaty(self.conn, "trade", ca, cb))

    def test_letters(self):
        a, b, ca, cb = self.pair()
        lid, ruler = diplomacy.send_letter(self.conn, self.fresh(a), cb, "Привет\n\n\nсосед <b>")
        self.assertEqual(ruler, b["id"])
        got = diplomacy.letters_for(self.conn, cb)
        self.assertEqual(got[0]["text"], "Привет\n\nсосед <b>")
        with self.assertRaises(game.GameError):
            diplomacy.send_letter(self.conn, self.fresh(a), cb, "x" * 600)
        with self.assertRaises(game.GameError):
            diplomacy.send_letter(self.conn, self.fresh(b), cb, "себе")

    def test_spy(self):
        a, b, ca, cb = self.pair()
        self.setc(ca, gold=500)
        self.setc(cb, food=100, wood=100)
        ok = diplomacy.spy(self.conn, self.fresh(a), cb, "sabotage", mock.Mock(random=lambda: 0.0))
        self.assertIn("✅", ok)
        self.assertEqual(game.country(self.conn, cb)["food"], 80)
        with self.assertRaises(game.GameError):  # одна операция в ход
            diplomacy.spy(self.conn, self.fresh(a), cb, "recon", mock.Mock(random=lambda: 0.0))
        self.assertEqual(len(diplomacy.intel_for(self.conn, ca)), 1)

    def test_spy_caught(self):
        a, b, ca, cb = self.pair()
        self.setc(ca, gold=500)
        rng = mock.Mock(random=lambda: 0.99)
        self.assertIn("❌", diplomacy.spy(self.conn, self.fresh(a), cb, "recon", rng))

    def test_naval_war_needs_fleet(self):
        a, b = self.user("Аня"), self.user("Боря")
        ca, cb = self.found(a, "Север"), self.found(b, "Юг")
        if cb in game.neighbours_of(self.conn, ca):
            self.skipTest("случайно соседи")
        with self.assertRaises(game.GameError):
            game.declare_war(self.conn, self.fresh(a), cb)
        with mock.patch.object(diplomacy, "NAVAL_REACH", 999), tx(self.conn):
            self.conn.execute("INSERT INTO techs(country_id,tech,day) VALUES(?,?,1)", (ca, "fleet"))
        with mock.patch.object(diplomacy, "NAVAL_REACH", 999):
            game.declare_war(self.conn, self.fresh(a), cb)
        self.assertTrue(game.at_war(self.conn, ca, cb))


class CultureTest(WorldBase):
    def test_flag_and_anthem(self):
        a = self.user("Аня")
        ca = self.found(a, "Север")
        culture.set_flag(self.conn, self.fresh(a), "h3", ["red", "white", "blue"])
        self.assertEqual(game.country(self.conn, ca)["flag"], "h3:red:white:blue")
        self.assertEqual(culture.flag_text("h3:red:white:blue").count("🟥"), 6)
        with self.assertRaises(game.GameError):
            culture.set_flag(self.conn, self.fresh(a), "h3", ["red", "pink", "blue"])
        culture.set_anthem(self.conn, self.fresh(a), "Вставай, страна огромная\nНа ужин будет суп")
        self.assertIn("суп", game.country(self.conn, ca)["anthem"])

    def test_propaganda_goes_to_herald(self):
        a, b = self.user("Аня"), self.user("Боря")
        ca = self.found(a, "Север")
        game.join_country(self.conn, self.fresh(b), ca)
        pid = culture.post(self.conn, self.fresh(b), "Картошка — наше всё")
        with self.assertRaises(game.GameError):
            culture.post(self.conn, self.fresh(b), "Ещё один")
        with self.assertRaises(game.GameError):
            culture.like(self.conn, self.fresh(b), pid)
        culture.like(self.conn, self.fresh(a), pid)
        day = current_day(self.conn)
        self.tick()
        self.assertTrue(any("Картошка" in t for t in game.news_for_day(self.conn, day)))

    def test_reports_hide_and_moderate(self):
        a = self.user("Аня")
        ca = self.found(a, "Север")
        pid = culture.post(self.conn, self.fresh(a), "Плохие слова")
        for i in range(culture.HIDE_AFTER_REPORTS):
            culture.report(self.conn, self.user(f"r{i}"), "post", pid)
        self.assertEqual(self.conn.execute("SELECT hidden FROM posts WHERE id=?", (pid,)).fetchone()[0], 1)
        self.assertEqual(len(culture.open_reports(self.conn)), 1)
        mod = self.user("Модер")
        with self.assertRaises(game.GameError):
            culture.moderate(self.conn, self.cfg, mod, "post", pid, "ban")
        self.cfg.admins = str(mod["tg_id"])
        culture.moderate(self.conn, self.cfg, mod, "post", pid, "ban")
        self.assertEqual(self.fresh(a)["banned"], 1)
        self.assertEqual(culture.open_reports(self.conn), [])

    def test_trial(self):
        a, o, v1, v2 = self.user("Аня"), self.user("Офицер"), self.user("В1"), self.user("В2")
        ca = self.found(a, "Север")
        for u in (o, v1, v2):
            game.join_country(self.conn, self.fresh(u), ca)
        game.set_role(self.conn, self.fresh(o), "soldier")
        game.appoint(self.conn, self.fresh(a), o["id"])
        with self.assertRaises(game.GameError):
            culture.open_trial(self.conn, self.fresh(a), v1["id"], "просто так")
        tid, _ = culture.open_trial(self.conn, self.fresh(a), o["id"], "украл сапоги")
        with self.assertRaises(game.GameError):
            culture.vote_trial(self.conn, self.fresh(o), tid, False)
        for u in (a, v1, v2):
            culture.vote_trial(self.conn, self.fresh(u), tid, True)
        self.tick()
        o2 = self.fresh(o)
        self.assertEqual(o2["role"], "worker")
        with self.assertRaises(game.GameError):
            game.set_role(self.conn, o2, "soldier")

    def test_acquittal_costs_happiness(self):
        a, o, v1 = self.user("Аня"), self.user("Офицер"), self.user("В1")
        ca = self.found(a, "Север")
        for u in (o, v1):
            game.join_country(self.conn, self.fresh(u), ca)
        game.set_role(self.conn, self.fresh(o), "soldier")
        game.appoint(self.conn, self.fresh(a), o["id"])
        tid, _ = culture.open_trial(self.conn, self.fresh(a), o["id"], "смотрел косо")
        culture.vote_trial(self.conn, self.fresh(v1), tid, False)
        self.tick()
        self.assertEqual(self.fresh(o)["role"], "officer")
        self.assertEqual(self.conn.execute("SELECT verdict FROM trials").fetchone()[0], "innocent")


if __name__ == "__main__":
    unittest.main()
