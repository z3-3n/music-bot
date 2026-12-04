import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import competition_hub as hub
from zina import db, vote_refs


class ContestantRouletteLinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "refs.sqlite3")
        self.patches = [patch.object(db, "DB_PATH", self.path), patch.object(hub, "DB_PATH", self.path)]
        for p in self.patches:
            p.start()
        await db.init_db()
        await hub.init_competition_db()
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,premium_choice,duration_mode,created_at,"
            "channel_id,discussion_chat_id,publish_target) VALUES(-100,1,'like','active',0,'manual',1,-1009,-1005,'channel')"
        )
        self.cid = campaign.lastrowid
        self.sara = (await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,created_at,status) VALUES(?,?,11,1,'active')",
            (self.cid, "سارة"))).lastrowid
        self.noor = (await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,created_at,status) VALUES(?,?,12,1,'active')",
            (self.cid, "نور"))).lastrowid
        await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,created_at,status) VALUES(?,?,1,'pending')", (self.cid, "مسودة"))

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.temp.cleanup()

    def _bot(self):
        return SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(username="z3_3nbot")),
            get_chat=AsyncMock(return_value=SimpleNamespace(username="P3_3g")),
            send_message=AsyncMock(),
        )

    def _start(self, bot, payload, user_id=50, name="خالد"):
        return SimpleNamespace(
            bot=bot, text=f"/start {payload}", chat=SimpleNamespace(id=user_id, type="private"),
            from_user=SimpleNamespace(id=user_id, is_bot=False, full_name=name, username=None), answer=AsyncMock(),
        )

    async def test_each_published_contestant_gets_a_stable_unique_link(self):
        items = await vote_refs.candidate_links(self.cid)
        self.assertEqual([name for _cid, name, _code in items], ["سارة", "نور"])
        self.assertNotEqual(items[0][2], items[1][2])
        self.assertEqual(await vote_refs.candidate_links(self.cid), items)  # same codes next time
        text = vote_refs.links_text(self.cid, "z3_3nbot", items)
        self.assertIn(f"https://t.me/z3_3nbot?start=cv_{items[0][2]}", text)

    async def test_visitor_from_roulette_is_counted_for_that_contestant_and_sent_to_vote(self):
        code = await vote_refs.code_for(self.cid, self.sara)
        bot = self._bot()
        start = self._start(bot, f"cv_{code}")
        await hub.competition_private_start(start)
        self.assertEqual(
            await db.one("SELECT campaign_id,candidate_id,visitor_name,is_new FROM vote_ref_visits WHERE visitor_id=50"),
            (self.cid, self.sara, "خالد", 1),
        )
        text = start.answer.await_args.args[0]
        self.assertIn("سارة", text)
        markup = start.answer.await_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, f"comp:like_vote:{self.cid}:{self.sara}")
        self.assertEqual(markup.inline_keyboard[1][0].url, "https://t.me/P3_3g/11")
        # coming again does not double count
        again = self._start(bot, f"cv_{code}")
        await hub.competition_private_start(again)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_ref_visits"))[0], 1)
        self.assertIn("محسوب من قبل", again.answer.await_args.args[0])

    async def test_stats_show_who_entered_and_who_actually_voted_by_name(self):
        sara_code = await vote_refs.code_for(self.cid, self.sara)
        noor_code = await vote_refs.code_for(self.cid, self.noor)
        bot = self._bot()
        for uid, name, code in ((50, "خالد", sara_code), (51, "منى", sara_code), (52, "فهد", noor_code)):
            await hub.competition_private_start(self._start(bot, f"cv_{code}", uid, name))
        # خالد voted for سارة, فهد voted for سارة (not for نور whose link he used)
        for uid, cand in ((50, self.sara), (52, self.sara)):
            await db.execute(
                "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,is_premium,weight,created_at) "
                "VALUES(?,?,?,'like',0,1,1)", (self.cid, cand, uid))
        rows = {row["name"]: row for row in await vote_refs.stats(self.cid)}
        self.assertEqual((rows["سارة"]["visits"], rows["سارة"]["voted"]), (2, 1))
        self.assertEqual([n for _u, n in rows["سارة"]["voters"]], ["خالد"])
        self.assertEqual((rows["نور"]["visits"], rows["نور"]["voted"]), (1, 0))
        text = vote_refs.stats_text(self.cid, await vote_refs.stats(self.cid))
        self.assertIn("سارة", text)
        self.assertIn("دخلوا من رابطه: 2", text)
        self.assertIn("صوّتوا له منهم: 1", text)
        self.assertIn("خالد", text)
        self.assertIn("مجموع الداخلين من الروليت: 3", text)
        summary = await hub._final_summary(self.cid)
        self.assertIn("من الروليت", summary)
        self.assertIn("سارة: دخل 2، صوّت 1", summary)

    async def test_invalid_or_ended_links_are_not_counted(self):
        bot = self._bot()
        bad = self._start(bot, "cv_zzzz")
        await hub.competition_private_start(bad)
        self.assertIn("غير صالح", bad.answer.await_args.args[0])
        code = await vote_refs.code_for(self.cid, self.sara)
        await db.execute("UPDATE vote_campaigns SET status='ended' WHERE id=?", (self.cid,))
        ended = self._start(bot, f"cv_{code}")
        await hub.competition_private_start(ended)
        self.assertIn("انتهت", ended.answer.await_args.args[0])
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_ref_visits"))[0], 0)

    async def test_control_panel_has_roulette_buttons_and_links_go_to_private(self):
        buttons = [b.callback_data for row in hub._candidate_control_keyboard(self.cid).inline_keyboard for b in row]
        self.assertIn(f"comp:rlinks:{self.cid}", buttons)
        self.assertIn(f"comp:rstats:{self.cid}", buttons)
        bot = self._bot()
        query = SimpleNamespace(
            id="q", data=f"comp:rlinks:{self.cid}", bot=bot, from_user=SimpleNamespace(id=1),
            answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock(), chat=SimpleNamespace(id=-100, type="supergroup")),
        )
        with patch.object(hub, "_authorized", AsyncMock(return_value=True)):
            await hub.competition_callbacks(query)
        self.assertEqual(bot.send_message.await_args.args[0], 1)
        self.assertIn("?start=cv_", bot.send_message.await_args.args[1])
        self.assertIn("أرسلت لك الروابط", query.answer.await_args.args[0])

    async def test_group_command_shows_roulette_stats_for_authorized_only(self):
        bot = self._bot()
        msg = SimpleNamespace(
            bot=bot, text="احصائيات الروليت", chat=SimpleNamespace(id=-100, type="supergroup"),
            from_user=SimpleNamespace(id=1), reply=AsyncMock(),
        )
        with patch.object(hub, "_authorized", AsyncMock(return_value=True)):
            await hub.contestant_roulette_command(msg)
        self.assertIn("إحصائيات الروليت", msg.reply.await_args.args[0])
        denied = SimpleNamespace(**{**vars(msg), "reply": AsyncMock()})
        with patch.object(hub, "_authorized", AsyncMock(return_value=False)):
            await hub.contestant_roulette_command(denied)
        self.assertIn("المخولين", denied.reply.await_args.args[0])
