import json
import re
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite
from aiogram.exceptions import TelegramAPIError
from aiogram.methods import SendMessage

from zina.bank import (
    apply_points_in_transaction,
    record_message_activity,
    transfer_points_in_transaction,
)
from zina.db import SCHEMA
from zina.games import (
    GAME_ALIASES,
    GAME_PACK,
    SAFE_ENTERTAINMENT,
    ActiveGameFilter,
    format_game_prompt,
    game_answer_button,
    is_correct_answer,
    normalize_answer,
    start_game,
)


class SharedBankTransactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_message_count_and_points_share_one_idempotent_transaction(self):
        import zina.db as db_module

        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/activity.sqlite3"
            with patch.object(db_module, "DB_PATH", path):
                async with aiosqlite.connect(path) as connection:
                    await connection.executescript(SCHEMA)
                await record_message_activity(-100, 7, 123)
                await record_message_activity(-100, 7, 123)
                self.assertEqual(
                    await db_module.one("SELECT messages FROM stats WHERE chat_id=-100 AND user_id=7"),
                    (2,),
                )
                await record_message_activity(-200, 7, 456)
                self.assertEqual(
                    await db_module.one("SELECT points FROM points WHERE chat_id=0 AND user_id=7"),
                    (2,),
                )
                self.assertEqual(
                    await db_module.one("SELECT COUNT(*) FROM points_ledger WHERE tx_key='message:-100:123'"),
                    (1,),
                )

    async def test_reward_is_idempotent_and_ledger_matches_balance(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            first = await apply_points_in_transaction(db, -100, 7, 5, "فوز لعبة", "game:1:7")
            duplicate = await apply_points_in_transaction(db, -100, 7, 5, "فوز لعبة", "game:1:7")
            await db.commit()
            self.assertTrue(first)
            self.assertFalse(duplicate)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (7,))
            self.assertEqual((await cur.fetchone())[0], 5)
            cur = await db.execute("SELECT COUNT(*) FROM points_ledger WHERE tx_key=?", ("game:1:7",))
            self.assertEqual((await cur.fetchone())[0], 1)

    async def test_transfer_moves_points_once_between_two_members(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            await db.execute("INSERT INTO points(chat_id,user_id,points) VALUES(0,7,40)")
            first = await transfer_points_in_transaction(db, -100, 7, 8, 15, "transfer:test")
            duplicate = await transfer_points_in_transaction(db, -100, 7, 8, 15, "transfer:test")
            await db.commit()
            self.assertTrue(first)
            self.assertFalse(duplicate)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=0 AND user_id=7")
            self.assertEqual((await cur.fetchone())[0], 25)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=0 AND user_id=8")
            self.assertEqual((await cur.fetchone())[0], 15)

    async def test_negative_adjustment_cannot_overdraw_balance(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ValueError):
                await apply_points_in_transaction(db, -100, 7, -1, "خصم", "debit:1")
            await db.rollback()


class GameExpiryTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def message(answer):
        return SimpleNamespace(
            chat=SimpleNamespace(id=-10077, type="supergroup"),
            from_user=SimpleNamespace(id=77),
            answer=answer,
        )

    async def test_starting_a_new_game_expires_an_old_stale_session(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/games.sqlite3"
            async with aiosqlite.connect(db_path) as db:
                await db.executescript(SCHEMA)
                await db.execute(
                    "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                    "VALUES(-10077,'لغز','قديم','جواب',1,5,?)",
                    (time.time() - 1,),
                )
                await db.commit()
            answer = AsyncMock()
            with patch("zina.games.DB_PATH", db_path):
                await start_game(self.message(answer), "لغز")
            answer.assert_awaited_once()
            async with aiosqlite.connect(db_path) as db:
                rows = await (await db.execute(
                    "SELECT status FROM game_sessions WHERE chat_id=-10077 ORDER BY id"
                )).fetchall()
            self.assertEqual([row[0] for row in rows], ["expired", "active"])

    async def test_failed_game_announcement_cancels_the_active_session(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/games.sqlite3"
            async with aiosqlite.connect(db_path) as db:
                await db.executescript(SCHEMA)
            error = TelegramAPIError(SendMessage(chat_id=-10077, text="game"), "send failed")
            answer = AsyncMock(side_effect=error)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.logging.exception"),
            ):
                await start_game(self.message(answer), "لغز")
            answer.assert_awaited_once()
            async with aiosqlite.connect(db_path) as db:
                rows = await (await db.execute(
                    "SELECT status FROM game_sessions WHERE chat_id=-10077"
                )).fetchall()
            self.assertEqual([row[0] for row in rows], ["cancelled"])


    async def test_general_question_uses_four_choice_buttons_and_stores_the_answer(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-buttons.sqlite3"
            async with aiosqlite.connect(db_path) as db:
                await db.executescript(SCHEMA)
            send = AsyncMock(return_value=SimpleNamespace(message_id=321))
            message = self.message(send)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
                patch("zina.games.random.choice", return_value=(
                    "ما الغاز الذي تحتاجه النباتات في البناء الضوئي؟", "ثاني أكسيد الكربون"
                )),
                patch("zina.games.random.shuffle", side_effect=lambda options: None),
            ):
                await start_game(message, "سؤال")
            send.assert_awaited_once()
            self.assertIn("اختر الإجابة من الأزرار", send.await_args.args[0])
            markup = send.await_args.kwargs["reply_markup"]
            buttons = [button for row in markup.inline_keyboard for button in row]
            self.assertEqual([button.text for button in buttons], [
                "ثاني أكسيد الكربون", "الأكسجين", "النيتروجين", "الهيدروجين"
            ])
            self.assertEqual(
                [button.callback_data for button in buttons],
                ["gameanswer:1:0", "gameanswer:1:1", "gameanswer:1:2", "gameanswer:1:3"],
            )
            async with aiosqlite.connect(db_path) as db:
                row = await (await db.execute(
                    "SELECT answer,options_json,message_id FROM game_sessions WHERE id=1"
                )).fetchone()
            self.assertEqual(row[0], "ثاني أكسيد الكربون")
            self.assertEqual(json.loads(row[1]), [button.text for button in buttons])
            self.assertEqual(row[2], 321)

    async def _create_general_button_game(self, db_path):
        async with aiosqlite.connect(db_path) as db:
            await db.executescript(SCHEMA)
            await db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at,"
                "options_json,message_id) VALUES(-10077,'عامة','سؤال؟','ثاني أكسيد الكربون',77,5,?,?,321)",
                (time.time() + 60, json.dumps([
                    "ثاني أكسيد الكربون", "الأكسجين", "النيتروجين", "الهيدروجين"
                ], ensure_ascii=False)),
            )
            await db.commit()

    @staticmethod
    def _game_callback(option_id):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-10077, type="supergroup"),
            message_id=321,
            edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
            answer=AsyncMock(),
        )
        return SimpleNamespace(
            data=f"gameanswer:1:{option_id}",
            message=message,
            from_user=SimpleNamespace(id=88, is_bot=False, full_name="المجيب"),
            answer=AsyncMock(),
        )

    async def test_general_button_wrong_answer_is_one_attempt_and_question_stays_open(self):
        """مثل مسابقة الأسئلة: الغلط يطلع للمجيب بس (بدون كشف الإجابة)، والسؤال يبقى للباقين."""
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-wrong.sqlite3"
            await self._create_general_button_game(db_path)
            query = self._game_callback(1)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
            ):
                await game_answer_button(query)
                self.assertIn("خطأ ياتنح", query.answer.await_args.args[0])
                self.assertNotIn("ثاني أكسيد الكربون", query.answer.await_args.args[0])
                query.message.edit_text.assert_not_awaited()
                again = self._game_callback(0)                       # نفس العضو ما له محاولة ثانية
                await game_answer_button(again)
                self.assertIn("محاولة وحدة", again.answer.await_args.args[0])
                other = self._game_callback(0)
                other.from_user = SimpleNamespace(id=99, is_bot=False, full_name="سارة")
                await game_answer_button(other)
            text = other.message.edit_text.await_args.args[0]
            self.assertIn('🏆 الفائز: <a href="tg://user?id=99">سارة</a>', text)
            async with aiosqlite.connect(db_path) as db:
                row = await (await db.execute(
                    "SELECT status,winner_id FROM game_sessions WHERE id=1"
                )).fetchone()
            self.assertEqual(row, ("completed", 99))

    async def test_general_button_correct_answer_awards_group_bank_points(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-correct.sqlite3"
            await self._create_general_button_game(db_path)
            query = self._game_callback(0)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
            ):
                await game_answer_button(query)
            text = query.message.edit_text.await_args.args[0]
            self.assertIn("✅ الإجابة: <b>ثاني أكسيد الكربون</b>", text)
            self.assertIn('🏆 الفائز: <a href="tg://user?id=88">المجيب</a> (+5 نقاط)', text)
            self.assertNotIn("88</a>", text.replace("المجيب</a>", ""))       # الاسم مو الآيدي
            markup = query.message.edit_text.await_args.kwargs["reply_markup"]
            self.assertEqual(markup.inline_keyboard[0][0].callback_data, "gamere:1")
            async with aiosqlite.connect(db_path) as db:
                points = await (await db.execute(
                    "SELECT points FROM points WHERE chat_id=0 AND user_id=88"
                )).fetchone()
            self.assertEqual(points, (5,))

    async def test_text_answer_handler_does_not_consume_button_game_answers(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-filter.sqlite3"
            await self._create_general_button_game(db_path)
            message = SimpleNamespace(
                text="ثاني أكسيد الكربون",
                chat=SimpleNamespace(id=-10077, type="supergroup"),
                from_user=SimpleNamespace(id=88, is_bot=False),
            )
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
            ):
                self.assertFalse(await ActiveGameFilter()(message))


