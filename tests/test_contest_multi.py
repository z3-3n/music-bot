"""أكثر من مسابقة أسئلة بنفس القروب + «انهاء المسابقة» لو انحذفت رسالتها."""
import json
import unittest
from unittest.mock import patch

from aiogram import methods as M
from aiogram.filters import CommandObject
from aiogram.types import User

import zina.db as zina_db
from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina import contests

OWNER = User(id=OWNER_ID, is_bot=False, first_name="Owner")


class MultiContestTests(DispatcherHarness):
    async def live_session(self, *, mode="number", question_message_id=None, creator=OWNER_ID):
        cur = await zina_db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) VALUES(?,?,?,?,'launched')",
            (GROUP.id, creator, "manual", mode),
        )
        draft_id = cur.lastrowid
        await zina_db.execute(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index,sent) "
            "VALUES(?,?,?,?,?,1)", (draft_id, 1, "س؟", json.dumps(["a", "b", "c", "d"]), 0),
        )
        cur = await zina_db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status,current_no,question_message_id) "
            "VALUES(?,?,?,'active',1,?)", (draft_id, GROUP.id, creator, question_message_id),
        )
        await zina_db.execute(
            "INSERT INTO contest_question_orders(session_id,question_no,order_json) VALUES(?,?,?)",
            (cur.lastrowid, 1, json.dumps([0, 1, 2, 3])),
        )
        return cur.lastrowid

    async def status(self, session_id):
        return (await zina_db.one("SELECT status FROM contest_sessions WHERE id=?", (session_id,)))[0]

    async def test_new_contest_setup_opens_while_another_is_live(self):
        await self.live_session()
        chat = type("C", (), {"id": OWNER_ID, "type": "private"})()
        answers = []

        class Msg:
            from_user = OWNER
            bot = self.bot

            async def answer(self, text, **_kw):
                answers.append(text)

        msg = Msg()
        msg.chat = chat
        with patch.object(contests, "_can_create_contest", return_value=True):
            await contests.contest_deep_start(msg, CommandObject(args=f"contest_manual_{GROUP.id}_{OWNER_ID}"))
        self.assertTrue(answers and "إعداد مسابقة جديدة" in answers[0], answers)
        self.assertEqual((await zina_db.one("SELECT COUNT(*) FROM contest_drafts WHERE chat_id=?", (GROUP.id,)))[0], 2)

    async def test_numeric_answer_goes_to_replied_contest_else_newest(self):
        old = await self.live_session(question_message_id=5001)
        new = await self.live_session(question_message_id=5002)

        def msg(reply_id):
            replied = type("R", (), {"message_id": reply_id})() if reply_id else None
            return type("M", (), {"chat": GROUP, "reply_to_message": replied})()

        self.assertEqual((await contests._numeric_target_session(msg(5001)))[0], old)
        self.assertEqual((await contests._numeric_target_session(msg(None)))[0], new)
        await zina_db.execute("UPDATE contest_questions SET sent=2 WHERE draft_id=(SELECT draft_id FROM contest_sessions WHERE id=?)", (new,))
        self.assertEqual((await contests._numeric_target_session(msg(None)))[0], old)   # سؤالها هي المفتوح

    async def test_end_contest_command(self):
        a = await self.live_session()
        b = await self.live_session()
        self.calls.clear()
        await self.say(User(id=31, is_bot=False, first_name="Mem"), "انهاء المسابقة")
        self.assertIn("إنهاء المسابقة متاح لمالك المجموعة أو بادئ المسابقة أو من وكّله.", self.replies())
        self.assertEqual(await self.status(a), "active")
        self.calls.clear()
        await self.say(OWNER, "انهاء المسابقة")
        self.assertIn("🛑 تم إنهاء 2 مسابقة.", self.replies())
        self.assertEqual((await self.status(a), await self.status(b)), ("finished", "finished"))
        self.calls.clear()
        await self.say(OWNER, "انهاء المسابقة")
        self.assertIn("لا توجد مسابقة قائمة في هذه المجموعة.", self.replies())

    async def test_end_by_reply_ends_only_that_one(self):
        a = await self.live_session(question_message_id=7001)
        b = await self.live_session(question_message_id=7002)
        import datetime

        from aiogram.types import Message, Update

        replied = Message(message_id=7001, date=datetime.datetime.now(), chat=GROUP, from_user=OWNER, text="q")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=OWNER, text="انهاء المسابقة", reply_to_message=replied)
        self.calls.clear()
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        self.assertIn("🛑 تم إنهاء المسابقة.", self.replies())
        self.assertEqual((await self.status(a), await self.status(b)), ("finished", "active"))
        sent = [c for c in self.calls if isinstance(c, M.SendMessage)]
        self.assertTrue(any("النتائج" in (c.text or "") or "انتهت" in (c.text or "") or "🏆" in (c.text or "") for c in sent))


if __name__ == "__main__":
    unittest.main()
