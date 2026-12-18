import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import zina.db as db_module
from zina.ai_memory import (
    CONCISE_MAX_TOKENS,
    DETAILED_MAX_TOKENS,
    MAX_CONCISE_LINES,
    MAX_HISTORY_MESSAGES,
    WEEK_SECONDS,
    build_messages,
    is_followup_question,
    limit_concise_answer,
    requests_detailed_answer,
)
from zina.db import SCHEMA
from zina.extra import AI_QUESTION_PATTERN, _ai_is_enabled, _answer_with_ai


class AIMemoryTests(unittest.TestCase):
    def test_question_command_accepts_plus_and_legacy_forms(self):
        self.assertEqual(AI_QUESTION_PATTERN.fullmatch("سؤال+ما عاصمة اليمن؟").group(1), "ما عاصمة اليمن؟")
        self.assertEqual(AI_QUESTION_PATTERN.fullmatch(".سؤال+ ما عاصمة اليمن؟").group(1), "ما عاصمة اليمن؟")
        self.assertEqual(AI_QUESTION_PATTERN.fullmatch(".سؤال ما عاصمة اليمن؟").group(1), "ما عاصمة اليمن؟")

    def test_memory_is_seven_days(self):
        self.assertEqual(WEEK_SECONDS, 604800)
        self.assertEqual(MAX_HISTORY_MESSAGES, 30)

    def test_followup_detection(self):
        self.assertTrue(is_followup_question("طيب كيف أطبقه؟"))
        self.assertTrue(is_followup_question("اشرح أكثر"))
        self.assertTrue(is_followup_question("هل هذا مرتبط بالسؤال الأول؟"))
        self.assertFalse(is_followup_question("مساء الخير"))
        self.assertFalse(is_followup_question(".نكتة"))

    def test_explicit_detail_requests_are_distinguished_from_normal_followups(self):
        self.assertTrue(requests_detailed_answer("اشرح بالتفصيل كيف يحدث هذا"))
        self.assertTrue(requests_detailed_answer("أريد شرحاً كاملاً خطوة بخطوة"))
        self.assertTrue(requests_detailed_answer("اشرح أكثر"))
        self.assertFalse(requests_detailed_answer("اشرح لي"))
        self.assertFalse(requests_detailed_answer("لا تشرح بالتفصيل، اختصر"))
        self.assertFalse(requests_detailed_answer("ما سبب ذلك؟"))

    def test_default_answer_instruction_is_short_but_detail_request_relaxes_it(self):
        concise = build_messages([], None, "ما فوائد القراءة؟")[0]["content"]
        detailed = build_messages([], None, "اشرح بالتفصيل فوائد القراءة")[0]["content"]
        self.assertIn("سطرين قصيرين كحد أقصى", concise)
        self.assertNotIn("لا تلتزم بحد الأسطر المختصر", concise)
        self.assertIn("لا تلتزم بحد الأسطر المختصر", detailed)

    def test_concise_output_is_hard_limited_to_two_wrapped_lines(self):
        answer = " ".join(["إجابة طويلة ومفصلة." for _ in range(80)])
        result = limit_concise_answer(answer)
        self.assertLessEqual(len(result.splitlines()), MAX_CONCISE_LINES)
        self.assertTrue(result.endswith("…"))

    def test_original_question_is_kept_as_context_anchor(self):
        messages = build_messages(
            [{"role": "assistant", "content": "إجابة سابقة"}],
            "ما أسباب تغيّر المناخ؟",
            "وما أثره على اليمن؟",
        )
        self.assertIn("ما أسباب تغيّر المناخ؟", messages[1]["content"])
        self.assertEqual(messages[-1], {"role": "user", "content": "وما أثره على اليمن؟"})

    def test_ai_messages_schema_and_index(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            columns = {row[1] for row in db.execute("PRAGMA table_info(ai_messages)")}
            self.assertTrue({"chat_id", "user_id", "role", "content", "created_at"}.issubset(columns))
            indexes = {row[1] for row in db.execute("PRAGMA index_list(ai_messages)")}
            self.assertIn("idx_ai_messages_owner_time", indexes)
        finally:
            db.close()


class AISettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_ai_ignores_channel_posts_without_users_and_bot_senders(self):
        for sender in (None, SimpleNamespace(is_bot=True)):
            message = SimpleNamespace(from_user=sender, reply=AsyncMock())
            await _answer_with_ai(message, "سؤال")
            message.reply.assert_not_awaited()

    async def test_token_budget_and_output_length_follow_explicit_detail_request(self):
        long_answer = "إجابة عربية طويلة ومفصلة. " * 80
        for prompt, expected_budget in (
            ("ما فوائد القراءة؟", CONCISE_MAX_TOKENS),
            ("اشرح بالتفصيل فوائد القراءة", DETAILED_MAX_TOKENS),
        ):
            create = AsyncMock(return_value=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=long_answer))]
            ))
            fake_ai = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(create=create))
            )
            message = SimpleNamespace(
                from_user=SimpleNamespace(id=44, is_bot=False),
                chat=SimpleNamespace(id=-10044),
                reply=AsyncMock(),
            )
            with (
                patch("zina.extra._ai", fake_ai),
                patch("zina.extra._ai_is_enabled", new=AsyncMock(return_value=True)),
                patch("zina.extra._ai_history", new=AsyncMock(return_value=([], None))),
                patch("zina.extra._save_ai_turn", new=AsyncMock()) as save_turn,
            ):
                await _answer_with_ai(message, prompt)

            self.assertEqual(create.await_args.kwargs["max_tokens"], expected_budget)
            saved_answer = save_turn.await_args.args[3]
            sent_answer = message.reply.await_args.args[0]
            self.assertEqual(sent_answer, saved_answer)
            if expected_budget == CONCISE_MAX_TOKENS:
                self.assertLessEqual(len(saved_answer.splitlines()), MAX_CONCISE_LINES)
                self.assertTrue(saved_answer.endswith("…"))
            else:
                self.assertEqual(saved_answer, long_answer.strip())

    async def test_group_setting_overrides_global_and_global_is_fallback(self):
        query = AsyncMock(side_effect=[(1,), (0,), (0,)])
        with patch("zina.extra.one", new=query):
            self.assertTrue(await _ai_is_enabled(-1001))  # Explicit group-on beats global-off.
            self.assertFalse(await _ai_is_enabled(-1002))  # Explicit group-off beats global-on.
            self.assertFalse(await _ai_is_enabled(-1003))  # No group override uses global-off.
        self.assertEqual(query.await_count, 3)
        self.assertTrue(all("ORDER BY CASE" in call.args[0] for call in query.await_args_list))

    async def test_ai_is_enabled_defaults_on_without_any_saved_setting(self):
        with patch("zina.extra.one", new=AsyncMock(return_value=None)):
            self.assertTrue(await _ai_is_enabled(-1001))


class AICompanionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db_module, "DB_PATH", str(Path(self.tmp.name) / "companion.sqlite3"))
        self.db_patch.start()
        from zina.db import init_db
        await init_db()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    @staticmethod
    def message(text, user_id, *, reply_to_message=None):
        return SimpleNamespace(
            text=text,
            chat=SimpleNamespace(id=-100500, type="supergroup"),
            from_user=SimpleNamespace(id=user_id, is_bot=False, full_name=f"User {user_id}"),
            reply_to_message=reply_to_message,
            bot=SimpleNamespace(id=9000),
            reply=AsyncMock(),
        )

    async def test_ai_history_is_saved_and_read_in_order_with_single_turn_transaction(self):
        from zina.extra import _ai_history, _save_ai_turn

        await _save_ai_turn(-100500, 10, "السؤال الأول", "الجواب الأول")
        await _save_ai_turn(-100500, 10, "متابعة", "جواب المتابعة")

        history, first_question = await _ai_history(-100500, 10)
        self.assertEqual(first_question, "السؤال الأول")
        self.assertEqual(
            history,
            [
                {"role": "user", "content": "السؤال الأول"},
                {"role": "assistant", "content": "الجواب الأول"},
                {"role": "user", "content": "متابعة"},
                {"role": "assistant", "content": "جواب المتابعة"},
            ],
        )
        self.assertEqual(
            await db_module.one("SELECT COUNT(*) FROM ai_messages WHERE chat_id=-100500 AND user_id=10"),
            (4,),
        )

    async def test_companion_triggers_only_for_fixed_replies_when_calling_zina(self):
        from zina.extra import AICompanionFilter

        companion = AICompanionFilter()
        to_zeena = SimpleNamespace(from_user=SimpleNamespace(id=9000, is_bot=True))
        # المرحلة 1 (R67): بالقروب تتبع «الردود العامة» المقفلة افتراضياً
        self.assertFalse(await companion(self.message("يا زينا السلام عليكم", 10)))
        self.assertFalse(await companion(self.message("زينا", 10)))
        await db_module.execute(
            "INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(-100500,'group_replies',1)"
        )
        self.assertTrue(await companion(self.message("يا زينا السلام عليكم", 10)))
        self.assertTrue(await companion(self.message("زينا", 10)))
        self.assertTrue(await companion(self.message("شكرا", 10, reply_to_message=to_zeena)))
        # السوالف صارت للشخصية «نايا»: زينا ما يرد عليها بالذكاء
        self.assertFalse(await companion(self.message("يا زينا كيف حالك؟", 10)))
        self.assertFalse(await companion(self.message("ردي علي", 10, reply_to_message=to_zeena)))
        self.assertFalse(await companion(self.message("حديث عادي", 10)))

    async def test_followup_only_when_replying_to_a_stored_zeena_ai_answer(self):
        """زينا ما يسولف بالذكاء: «ايش عادك سويت؟» أو «كيف حالك؟» ما تروح للذكاء حتى لو سأل «سؤال+» قبل.
        المتابعة بالذكاء بس لما يرد على جواب «سؤال+» نفسه."""
        from zina.extra import AIFollowupFilter, _save_ai_turn

        await _save_ai_turn(-100500, 10, "ما عاصمة اليمن؟", "صنعاء.")
        followup = AIFollowupFilter()
        for text in ("ايش عادك سويت؟", "كيف حالك", "وين رحت؟", "هل تعرف شي؟", "يعني ايش"):
            self.assertFalse(await followup(self.message(text, 10)), text)
        to_answer = SimpleNamespace(from_user=SimpleNamespace(id=9000, is_bot=True), text="صنعاء.")
        self.assertTrue(await followup(self.message("ليش صارت عاصمة؟", 10, reply_to_message=to_answer)))
        # رد على رسالة ثانية من زينا (رد ثابت) ← لا
        fixed = SimpleNamespace(from_user=SimpleNamespace(id=9000, is_bot=True), text="هلا والله")
        self.assertFalse(await followup(self.message("كيف حالك؟", 10, reply_to_message=fixed)))
        # عضو ثاني يرد على جواب غيره ← لا (الذاكرة لكل عضو)
        self.assertFalse(await followup(self.message("ليش؟", 11, reply_to_message=to_answer)))
        # جواب قديم (أكثر من أسبوع) ← لا
        await db_module.execute("UPDATE ai_messages SET created_at=created_at-700000")
        self.assertFalse(await followup(self.message("ليش؟", 10, reply_to_message=to_answer)))

    async def test_zina_companion_uses_fixed_replies_without_ai(self):
        from zina import fixed_replies
        from zina.extra import ai_companion_reply

        fixed_replies._LAST_SENT.clear()
        create = AsyncMock()
        fake_ai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        greeting = self.message("زينا السلام عليكم", 11)
        name_only = self.message("يا زينا", 12)
        chat = self.message("زينا تحبيني؟", 13)
        with (
            patch("zina.extra._ai", fake_ai),
            patch("zina.extra._ai_is_enabled", new=AsyncMock(return_value=True)),
        ):
            await ai_companion_reply(greeting)
            await ai_companion_reply(name_only)
            await ai_companion_reply(chat)
        create.assert_not_awaited()
        self.assertIn("وعليكم السلام", greeting.reply.await_args.args[0])
        self.assertIn("الاوامر", name_only.reply.await_args.args[0])
        chat.reply.assert_not_awaited()
        self.assertEqual(await db_module.one("SELECT COUNT(*) FROM ai_chat_messages"), (0,))

    async def test_general_group_replies_are_fixed_and_only_at_message_start(self):
        from zina import fixed_replies
        from zina.extra import answer_general_ai

        fixed_replies._LAST_SENT.clear()
        create = AsyncMock()
        fake_ai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        hello = self.message("السلام عليكم يا جماعة الخير", 31)
        morning = self.message("صباح الخير 🌞", 32)
        middle = self.message("قلت له السلام عليكم", 33)
        chat = self.message("كيف سويت الشغل؟", 34)
        with (
            patch("zina.extra._ai", fake_ai),
            patch("zina.extra._ai_is_enabled", new=AsyncMock(return_value=True)),
            patch("zina.extra.is_feature_enabled", new=AsyncMock(return_value=True)),
        ):
            for message in (hello, morning, middle, chat):
                await answer_general_ai(message, message.text)
        create.assert_not_awaited()
        self.assertIn("وعليكم السلام", hello.reply.await_args.args[0])
        self.assertIn("صباح", morning.reply.await_args.args[0])
        middle.reply.assert_not_awaited()
        chat.reply.assert_not_awaited()
        self.assertEqual(await db_module.one("SELECT COUNT(*) FROM ai_chat_messages"), (0,))

    async def test_disabling_group_replies_suppresses_only_unaddressed_group_ai(self):
        from zina.extra import answer_general_ai

        create = AsyncMock()
        fake_ai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        message = self.message("كيف حالك؟", 32)
        with (
            patch("zina.extra._ai", fake_ai),
            patch("zina.extra._ai_is_enabled", new=AsyncMock(return_value=True)),
            patch("zina.extra.is_feature_enabled", new=AsyncMock(return_value=False)),
        ):
            await answer_general_ai(message, message.text)

        create.assert_not_awaited()
        message.reply.assert_not_awaited()

    async def test_text_handler_routes_unmatched_group_text_to_general_ai(self):
        from zina import handlers

        message = SimpleNamespace(
            text="كيف حالك؟",
            caption=None,
            entities=[],
            caption_entities=[],
            chat=SimpleNamespace(id=-100500, type="supergroup", title="اختبار"),
            from_user=SimpleNamespace(id=40, is_bot=False, full_name="عضو"),
            bot=SimpleNamespace(),
            message_id=123,
            reply=AsyncMock(),
            delete=AsyncMock(),
        )
        with (
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=None)),
            patch("zina.handlers.protection_is_enabled", new=AsyncMock(return_value=False)),
            patch("zina.handlers._word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch("zina.handlers._apply_message_reaction", new=AsyncMock()),
            patch("zina.handlers.record_message_activity", new=AsyncMock()),
            patch("zina.handlers.is_feature_enabled", new=AsyncMock(return_value=True)),
            patch("zina.extra.answer_general_ai", new=AsyncMock()) as general_ai,
        ):
            await handlers.text_handler(message)
        general_ai.assert_awaited_once_with(message, "كيف حالك؟")

    async def test_text_handler_stops_general_ai_when_general_replies_are_disabled(self):
        from zina import handlers

        message = SimpleNamespace(
            text="كلام عادي",
            caption=None,
            entities=[],
            caption_entities=[],
            chat=SimpleNamespace(id=-100500, type="supergroup", title="اختبار"),
            from_user=SimpleNamespace(id=41, is_bot=False, full_name="عضو"),
            bot=SimpleNamespace(),
            message_id=124,
            reply=AsyncMock(),
            delete=AsyncMock(),
        )
        async def feature_enabled(_chat_id, feature):
            return feature != "group_replies"

        with (
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=None)),
            patch("zina.handlers.protection_is_enabled", new=AsyncMock(return_value=False)),
            patch("zina.handlers._word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch("zina.handlers._apply_message_reaction", new=AsyncMock()),
            patch("zina.handlers.record_message_activity", new=AsyncMock()),
            patch("zina.handlers.is_feature_enabled", new=AsyncMock(side_effect=feature_enabled)),
            patch("zina.extra.answer_general_ai", new=AsyncMock()) as general_ai,
        ):
            await handlers.text_handler(message)
        general_ai.assert_not_awaited()

    async def test_sual_plus_remains_independent_when_general_replies_are_off(self):
        from zina.extra import ai_question

        message = self.message("سؤال+كيف أطور موضوعي؟", 42)
        with (
            patch("zina.extra.is_feature_enabled", new=AsyncMock(return_value=False)),
            patch("zina.extra._answer_with_ai", new=AsyncMock()) as answer,
        ):
            await ai_question(message)
        answer.assert_awaited_once_with(message, "كيف أطور موضوعي؟")

    async def test_companion_discards_history_older_than_one_day(self):
        from zina.db import execute
        from zina.extra import _companion_history

        await execute(
            "INSERT INTO ai_chat_messages(chat_id,user_id,role,content,created_at) VALUES(-100500,11,'user','قديم',?)",
            (time.time() - 25 * 60 * 60,),
        )
        await execute(
            "INSERT INTO ai_chat_messages(chat_id,user_id,role,content,created_at) VALUES(-100500,22,'user','عضو آخر',?)",
            (time.time(),),
        )
        self.assertEqual(await _companion_history(-100500, 11), [])
        self.assertEqual(
            await db_module.one("SELECT COUNT(*) FROM ai_chat_messages WHERE user_id=11"),
            (0,),
        )
        self.assertEqual(
            await db_module.one("SELECT content FROM ai_chat_messages WHERE user_id=22"),
            ("عضو آخر",),
        )


if __name__ == "__main__":
    unittest.main()
