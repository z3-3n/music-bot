"""«توكيل» لازم يعطي الموكَّل تحكم فعلي بأزرار المسابقة (عبر نفس ترتيب راوترات التشغيل)."""
import os
import sys
import uuid
import tempfile
import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.methods import AnswerCallbackQuery, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

import zina.db as db

CHAT = -10077
STARTER, DELEGATE, STRANGER, GROUP_OWNER = 55, 77, 88, 11


def _user(uid):
    return User(id=uid, is_bot=False, first_name=f"u{uid}")


class ContestDelegationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import main

        path = os.path.join(tempfile.mkdtemp(), "z.sqlite3")
        self._db_patches = [
            patch.object(module, "DB_PATH", path)
            for name, module in list(sys.modules.items())
            if (name == "zina" or name.startswith("zina.")) and hasattr(module, "DB_PATH")
        ]
        for item in self._db_patches:
            item.start()
        from zina.auto_clean import init_auto_clean_db
        from zina.competition_hub import init_competition_db
        from zina.contests import init_contests_db

        await db.init_db()
        await init_contests_db()
        await init_competition_db()
        await init_auto_clean_db()
        self._routers = self._all_routers(main)
        self.dispatcher = main.build_dispatcher()
        self.bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        draft = await db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state) VALUES(?,?,?,?,?)",
            (CHAT, STARTER, "manual", "number", "launched"),
        )
        await db.execute(
            "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) VALUES(?,?,?,?,?)",
            (draft.lastrowid, 1, "س؟", '["a","b","c","d"]', 0),
        )
        session = await db.execute(
            "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,status) VALUES(?,?,?,'active')",
            (draft.lastrowid, CHAT, STARTER),
        )
        self.session_id = session.lastrowid
        self.calls = []
        self.update_id = 0

    @staticmethod
    def _all_routers(main):
        return [value for name, value in vars(main).items() if name.endswith("_router")]

    async def asyncTearDown(self):
        await self.bot.session.close()
        for item in self._db_patches:
            item.stop()
        for router in self._routers:
            router._parent_router = None

    async def _feed(self, update):
        async def fake_call(bot_self, method, request_timeout=None):
            self.calls.append(method)
            return True

        async def status(_bot, _chat, user_id):
            return "creator" if user_id == GROUP_OWNER else "member"

        with (
            patch.object(Bot, "__call__", fake_call),
            patch("zina.roles._get_member_status", new=status),
            patch.object(Bot, "get_me", new=AsyncMock(return_value=User(id=999, is_bot=True, first_name="Z", username="z3_3nbot"))),
        ):
            await self.dispatcher.feed_update(self.bot, update)

    def _replies(self):
        return [c.text for c in self.calls if isinstance(c, SendMessage)]

    def _alerts(self):
        return [c.text or "" for c in self.calls if isinstance(c, AnswerCallbackQuery)]

    async def _say(self, uid, text, reply_to_uid=None):
        self.update_id += 1
        reply = None
        if reply_to_uid:
            reply = Message(message_id=500, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                            from_user=_user(reply_to_uid), text="مرحبا")
        await self._feed(Update(update_id=self.update_id, message=Message(
            message_id=600 + self.update_id, date=datetime.now(UTC),
            chat=Chat(id=CHAT, type="supergroup"), from_user=_user(uid), text=text,
            reply_to_message=reply,
        )))

    async def _press(self, uid, data):
        self.update_id += 1
        self.calls.clear()
        message = Message(message_id=40, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                          from_user=User(id=999, is_bot=True, first_name="Z"), text="ctl")
        await self._feed(Update(update_id=self.update_id, callback_query=CallbackQuery(
            id=uuid.uuid4().hex, chat_instance="1", data=data, message=message, from_user=_user(uid),
        )))

    async def _status(self):
        return (await db.one("SELECT status FROM contest_sessions WHERE id=?", (self.session_id,)))[0]

    async def test_delegate_controls_pause_resume_and_finish(self):
        # قبل التوكيل: مرفوض
        await self._press(DELEGATE, f"ct:pause:{self.session_id}")
        self.assertTrue(any("وكّله" in (t or "") for t in self._alerts() + self._replies()), self._replies())
        self.assertEqual(await self._status(), "active")

        await self._say(STARTER, "توكيل", reply_to_uid=DELEGATE)
        self.assertTrue(any("تم توكيل" in (t or "") for t in self._replies()), self._replies())
        row = await db.one("SELECT user_id FROM contest_delegations WHERE session_id=?", (self.session_id,))
        self.assertEqual(row[0], DELEGATE)

        await self._press(DELEGATE, f"ct:pause:{self.session_id}")
        self.assertEqual(await self._status(), "paused", self._alerts())
        await self._press(DELEGATE, f"ct:resume:{self.session_id}")
        self.assertEqual(await self._status(), "active", self._alerts())

        # شخص غريب ما زال مرفوض
        await self._press(STRANGER, f"ct:pause:{self.session_id}")
        self.assertEqual(await self._status(), "active")

        await self._press(DELEGATE, f"ct:finish:{self.session_id}")
        self.assertEqual(await self._status(), "finished", self._alerts())

    async def test_group_owner_can_delegate_and_control_without_starting(self):
        await self._press(GROUP_OWNER, f"ct:pause:{self.session_id}")
        self.assertEqual(await self._status(), "paused", self._alerts())
        await self._say(GROUP_OWNER, "توكيل", reply_to_uid=DELEGATE)
        self.assertTrue(any("تم توكيل" in (t or "") for t in self._replies()), self._replies())

    async def test_stranger_cannot_delegate(self):
        await self._say(STRANGER, "توكيل", reply_to_uid=DELEGATE)
        self.assertTrue(any("التوكيل متاح" in (t or "") for t in self._replies()), self._replies())
        self.assertIsNone(await db.one("SELECT 1 FROM contest_delegations"))

    async def test_zeena_prefix_also_delegates(self):
        await self._say(STARTER, "زينا توكيل", reply_to_uid=DELEGATE)
        self.assertIsNotNone(await db.one("SELECT 1 FROM contest_delegations"), self._replies())


if __name__ == "__main__":
    unittest.main()
