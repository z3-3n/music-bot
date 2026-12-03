import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import (
    Chat,
    MessageReactionCountUpdated,
    ReactionCount,
    ReactionTypePaid,
)

from zina import competition_hub as hub
from zina import db


class CompetitionHubTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "competition.sqlite3")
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

    async def test_numeric_answer_bypasses_interrupted_competition_wizard_state(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=55, is_bot=False),
            chat=SimpleNamespace(id=-100123, type="supergroup"),
            text="2",
        )
        with (
            patch.object(hub, "one", new=AsyncMock(return_value=(1,))),
            patch.object(hub, "_get_state", new=AsyncMock(return_value=("campaign_ad", {}))) as get_state,
        ):
            matched = await hub.CompetitionInputFilter()(message)
        self.assertFalse(matched)
        get_state.assert_not_awaited()

    def test_hub_has_real_section_callbacks(self):
        keyboard = hub.main_keyboard(55)
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(callbacks, ["comp:owner:55:section:votes", "comp:owner:55:section:questions", "comp:owner:55:section:draw"])

    async def test_competition_entry_buttons_reject_non_author_even_if_manager(self):
        query = SimpleNamespace(
            data="comp:owner:55:section:votes",
            from_user=SimpleNamespace(id=99),
            answer=AsyncMock(),
            message=SimpleNamespace(chat=SimpleNamespace(id=-100, type="supergroup")),
        )
        await hub.competition_callbacks(query)
        query.answer.assert_awaited_once_with(
            "هذه الأزرار تخص صاحب الأمر الذي فتح القائمة.", show_alert=True
        )

    def test_competition_setup_links_embed_the_command_author(self):
        buttons = hub._question_keyboard("zeena_bot", -100123, 55).inline_keyboard
        self.assertIn("contest_manual_-100123_55", buttons[0][0].url)
        self.assertIn("contest_ai_-100123_55", buttons[1][0].url)

    async def test_campaign_management_controls_belong_only_to_the_creator(self):
        campaign = {"creator_id": 55, "control_chat_id": -100, "channel_id": -200}
        bot = SimpleNamespace(get_chat_member=AsyncMock())
        self.assertTrue(await hub._authorized(bot, campaign, 55))
        self.assertFalse(await hub._authorized(bot, campaign, 99))
        bot.get_chat_member.assert_not_awaited()

    def test_deserving_phrase_matches_inside_arabic_sentence_with_diacritics(self):
        self.assertTrue(hub.contains_deserving_phrase("أعتقد أنه يَسْتَحِق الفوز فعلًا"))
        self.assertTrue(hub.contains_deserving_phrase("هي تستحق الجائزة"))
        self.assertFalse(hub.contains_deserving_phrase("استحقاق الجائزة مهم"))
        self.assertFalse(hub.contains_deserving_phrase("يستحقون"))

    def test_vote_weight_counts_premium_and_stars_without_claiming_star_identity(self):
        self.assertEqual(hub.calculate_candidate_total(3, 2, 4, True, True, 5), 27)
        self.assertEqual(hub.calculate_candidate_total(3, 2, 4, False, False, 5), 5)

    def test_long_report_is_split_without_dropping_statistics(self):
        text = "\n\n".join(f"متسابق {index} بيانات مفصلة" for index in range(100))
        chunks = hub._split_report(text, limit=180)
        self.assertTrue(all(len(chunk) <= 180 for chunk in chunks))
        self.assertEqual("\n\n".join(chunks), text)

    def test_membership_status_understands_restricted_and_left_members(self):
        self.assertTrue(hub.is_member_status("member"))
        self.assertTrue(hub.is_member_status("restricted", True))
        self.assertFalse(hub.is_member_status("restricted", False))
        self.assertFalse(hub.is_member_status("left"))
        self.assertFalse(hub.is_member_status("kicked"))

    async def test_durable_schema_enforces_one_like_choice_per_voter_but_allows_deserves_per_candidate(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,created_at,status) VALUES(-100,1,'like',1,'active')"
        )
        campaign_id = campaign.lastrowid
        first = await db.execute("INSERT INTO vote_candidates(campaign_id,display_name,created_at) VALUES(?,?,1)", (campaign_id, "أ"))
        second = await db.execute("INSERT INTO vote_candidates(campaign_id,display_name,created_at) VALUES(?,?,1)", (campaign_id, "ب"))
        await db.execute(
            "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,created_at) VALUES(?,?,10,'like',1)",
            (campaign_id, first.lastrowid),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            await db.execute(
                "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,created_at) VALUES(?,?,10,'like',1)",
                (campaign_id, second.lastrowid),
            )
        await db.execute("DELETE FROM vote_campaign_votes WHERE campaign_id=?", (campaign_id,))
        await db.execute("UPDATE vote_campaigns SET vote_mode='deserves' WHERE id=?", (campaign_id,))
        await db.execute(
            "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,created_at) VALUES(?,?,10,'deserves',1)",
            (campaign_id, first.lastrowid),
        )
        await db.execute(
            "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,created_at) VALUES(?,?,10,'deserves',1)",
            (campaign_id, second.lastrowid),
        )
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_campaign_votes WHERE campaign_id=?", (campaign_id,)))[0], 2)

    async def test_like_vote_is_durable_and_can_be_retracted_without_duplicate_counting(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,stars_choice,premium_choice,duration_mode,created_at) "
            "VALUES(-100,1,'like','active',0,0,'manual',1)"
        )
        candidate = await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,created_at) VALUES(?,?,77,1)",
            (campaign.lastrowid, "المتسابق"),
        )
        bot = SimpleNamespace(edit_message_reply_markup=AsyncMock())
        query = SimpleNamespace(
            bot=bot,
            from_user=SimpleNamespace(id=42, is_premium=False),
            answer=AsyncMock(),
        )
        await hub._record_like_vote(query, campaign.lastrowid, candidate.lastrowid)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_campaign_votes WHERE campaign_id=?", (campaign.lastrowid,)))[0], 1)
        await hub._record_like_vote(query, campaign.lastrowid, candidate.lastrowid)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_campaign_votes WHERE campaign_id=?", (campaign.lastrowid,)))[0], 0)
        self.assertEqual(
            dict(await db.all_rows("SELECT event_type,COUNT(*) FROM vote_campaign_events WHERE campaign_id=? GROUP BY event_type", (campaign.lastrowid,))),
            {"vote_added": 1, "vote_retracted": 1},
        )
        self.assertEqual(query.answer.await_count, 2)

    async def test_native_paid_reaction_update_records_latest_telegram_counter(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,channel_id,creator_id,vote_mode,status,stars_choice,votes_per_star,premium_choice,duration_mode,created_at) "
            "VALUES(-100,-100100,1,'like','active',1,3,0,'manual',1)"
        )
        candidate = await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,created_at) VALUES(?,?,55,1)",
            (campaign.lastrowid, "المرشح"),
        )
        update = MessageReactionCountUpdated(
            chat=Chat(id=-100100, type="channel"), message_id=55, date=10,
            reactions=[ReactionCount(type=ReactionTypePaid(), total_count=7)],
        )
        await hub.record_paid_star_aggregate(update)
        self.assertEqual((await db.one("SELECT stars_count FROM vote_candidate_stars WHERE candidate_id=?", (candidate.lastrowid,)))[0], 7)

    async def test_native_star_counter_is_frozen_and_multiplier_applied_at_end(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,stars_choice,votes_per_star,premium_choice,duration_mode,created_at) "
            "VALUES(-100,1,'like','active',1,4,0,'manual',1)"
        )
        candidate = await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,created_at) VALUES(?,?,77,1)",
            (campaign.lastrowid, "المرشح"),
        )
        await db.execute("INSERT INTO vote_candidate_stars(candidate_id,stars_count,updated_at) VALUES(?,?,1)", (candidate.lastrowid, 3))
        active_campaign = await hub._campaign(campaign.lastrowid)
        _, _, count, _, live_score = await hub._candidate_tally(active_campaign, candidate.lastrowid)
        self.assertEqual((count, live_score), (3, 0))

        bot = SimpleNamespace(edit_message_reply_markup=AsyncMock(), send_message=AsyncMock())
        await hub._finish_campaign(bot, campaign.lastrowid, "manual")
        self.assertEqual((await db.one("SELECT final_count FROM vote_candidate_stars WHERE candidate_id=?", (candidate.lastrowid,)))[0], 3)
        final_text = bot.send_message.await_args_list[0].args[1]
        self.assertIn("3 × 4 = 12 صوتاً", final_text)
        self.assertIn("الإجمالي النهائي: 12", final_text)

    async def test_final_report_orders_native_stars_and_like_scores(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,stars_choice,votes_per_star,premium_choice,duration_mode,created_at) "
            "VALUES(-100,1,'like','active',1,4,0,'manual',1)"
        )
        first = await db.execute("INSERT INTO vote_candidates(campaign_id,display_name,created_at) VALUES(?,?,1)", (campaign.lastrowid, "بالنجوم"))
        second = await db.execute("INSERT INTO vote_candidates(campaign_id,display_name,created_at) VALUES(?,?,1)", (campaign.lastrowid, "باللايكي"))
        await db.execute("INSERT INTO vote_candidate_stars(candidate_id,stars_count,updated_at) VALUES(?,?,1)", (first.lastrowid, 3))
        for voter_id in range(10, 18):
            await db.execute(
                "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,is_premium,weight,created_at) VALUES(?,?,?,'like',0,1,1)",
                (campaign.lastrowid, second.lastrowid, voter_id),
            )
        bot = SimpleNamespace(edit_message_reply_markup=AsyncMock(), send_message=AsyncMock())
        await hub._finish_campaign(bot, campaign.lastrowid, "manual")
        report = "\n".join(call.args[1] for call in bot.send_message.await_args_list)
        self.assertLess(report.index("بالنجوم"), report.index("باللايكي"))
        self.assertIn("3 × 4 = 12 صوتاً", report)
        self.assertIn("المتصدر", report)
        self.assertNotIn("|", report)

    async def test_final_message_puts_winner_first_then_names_then_vote_counts(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,stars_choice,votes_per_star,premium_choice,duration_mode,created_at) "
            "VALUES(-100,1,'deserves','active',0,1,0,'manual',1)"
        )
        cid = campaign.lastrowid
        low = await db.execute("INSERT INTO vote_candidates(campaign_id,display_name,created_at) VALUES(?,?,1)", (cid, "خالد"))
        high = await db.execute("INSERT INTO vote_candidates(campaign_id,display_name,created_at) VALUES(?,?,1)", (cid, "نورة"))
        for voter, cand in ((10, high.lastrowid), (11, high.lastrowid), (12, low.lastrowid)):
            await db.execute(
                "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,is_premium,weight,created_at) VALUES(?,?,?,'deserves',0,1,1)",
                (cid, cand, voter),
            )
            await hub._log_event(cid, cand, voter, "vote_added", "deserves", 1)
        await hub._log_event(cid, low.lastrowid, 10, "duplicate", "deserves", 0)
        await hub._log_event(cid, low.lastrowid, 13, "rejected_membership", "deserves", 0)
        bot = SimpleNamespace(edit_message_reply_markup=AsyncMock(), send_message=AsyncMock())
        await hub._finish_campaign(bot, cid, "manual")
        text = bot.send_message.await_args_list[0].args[1]
        self.assertIn("إنهاء يدوي", text)
        self.assertNotIn("(manual)", text)
        self.assertLess(text.index("الفائز:"), text.index("الترتيب بالأسماء"))
        self.assertIn("<b>نورة</b> — 2 صوت", text)
        section = text[text.index("الترتيب بالأسماء"):]
        self.assertLess(section.index("نورة"), section.index("خالد"))
        self.assertIn("✅ أصوات محتسبة: 3", text)
        self.assertIn("❌ أصوات مرفوضة أو مكررة: 2", text)
        self.assertIn("👥 المصوتون: 3", text)
        markup = bot.send_message.await_args_list[-1].kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, "ct:purge:-100")

    async def test_purge_drafts_removes_unstarted_vote_campaigns_only(self):
        from zina import contests

        await contests.init_contests_db()
        draft = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,created_at) VALUES(-100,1,'like','draft',1)"
        )
        live = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,created_at) VALUES(-100,1,'like','active',1)"
        )
        result = await contests.purge_contest_drafts(-100)
        self.assertEqual(result["votes"], 1)
        self.assertIsNone(await db.one("SELECT 1 FROM vote_campaigns WHERE id=?", (draft.lastrowid,)))
        self.assertIsNotNone(await db.one("SELECT 1 FROM vote_campaigns WHERE id=?", (live.lastrowid,)))

    def test_deserving_phrase_accepts_all_forms_user_listed(self):
        for text in ("يستحق", "استحق", "أستحق", "تستحق", "مستحق", "مستحقة والله"):
            self.assertTrue(hub.contains_deserving_phrase(text), text)

    async def _deserves_campaign(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,premium_choice,duration_mode,created_at) "
            "VALUES(-100,1,'deserves','active',0,'manual',1)"
        )
        candidate = await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,created_at) VALUES(?,?,1)",
            (campaign.lastrowid, "ريم"),
        )
        return campaign.lastrowid, candidate.lastrowid

    def _vote_message(self, bot, user_id=10):
        return SimpleNamespace(
            bot=bot, chat=SimpleNamespace(id=-100, type="supergroup"),
            from_user=SimpleNamespace(id=user_id, is_bot=False, is_premium=False, full_name="سالم"),
            delete=AsyncMock(), reply=AsyncMock(),
        )

    async def test_deserving_vote_from_user_without_start_is_queued_then_counted_on_start(self):
        from aiogram.exceptions import TelegramForbiddenError

        campaign_id, candidate_id = await self._deserves_campaign()
        bot = SimpleNamespace(
            send_chat_action=AsyncMock(side_effect=TelegramForbiddenError(method=None, message="forbidden")),
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=321)),
            get_me=AsyncMock(return_value=SimpleNamespace(username="z3_3nbot")),
            delete_message=AsyncMock(),
        )
        message = self._vote_message(bot)
        with patch.object(hub, "_spawn", side_effect=lambda coro: coro.close()):
            await hub._record_deserving_vote(message, campaign_id, candidate_id)

        message.delete.assert_awaited_once()
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_campaign_votes"))[0], 0)
        self.assertEqual(
            await db.one("SELECT chat_id,notice_message_id FROM vote_pending_starts WHERE user_id=10"), (-100, 321)
        )
        notice_markup = bot.send_message.await_args.kwargs["reply_markup"]
        self.assertEqual(notice_markup.inline_keyboard[0][0].url, "https://t.me/z3_3nbot?start=vote")

        start = SimpleNamespace(
            bot=bot, text="/start vote", chat=SimpleNamespace(id=10, type="private"),
            from_user=SimpleNamespace(id=10, is_bot=False), answer=AsyncMock(),
        )
        await hub.competition_private_start(start)
        self.assertEqual(
            await db.one("SELECT candidate_id,user_id FROM vote_campaign_votes"), (candidate_id, 10)
        )
        self.assertIsNone(await db.one("SELECT 1 FROM vote_pending_starts"))
        bot.delete_message.assert_awaited_with(-100, 321)
        self.assertIn("تم احتساب صوتك لـ <b>ريم</b>", start.answer.await_args.args[0])
        self.assertIsNotNone(await db.one("SELECT 1 FROM bot_starters WHERE user_id=10"))

    async def test_deserving_vote_from_started_user_is_counted_and_message_deleted(self):
        campaign_id, candidate_id = await self._deserves_campaign()
        bot = SimpleNamespace(send_chat_action=AsyncMock(), send_message=AsyncMock())
        message = self._vote_message(bot, user_id=11)
        await hub._record_deserving_vote(message, campaign_id, candidate_id)
        message.delete.assert_awaited_once()
        message.reply.assert_not_awaited()
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_campaign_votes WHERE user_id=11"))[0], 1)
        self.assertEqual(bot.send_message.await_args.args[0], 11)
        self.assertIn("تم احتساب صوتك", bot.send_message.await_args.args[1])
        # writing it again does not double count
        await hub._record_deserving_vote(self._vote_message(bot, user_id=11), campaign_id, candidate_id)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_campaign_votes WHERE user_id=11"))[0], 1)
        self.assertIn("مسجل من قبل", bot.send_message.await_args.args[1])

    async def test_plain_start_continues_to_normal_welcome(self):
        from aiogram.dispatcher.event.bases import SkipHandler

        start = SimpleNamespace(
            bot=SimpleNamespace(), text="/start", chat=SimpleNamespace(id=12, type="private"),
            from_user=SimpleNamespace(id=12, is_bot=False), answer=AsyncMock(),
        )
        with self.assertRaises(SkipHandler):
            await hub.competition_private_start(start)
        start.answer.assert_not_awaited()

    async def test_dispatcher_passes_plain_start_to_next_router(self):
        from datetime import datetime

        from aiogram import Bot, Dispatcher, Router
        from aiogram.filters import CommandStart
        from aiogram.types import Chat as TgChat, Message as TgMessage, Update, User

        welcome = Router()
        seen = []

        @welcome.message(CommandStart())
        async def _welcome(message):
            seen.append(message.text)

        dispatcher = Dispatcher()
        hub.router._parent_router = None
        try:
            dispatcher.include_router(hub.router)
            dispatcher.include_router(welcome)
            bot = Bot("123:abc")
            update = Update(update_id=1, message=TgMessage(
                message_id=1, date=datetime.now(), chat=TgChat(id=5, type="private"),
                from_user=User(id=5, is_bot=False, first_name="a"), text="/start",
            ))
            await dispatcher.feed_update(bot, update)
            await bot.session.close()
        finally:
            hub.router._parent_router = None
        self.assertEqual(seen, ["/start"])

    def test_parse_channel_reference_accepts_username_link_id_and_forward(self):
        msg = lambda text: SimpleNamespace(text=text, caption=None, forward_origin=None, forward_from_chat=None)
        self.assertEqual(hub.parse_channel_reference(msg("@MyChannel")), "@MyChannel")
        self.assertEqual(hub.parse_channel_reference(msg("https://t.me/MyChannel")), "@MyChannel")
        self.assertEqual(hub.parse_channel_reference(msg("t.me/MyChannel/55")), "@MyChannel")
        self.assertEqual(hub.parse_channel_reference(msg("https://t.me/c/123456/7")), -100123456)
        self.assertEqual(hub.parse_channel_reference(msg("-1001234567")), -1001234567)
        self.assertIsNone(hub.parse_channel_reference(msg("https://t.me/+AbCdEf")))
        forwarded = SimpleNamespace(text=None, caption=None, forward_from_chat=None,
                                    forward_origin=SimpleNamespace(chat=SimpleNamespace(id=-1009, type="channel")))
        self.assertEqual(hub.parse_channel_reference(forwarded), -1009)

    def _admin_bot(self, *, bot_status="administrator", user_status="creator", can_post=True, linked=None):
        async def member(chat_id, user_id):
            if user_id == 999:
                return SimpleNamespace(status=bot_status, can_post_messages=can_post)
            return SimpleNamespace(status=user_status)
        sent = iter(range(500, 600))
        return SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(id=999, username="z3_3nbot")),
            get_chat_member=AsyncMock(side_effect=member),
            get_chat=AsyncMock(return_value=SimpleNamespace(id=-100200, type="channel", title="قناتي", linked_chat_id=linked)),
            send_message=AsyncMock(side_effect=lambda *a, **k: SimpleNamespace(message_id=next(sent))),
            copy_message=AsyncMock(side_effect=lambda **k: SimpleNamespace(message_id=next(sent))),
            edit_message_reply_markup=AsyncMock(),
        )

    async def _ready_campaign(self, mode="like"):
        result = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,discussion_chat_id,creator_id,vote_mode,status,announcement_chat_id,"
            "announcement_message_id,stars_choice,premium_choice,duration_mode,created_at) "
            "VALUES(-100,-100,55,?,'draft',-100,9,0,0,'manual',1)", (mode,),
        )
        return result.lastrowid

    def _comp_query(self, data, bot):
        return SimpleNamespace(
            data=data, bot=bot, from_user=SimpleNamespace(id=55), answer=AsyncMock(),
            message=SimpleNamespace(chat=SimpleNamespace(id=-100, type="supergroup"), edit_text=AsyncMock(), answer=AsyncMock()),
        )

    async def test_start_requires_choosing_publish_target_first(self):
        cid = await self._ready_campaign()
        bot = self._admin_bot()
        query = self._comp_query(f"comp:start:{cid}", bot)
        await hub.competition_callbacks(query)
        self.assertIn("مكان النشر", query.answer.await_args.args[0])
        bot.send_message.assert_not_awaited()

    async def test_settings_offer_channel_group_both_and_group_target_publishes_in_group(self):
        cid = await self._ready_campaign()
        bot = self._admin_bot()
        settings = [b.callback_data for row in hub._settings_keyboard(cid).inline_keyboard for b in row]
        self.assertIn(f"comp:target:{cid}", settings)
        query = self._comp_query(f"comp:target:{cid}", bot)
        await hub.competition_callbacks(query)
        choices = [b.callback_data for row in query.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertEqual(choices[:3], [f"comp:target_set:{m}:{cid}" for m in ("group", "channel", "both")])

        await hub.competition_callbacks(self._comp_query(f"comp:target_set:group:{cid}", bot))
        self.assertEqual((await hub._campaign(cid))["publish_target"], "group")
        await hub.competition_callbacks(self._comp_query(f"comp:start:{cid}", bot))
        self.assertEqual((await hub._campaign(cid))["status"], "active")
        self.assertEqual({c.args[0] for c in bot.send_message.await_args_list}, {-100})

    async def test_channel_link_is_sent_in_private_and_verified(self):
        cid = await self._ready_campaign()
        bot = self._admin_bot(linked=-100)
        query = self._comp_query(f"comp:target_set:channel:{cid}", bot)
        await hub.competition_callbacks(query)
        urls = [b.url for row in query.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row if b.url]
        self.assertEqual(urls, [f"https://t.me/z3_3nbot?start=camptarget_{cid}"])

        start = SimpleNamespace(bot=bot, text=f"/start camptarget_{cid}", chat=SimpleNamespace(id=55, type="private"),
                                from_user=SimpleNamespace(id=55, is_bot=False), answer=AsyncMock())
        await hub.competition_private_start(start)
        state = await hub._get_state(55, 55)
        self.assertEqual(state[0], "campaign_channel_link")

        link = SimpleNamespace(bot=bot, text="@MyChannel", caption=None, forward_origin=None, forward_from_chat=None,
                               photo=None, video=None, document=None, animation=None,
                               chat=SimpleNamespace(id=55, type="private"), from_user=SimpleNamespace(id=55, is_bot=False),
                               reply=AsyncMock())
        await hub.competition_wizard_input(link, state)
        campaign = await hub._campaign(cid)
        self.assertEqual((campaign["channel_id"], campaign["discussion_chat_id"]), (-100200, -100))
        self.assertIn("تم ربط القناة", link.reply.await_args.args[0])
        bot.get_chat.assert_awaited_with("@MyChannel")

    async def test_channel_where_bot_is_not_admin_is_rejected_with_clear_reason(self):
        cid = await self._ready_campaign()
        bot = self._admin_bot(bot_status="member")
        chat, error = await hub.verify_channel_for_campaign(bot, "@x", 55)
        self.assertIsNone(chat)
        self.assertIn("ارفع البوت مشرف في القناة", error)
        await db.execute("UPDATE vote_campaigns SET publish_target='channel',channel_id=-100200 WHERE id=?", (cid,))
        query = self._comp_query(f"comp:start:{cid}", bot)
        await hub.competition_callbacks(query)
        self.assertIn("ارفع البوت مشرف في القناة", query.answer.await_args.args[0])
        self.assertEqual((await hub._campaign(cid))["status"], "draft")

    async def test_both_target_mirrors_candidate_in_group_and_counts_deserves_replies_there(self):
        cid = await self._ready_campaign(mode="deserves")
        await db.execute(
            "UPDATE vote_campaigns SET publish_target='both',channel_id=-100200,discussion_chat_id=NULL WHERE id=?", (cid,)
        )
        bot = self._admin_bot()
        await hub.competition_callbacks(self._comp_query(f"comp:start:{cid}", bot))
        self.assertEqual((await hub._campaign(cid))["status"], "active")
        self.assertEqual([c.kwargs["chat_id"] for c in bot.copy_message.await_args_list], [-100200, -100])
        cand = await db.execute("INSERT INTO vote_candidates(campaign_id,display_name,created_at,status) VALUES(?,?,1,'pending')", (cid, "منى"))
        await hub.competition_callbacks(self._comp_query(f"comp:publish_candidate:{cid}:{cand.lastrowid}", bot))
        row = await db.one("SELECT channel_message_id,group_message_id,status FROM vote_candidates WHERE id=?", (cand.lastrowid,))
        self.assertEqual(row[2], "active")
        self.assertIsNotNone(row[1])
        reply = SimpleNamespace(
            from_user=SimpleNamespace(id=7, is_bot=False), chat=SimpleNamespace(id=-100, type="supergroup"),
            text="يستحق", caption=None, reply_to_message=SimpleNamespace(message_id=row[1]),
        )
        self.assertEqual(await hub.DeservingReplyFilter()(reply), {"deserving_candidate": (cand.lastrowid, cid)})

    def test_any_approval_word_counts_as_a_vote(self):
        for text in (
            "يستحق", "ايوه", "إيوه", "ايووووه", "نعم", "اكيد", "أكيييد", "اي والله", "إي والله يستاهل",
            "طبعاً", "موافق", "مستاهل", "👍", "✅", "اي", "صح", "تمام", "كفو", "نعم يستحق الفوز",
            "والله تستاهلين", "أكيد يستحق 🔥",
        ):
            self.assertTrue(hub.contains_deserving_phrase(text), text)

    def test_refusals_and_unrelated_comments_are_not_votes(self):
        for text in (
            "ما يستحق", "لا يستحق", "مو مستاهل", "اكيد لا", "مب موافق", "ابد ما يستاهل",
            "متى تبدأ المسابقة", "اي وقت النتائج؟", "السلام عليكم", "", "يستحقون",
        ):
            self.assertFalse(hub.contains_deserving_phrase(text), text)

    async def _channel_deserves_campaign(self):
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,premium_choice,duration_mode,created_at,"
            "channel_id,discussion_chat_id,publish_target) VALUES(-100,1,'deserves','active',0,'manual',1,-1009,-1005,'channel')"
        )
        return campaign.lastrowid

    def _comment(self, text, *, reply_id=None, thread_id=None, user_id=7):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=user_id, is_bot=False), chat=SimpleNamespace(id=-1005, type="supergroup"),
            text=text, caption=None, is_automatic_forward=None, message_thread_id=thread_id,
            reply_to_message=SimpleNamespace(message_id=reply_id) if reply_id else None,
        )

    async def test_comment_is_attributed_to_the_contestant_whose_post_it_is_under(self):
        cid = await self._channel_deserves_campaign()
        sara = await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,discussion_message_id,created_at,status) "
            "VALUES(?,?,11,501,1,'active')", (cid, "سارة"))
        noor = await db.execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,discussion_message_id,created_at,status) "
            "VALUES(?,?,12,502,1,'active')", (cid, "نور"))
        flt = hub.DeservingReplyFilter()
        # direct comment under Sara's post
        self.assertEqual(await flt(self._comment("ايوه", reply_id=501, thread_id=501)),
                         {"deserving_candidate": (sara.lastrowid, cid)})
        # comment that replies to ANOTHER comment inside Noor's thread still counts for Noor
        self.assertEqual(await flt(self._comment("اكيد", reply_id=777, thread_id=502)),
                         {"deserving_candidate": (noor.lastrowid, cid)})
        # thread id only (no reply object)
        self.assertEqual(await flt(self._comment("نعم", thread_id=502)),
                         {"deserving_candidate": (noor.lastrowid, cid)})
        # a refusal or a comment outside any contestant thread is ignored
        self.assertFalse(await flt(self._comment("ما يستحق", reply_id=501, thread_id=501)))
        self.assertFalse(await flt(self._comment("يستحق", reply_id=999, thread_id=999)))
        self.assertFalse(await flt(self._comment("يستحق")))

    def test_candidate_name_is_read_from_the_channel_post(self):
        self.assertEqual(hub.candidate_name_from_post("هل يستحق #سارة_محمد"), "سارة محمد")
        self.assertEqual(hub.candidate_name_from_post("هل تستحق #نور الفوز؟"), "نور")
        self.assertEqual(hub.candidate_name_from_post("هل يستحق أحمد الفوز؟"), "أحمد")
        self.assertIsNone(hub.candidate_name_from_post("صباح الخير يا متابعين"))

    async def test_manual_channel_post_becomes_a_contestant_and_its_comments_count(self):
        cid = await self._channel_deserves_campaign()
        bot = SimpleNamespace(send_message=AsyncMock())
        forwarded = SimpleNamespace(
            bot=bot, chat=SimpleNamespace(id=-1005, type="supergroup"), message_id=900,
            text="هل يستحق #سارة", caption=None, is_automatic_forward=True,
            forward_origin=SimpleNamespace(type="channel", chat=SimpleNamespace(id=-1009), message_id=44),
        )
        await hub.link_discussion_copy(forwarded)
        row = await db.one(
            "SELECT id,display_name,channel_message_id,discussion_message_id,status FROM vote_candidates WHERE campaign_id=?", (cid,))
        self.assertEqual(row[1:], ("سارة", 44, 900, "active"))
        self.assertIn("سارة", bot.send_message.await_args.args[1])
        # the same post forwarded again is not duplicated
        await hub.link_discussion_copy(forwarded)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_candidates WHERE campaign_id=?", (cid,)))[0], 1)
        self.assertEqual(await hub.DeservingReplyFilter()(self._comment("ايوه", reply_id=900, thread_id=900)),
                         {"deserving_candidate": (row[0], cid)})
        # unrelated channel posts are ignored
        other = SimpleNamespace(**{**vars(forwarded), "text": "صباح الخير", "message_id": 901,
                                   "forward_origin": SimpleNamespace(type="channel", chat=SimpleNamespace(id=-1009), message_id=45)})
        await hub.link_discussion_copy(other)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM vote_candidates WHERE campaign_id=?", (cid,)))[0], 1)

    async def test_existing_giveaway_tables_are_used_without_replacing_data(self):
        result = await db.execute(
            "INSERT INTO giveaways(chat_id,created_by,prize,winners_count,ends_at) VALUES(-100,1,'جائزة',1,9999999999)"
        )
        row = await db.one("SELECT prize,status FROM giveaways WHERE id=?", (result.lastrowid,))
        self.assertEqual(row, ("جائزة", "active"))
        self.assertEqual((await db.one("SELECT COUNT(*) FROM giveaway_entries"))[0], 0)