class SharedBankAndGamesTests(unittest.TestCase):
    def test_shared_bank_ledger_schema(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("points", tables)
            self.assertIn("points_ledger", tables)
            columns = {r[1] for r in db.execute("PRAGMA table_info(points_ledger)")}
            self.assertTrue({"chat_id", "user_id", "delta", "reason", "tx_key"}.issubset(columns))
        finally:
            db.close()

    def test_game_sessions_allow_several_active_questions_per_group(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                "VALUES(1,'لغز','سؤال','جواب',2,5,9999999999)"
            )
            if True:                                   # كل عضو يطلب سؤاله بنفس الوقت
                db.execute(
                    "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                    "VALUES(1,'رياضيات','سؤال آخر','جواب',3,5,9999999999)"
                )
            db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                "VALUES(2,'لغز','سؤال','جواب',2,5,9999999999)"
            )
        finally:
            db.close()

    def test_arabic_answer_normalization(self):
        self.assertEqual(normalize_answer("  إِجابة   صحيحة "), normalize_answer("اجابة صحيحة"))
        self.assertEqual(normalize_answer("على"), normalize_answer("علي"))
        self.assertTrue(is_correct_answer("المريخ", "عطارد|الزهرة|المريخ"))
        self.assertFalse(is_correct_answer("الأرض", "عطارد|الزهرة|المريخ"))

    def test_game_prompt_uses_real_line_breaks_and_escapes_html(self):
        prompt = format_game_prompt("لغز<&", "سؤال <اختبار>", 5, "3 دقائق")
        self.assertIn("\n", prompt)
        self.assertNotIn("\\n", prompt)
        self.assertIn("&lt;اختبار&gt;", prompt)

    def test_safe_entertainment_commands_are_registered(self):
        self.assertTrue({".روليت", ".أحكام", ".عقاب", ".كت تويت", ".زووم"}.issubset(SAFE_ENTERTAINMENT))
        self.assertTrue(all(SAFE_ENTERTAINMENT.values()))

    def test_initial_game_catalog_and_aliases(self):
        self.assertGreaterEqual(len(GAME_PACK), 10)
        self.assertEqual(GAME_ALIASES["حزورة"], "لغز")
        self.assertEqual(GAME_ALIASES["معاني"], "إنجليزي")
        self.assertEqual(GAME_ALIASES["بات"], "الأسرع")
        self.assertIn("المختلف", GAME_PACK)
        self.assertIn("الأسرع", GAME_PACK)
        self.assertIn("ترتيب", GAME_PACK)


