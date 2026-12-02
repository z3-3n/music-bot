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

    async def test_existing_giveaway_tables_are_used_without_replacing_data(self):
        result = await db.execute(
            "INSERT INTO giveaways(chat_id,created_by,prize,winners_count,ends_at) VALUES(-100,1,'جائزة',1,9999999999)"
        )
        row = await db.one("SELECT prize,status FROM giveaways WHERE id=?", (result.lastrowid,))
        self.assertEqual(row, ("جائزة", "active"))
        self.assertEqual((await db.one("SELECT COUNT(*) FROM giveaway_entries"))[0], 0)
