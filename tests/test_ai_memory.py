import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
        self.assertIn("سطرين إلى أربعة أسطر قصيرة", concise)
        self.assertNotIn("لا تلتزم بحد الأسطر المختصر", concise)
        self.assertIn("لا تلتزم بحد الأسطر المختصر", detailed)

    def test_concise_output_is_hard_limited_to_four_wrapped_lines(self):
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
        with patch("zina.extra.one", new=AsyncMock(side_effect=[(1,), (0,), (0,), (1,), None, (0,)])):
            self.assertTrue(await _ai_is_enabled(-1001))  # Explicit group-on beats global-off.
            self.assertFalse(await _ai_is_enabled(-1002))  # Explicit group-off beats global-on.
            self.assertFalse(await _ai_is_enabled(-1003))  # No group override uses global-off.

    async def test_ai_is_enabled_defaults_on_without_any_saved_setting(self):
        with patch("zina.extra.one", new=AsyncMock(return_value=None)):
            self.assertTrue(await _ai_is_enabled(-1001))


if __name__ == "__main__":
    unittest.main()
