import json
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite
from aiogram.types import InlineKeyboardMarkup

import zina.db as db_module
from zina import ai_quiz
from zina.db import SCHEMA


class AIQuizParsingTests(unittest.TestCase):
    def test_parses_valid_ai_response(self):
        self.assertEqual(
            ai_quiz.parse_ai_quiz_response(
                '```json\n{"question":"ما عاصمة اليمن؟","options":["صنعاء","عدن","تعز","إب"],"correct_index":0}\n```'
            ),
            ("ما عاصمة اليمن؟", ["صنعاء", "عدن", "تعز", "إب"], 0),
        )

    def test_rejects_duplicate_options_and_bad_correct_index(self):
        duplicate = '{"question":"س؟","options":["نعم","نعم","لا","ربما"],"correct_index":0}'
        invalid_index = '{"question":"س؟","options":["أ","ب","ج","د"],"correct_index":4}'
        with self.assertRaises(ai_quiz.AIQuizFormatError):
            ai_quiz.parse_ai_quiz_response(duplicate)
        with self.assertRaises(ai_quiz.AIQuizFormatError):
            ai_quiz.parse_ai_quiz_response(invalid_index)

    def test_keyboard_has_four_callback_options(self):
        keyboard = ai_quiz.quiz_keyboard(17, ["أ", "ب", "ج", "د"])
        self.assertIsInstance(keyboard, InlineKeyboardMarkup)
        self.assertEqual([len(row) for row in keyboard.inline_keyboard], [2, 2])
        self.assertEqual(
            [button.callback_data for row in keyboard.inline_keyboard for button in row],
            ["aiquiz:17:0", "aiquiz:17:1", "aiquiz:17:2", "aiquiz:17:3"],
        )


class AIQuizSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.path = f"{self.tempdir.name}/ai-quiz.sqlite3"
        self.db_patch = patch.object(db_module, "DB_PATH", self.path)
        self.db_patch.start()
        async with aiosqlite.connect(self.path) as connection:
            await connection.executescript(SCHEMA)

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tempdir.cleanup()

    async def test_reservation_allows_only_one_open_quiz_in_group(self):
        first = await ai_quiz._reserve_quiz(-100, 1)
        second = await ai_quiz._reserve_quiz(-100, 2)
        other_group = await ai_quiz._reserve_quiz(-200, 2)
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertIsNotNone(other_group)

    async def _create_active_quiz(self, correct_option_id):
        now = time.time()
        async with aiosqlite.connect(self.path) as connection:
            cursor = await connection.execute(
                "INSERT INTO ai_quiz_sessions(chat_id,message_id,created_by,question,options_json,"
                "correct_option_id,status,created_at,expires_at) "
                "VALUES(-100,55,1,'سؤال؟',?,?,'active',?,?)",
                (json.dumps(["أ", "ب", "ج", "د"]), correct_option_id, now, now + 60),
            )
            await connection.commit()
            return cursor.lastrowid

    @staticmethod
    def _callback(quiz_id, option_id, user_id=42):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100),
            message_id=55,
            edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
            answer=AsyncMock(),
        )
        query = SimpleNamespace(
            data=f"aiquiz:{quiz_id}:{option_id}",
            message=message,
            from_user=SimpleNamespace(id=user_id, is_bot=False),
            answer=AsyncMock(),
        )
        return query

    async def test_first_wrong_answer_closes_quiz_and_posts_requested_phrase(self):
        quiz_id = await self._create_active_quiz(correct_option_id=0)
        query = self._callback(quiz_id, 1)
        await ai_quiz.ai_quiz_answer(query)
        row = await db_module.one(
            "SELECT status,winner_id FROM ai_quiz_sessions WHERE id=?", (quiz_id,)
        )
        self.assertEqual(row, ("completed", None))
        query.message.edit_reply_markup.assert_awaited_once_with(reply_markup=None)
        query.message.answer.assert_awaited_once_with(
            "خطأ ياتنح روح قوي معلوماتك اكثر وارجع تعال عندي اسأل😏😜\n"
            "الإجابة الصحيحة هي: <b>أ</b>"
        )
        self.assertEqual(
            await db_module.one("SELECT COUNT(*) FROM ai_quiz_answers WHERE quiz_id=?", (quiz_id,)),
            (1,),
        )

    async def test_first_correct_answer_awards_five_points_exactly_once(self):
        quiz_id = await self._create_active_quiz(correct_option_id=2)
        query = self._callback(quiz_id, 2)
        await ai_quiz.ai_quiz_answer(query)
        self.assertEqual(
            await db_module.one("SELECT status,winner_id FROM ai_quiz_sessions WHERE id=?", (quiz_id,)),
            ("completed", 42),
        )
        self.assertEqual(
            await db_module.one("SELECT points FROM points WHERE chat_id=0 AND user_id=42"),
            (5,),
        )
        self.assertEqual(
            await db_module.one("SELECT COUNT(*) FROM points_ledger WHERE tx_key=?", (f"ai_quiz:{quiz_id}:42",)),
            (1,),
        )
        query.message.edit_text.assert_awaited_once_with(
            ai_quiz.CORRECT_RESULT_TEXT, reply_markup=None
        )

    async def test_timeout_without_correct_answer_reveals_the_answer(self):
        quiz_id = await self._create_active_quiz(correct_option_id=3)
        bot = SimpleNamespace(edit_message_text=AsyncMock())
        await ai_quiz._expire_after(bot, -100, 55, quiz_id, 0)
        self.assertEqual(
            await db_module.one("SELECT status FROM ai_quiz_sessions WHERE id=?", (quiz_id,)), ("expired",)
        )
        text = bot.edit_message_text.await_args.kwargs["text"]
        self.assertIn("الإجابة الصحيحة", text)
        self.assertIn("د", text)

    async def test_timeout_does_nothing_after_the_quiz_was_answered(self):
        quiz_id = await self._create_active_quiz(correct_option_id=2)
        await ai_quiz.ai_quiz_answer(self._callback(quiz_id, 2))
        bot = SimpleNamespace(edit_message_text=AsyncMock())
        await ai_quiz._expire_after(bot, -100, 55, quiz_id, 0)
        bot.edit_message_text.assert_not_awaited()

