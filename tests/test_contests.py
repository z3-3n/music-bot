import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import contests, db
from zina.contests import (
    CONTEST_START_PATTERN,
    _parse_option_lines,
    _session_keyboard,
    answer_option_labels,
    can_create_contest_power,
    can_start_contest_power,
    can_stop_contest,
    can_transition_contest,
    map_numeric_answer,
    normalize_question,
    randomized_option_order,
)
from zina.roles import ROLE_POWER


class ContestAnswerMappingTests(unittest.TestCase):
    def test_number_maps_to_shuffled_original_index(self):
        order = [2, 0, 3, 1]
        self.assertEqual(map_numeric_answer(1, order), 2)
        self.assertEqual(map_numeric_answer(2, order), 0)
        self.assertEqual(map_numeric_answer(3, order), 3)
        self.assertEqual(map_numeric_answer(4, order), 1)

    def test_correct_answer_position_changes_on_adjacent_questions(self):
        for correct_index in range(4):
            for previous_position in range(4):
                with self.subTest(correct_index=correct_index, previous_position=previous_position):
                    for _ in range(25):
                        order = randomized_option_order(correct_index, previous_position)
                        self.assertEqual(set(order), set(range(4)))
                        self.assertNotEqual(order.index(correct_index), previous_position)

    def test_numeric_answer_modes_render_numbers_not_letters(self):
        self.assertEqual(answer_option_labels("number"), ("١", "٢", "٣", "٤"))
        self.assertEqual(answer_option_labels("number_en"), ("1", "2", "3", "4"))
        self.assertEqual(answer_option_labels("buttons"), ("أ", "ب", "ج", "د"))

    def test_invalid_number_is_rejected(self):
        order = [2, 0, 3, 1]
        self.assertIsNone(map_numeric_answer(0, order))
        self.assertIsNone(map_numeric_answer(5, order))

    def test_invalid_order_is_rejected(self):
        self.assertIsNone(map_numeric_answer(1, [0, 1, 2]))
        self.assertIsNone(map_numeric_answer(1, [0, 1, 2, 4]))

    def test_manual_options_accept_numbered_newlines_without_pipe(self):
        self.assertEqual(
            _parse_option_lines("1. صنعاء\n2. عدن\n3. تعز\n4. إب"),
            ["صنعاء", "عدن", "تعز", "إب"],
        )

    def test_question_normalization_ignores_case_and_spacing(self):
        self.assertEqual(normalize_question("  كم   عدد الكواكب؟ "), normalize_question("كم عدد الكواكب؟"))
        self.assertNotEqual(normalize_question("سؤال أول"), normalize_question("سؤال ثان"))


    def test_active_and_paused_keyboards_keep_finish_control(self):
        for status in ("active", "paused"):
            keyboard = _session_keyboard(42, status)
            callbacks = [
                button.callback_data
                for row in keyboard.inline_keyboard
                for button in row
            ]
            self.assertIn("ct:finish:42", callbacks)
        self.assertIn("ct:resume:42", [
            button.callback_data
            for row in _session_keyboard(42, "paused").inline_keyboard
            for button in row
        ])

class ContestStateTransitionTests(unittest.TestCase):
    def test_only_active_sessions_can_pause(self):
        self.assertTrue(can_transition_contest("active", "pause"))
        self.assertFalse(can_transition_contest("paused", "pause"))
        self.assertFalse(can_transition_contest("finished", "pause"))

    def test_only_paused_sessions_can_resume(self):
        self.assertTrue(can_transition_contest("paused", "resume"))
        self.assertFalse(can_transition_contest("active", "resume"))
        self.assertFalse(can_transition_contest("finished", "resume"))

    def test_finish_is_allowed_once_for_live_session_states(self):
        for status in ("active", "paused", "awaiting_more"):
            self.assertTrue(can_transition_contest(status, "finish"))
        self.assertFalse(can_transition_contest("finished", "finish"))

    def test_private_contest_deep_link_pattern_matches_start_payload(self):
        self.assertRegex("/start contest_manual_-100123_55", CONTEST_START_PATTERN)
        self.assertRegex("/start contest_ai_-100123_55", CONTEST_START_PATTERN)
        self.assertNotRegex("/start help", CONTEST_START_PATTERN)