class XOGameTests(unittest.TestCase):
    def test_winner_detection_all_directions(self):
        from zina.games import XO_COMMAND_PATTERN, xo_winner
        self.assertIsNotNone(XO_COMMAND_PATTERN.fullmatch(".اكس او"))
        self.assertIsNotNone(XO_COMMAND_PATTERN.fullmatch("اكس او"))
        self.assertEqual(xo_winner("XXX------"), "X")
        self.assertEqual(xo_winner("O---O---O"), "O")
        self.assertEqual(xo_winner("X---X---X"), "X")
        self.assertEqual(xo_winner("X-O-X-O--"), None)

    def test_xo_game_table_is_persistent(self):
        import sqlite3

        from zina.db import SCHEMA
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            columns = {row[1] for row in db.execute("PRAGMA table_info(xo_games)")}
            self.assertTrue({"chat_id", "message_id", "board", "status", "player_x", "player_o", "turn_user_id"}.issubset(columns))
            self.assertTrue({"rows", "cols", "name_x", "name_o", "created_by"}.issubset(columns))
            indexes = {row[1] for row in db.execute("PRAGMA index_list(xo_games)")}
            self.assertNotIn("idx_one_open_xo_game_per_group", indexes)   # أكثر من لعبة بنفس الوقت
        finally:
            db.close()


