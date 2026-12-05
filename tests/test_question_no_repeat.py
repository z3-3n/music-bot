"""لعبة «سؤال»: ما يتكرر السؤال في نفس المجموعة قبل 30 سؤال غيره."""
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite

from zina.db import SCHEMA
from zina.games import (
    GAME_PACK,
    GENERAL_BUTTON_OPTIONS,
    NO_REPEAT_WINDOW,
    is_correct_answer,
    normalize_answer,
    pick_question,
    start_game,
)
from zina.general_questions import GENERAL_QUESTIONS


class QuestionBankTests(unittest.TestCase):
    def test_bank_is_big_enough_and_every_question_has_four_distinct_buttons(self):
        self.assertGreaterEqual(len(GAME_PACK["عامة"]), 120)
        self.assertEqual(len({q for q, *_ in GENERAL_QUESTIONS}), len(GENERAL_QUESTIONS))
        for question, answer in GAME_PACK["عامة"]:
            options = GENERAL_BUTTON_OPTIONS[question]
            self.assertEqual(len(options), 4, question)
            self.assertEqual(len({normalize_answer(o) for o in options}), 4, question)
            self.assertEqual(sum(is_correct_answer(o, answer) for o in options), 1, question)
            for option in options:
                self.assertLessEqual(len(option), 60, option)

    def test_pick_question_skips_the_recent_window(self):
        pack = [(f"س{i}", "ج") for i in range(40)]
        recent = [f"س{i}" for i in range(30)]
        for _ in range(200):
            self.assertNotIn(pick_question(pack, recent)[0], set(recent))

    def test_small_packs_never_get_stuck(self):
        pack = [("أ", "1"), ("ب", "2"), ("ج", "3")]
        # آخر سؤالين محجوبين، فالمتاح واحد فقط
        for _ in range(50):
            self.assertEqual(pick_question(pack, ["أ", "ب"])[0], "ج")
        self.assertIn(pick_question([("أ", "1")], ["أ"])[0], {"أ"})


class NoRepeatInGroupTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_hundred_rounds_never_repeat_within_thirty(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/games.sqlite3"
            async with aiosqlite.connect(path) as db:
                await db.executescript(SCHEMA)
            message = SimpleNamespace(
                chat=SimpleNamespace(id=-10077, type="supergroup"),
                from_user=SimpleNamespace(id=77),
                answer=AsyncMock(return_value=SimpleNamespace(message_id=1)),
            )
            asked = []
            with (
                patch("zina.games.DB_PATH", path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
            ):
                for _ in range(200):
                    await start_game(message, "سؤال")
                    async with aiosqlite.connect(path) as db:
                        row = await (await db.execute(
                            "SELECT id,question,options_json FROM game_sessions "
                            "WHERE status='active' ORDER BY id DESC LIMIT 1"
                        )).fetchone()
                        self.assertIsNotNone(row)
                        self.assertEqual(len(json.loads(row[2])), 4)
                        asked.append(row[1])
                        # نختم السؤال عشان يبدأ اللي بعده
                        await db.execute("UPDATE game_sessions SET status='completed' WHERE id=?", (row[0],))
                        await db.commit()
            for index, question in enumerate(asked):
                previous = asked[max(0, index - NO_REPEAT_WINDOW):index]
                self.assertNotIn(question, previous, f"تكرر بعد أقل من 30 سؤال عند الجولة {index}")
            # وتتنوع فعلاً عبر البنك كله
            self.assertGreater(len(set(asked)), 100)

    async def test_history_is_per_group(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/games.sqlite3"
            async with aiosqlite.connect(path) as db:
                await db.executescript(SCHEMA)
                for question, answer in GAME_PACK["عامة"][:-1]:
                    await db.execute(
                        "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,status,expires_at) "
                        "VALUES(-1,'عامة',?,?,1,'completed',0)", (question, answer),
                    )
                await db.commit()
            from zina.games import _recent_questions
            with patch("zina.games.DB_PATH", path):
                self.assertEqual(len(await _recent_questions(-1, "عامة")), NO_REPEAT_WINDOW)
                self.assertEqual(await _recent_questions(-2, "عامة"), [])


if __name__ == "__main__":
    unittest.main()
