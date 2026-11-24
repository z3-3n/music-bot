import sqlite3
import unittest

from zina.ai_memory import (
    MAX_HISTORY_MESSAGES,
    WEEK_SECONDS,
    build_messages,
    is_followup_question,
)
from zina.db import SCHEMA
from zina.extra import AI_QUESTION_PATTERN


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


if __name__ == "__main__":
    unittest.main()
