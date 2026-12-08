import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import competition_hub as hub
from zina import contest_join, db, vote_refs


class ContestJoinTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "contest.sqlite3")
        self.db_patch = patch.object(db, "DB_PATH", self.path)
        self.hub_patch = patch.object(hub, "DB_PATH", self.path)
        self.db_patch.start()
        self.hub_patch.start()
        await db.init_db()
        await hub.init_competition_db()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.hub_patch.stop()
        self.temp.cleanup()

    # ── أدوات ──
    def make_bot(self, *, member_status="member", photo=True):
        sent = iter(range(700, 900))

        async def member(chat_id, user_id):
            if user_id == 999:
                return SimpleNamespace(status="administrator", can_post_messages=True)
            return SimpleNamespace(status=member_status)

        photos = SimpleNamespace(photos=[[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="big")]] if photo else [])
        return SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(id=999, username="z3_3nbot")),
            get_chat_member=AsyncMock(side_effect=member),
            get_chat=AsyncMock(return_value=SimpleNamespace(id=-100200, type="channel", username="mych", bio="أحب الشعر", invite_link=None)),
            get_user_profile_photos=AsyncMock(return_value=photos),
            send_message=AsyncMock(side_effect=lambda *a, **k: SimpleNamespace(message_id=next(sent))),
            send_photo=AsyncMock(side_effect=lambda *a, **k: SimpleNamespace(message_id=next(sent))),
            copy_message=AsyncMock(side_effect=lambda **k: SimpleNamespace(message_id=next(sent))),
            edit_message_text=AsyncMock(), edit_message_reply_markup=AsyncMock(),
        )

    async def campaign(self, mode="like", status="active"):
        result = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,channel_id,discussion_chat_id,creator_id,vote_mode,status,"
            "announcement_chat_id,announcement_message_id,stars_choice,premium_choice,duration_mode,created_at,publish_target) "
            "VALUES(-100,-100200,-100,55,?,?,-100,9,0,0,'manual',1,'channel')", (mode, status),
        )
        return result.lastrowid

    def user(self, uid=7, name="سارة"):
        return SimpleNamespace(id=uid, is_bot=False, full_name=name, first_name=name, username=None, is_premium=False)

    def start(self, bot, payload, user=None):
        user = user or self.user()
        return SimpleNamespace(bot=bot, text=f"/start {payload}", chat=SimpleNamespace(id=user.id, type="private"),
                               from_user=user, answer=AsyncMock(), reply=AsyncMock())

    def query(self, bot, data, user=None):
        user = user or self.user()
        return SimpleNamespace(bot=bot, data=data, from_user=user, answer=AsyncMock(),
                               message=SimpleNamespace(chat=SimpleNamespace(id=user.id, type="private"), edit_text=AsyncMock()))

    @staticmethod
    def buttons(markup):
        return [b for row in markup.inline_keyboard for b in row]

    # ── 1) زر الاشتراك تحت الإعلان ──
    async def test_start_post_announcement_gets_join_button(self):
        cid = await self.campaign(status="draft")
        bot = self.make_bot()
        query = SimpleNamespace(bot=bot, from_user=SimpleNamespace(id=55), answer=AsyncMock(),
                                message=SimpleNamespace(chat=SimpleNamespace(id=-100, type="supergroup"),
                                                        edit_text=AsyncMock(), answer=AsyncMock()))
        await hub._start_campaign(query, await hub._campaign(cid))
        markup = bot.copy_message.await_args.kwargs["reply_markup"]
        self.assertEqual(self.buttons(markup)[0].text, "🙋 الاشتراك بالمسابقة")
        self.assertEqual(self.buttons(markup)[0].url, f"https://t.me/z3_3nbot?start=cj_{cid}")
        self.assertEqual((await hub._campaign(cid))["status"], "active")

    async def test_announcement_falls_back_without_button_if_copy_with_markup_fails(self):
        from aiogram.exceptions import TelegramBadRequest

        cid = await self.campaign(status="draft")
        bot = self.make_bot()
        calls = []

        async def copy(**kwargs):
            calls.append(kwargs)
            if "reply_markup" in kwargs:
                raise TelegramBadRequest(method=None, message="bad markup")
            return SimpleNamespace(message_id=1)
        bot.copy_message = AsyncMock(side_effect=copy)
        query = SimpleNamespace(bot=bot, from_user=SimpleNamespace(id=55), answer=AsyncMock(),
                                message=SimpleNamespace(chat=SimpleNamespace(id=-100, type="supergroup"),
                                                        edit_text=AsyncMock(), answer=AsyncMock()))
        await hub._start_campaign(query, await hub._campaign(cid))
        self.assertEqual(len(calls), 2)
        self.assertEqual((await hub._campaign(cid))["status"], "active")

    # ── 2) التسجيل ──
    async def test_join_requires_subscription_first(self):
        cid = await self.campaign()
        bot = self.make_bot(member_status="left")
        message = self.start(bot, f"cj_{cid}")
        await hub.competition_private_start(message)
        text = message.answer.await_args.args[0]
        self.assertIn("الاشتراك", text)
        data = [b.callback_data for b in self.buttons(message.answer.await_args.kwargs["reply_markup"])]
        self.assertIn(f"cj:check:{cid}", data)
        query = self.query(bot, f"cj:check:{cid}")
        await contest_join.join_callbacks(query)
        self.assertTrue(query.answer.await_args.kwargs.get("show_alert"))

    async def test_subscribed_member_is_asked_profile_or_name(self):
        cid = await self.campaign()
        bot = self.make_bot()
        message = self.start(bot, f"cj_{cid}")
        await hub.competition_private_start(message)
        data = [b.callback_data for b in self.buttons(message.answer.await_args.kwargs["reply_markup"])]
        self.assertEqual(data, [f"cj:profile:{cid}", f"cj:name:{cid}", f"cj:cancel:{cid}"])

    async def test_profile_publish_posts_photo_bio_and_name_with_like_button(self):
        cid = await self.campaign(mode="like")
        bot = self.make_bot()
        await contest_join.join_callbacks(self.query(bot, f"cj:profile:{cid}"))
        photo_call = bot.send_photo.await_args
        self.assertEqual(photo_call.args[:2], (-100200, "big"))
        caption = photo_call.kwargs["caption"]
        self.assertLess(caption.index("أحب الشعر"), caption.index("tg://user?id=7"))  # النبذة ثم الاسم تحت
        like = self.buttons(photo_call.kwargs["reply_markup"])[0]
        row = await db.one("SELECT id,user_id,status,channel_message_id FROM vote_candidates WHERE campaign_id=?", (cid,))
        self.assertEqual(row[1:3], (7, "active"))
        self.assertEqual(like.callback_data, f"comp:like_vote:{cid}:{row[0]}")
        # بطاقة المتسابق بأزرار النسخ
        card = bot.send_message.await_args_list[-1]
        self.assertEqual(card.args[0], 7)
        code = await vote_refs.code_for(cid, row[0])
        copy = {b.text: b.copy_text.text for b in self.buttons(card.kwargs["reply_markup"]) if b.copy_text}
        self.assertEqual(copy["📋 نسخ كود المتسابق"], f"cv_{code}")
        self.assertEqual(copy["🎡 نسخ أمر الروليت"], f"روليت متسابق cv_{code}")
        self.assertEqual(copy["🔗 نسخ رابط التصويت"], f"https://t.me/mych/{row[3]}")

    async def test_deserves_mode_has_no_button_and_one_registration_per_member(self):
        cid = await self.campaign(mode="deserves")
        bot = self.make_bot()
        await contest_join.join_callbacks(self.query(bot, f"cj:profile:{cid}"))
        self.assertIsNone(bot.send_photo.await_args.kwargs["reply_markup"])
        self.assertIn("هل يستحق سارة الفوز؟", bot.send_photo.await_args.kwargs["caption"])
        again = self.query(bot, f"cj:profile:{cid}")
        await contest_join.join_callbacks(again)
        self.assertEqual(bot.send_photo.await_count, 1)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_candidates WHERE campaign_id=?", (cid,)))[0], 1)

    async def test_name_option_publishes_text_only(self):
        cid = await self.campaign()
        bot = self.make_bot()
        await contest_join.join_callbacks(self.query(bot, f"cj:name:{cid}"))
        state = await hub._get_state(7, 7)
        self.assertEqual(state[0], contest_join.NAME_STATE)
        reply = SimpleNamespace(bot=bot, text="أبو نورة", caption=None, chat=SimpleNamespace(id=7, type="private"),
                                from_user=self.user(), reply=AsyncMock())
        await hub.competition_wizard_input(reply, state)
        bot.send_photo.assert_not_awaited()
        post = bot.send_message.await_args_list[0]
        self.assertEqual(post.args[:2], (-100200, "هل يستحق أبو نورة الفوز؟"))
        self.assertIsNone(await hub._get_state(7, 7))

    async def test_paused_or_ended_campaign_refuses_join(self):
        cid = await self.campaign(status="ended")
        message = self.start(self.make_bot(), f"cj_{cid}")
        await hub.competition_private_start(message)
        self.assertIn("انتهت", message.answer.await_args.args[0])

    # ── 4) روليت المتسابق ──
    async def registered(self, mode="like"):
        cid = await self.campaign(mode=mode)
        bot = self.make_bot()
        await contest_join.join_callbacks(self.query(bot, f"cj:profile:{cid}"))
        cand = (await db.one("SELECT id FROM vote_candidates WHERE campaign_id=?", (cid,)))[0]
        return cid, cand, await vote_refs.code_for(cid, cand), bot

    async def test_channel_roulette_needs_vote_then_enters(self):
        cid, cand, code, bot = await self.registered()
        post = SimpleNamespace(bot=bot, text=f"روليت متسابق cv_{code} 2", from_user=None,
                               chat=SimpleNamespace(id=-100777, type="channel"), delete=AsyncMock())
        await contest_join.roulette_channel_command(post)
        rid, winners, chat = await db.one("SELECT id,winners,chat_id FROM vote_roulettes")
        self.assertEqual((winners, chat), (2, -100777))
        post.delete.assert_awaited()
        voter = self.user(30, "علي")
        message = self.start(bot, f"vr_{rid}", voter)
        await hub.competition_private_start(message)
        self.assertIn("شرط دخول الروليت", message.answer.await_args.args[0])
        data = [b.callback_data for b in self.buttons(message.answer.await_args.kwargs["reply_markup"]) if b.callback_data]
        self.assertIn(f"comp:like_vote:{cid}:{cand}", data)
        self.assertIsNotNone(await db.one("SELECT 1 FROM vote_ref_visits WHERE candidate_id=? AND visitor_id=30", (cand,)))
        await db.execute("INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,created_at) VALUES(?,?,30,'like',1)", (cid, cand))
        query = self.query(bot, f"vr:join:{rid}", voter)
        await contest_join.roulette_join_callback(query)
        self.assertIn("دخلت روليت", query.message.edit_text.await_args.args[0])
        self.assertIsNotNone(await db.one("SELECT 1 FROM vote_roulette_entries WHERE roulette_id=? AND user_id=30", (rid,)))

    async def test_contestant_cannot_enter_own_roulette_and_strangers_cannot_create_in_group(self):
        cid, cand, code, bot = await self.registered()
        stranger = SimpleNamespace(bot=bot, text=f"روليت cv_{code}", from_user=self.user(44, "غريب"),
                                   chat=SimpleNamespace(id=-100555, type="supergroup"), reply=AsyncMock(), delete=AsyncMock())
        with patch("zina.roulette_refs.can_manage", new=AsyncMock(return_value=False)):
            await contest_join.roulette_group_command(stranger)
        self.assertIn("لصاحب الكود", stranger.reply.await_args.args[0])
        owner = SimpleNamespace(bot=bot, text=f"روليت cv_{code}", from_user=self.user(),
                                chat=SimpleNamespace(id=-100555, type="supergroup"), reply=AsyncMock(), delete=AsyncMock())
        with patch("zina.roulette_refs.can_manage", new=AsyncMock(return_value=False)):
            await contest_join.roulette_group_command(owner)
        rid = (await db.one("SELECT id FROM vote_roulettes"))[0]
        message = self.start(bot, f"vr_{rid}")
        await hub.competition_private_start(message)
        self.assertIn("روليتك أنت", message.answer.await_args.args[0])

    async def test_roulette_draws_on_campaign_end_only_from_standing_votes(self):
        cid, cand, code, bot = await self.registered()
        rid, _ = await contest_join.create_roulette(bot, -100777, code, 7, winners=5)
        for uid in (30, 31, 32):
            await db.execute("INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,created_at) VALUES(?,?,?,'like',1)", (cid, cand, uid))
            await contest_join.roulette_join_callback(self.query(bot, f"vr:join:{rid}", self.user(uid, f"u{uid}")))
        # 31 سحب صوته بعد ما دخل → يطلع من السحب
        await db.execute("DELETE FROM vote_campaign_votes WHERE user_id=31")
        self.assertTrue(await hub._finish_campaign(bot, cid, "manual"))
        self.assertEqual((await db.one("SELECT status FROM vote_roulettes WHERE id=?", (rid,)))[0], "ended")
        results = [c for c in bot.send_message.await_args_list if "سحب روليت المتسابق" in str(c.args[1:2])]
        self.assertEqual({c.args[0] for c in results}, {-100777, 7})
        text = results[0].args[1]
        self.assertIn("المؤهلين للسحب: 2", text)
        self.assertIn("tg://user?id=30", text)
        self.assertNotIn("tg://user?id=31", text)
        late = self.start(bot, f"vr_{rid}", self.user(40))
        await hub.competition_private_start(late)
        self.assertIn("انتهى", late.answer.await_args.args[0])

    def test_roulette_regex(self):
        self.assertEqual(contest_join.ROULETTE_RE.match(".روليت متسابق cv_ab12cd34 3").groups(), ("ab12cd34", "3"))
        self.assertEqual(contest_join.ROULETTE_RE.match("روليت ab12cd34").groups(), ("ab12cd34", None))
        self.assertIsNone(contest_join.ROULETTE_RE.match("روليت المتسابقين"))
        self.assertIsNone(contest_join.ROULETTE_RE.match("روليت خارجي مسابقة"))


if __name__ == "__main__":
    unittest.main()