class XOAITests(unittest.IsolatedAsyncioTestCase):
    def test_ai_wins_blocks_and_never_loses_when_perfect(self):
        import random

        from zina import games
        rng = random.Random(1)
        self.assertEqual(games.xo_ai_move("OO-XX----", "O", rng), 2)   # يكسب
        self.assertEqual(games.xo_ai_move("XX-O-----", "O", rng), 2)   # يسد
        with patch.object(games, "XO_AI_MISTAKE", 0):
            def human_turns(board):  # كل حركات الإنسان الممكنة
                if games.xo_winner(board) or "-" not in board:
                    return [board]
                out = []
                for i, cell in enumerate(board):
                    if cell == "-":
                        after = board[:i] + "X" + board[i + 1:]
                        if games.xo_winner(after) or "-" not in after:
                            out.append(after)
                            continue
                        j = games.xo_ai_move(after, "O", rng)
                        out.extend(human_turns(after[:j] + "O" + after[j + 1:]))
                return out
            self.assertNotIn("X", {games.xo_winner(b) for b in human_turns("---------")})

    def test_mode_choice_buttons(self):
        from zina.games import xo_keyboard
        data = [b.callback_data for row in xo_keyboard(5, "---------", "waiting", None, None).inline_keyboard for b in row]
        self.assertEqual(data, ["xo:j:5", "xo:ai:5", "xo:h:5"])

    async def test_ai_game_flow(self):
        from zina import db, games
        with tempfile.TemporaryDirectory() as tmp, patch.object(db, "DB_PATH", f"{tmp}/x.db"):
            await db.init_db()
            game_id = (await db.execute(
                "INSERT INTO xo_games(chat_id,message_id,board,status) VALUES(-1,9,'---------','waiting')"
            )).lastrowid

            def query(data, uid=7):
                return SimpleNamespace(
                    data=data, from_user=SimpleNamespace(id=uid), answer=AsyncMock(),
                    message=SimpleNamespace(chat=SimpleNamespace(id=-1), message_id=9, edit_text=AsyncMock()),
                )
            q = query(f"xo:ai:{game_id}")
            await games.xo_callback(q)
            row = await db.one("SELECT player_x,player_o,status,turn_user_id FROM xo_games WHERE id=?", (game_id,))
            self.assertEqual(row, (7, games.XO_AI, "active", 7))
            self.assertIn("🤖 زينا", q.message.edit_text.await_args.args[0])
            other = query(f"xo:m:{game_id}:0", uid=8)
            await games.xo_callback(other)
            self.assertIn("ليس دورك", other.answer.await_args.args[0])
            await games.xo_callback(query(f"xo:m:{game_id}:4"))
            board, turn = await db.one("SELECT board,turn_user_id FROM xo_games WHERE id=?", (game_id,))
            self.assertEqual(board[4], "X")
            self.assertEqual(board.count("O"), 1)   # الذكاء رد على طول
            self.assertEqual(turn, 7)

    async def test_stale_game_is_replaced(self):
        from zina import db, games
        with tempfile.TemporaryDirectory() as tmp, patch.object(db, "DB_PATH", f"{tmp}/x.db"):
            await db.init_db()
            await db.execute("INSERT INTO xo_games(chat_id,message_id,status,player_x,player_o,turn_user_id,created_at) "
                             "VALUES(-1,9,'active',7,-1,7,datetime('now','-1 hour'))")
            message = SimpleNamespace(chat=SimpleNamespace(id=-1, type="supergroup"), reply=AsyncMock(),
                                      answer=AsyncMock(return_value=SimpleNamespace(message_id=10)))
            await games.start_xo_game(message)
            message.reply.assert_not_awaited()
            self.assertEqual((await db.one("SELECT COUNT(*) FROM xo_games WHERE status='waiting'"))[0], 1)


