import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.dispatcher.event.bases import SkipHandler

from zina import competition_hub as hub
from zina import db
from zina import roulette_refs as rr


def _bot():
    sent = iter(range(700, 800))
    return SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(id=999, username="z3_3nbot")),
        send_message=AsyncMock(side_effect=lambda *a, **k: SimpleNamespace(message_id=next(sent))),
        edit_message_text=AsyncMock(),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member")),
    )


def _start(bot, user_id, payload, name="لاعب"):
    return SimpleNamespace(
        bot=bot, text=f"/start {payload}".strip(), chat=SimpleNamespace(id=user_id, type="private"),
        from_user=SimpleNamespace(id=user_id, is_bot=False, full_name=name, username=None), answer=AsyncMock(),
    )


class ExternalRouletteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        path = str(Path(self.temp.name) / "rr.sqlite3")
        self.patches = [patch.object(db, "DB_PATH", path), patch.object(hub, "DB_PATH", path)]
        for item in self.patches:
            item.start()
        await db.init_db()
        await hub.init_competition_db()

    async def asyncTearDown(self):
        for item in self.patches:
            item.stop()
        self.temp.cleanup()

    async def _join(self, bot, roulette_id, user_id, name):
        message = _start(bot, user_id, f"rj_{roulette_id}", name)
        await hub.competition_private_start(message)
        text = message.answer.await_args.args[0]
        return re.search(r"start=r_([0-9a-f]{8})", text).group(1), text

    async def test_group_post_has_participation_button_that_opens_bot_start(self):
        bot = _bot()
        roulette_id = await rr.create_roulette(bot, -100, 1, "جائزة")
        markup = bot.send_message.await_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].url, f"https://t.me/z3_3nbot?start=rj_{roulette_id}")
        self.assertIn("Start", bot.send_message.await_args.args[1])

    async def test_join_through_start_gives_unique_link_and_updates_counter(self):
        bot = _bot()
        roulette_id = await rr.create_roulette(bot, -100, 1)
        code_a, text = await self._join(bot, roulette_id, 10, "سارة")
        self.assertIn("تم تسجيلك", text)
        code_b, _ = await self._join(bot, roulette_id, 11, "علي")
        self.assertNotEqual(code_a, code_b)
        again, text = await self._join(bot, roulette_id, 10, "سارة")
        self.assertEqual(again, code_a)
        self.assertIn("مسجل من قبل", text)
        self.assertIn("المشاركون: 2", bot.edit_message_text.await_args.kwargs["text"])
        self.assertIsNotNone(await db.one("SELECT 1 FROM bot_starters WHERE user_id=10"))

    async def test_visitors_through_link_are_counted_once_per_contestant_and_reported(self):
        bot = _bot()
        roulette_id = await rr.create_roulette(bot, -100, 1)
        code_a, _ = await self._join(bot, roulette_id, 10, "سارة")
        code_b, _ = await self._join(bot, roulette_id, 11, "علي")
        for visitor, code in ((20, code_a), (21, code_a), (22, code_b)):
            with self.assertRaises(SkipHandler):  # welcome still shows after counting
                await hub.competition_private_start(_start(bot, visitor, f"r_{code}"))
        # same visitor again / through another link: not counted twice
        repeat = _start(bot, 20, f"r_{code_b}")
        with self.assertRaises(SkipHandler):
            await hub.competition_private_start(repeat)
        self.assertIn("محسوب من قبل", repeat.answer.await_args.args[0])
        # contestant opening their own link is ignored
        with self.assertRaises(SkipHandler):
            await hub.competition_private_start(_start(bot, 10, f"r_{code_a}"))

        rows = await db.all_rows("SELECT participant_id,COUNT(*),SUM(is_new) FROM ref_visits GROUP BY participant_id ORDER BY participant_id")
        self.assertEqual(rows, [(10, 2, 2), (11, 1, 1)])
        report = await rr.standings_text(roulette_id)
        self.assertLess(report.index("سارة"), report.index("علي"))
        self.assertIn("سارة</a> — 2 داخل عبر رابطه", report)
        self.assertIn("مجموع الداخلين عبر الروابط: 3", report)

    async def test_existing_bot_user_is_counted_but_not_as_new(self):
        bot = _bot()
        roulette_id = await rr.create_roulette(bot, -100, 1)
        code, _ = await self._join(bot, roulette_id, 10, "سارة")
        await hub.remember_bot_starter(30)
        with self.assertRaises(SkipHandler):
            await hub.competition_private_start(_start(bot, 30, f"r_{code}"))
        self.assertEqual(await db.one("SELECT is_new FROM ref_visits WHERE visitor_id=30"), (0,))

    async def test_finish_stops_counting_and_buttons_are_admin_only(self):
        bot = _bot()
        roulette_id = await rr.create_roulette(bot, -100, 1)
        code, _ = await self._join(bot, roulette_id, 10, "سارة")
        query = SimpleNamespace(data=f"rr:end:{roulette_id}", bot=bot, from_user=SimpleNamespace(id=50), answer=AsyncMock())
        with patch.object(rr, "power", new=AsyncMock(return_value=0)):
            await rr.roulette_callbacks(query)
        query.answer.assert_awaited_with("هذا الزر للمشرفين فقط.", show_alert=True)
        with patch.object(rr, "power", new=AsyncMock(return_value=300)):
            await rr.roulette_callbacks(query)
        self.assertEqual((await db.one("SELECT status FROM ref_roulettes WHERE id=?", (roulette_id,)))[0], "ended")
        late = _start(bot, 40, f"r_{code}")
        with self.assertRaises(SkipHandler):
            await hub.competition_private_start(late)
        self.assertIn("انتهى", late.answer.await_args.args[0])
        self.assertIsNone(await db.one("SELECT 1 FROM ref_visits WHERE visitor_id=40"))

    def test_create_command_pattern(self):
        self.assertTrue(rr.CREATE_RE.match("روليت خارجي"))
        self.assertTrue(rr.CREATE_RE.match(".روليت خارجي جائزة 100 ريال"))
        self.assertFalse(rr.CREATE_RE.match(".روليت"))

    def test_draw_menu_has_external_roulette_button(self):
        callbacks = [b.callback_data for row in hub._draw_keyboard(55).inline_keyboard for b in row]
        self.assertIn("comp:owner:55:draw:roulette", callbacks)


if __name__ == "__main__":
    unittest.main()
