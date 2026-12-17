"""Полное управление через Telegram: меню на кнопках, ввод текстом, уведомления."""

import json
import unittest

from junta import bot, botmenu, culture, game, notify, season
from junta.db import current_day, tx

from tests.test_game import Base, FakeBot, WarTest


def buttons(kb):
    return [btn for row in kb for btn in row]


def datas(kb):
    return [btn.get("callback_data") for btn in buttons(kb)]


class MenuTest(Base):
    def setUp(self):
        super().setUp()
        self.cfg.public_url = "https://junta.example"
        self.fb = FakeBot()
        self.w = bot.BotWorker(self.cfg, self.fb)

    def cb(self, user, data, mid=77):
        self.w.handle(self.conn, {"update_id": 9, "callback_query": {
            "id": "q", "data": data, "from": {"id": user["tg_id"], "first_name": user["name"]},
            "message": {"message_id": mid, "chat": {"id": user["tg_id"]}}}})
        return self.fb.calls[-1][1].get("text")

    def text(self, user, text):
        self.w.handle(self.conn, {"update_id": 9, "message": {
            "chat": {"id": user["tg_id"], "type": "private"},
            "from": {"id": user["tg_id"], "first_name": user["name"]}, "text": text}})
        return self.fb.sent[-1][1]

    def last_edit(self):
        return [kw for m, kw in self.fb.calls if m == "editMessageText"][-1]

    def test_every_screen_renders(self):
        a, b, ca, cb = WarTest.neighbours(self)
        stranger = self.user("Бродяга")
        self.cfg.admins = str(a["tg_id"])
        for u, arg in ((a, cb), (b, ca), (stranger, ca)):
            u = self.fresh(u)
            for name in botmenu.SCREENS:
                a2 = str(arg) if name in ("with", "spy", "country") else ""
                text, kb = botmenu.screen(self.conn, self.cfg, u, name, a2)
                self.assertTrue(text)
                for btn in buttons(kb):
                    if "callback_data" in btn:
                        self.assertLessEqual(len(btn["callback_data"].encode()), 64)
                        self.assertLessEqual(len(btn["text"]), 60)

    def test_main_menu_has_app_button_and_ruler_panel(self):
        a = self.user("Аня")
        self.found(a, "Север")
        text, kb = botmenu.screen(self.conn, self.cfg, self.fresh(a), "main")
        self.assertIn("m:ruler", datas(kb))
        self.assertTrue(any(btn.get("web_app") for btn in buttons(kb)))
        text, kb = botmenu.screen(self.conn, self.cfg, self.fresh(self.user("Б")), "main")
        self.assertIn("t:found", datas(kb))
        self.assertNotIn("m:ruler", datas(kb))

    def test_menu_button_set_on_setup(self):
        self.w.setup()
        methods = [m for m, _ in self.fb.calls]
        self.assertIn("setChatMenuButton", methods)
        kw = dict(self.fb.calls)["setChatMenuButton"]
        self.assertEqual(kw["menu_button"]["web_app"]["url"], "https://junta.example")

    def test_found_country_by_text_and_rule_by_buttons(self):
        u = self.user("Гоша")
        self.text(u, "/menu")
        self.assertIn("Хунта", self.fb.sent[-1][1])
        self.cb(u, "t:found")
        self.assertIn("Как назовём", self.fb.sent[-1][1])
        self.assertIn("основана", self.text(u, "Кнопкостан"))
        u = self.fresh(u)
        cid = u["country_id"]
        self.cb(u, "m:ruler")
        self.assertIn("Кнопкостан", self.last_edit()["text"])
        self.cb(u, "a:tax:50")
        self.assertEqual(game.country(self.conn, cid)["tax"], 50)
        self.cb(u, "a:borders")
        self.assertEqual(game.country(self.conn, cid)["open_borders"], 0)
        n = game.provinces_of(self.conn, cid)
        self.cb(u, "a:settle")
        self.assertEqual(game.provinces_of(self.conn, cid), n + 1)
        self.cb(u, "a:mk:food:sell")
        self.cb(u, "a:res:tools")
        self.assertEqual(game.country(self.conn, cid)["research"], "tools")
        self.cb(u, "a:duty:study")
        self.assertEqual(self.conn.execute("SELECT duty FROM checkins").fetchone()[0], "study")
        # указ и гимн текстом
        self.cb(u, "t:anthem")
        self.text(u, "Раз картошка\nДва картошка")
        self.assertIn("Два", game.country(self.conn, cid)["anthem"])
        # без ожидания текст не теряется молча
        self.assertIn("/menu", self.text(u, "просто так"))
        # флаг по шагам
        self.cb(u, "m:flag:h3.red.white")
        self.assertIn("a:flag:h3.red.white.blue", datas(self.last_edit()["reply_markup"]["inline_keyboard"]))
        self.cb(u, "a:flag:h3.red.white.blue")
        self.assertEqual(game.country(self.conn, cid)["flag"], "h3:red:white:blue")

    def test_errors_are_shown_not_crash(self):
        u = self.user("Гоша")
        self.assertIn("⚠️", self.cb(u, "a:tax:50"))
        self.assertIn("⚠️", self.cb(u, "a:mk"))
        self.assertIn("⚠️", self.cb(u, "t:letter:1"))
        self.assertIn("⚠️", self.cb(u, "a:nonsense:1"))

    def test_diplomacy_letters_and_notifications(self):
        a, b, ca, cb = WarTest.neighbours(self)
        with tx(self.conn):
            self.conn.execute("UPDATE users SET bot_chat=1")
        self.cb(self.fresh(a), f"a:treaty:{cb}:pact")
        self.cb(self.fresh(b), f"a:treaty:{ca}:pact")
        self.cb(self.fresh(a), f"m:with:{cb}")
        self.assertIn(f"a:betray:{cb}", datas(self.last_edit()["reply_markup"]["inline_keyboard"]))
        self.cb(self.fresh(a), f"t:letter:{cb}")
        self.text(self.fresh(a), "Привет, сосед")
        out = notify.take(self.conn)
        self.assertEqual(out[0][0], b["tg_id"])
        self.assertIn("Привет, сосед", out[0][1])
        self.assertIn(f"t:letter:{ca}", datas(out[0][2]))
        self.assertEqual(notify.take(self.conn), [])
        # жалоба на письмо уходит модераторам
        self.cfg.admins = str(self.user("Модер")["tg_id"])
        with tx(self.conn):
            self.conn.execute("UPDATE users SET bot_chat=1")
        lid = self.conn.execute("SELECT id FROM letters").fetchone()[0]
        self.assertIn("Жалоба", self.cb(self.fresh(b), f"a:rep:letter:{lid}"))
        out = notify.take(self.conn)
        self.assertEqual(len(out), 1)
        self.assertIn(f"a:mod:letter:{lid}:ban", datas(out[0][2]))

    def test_posts_trials_and_moderation(self):
        a, o, v = self.user("Аня"), self.user("Офицер"), self.user("Вася")
        ca = self.found(a, "Север")
        for u in (o, v):
            game.join_country(self.conn, self.fresh(u), ca)
        with tx(self.conn):
            self.conn.execute("UPDATE users SET bot_chat=1")
        self.cb(self.fresh(v), "t:post")
        self.text(self.fresh(v), "Картошка спасёт мир")
        pid = self.conn.execute("SELECT id FROM posts").fetchone()[0]
        self.cb(self.fresh(a), f"a:like:{pid}")
        self.assertEqual(culture.posts(self.conn, current_day(self.conn))[0]["likes"], 1)
        game.set_role(self.conn, self.fresh(o), "soldier")
        self.cb(self.fresh(a), f"a:appoint:{o['id']}:1")
        self.assertEqual(self.fresh(o)["role"], "officer")
        self.cb(self.fresh(a), f"t:trial:{o['id']}")
        self.text(self.fresh(a), "проспал парад")
        out = notify.take(self.conn)
        self.assertEqual({x[0] for x in out}, {o["tg_id"], a["tg_id"], v["tg_id"]})
        tid = self.conn.execute("SELECT id FROM trials").fetchone()[0]
        self.cb(self.fresh(v), f"a:tv:{tid}:1")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM trial_votes").fetchone()[0], 1)
        # модератор банит автора плаката прямо из бота
        self.cfg.admins = str(a["tg_id"])
        self.cb(self.fresh(a), f"a:mod:post:{pid}:ban")
        self.assertEqual(self.fresh(v)["banned"], 1)
        self.assertIn("⚠️", self.cb(self.fresh(v), "m:main"))

    def test_crisis_aid_from_bot(self):
        a = self.user("Аня")
        ca = self.found(a, "Север")
        with tx(self.conn):
            self.conn.execute("INSERT INTO crises(kind,started_day,ends_day,target) VALUES('plague',1,5,30)")
            self.conn.execute("UPDATE countries SET gold=100 WHERE id=?", (ca,))
        self.cb(self.fresh(a), "m:main")
        self.assertIn("m:crisis", datas(self.last_edit()["reply_markup"]["inline_keyboard"]))
        self.assertIn("20", self.cb(self.fresh(a), "a:aid:20"))
        self.assertEqual(season.crisis_public(self.conn)["pool"], 20)

    def test_outbox_respects_bot_chat_and_expiry(self):
        a = self.user("Аня")
        self.assertFalse(notify.queue(self.conn, a["id"], "x"))
        with tx(self.conn):
            self.conn.execute("UPDATE users SET bot_chat=1")
        self.assertTrue(notify.queue(self.conn, a["id"], "x", [[{"text": "y", "callback_data": "m:main"}]]))
        with tx(self.conn):
            self.conn.execute("UPDATE outbox SET created_at=0")
        self.assertEqual(notify.take(self.conn), [])


if __name__ == "__main__":
    unittest.main()