class ConcurrentQuestionGameTests(unittest.IsolatedAsyncioTestCase):
    """كل عضو يطلب سؤاله بنفس الوقت، والفائز يطلع باسمه، وزر «العب مرة ثانية» بنفس الرسالة."""

    async def asyncSetUp(self):
        from zina import db
        self.tmp = tempfile.TemporaryDirectory()
        self.path = f"{self.tmp.name}/g.db"
        self.patches = [patch.object(db, "DB_PATH", self.path), patch("zina.games.DB_PATH", self.path),
                        patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True))]
        for p in self.patches:
            p.start()
        await db.init_db()
        self.next_id = 500

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def _message(self, uid, text="", name="لاعب", reply_to=None):
        self.next_id += 1
        sent = SimpleNamespace(message_id=self.next_id)
        return SimpleNamespace(
            text=text, chat=SimpleNamespace(id=-5, type="supergroup"),
            from_user=SimpleNamespace(id=uid, is_bot=False, full_name=name),
            answer=AsyncMock(return_value=sent), reply=AsyncMock(), reply_to_message=reply_to)

    async def _statuses(self):
        async with aiosqlite.connect(self.path) as db:
            return await (await db.execute("SELECT id,created_by,status,message_id FROM game_sessions ORDER BY id")).fetchall()

    async def test_many_members_get_their_own_question_at_the_same_time(self):
        for uid in (1, 2, 3):
            message = self._message(uid)
            await start_game(message, "سؤال")
            self.assertIn("لعبة عامة", message.answer.await_args.args[0])
        rows = await self._statuses()
        self.assertEqual([(r[1], r[2]) for r in rows], [(1, "active"), (2, "active"), (3, "active")])
        self.assertEqual(len({r[3] for r in rows}), 3)                 # كل سؤال برسالته
        for _ in range(2):
            await start_game(self._message(1), "سؤال")
        message = self._message(1)
        await start_game(message, "سؤال")                              # الحد لكل عضو: 3
        self.assertIn("عندك 3 أسئلة شغالة", message.answer.await_args.args[0])

    async def test_short_s_command_starts_a_question(self):
        from zina import games
        self.assertIsNotNone(re.fullmatch(r"^\.?س$", "س"))
        with patch.object(games, "start_game", new=AsyncMock()) as start:
            await games.short_question_command(self._message(1, "س"))
        self.assertEqual(start.await_args.args[1], "سؤال")

    async def test_text_answers_go_to_the_right_question_and_show_winner_name(self):
        from zina import games
        with patch("zina.games.random.choice", side_effect=[("ما عاصمة اليمن؟", "صنعاء"), ("كم يساوي 12 × 8؟", "96")]):
            await start_game(self._message(1), "عواصم")
            await start_game(self._message(2), "رياضيات")
        answer = self._message(9, "96", name="خالد")
        self.assertTrue(await ActiveGameFilter()(answer))
        await games.game_answer_handler(answer)
        text = answer.reply.await_args.args[0]
        self.assertIn('الفائز: <a href="tg://user?id=9">خالد</a>', text)
        self.assertEqual(answer.reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data, "gamere:2")
        rows = await self._statuses()
        self.assertEqual([r[2] for r in rows], ["active", "completed"])  # سؤال العاصمة لسا مفتوح

    async def test_replay_button_starts_a_new_question_in_the_same_message(self):
        from zina import games
        message = self._message(1)
        await start_game(message, "سؤال")
        msg_id = (await self._statuses())[0][3]
        async with aiosqlite.connect(self.path) as db:
            await db.execute("UPDATE game_sessions SET status='completed' WHERE id=1")
            await db.commit()
        bot_message = SimpleNamespace(chat=SimpleNamespace(id=-5, type="supergroup"), message_id=msg_id,
                                      edit_text=AsyncMock())
        query = SimpleNamespace(data="gamere:1", message=bot_message, answer=AsyncMock(),
                                from_user=SimpleNamespace(id=4, is_bot=False, full_name="ريم"))
        await games.game_replay_button(query)
        self.assertIn("لعبة عامة", bot_message.edit_text.await_args.args[0])
        rows = await self._statuses()
        self.assertEqual((rows[1][1], rows[1][2], rows[1][3]), (4, "active", msg_id))
        again = SimpleNamespace(data="gamere:1", message=bot_message, answer=AsyncMock(),
                                from_user=SimpleNamespace(id=5, is_bot=False, full_name="س"))
        await games.game_replay_button(again)                          # الضغطة الثانية ما تفتح سؤالين
        self.assertIn("فيه سؤال شغال", again.answer.await_args.args[0])
        self.assertEqual(len(await self._statuses()), 2)

    async def test_time_out_reveals_answer_with_replay_button(self):
        from zina import games
        with patch("zina.games.random.choice", return_value=("ما عاصمة اليمن؟", "صنعاء")):
            await start_game(self._message(1), "عواصم")
        bot = SimpleNamespace(edit_message_text=AsyncMock())
        await games._game_timeout(bot, 1, -1)
        text = bot.edit_message_text.await_args.args[0]
        self.assertIn("انتهى الوقت", text)
        self.assertIn("صنعاء", text)
        self.assertEqual(bot.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,
                         "gamere:1")
        self.assertEqual((await self._statuses())[0][2], "expired")


class XOBoardsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from zina import db
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(db, "DB_PATH", f"{self.tmp.name}/x.db")
        self.patch.start()
        await db.init_db()
        self.mid = 100

    async def asyncTearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    async def _start(self, uid=7, name="أحمد"):
        from zina import games
        self.mid += 1
        message = SimpleNamespace(chat=SimpleNamespace(id=-1, type="supergroup"), reply=AsyncMock(),
                                  from_user=SimpleNamespace(id=uid, full_name=name),
                                  answer=AsyncMock(return_value=SimpleNamespace(message_id=self.mid)))
        await games.start_xo_game(message)
        return message, self.mid

    def _query(self, data, mid, uid=7, name="أحمد"):
        return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, full_name=name), answer=AsyncMock(),
                               message=SimpleNamespace(chat=SimpleNamespace(id=-1), message_id=mid, edit_text=AsyncMock()))

    async def _game_id(self, mid):
        from zina import db
        return (await db.one("SELECT id FROM xo_games WHERE message_id=?", (mid,)))[0]

    def test_bigger_boards_need_four_in_a_row(self):
        from zina.games import xo_lines, xo_need, xo_winner
        self.assertEqual((xo_need(3, 3), xo_need(5, 6), xo_need(6, 8)), (3, 4, 4))
        empty = "-" * 30
        def put(board, cells, s="X"):
            return "".join(s if i in cells else c for i, c in enumerate(board))
        self.assertIsNone(xo_winner(put(empty, {0, 1, 2}), 5, 6))               # 3 ما تكفي
        self.assertEqual(xo_winner(put(empty, {2, 3, 4, 5}), 5, 6), "X")        # أفقي
        self.assertEqual(xo_winner(put(empty, {1, 7, 13, 19}, "O"), 5, 6), "O")  # عمودي
        self.assertEqual(xo_winner(put(empty, {0, 7, 14, 21}), 5, 6), "X")      # مائل
        self.assertEqual(xo_winner(put(empty, {5, 10, 15, 20}), 5, 6), "X")     # مائل عكسي
        self.assertIsNone(xo_winner(put(empty, {4, 5, 6, 7}), 5, 6))            # ما يلف للصف الثاني
        self.assertTrue(all(len(line) == 4 for line in xo_lines(6, 8)))

    def test_ai_and_hint_on_big_board(self):
        import random

        from zina import games
        rng = random.Random(3)
        board = list("-" * 48)
        for i in (0, 1, 2):
            board[i] = "X"
        board = "".join(board)
        self.assertEqual(games.xo_ai_move(board, "O", rng, 6, 8), 3)            # يسد
        self.assertEqual(games.xo_hint(board, 6, 8, "X"), (3, "win"))
        board = board[:3] + "O" + board[4:]
        for i in (9, 17, 25):
            board = board[:i] + "O" + board[i + 1:]
        self.assertEqual(games.xo_ai_move(board, "O", rng, 6, 8), 33)           # يكسب عمودي
        self.assertEqual(games.xo_hint(board, 6, 8, "X"), (33, "block"))
        # لعبة كاملة عشوائية: ما يلعب بخانة محجوزة وما يعلق
        board = "-" * 48
        turn = "X"
        while not games.xo_winner(board, 6, 8) and "-" in board:
            i = games.xo_ai_move(board, turn, rng, 6, 8)
            self.assertEqual(board[i], "-")
            board = board[:i] + turn + board[i + 1:]
            turn = "O" if turn == "X" else "X"

    async def test_full_flow_size_choice_names_hint_and_replay(self):
        from zina import db, games
        message, mid = await self._start()
        markup = message.answer.await_args.kwargs["reply_markup"]
        self.assertEqual([b.text for b in markup.inline_keyboard[0]], ["3×3", "5×6", "6×8"])
        self.assertEqual(markup.inline_keyboard[1][0].text, "❓ طريقة اللعب")
        gid = await self._game_id(mid)
        stranger = self._query(f"xo:s:{gid}:6", mid, uid=8)
        await games.xo_callback(stranger)
        self.assertIn("لعبة غيرك", stranger.answer.await_args.args[0])
        help_q = self._query(f"xo:h:{gid}", mid, uid=8)
        await games.xo_callback(help_q)
        self.assertIn("3 علامات", help_q.answer.await_args.args[0])
        await games.xo_callback(self._query(f"xo:s:{gid}:6", mid))
        self.assertEqual((await db.one("SELECT rows,cols,length(board) FROM xo_games WHERE id=?", (gid,))), (6, 8, 48))
        q = self._query(f"xo:ai:{gid}", mid)
        await games.xo_callback(q)
        text = q.message.edit_text.await_args.args[0]
        self.assertIn('<a href="tg://user?id=7">أحمد</a>', text)           # الاسم مو الآيدي
        self.assertNotIn(">7<", text)
        self.assertIn("4 علامات", text)
        rows = q.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([len(r) for r in rows[:6]], [8] * 6)
        self.assertEqual([b.text for b in rows[6]], ["❓ طريقة اللعب", "💡 تلميح"])
        hint = self._query(f"xo:t:{gid}", mid)
        await games.xo_callback(hint)
        self.assertIn("💡", hint.answer.await_args.args[0])
        cells = [b.text for r in hint.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[:6] for b in r]
        self.assertEqual(cells.count("💡"), 1)
        # نخلص اللعبة: الإنسان يفوز بصف 4
        await db.execute("UPDATE xo_games SET board=? WHERE id=?", ("XXX-" + "O" * 3 + "-" * 41, gid))
        win = self._query(f"xo:m:{gid}:3", mid)
        await games.xo_callback(win)
        text = win.message.edit_text.await_args.args[0]
        self.assertIn('الفائز: <a href="tg://user?id=7">أحمد</a>', text)
        last = win.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[-1][0]
        self.assertEqual((last.text, last.callback_data), ("🔁 العب مرة ثانية", f"xo:r:{gid}"))
        outsider = self._query(f"xo:r:{gid}", mid, uid=8)
        await games.xo_callback(outsider)
        self.assertIn("للاعبين نفسهم", outsider.answer.await_args.args[0])
        await games.xo_callback(self._query(f"xo:r:{gid}", mid))
        row = await db.one("SELECT board,status,player_x,player_o,turn_user_id FROM xo_games WHERE id=?", (gid,))
        self.assertEqual(row, ("-" * 48, "active", 7, games.XO_AI, 7))

    async def test_two_games_at_once_and_pvp_replay_swaps_who_starts(self):
        from zina import db, games
        _m1, mid1 = await self._start(uid=7)
        _m2, mid2 = await self._start(uid=8, name="سالم")
        g1, g2 = await self._game_id(mid1), await self._game_id(mid2)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM xo_games WHERE status='waiting'"))[0], 2)
        await games.xo_callback(self._query(f"xo:s:{g2}:3", mid2, uid=8))
        await games.xo_callback(self._query(f"xo:j:{g2}", mid2, uid=8, name="سالم"))
        join = self._query(f"xo:j:{g2}", mid2, uid=9, name="منى")
        await games.xo_callback(join)
        text = join.message.edit_text.await_args.args[0]
        self.assertIn("سالم", text)
        self.assertIn("منى", text)
        await db.execute("UPDATE xo_games SET status='finished',board='XXXOO----' WHERE id=?", (g2,))
        await games.xo_callback(self._query(f"xo:r:{g2}", mid2, uid=9))
        row = await db.one("SELECT player_x,player_o,name_x,turn_user_id,status FROM xo_games WHERE id=?", (g2,))
        self.assertEqual(row, (9, 8, "منى", 9, "active"))
        self.assertEqual((await db.one("SELECT status FROM xo_games WHERE id=?", (g1,)))[0], "waiting")


class OldDatabaseUpgradeTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_one_game_per_group_limits_are_removed_without_touching_data(self):
        from zina import db
        with tempfile.TemporaryDirectory() as tmp:
            path = f"{tmp}/old.db"
            raw = sqlite3.connect(path)
            raw.executescript(
                "CREATE TABLE xo_games(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL,"
                " message_id INTEGER NOT NULL DEFAULT 0, board TEXT NOT NULL DEFAULT '---------',"
                " status TEXT NOT NULL DEFAULT 'waiting', player_x INTEGER, player_o INTEGER,"
                " turn_user_id INTEGER, created_at DATETIME DEFAULT CURRENT_TIMESTAMP);"
                "CREATE UNIQUE INDEX idx_one_open_xo_game_per_group ON xo_games(chat_id)"
                " WHERE status IN ('waiting','active');"
                "INSERT INTO xo_games(chat_id,status,player_x,player_o,turn_user_id,board)"
                " VALUES(-1,'active',1,2,2,'X--------');")
            raw.commit()
            raw.close()
            with patch.object(db, "DB_PATH", path):
                await db.init_db()
                self.assertEqual(await db.one("SELECT rows,cols,board,status FROM xo_games"),
                                 (3, 3, "X--------", "active"))
                await db.execute("INSERT INTO xo_games(chat_id,status) VALUES(-1,'waiting')")
                self.assertEqual((await db.one("SELECT COUNT(*) FROM xo_games WHERE chat_id=-1"))[0], 2)


class ContestTieTests(unittest.IsolatedAsyncioTestCase):
    async def test_tied_leaders_are_a_draw_not_a_random_winner(self):
        from zina import contests
        rows = [(1, "علي", "عضو", 3), (2, "منى", "عضو", 3), (3, "سالم", "عضو", 1)]
        with patch.object(contests, "all_rows", new=AsyncMock(return_value=rows)), \
                patch.object(contests, "one", new=AsyncMock(return_value=(5, 2))):
            text = await contests._contest_results_text(1, 1)
        self.assertIn("🤝 <b>تعادل على المركز الأول:</b>", text)
        self.assertIn("علي", text.split("\n")[2])
        self.assertIn("منى", text.split("\n")[2])
        self.assertNotIn("الفائز", text)
        self.assertEqual(text.count("🥇"), 2)                              # الاثنين نفس المركز
        self.assertIn("🥉", text)
        with patch.object(contests, "all_rows", new=AsyncMock(return_value=rows[1:])), \
                patch.object(contests, "one", new=AsyncMock(return_value=(5, 2))):
            text = await contests._contest_results_text(1, 1)
        self.assertIn("🏆 <b>الفائز:</b>", text)
        self.assertIn("منى", text)


if __name__ == "__main__":
    unittest.main()
