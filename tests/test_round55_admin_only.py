"""R55: زينا ما تشتغل بالقروب إلا إذا كانت مشرفة."""
import datetime
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.methods import GetChatMember, GetMe, SendMessage
from aiogram.types import (CallbackQuery, Chat, ChatMemberAdministrator, ChatMemberLeft, ChatMemberMember,
                           ChatMemberUpdated, Message, User)

from zina import admin_gate

BOT = User(id=999, is_bot=True, first_name="Zeena", username="z3_3nbot")
GROUP = Chat(id=-1001234567890, type="supergroup", title="قروب")
PERSON = User(id=55, is_bot=False, first_name="عضو")


def _admin():
    return ChatMemberAdministrator(user=BOT, status="administrator", can_be_edited=False, is_anonymous=False,
                                   can_manage_chat=True, can_delete_messages=True, can_manage_video_chats=True,
                                   can_restrict_members=True, can_promote_members=False, can_change_info=True,
                                   can_invite_users=True, can_post_stories=False, can_edit_stories=False,
                                   can_delete_stories=False)


class AdminGateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        admin_gate.clear()
        self.env = patch.dict("os.environ", {"ZEENA_REQUIRE_ADMIN": "1"})
        self.env.start()
        self.bot = Bot("123:abc")
        self.is_admin = False
        self.sent = []
        self.lookups = 0

        async def fake(method, request_timeout=None):
            if isinstance(method, GetMe):
                return BOT
            if isinstance(method, GetChatMember):
                self.lookups += 1
                return _admin() if self.is_admin else ChatMemberMember(user=BOT, status="member")
            if isinstance(method, SendMessage):
                self.sent.append(method.text)
                return Message(message_id=1, date=datetime.datetime.now(), chat=GROUP, from_user=BOT, text="x")
            return True
        async def call(_bot, method, request_timeout=None):
            return await fake(method, request_timeout)
        self.patch = patch.object(Bot, "__call__", new=call)
        self.patch.start()
        self.blocked = patch.object(admin_gate, "_blocked", new=AsyncMock(return_value=False))
        self.blocked.start()
        self.handled = []

    async def asyncTearDown(self):
        self.patch.stop()
        self.blocked.stop()
        self.env.stop()
        admin_gate.clear()
        await self.bot.session.close()

    async def handler(self, event, data):
        self.handled.append(event)
        return "ok"

    def message(self, text, chat=GROUP):
        return Message(message_id=7, date=datetime.datetime.now(), chat=chat, from_user=PERSON,
                       text=text).as_(self.bot)

    async def feed(self, event):
        return await admin_gate.AdminOnlyMiddleware()(self.handler, event, {"bot": self.bot})

    async def test_not_admin_ignores_and_warns_once(self):
        await self.feed(self.message("الاوامر"))
        await self.feed(self.message("ايدي"))
        await self.feed(self.message("هلا والله"))
        self.assertEqual(self.handled, [])
        self.assertEqual(self.sent, [admin_gate.NEED_ADMIN])          # تنبيه واحد بس
        self.assertEqual(self.lookups, 1)                              # الحالة محفوظة

    async def test_plain_chat_gets_no_warning(self):
        await self.feed(self.message("هلا والله"))
        self.assertEqual(self.sent, [])

    async def test_admin_works_normally(self):
        self.is_admin = True
        self.assertEqual(await self.feed(self.message("الاوامر")), "ok")
        self.assertEqual(self.sent, [])

    async def test_private_chat_always_works(self):
        private = Chat(id=PERSON.id, type="private", first_name="عضو")
        self.assertEqual(await self.feed(self.message("الاوامر", private)), "ok")
        self.assertEqual(self.lookups, 0)

    async def test_button_answers_with_alert(self):
        query = CallbackQuery(id="1", from_user=PERSON, chat_instance="x", data="menu",
                              message=self.message("x")).as_(self.bot)
        await self.feed(query)
        self.assertEqual(self.handled, [])

    async def test_can_turn_off_from_env(self):
        with patch.dict("os.environ", {"ZEENA_REQUIRE_ADMIN": "0"}):
            self.assertEqual(await self.feed(self.message("الاوامر")), "ok")

    async def test_promotion_unlocks_right_away(self):
        await self.feed(self.message("الاوامر"))
        self.assertEqual(self.handled, [])
        event = ChatMemberUpdated(chat=GROUP, from_user=PERSON, date=datetime.datetime.now(),
                                  old_chat_member=ChatMemberMember(user=BOT, status="member"),
                                  new_chat_member=_admin()).as_(self.bot)
        await self.feed(event)
        self.assertIn(admin_gate.NOW_ADMIN, self.sent)
        self.is_admin = False                                          # (ما نسأل تلجرام: الحالة من الحدث)
        self.assertEqual(await self.feed(self.message("الاوامر")), "ok")

    async def test_added_as_member_warns_immediately(self):
        event = ChatMemberUpdated(chat=GROUP, from_user=PERSON, date=datetime.datetime.now(),
                                  old_chat_member=ChatMemberLeft(user=BOT, status="left"),
                                  new_chat_member=ChatMemberMember(user=BOT, status="member")).as_(self.bot)
        await self.feed(event)
        self.assertEqual(self.sent, [admin_gate.NEED_ADMIN])


if __name__ == "__main__":
    unittest.main()
