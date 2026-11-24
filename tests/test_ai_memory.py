import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina.ai_memory import (
    MAX_HISTORY_MESSAGES,
    WEEK_SECONDS,
    build_messages,
    is_followup_question,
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