class StarMultiplierRoutingTests(unittest.IsolatedAsyncioTestCase):
    """معامل النجوم (1-4) لازم يوصل لإعداد المسابقة حتى لو فيه مسابقة أسئلة عالقة بالقروب."""

    async def asyncSetUp(self):
        from zina.contests import init_contests_db

        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "routing.sqlite3")
        self.patches = [patch.object(db, "DB_PATH", self.path), patch.object(hub, "DB_PATH", self.path)]
        for p in self.patches:
            p.start()
        await db.init_db()
        await init_contests_db()
        await hub.init_competition_db()
        self.chat = -100777
        campaign = await db.execute(
            "INSERT INTO vote_campaigns(control_chat_id,creator_id,vote_mode,status,created_at) "
            "VALUES(?,55,'like','draft',0)", (self.chat,))
        self.campaign_id = campaign.lastrowid
        draft = await db.execute("INSERT INTO contest_drafts(chat_id,creator_id,mode) VALUES(?,9,'manual')", (self.chat,))
        await db.execute("INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status,current_no) "
                         "VALUES(?,?,9,'active',1)", (draft.lastrowid, self.chat))
        self.draft_id = draft.lastrowid

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    async def send(self, text):
        from datetime import UTC, datetime

        from aiogram import Bot, Dispatcher
        from aiogram.types import Message, Update, User

        from zina.contests import router as contests_router

        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        dp = Dispatcher()
        dp.include_router(hub.router)        # نفس ترتيب main.py
        dp.include_router(contests_router)
        replies = []

        async def fake_reply(message, reply_text, **kwargs):
            replies.append(reply_text)

        try:
            with patch.object(Message, "reply", new=fake_reply), \
                 patch("zina.contests.has_bot_role", new=AsyncMock(return_value=True)):
                message = Message(message_id=5, date=datetime.now(UTC), chat=Chat(id=self.chat, type="supergroup"),
                                  from_user=User(id=55, is_bot=False, first_name="Owner"), text=text)
                await dp.feed_update(bot, Update(update_id=1, message=message))
        finally:
            hub.router._parent_router = None
            contests_router._parent_router = None
            await bot.session.close()
        return replies

    async def question(self, sent):
        await db.execute(
            "INSERT OR REPLACE INTO contest_questions(draft_id,question_no,question,options_json,correct_index,sent) "
            "VALUES(?,1,'س','[\"a\",\"b\",\"c\",\"d\"]',0,?)", (self.draft_id, sent))

    async def test_multiplier_saved_when_contest_question_already_decided(self):
        await self.question(2)   # السؤال انحسم والمسابقة لسا «active»
        await hub._set_state(55, self.chat, "campaign_star_weight", {"campaign_id": self.campaign_id})
        replies = await self.send("3")
        self.assertEqual(await db.one("SELECT stars_choice,votes_per_star FROM vote_campaigns WHERE id=?",
                                      (self.campaign_id,)), (1, 3))
        self.assertEqual(len(replies), 1)
        self.assertIn("3 صوت لكل نجمة", replies[0])
        self.assertNotIn("انتهى", replies[0])
        self.assertIsNone(await hub._get_state(55, self.chat))

    async def test_open_question_still_gets_numeric_answers(self):
        await self.question(1)   # سؤال مفتوح فعلاً: الرقم إجابة
        await hub._set_state(55, self.chat, "campaign_star_weight", {"campaign_id": self.campaign_id})
        await self.send("3")
        self.assertEqual(await db.one("SELECT votes_per_star FROM vote_campaigns WHERE id=?",
                                      (self.campaign_id,)), (1,))
        self.assertIsNotNone(await hub._get_state(55, self.chat))

    async def test_final_total_multiplies_reported_stars(self):
        self.assertEqual(hub.calculate_candidate_total(4, 1, 7, True, True, 3), 4 + 2 + 21)
        self.assertEqual(hub.calculate_candidate_total(4, 1, 7, True, False, 3), 6)