class ContestPermissionTests(unittest.TestCase):
    def test_manual_and_ai_creation_use_distinct_minimum_ranks(self):
        self.assertFalse(can_create_contest_power(ROLE_POWER["مميز"], "manual"))
        self.assertTrue(can_create_contest_power(ROLE_POWER["مالك اساسي"], "manual"))
        self.assertFalse(can_create_contest_power(ROLE_POWER["مميز"], "ai"))
        self.assertTrue(can_create_contest_power(ROLE_POWER["مالك اساسي"], "ai"))

    def test_start_requires_basic_owner_or_higher(self):
        self.assertFalse(can_start_contest_power(ROLE_POWER["مالك"]))
        self.assertTrue(can_start_contest_power(ROLE_POWER["مالك اساسي"]))
        self.assertTrue(can_start_contest_power(ROLE_POWER["مطور"]))

    def test_stop_is_limited_to_group_owner_starter_or_delegated_user(self):
        self.assertFalse(can_stop_contest(False, False, False))
        self.assertTrue(can_stop_contest(True, False, False))
        self.assertTrue(can_stop_contest(False, True, False))
        self.assertTrue(can_stop_contest(False, False, True))


class ContestDatabaseAndCallbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "contest.sqlite3"))
        self.db_patch.start()
        await contests.init_contests_db()
        await db.execute(
            "CREATE TABLE roles(chat_id INTEGER,user_id INTEGER,role TEXT,PRIMARY KEY(chat_id,user_id))"
        )

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    async def test_contest_final_standings_link_each_player_name(self):
        from zina.contests import _finish_contest_locked

        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode) VALUES(-100123,55,'manual')"
        )
        session = await db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status,current_no,question_message_id) "
            "VALUES(?,?,?,'active',1,777)",
            (draft.lastrowid, -100123, 55),
        )
        await db.execute(
            "INSERT INTO contest_scores(session_id,user_id,display_name,rank_label,points) "
            "VALUES(?,77,'Winner Name','عضو',5)",
            (session.lastrowid,),
        )
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(), send_message=AsyncMock(),
            edit_message_reply_markup=AsyncMock(), delete_message=AsyncMock(),
        )

        self.assertTrue(await _finish_contest_locked(bot, session.lastrowid))
        text = bot.send_message.await_args.args[1]
        self.assertIn('<a href="tg://user?id=77">Winner Name</a>', text)

    async def test_live_contest_management_buttons_are_restricted_to_creator(self):
        from zina.contests import _is_contest_starter

        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode) VALUES(-100123,55,'manual')"
        )
        session = await db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status) "
            "VALUES(?,?,?,'active')",
            (draft.lastrowid, -100123, 55),
        )
        self.assertTrue(await _is_contest_starter(session.lastrowid, 55))
        self.assertFalse(await _is_contest_starter(session.lastrowid, 99))

    async def test_insert_ids_come_from_the_insert_connection(self):
        inserted = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode) VALUES(?,?,?)",
            (-100123, 55, "manual"),
        )
        self.assertGreater(inserted.lastrowid, 0)
        self.assertEqual(
            (await db.one("SELECT id FROM contest_drafts WHERE chat_id=?", (-100123,)))[0],
            inserted.lastrowid,
        )

    async def test_attempts_are_unique_per_user_question_and_scores_keep_rank(self):
        await db.execute("INSERT INTO contest_scores(session_id,user_id,rank_label,points) VALUES(1,2,'مالك',3)")
        await db.execute("INSERT INTO contest_attempts VALUES(1,1,2,0,10)")
        duplicate = await db.execute("INSERT OR IGNORE INTO contest_attempts VALUES(1,1,2,1,11)")
        self.assertEqual(duplicate.rowcount, 0)
        self.assertEqual(
            await db.one("SELECT selected_index FROM contest_attempts WHERE session_id=1 AND question_no=1 AND user_id=2"),
            (0,),
        )
        self.assertEqual(await db.one("SELECT rank_label,points FROM contest_scores WHERE session_id=1 AND user_id=2"),
                         ("مالك", 3))

    async def test_manual_wizard_saves_four_questions_in_order(self):
        inserted = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) "
            "VALUES(-100123,55,'manual','buttons','question')"
        )
        draft_id = inserted.lastrowid
        bot = SimpleNamespace()

        def wizard_message(text):
            return SimpleNamespace(
                chat=SimpleNamespace(type="private"),
                from_user=SimpleNamespace(id=55, is_bot=False),
                text=text, bot=bot, answer=AsyncMock(),
            )

        callback_index = 0

        def query(data):
            nonlocal callback_index
            callback_index += 1
            return SimpleNamespace(
                id=f"manual-callback-{callback_index}", data=data, from_user=SimpleNamespace(id=55), bot=bot,
                answer=AsyncMock(),
                message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
            )

        for number in range(1, 5):
            if number > 1:
                await contests.contest_callbacks(query(f"ct:add:{draft_id}"))
            await contests.private_contest_wizard(wizard_message(f"سؤال يدوي رقم {number}"))
            options = "1. صنعاء\n2. عدن\n3. تعز\n4. إب" if number == 1 else (
                f"1. خيار {number} أ\n2. خيار {number} ب\n3. خيار {number} ج\n4. خيار {number} د"
            )
            await contests.private_contest_wizard(wizard_message(options))
            await contests.contest_callbacks(query(f"ct:correct:{(number - 1) % 4}:{draft_id}"))

        rows = await db.all_rows(
            "SELECT question_no,question FROM contest_questions WHERE draft_id=? ORDER BY question_no",
            (draft_id,),
        )
        self.assertEqual(rows, [(n, f"سؤال يدوي رقم {n}") for n in range(1, 5)])

    async def test_manual_duplicate_is_blocked_across_recent_group_contests(self):
        old = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,state) VALUES(-100123,7,'manual','ready')"
        )
        await db.execute(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) "
            "VALUES(?,1,?,'[]',0)",
            (old.lastrowid, "ما عاصمة اليمن؟"),
        )
        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) "
            "VALUES(-100123,55,'manual','buttons','question')"
        )
        message = SimpleNamespace(
            chat=SimpleNamespace(type="private"), from_user=SimpleNamespace(id=55, is_bot=False),
            text="ما عاصمة اليمن؟", bot=SimpleNamespace(), answer=AsyncMock(),
        )
        await contests.private_contest_wizard(message)
        self.assertEqual(await db.one("SELECT state FROM contest_drafts WHERE id=?", (draft.lastrowid,)), ("question",))
        message.answer.assert_awaited_once()
        self.assertIn("آخر 1500 سؤال يدوي", message.answer.await_args.args[0])

    async def test_manual_question_can_repeat_only_after_1500_newer_questions(self):
        history = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,state) VALUES(-100123,7,'manual','ready')"
        )
        await db.execute(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) "
            "VALUES(?,1,'سؤال قديم؟','[]',0)", (history.lastrowid,),
        )
        import sqlite3
        connection = sqlite3.connect(db.DB_PATH)
        connection.executemany(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) VALUES(?,? ,?,'[]',0)",
            [(history.lastrowid, n, f"سؤال مختلف رقم {n}") for n in range(2, 1502)],
        )
        connection.commit()
        connection.close()

        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) "
            "VALUES(-100123,55,'manual','buttons','question')"
        )
        message = SimpleNamespace(
            chat=SimpleNamespace(type="private"), from_user=SimpleNamespace(id=55, is_bot=False),
            text="سؤال قديم", bot=SimpleNamespace(), answer=AsyncMock(),
        )
        await contests.private_contest_wizard(message)
        self.assertEqual(await db.one("SELECT state FROM contest_drafts WHERE id=?", (draft.lastrowid,)), ("options",))
        message.answer.assert_awaited_once()

    async def test_four_saved_questions_publish_in_order_and_remove_previous_message(self):
        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) "
            "VALUES(-100123,55,'manual','number','launched')"
        )
        draft_id = draft.lastrowid
        for number in range(1, 5):
            await db.execute(
                "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) "
                "VALUES(?,?,?,?,0)",
                (draft_id, number, f"سؤال {number}", json.dumps([f"إجابة {number}-{i}" for i in range(4)], ensure_ascii=False)),
            )
        session = await db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status,intro_message_id) "
            "VALUES(?,-100123,55,'active',999)", (draft_id,)
        )
        sent_ids = iter((1001, 1002, 1003, 1004))
        bot = SimpleNamespace(
            send_message=AsyncMock(side_effect=lambda *args, **kwargs: SimpleNamespace(message_id=next(sent_ids))),
            delete_message=AsyncMock(),
            unpin_chat_message=AsyncMock(),
        )
        published = []
        for expected in range(1, 5):
            self.assertTrue(await contests._publish_next(bot, session.lastrowid))
            state = await db.one("SELECT current_no,question_message_id FROM contest_sessions WHERE id=?", (session.lastrowid,))
            self.assertEqual(state, (expected, 1000 + expected))
            published.append(bot.send_message.await_args.args[1])
            await db.execute(
                "UPDATE contest_questions SET sent=2 WHERE draft_id=? AND question_no=?",
                (draft_id, expected),
            )
        self.assertEqual([f"السؤال {n}" in text for n, text in enumerate(published, 1)], [True] * 4)
        deleted_ids = [call.args[1] for call in bot.delete_message.await_args_list]
        self.assertEqual(deleted_ids, [999, 1001, 1002, 1003])

    async def test_callback_is_acknowledged_once_and_later_alert_is_visible(self):
        callback = SimpleNamespace(
            id="test-callback-fast-ack",
            answer=AsyncMock(),
            message=SimpleNamespace(answer=AsyncMock()),
        )
        await contests._safe_callback_answer(callback)
        await contests._safe_callback_answer(callback, "غير مسموح", show_alert=True)
        callback.answer.assert_awaited_once()
        callback.message.answer.assert_awaited_once_with("غير مسموح")

    async def test_button_answer_is_acknowledged_before_answer_processing(self):
        query = SimpleNamespace(
            id="answer-callback",
            data="ct:answer:12:3:1",
            from_user=SimpleNamespace(id=55),
            answer=AsyncMock(),
            message=SimpleNamespace(answer=AsyncMock()),
        )

        async def record_answer(*args):
            self.assertEqual(args[0], query)
            query.answer.assert_awaited_once_with(None, show_alert=False)

        with patch.object(contests, "_record_answer", new=AsyncMock(side_effect=record_answer)):
            await contests.contest_callbacks(query)
        query.answer.assert_awaited_once()

    async def test_correct_and_incorrect_answers_are_recorded_and_correct_answer_scores(self):
        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) "
            "VALUES(-100123,55,'manual','buttons','launched')"
        )
        await db.execute(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index,sent) "
            "VALUES(?,1,'سؤال',?,2,1)",
            (draft.lastrowid, json.dumps(["أ", "ب", "ج", "د"], ensure_ascii=False)),
        )
        session = await db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status,current_no,question_message_id) "
            "VALUES(?,-100123,55,'active',1,900)", (draft.lastrowid,)
        )
        bot = SimpleNamespace(edit_message_text=AsyncMock(), send_message=AsyncMock())
        wrong_event = SimpleNamespace(
            from_user=SimpleNamespace(id=66, is_bot=False, full_name="Wrong"), bot=bot,
        )
        correct_event = SimpleNamespace(
            from_user=SimpleNamespace(id=77, is_bot=False, full_name="Winner"), bot=bot,
        )

        self.assertFalse(await contests._record_answer(wrong_event, session.lastrowid, 1, 0))
        self.assertTrue(await contests._record_answer(correct_event, session.lastrowid, 1, 2))
        self.assertEqual(
            await db.one("SELECT selected_index FROM contest_attempts WHERE user_id=66"), (0,)
        )
        self.assertEqual(
            await db.one("SELECT user_id FROM contest_winners WHERE session_id=?", (session.lastrowid,)),
            (77,),
        )
        self.assertEqual(
            await db.one("SELECT points FROM contest_scores WHERE session_id=? AND user_id=77", (session.lastrowid,)),
            (1,),
        )


    async def _ai_draft(self, state="ai_count", pending=None):
        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,state,pending_json) VALUES(-100123,55,'ai',?,?)",
            (state, json.dumps(pending or {"category": "علوم", "level": "سهل"}, ensure_ascii=False)),
        )
        return draft.lastrowid

    async def test_ai_count_keyboard_offers_custom_count_after_thirty(self):
        draft_id = await self._ai_draft(state="ai_level")
        query = SimpleNamespace(
            id="lvl", data=f"ct:level:0:{draft_id}", from_user=SimpleNamespace(id=55),
            answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
        )
        await contests.contest_callbacks(query)
        markup = query.message.edit_text.await_args.kwargs["reply_markup"]
        labels = [b.text for row in markup.inline_keyboard for b in row]
        self.assertEqual(labels[-5:], ["30", "50", "100", "250", "✏️ اختيار عدد الأسئلة"])

    async def test_custom_ai_question_count_is_asked_then_saved(self):
        draft_id = await self._ai_draft()
        query = SimpleNamespace(
            id="cnt", data=f"ct:count:custom:{draft_id}", from_user=SimpleNamespace(id=55),
            answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
        )
        await contests.contest_callbacks(query)
        self.assertEqual(await db.one("SELECT state FROM contest_drafts WHERE id=?", (draft_id,)), ("ai_count_input",))
        self.assertIn("من 1 إلى 250", query.message.edit_text.await_args.args[0])

        def private(text):
            return SimpleNamespace(
                chat=SimpleNamespace(type="private", id=55), from_user=SimpleNamespace(id=55),
                text=text, bot=SimpleNamespace(), answer=AsyncMock(),
            )

        bad = private("251")
        self.assertEqual((await contests._private_draft(55))[5], "ai_count_input")
        await contests.private_contest_wizard(bad)
        self.assertIn("من 1 إلى", bad.answer.await_args.args[0])
        good = private("١٠٠")
        await contests.private_contest_wizard(good)
        state, pending = await db.one("SELECT state,pending_json FROM contest_drafts WHERE id=?", (draft_id,))
        self.assertEqual((state, json.loads(pending)["count"]), ("ai_answer_mode", 100))

    async def test_large_ai_counts_are_generated_in_batches(self):
        draft_id = await self._ai_draft(state="ai_generate")
        calls = []

        async def create(**kwargs):
            calls.append(kwargs["messages"][1]["content"])
            start = len(calls) * 100
            items = [
                {"question": f"سؤال رقم {start + i}", "options": ["أ", "ب", "ج", "د"], "correct_index": 1}
                for i in range(15)
            ]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=json.dumps(items, ensure_ascii=False)))])

        fake_ai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        message = SimpleNamespace(answer=AsyncMock())
        with patch.object(contests, "_ai", fake_ai):
            await contests._generate_ai_questions(
                message, draft_id, {"category": "علوم", "level": "سهل", "count": 40}
            )
        self.assertEqual(len(calls), 3)
        self.assertIn("العدد: 10", calls[-1])
        self.assertEqual(
            await db.one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?", (draft_id,)), (40,)
        )

    async def test_250_ai_questions_run_batches_in_parallel_with_progress(self):
        import asyncio

        draft_id = await self._ai_draft(state="ai_generate")
        running = {"now": 0, "max": 0, "calls": 0}

        async def create(**kwargs):
            running["calls"] += 1
            base = running["calls"] * 1000
            running["now"] += 1
            running["max"] = max(running["max"], running["now"])
            await asyncio.sleep(0)
            running["now"] -= 1
            items = [
                {"question": f"سؤال رقم {base + i}", "options": ["أ", "ب", "ج", "د"], "correct_index": 2}
                for i in range(15)
            ]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=json.dumps(items, ensure_ascii=False)))])

        fake_ai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with patch.object(contests, "_ai", fake_ai):
            await contests._generate_ai_questions(
                message, draft_id, {"category": "عامة", "level": "متوسط", "count": 250}
            )
        self.assertEqual(
            await db.one("SELECT COUNT(*),MAX(question_no) FROM contest_questions WHERE draft_id=?", (draft_id,)), (250, 250)
        )
        self.assertEqual(running["calls"], 17)
        self.assertEqual(running["max"], contests.AI_PARALLEL_BATCHES)
        self.assertIn("/250", message.edit_text.await_args_list[0].args[0])
        self.assertIn("250", message.answer.await_args.args[0])

    async def test_failed_batch_does_not_lose_the_rest(self):
        draft_id = await self._ai_draft(state="ai_generate")
        calls = []

        async def create(**kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("rate limited")
            items = [{"question": f"س {len(calls)}-{i}", "options": ["1", "2", "3", "4"], "correct_index": 0}
                     for i in range(15)]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=json.dumps(items, ensure_ascii=False)))])

        fake_ai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with patch.object(contests, "_ai", fake_ai):
            await contests._generate_ai_questions(message, draft_id, {"category": "عامة", "level": "سهل", "count": 45})
        self.assertEqual(await db.one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?", (draft_id,)), (45,))

    async def _live_session(self, questions=2):
        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) "
            "VALUES(-100123,55,'manual','buttons','launched')"
        )
        for n in range(1, questions + 1):
            await db.execute(
                "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index,sent) "
                "VALUES(?,?,?,?,1,?)",
                (draft.lastrowid, n, f"سؤال {n}", json.dumps(["أ", "ب", "ج", "د"], ensure_ascii=False),
                 1 if n == 1 else 0),
            )
        await db.execute(
            "INSERT INTO contest_question_orders(session_id,question_no,order_json) VALUES(1,1,'[0,1,2,3]')"
        )
        session = await db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status,current_no,question_message_id) "
            "VALUES(?,-100123,55,'active',1,900)", (draft.lastrowid,)
        )
        return draft.lastrowid, session.lastrowid

    async def test_question_keyboard_has_skip_button(self):
        datas = [b.callback_data for row in contests._question_keyboard(7).inline_keyboard for b in row]
        self.assertIn("ct:skip:7", datas)

    async def test_skip_reveals_answer_keeps_it_and_sends_next_question(self):
        draft_id, session_id = await self._live_session()
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(), delete_message=AsyncMock(),
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=901)),
        )
        query = SimpleNamespace(
            id="skip", data=f"ct:skip:{session_id}", from_user=SimpleNamespace(id=55), bot=bot,
            answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()),
        )
        await contests.contest_callbacks(query)
        reveal = bot.edit_message_text.await_args.kwargs
        self.assertIn("تم تخطي السؤال 1", reveal["text"])
        self.assertIn("الإجابة الصحيحة: <b>ب</b>", reveal["text"])
        self.assertIsNone(reveal["reply_markup"])
        bot.delete_message.assert_not_awaited()  # the reveal stays visible
        self.assertEqual(
            await db.one("SELECT current_no,question_message_id FROM contest_sessions WHERE id=?", (session_id,)),
            (2, 901),
        )
        self.assertIn("السؤال 2", bot.send_message.await_args.args[1])

    async def test_skip_is_only_for_the_contest_controller(self):
        _draft_id, session_id = await self._live_session()
        bot = SimpleNamespace(edit_message_text=AsyncMock(), send_message=AsyncMock())
        query = SimpleNamespace(
            id="skip2", data=f"ct:skip:{session_id}", from_user=SimpleNamespace(id=99), bot=bot,
            answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()),
        )
        with patch.object(contests, "is_group_creator", new=AsyncMock(return_value=False)):
            await contests.contest_callbacks(query)
        bot.edit_message_text.assert_not_awaited()

    async def test_timeout_without_winner_shows_the_correct_answer(self):
        _draft_id, session_id = await self._live_session(questions=1)
        bot = SimpleNamespace(edit_message_text=AsyncMock(), send_message=AsyncMock())
        self.assertTrue(await contests._close_question(bot, session_id, 1, None, None))
        text = bot.edit_message_text.await_args.kwargs["text"]
        self.assertIn("ولا أحد جاوب صح", text)
        self.assertIn("الإجابة الصحيحة: <b>ب</b>", text)


    async def test_finish_posts_winner_ranking_by_name_and_answer_counts_and_clears_next_button(self):
        draft_id, session_id = await self._live_session(questions=2)
        # question 1 resolved; question 2 never sent
        await db.execute("UPDATE contest_questions SET sent=2 WHERE draft_id=? AND question_no=1", (draft_id,))
        for user_id, name, points in ((77, "سارة", 3), (66, "محمد", 1)):
            await db.execute(
                "INSERT INTO contest_scores(session_id,user_id,display_name,rank_label,points) VALUES(?,?,?,?,?)",
                (session_id, user_id, name, "عضو", points),
            )
        # attempts: correct index is 1 → two correct, three wrong
        for user_id, selected in ((77, 1), (66, 1), (11, 0), (12, 2), (13, 3)):
            await db.execute(
                "INSERT INTO contest_attempts(session_id,question_no,user_id,selected_index,created_at) VALUES(?,1,?,?,0)",
                (session_id, user_id, selected),
            )
        bot = SimpleNamespace(
            send_message=AsyncMock(), edit_message_text=AsyncMock(),
            edit_message_reply_markup=AsyncMock(), delete_message=AsyncMock(),
        )
        self.assertTrue(await contests._finish_contest(bot, session_id, trigger_message_id=555))
        text = bot.send_message.await_args.args[1]
        self.assertLess(text.index("الفائز"), text.index("ترتيب النقاط"))
        self.assertIn("سارة</a> — 3 نقطة", text.split("ترتيب النقاط")[0])
        self.assertLess(text.index("سارة", text.index("ترتيب")), text.index("محمد"))
        self.assertNotIn("tg://user?id=77\">77", text)
        self.assertIn("✅ إجابات صحيحة: 2", text)
        self.assertIn("❌ إجابات خاطئة: 3", text)
        self.assertIn("❓ الأسئلة المطروحة: 1", text)
        # the message with «🚀 إرسال السؤال التالي» loses its buttons, the prompt is deleted
        bot.edit_message_reply_markup.assert_awaited_once_with(chat_id=-100123, message_id=900, reply_markup=None)
        bot.delete_message.assert_awaited_once_with(-100123, 555)

    async def test_finish_with_open_question_reveals_answer_instead_of_leaving_buttons(self):
        _draft_id, session_id = await self._live_session(questions=1)
        bot = SimpleNamespace(
            send_message=AsyncMock(), edit_message_text=AsyncMock(),
            edit_message_reply_markup=AsyncMock(), delete_message=AsyncMock(),
        )
        self.assertTrue(await contests._finish_contest(bot, session_id, trigger_message_id=900))
        kwargs = bot.edit_message_text.await_args.kwargs
        self.assertIsNone(kwargs["reply_markup"])
        self.assertIn("الإجابة الصحيحة: <b>ب</b>", kwargs["text"])
        bot.delete_message.assert_not_awaited()


    async def test_purge_drafts_removes_leftovers_but_keeps_live_contest_and_scores(self):
        live_draft, live_session = await self._live_session(questions=1)
        old = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,state) VALUES(-100123,55,'manual','launched')"
        )
        await db.execute(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index,sent) VALUES(?,1,'q','[\"a\",\"b\"]',0,2)",
            (old.lastrowid,),
        )
        finished = await db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status,current_no) VALUES(?,-100123,55,'finished',1)",
            (old.lastrowid,),
        )
        await db.execute(
            "INSERT INTO contest_scores(session_id,user_id,display_name,points) VALUES(?,7,'x',3)", (finished.lastrowid,)
        )
        await db.execute(
            "INSERT INTO contest_attempts(session_id,question_no,user_id,selected_index,created_at) VALUES(?,1,7,0,0)",
            (finished.lastrowid,),
        )
        stale = await self._ai_draft(state="ai_level")
        await db.execute(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) VALUES(?,1,'q','[]',0)",
            (stale,),
        )
        other_chat = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,state) VALUES(-999,55,'manual','ready')"
        )

        result = await contests.purge_contest_drafts(-100123)

        self.assertEqual(result["drafts"], 1)
        self.assertEqual(result["finished"], 1)
        self.assertEqual(result["questions"], 2)
        self.assertIsNone(await db.one("SELECT 1 FROM contest_drafts WHERE id=?", (stale,)))
        self.assertIsNotNone(await db.one("SELECT 1 FROM contest_drafts WHERE id=?", (other_chat.lastrowid,)))
        self.assertEqual((await db.one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?", (live_draft,)))[0], 1)
        self.assertEqual((await db.one("SELECT points FROM contest_scores WHERE session_id=?", (finished.lastrowid,)))[0], 3)
        self.assertEqual((await db.one("SELECT COUNT(*) FROM contest_attempts WHERE session_id=?", (finished.lastrowid,)))[0], 0)
        self.assertEqual((await db.one("SELECT status FROM contest_sessions WHERE id=?", (live_session,)))[0], "active")
        self.assertIn("تم مسح", contests.purge_report(result))

    async def test_results_message_has_purge_button_and_button_is_owner_only(self):
        _draft_id, session_id = await self._live_session(questions=1)
        bot = SimpleNamespace(
            send_message=AsyncMock(), edit_message_text=AsyncMock(),
            edit_message_reply_markup=AsyncMock(), delete_message=AsyncMock(),
        )
        await contests._finish_contest(bot, session_id)
        markup = bot.send_message.await_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, "ct:purge:-100123")

        stranger = SimpleNamespace(
            id="p", data="ct:purge:-100123", from_user=SimpleNamespace(id=999), answer=AsyncMock(),
            message=SimpleNamespace(edit_reply_markup=AsyncMock(), answer=AsyncMock()), bot=SimpleNamespace(),
        )
        with patch.object(contests, "power", new=AsyncMock(return_value=0)), \
             patch.object(contests, "purge_contest_drafts", new=AsyncMock()) as purge:
            await contests.contest_callbacks(stranger)
            purge.assert_not_awaited()
            starter = SimpleNamespace(
                id="p2", data="ct:purge:-100123", from_user=SimpleNamespace(id=55), answer=AsyncMock(),
                message=SimpleNamespace(edit_reply_markup=AsyncMock(), answer=AsyncMock()), bot=SimpleNamespace(),
            )
            purge.return_value = {"drafts": 0, "finished": 1, "questions": 1, "votes": 0}
            await contests.contest_callbacks(starter)
            purge.assert_awaited_once_with(-100123)
        starter.message.answer.assert_awaited()


if __name__ == "__main__":
    unittest.main()
