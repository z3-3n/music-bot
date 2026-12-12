"""«تفعيل/تعطيل الترحيب» (و«ترحيب تشغيل/ايقاف») توقف/ترجع ترحيب القروب وترحيب القناة بالمشتركين."""
import datetime
import unittest

from aiogram import methods as M
from aiogram.types import Chat, ChatMemberLeft, ChatMemberMember, ChatMemberOwner, ChatMemberUpdated, Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina import channel_bridge

CHANNEL = Chat(id=-1007770002, type="channel", title="قناة")
CH_OWNER = User(id=5250, is_bot=False, first_name="Boss")
NEWBIE = User(id=5251, is_bot=False, first_name="New")


class WelcomeToggleTests(DispatcherHarness):
    async def asyncSetUp(self):
        channel_bridge._CREATOR_CACHE.clear()
        await super().asyncSetUp()

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetChatAdministrators) and method.chat_id == CHANNEL.id:
            self.calls.append(method)
            return [ChatMemberOwner(user=CH_OWNER, status="creator", is_anonymous=False)]
        if isinstance(method, M.GetChatMember) and method.chat_id == CHANNEL.id and method.user_id == CH_OWNER.id:
            self.calls.append(method)
            return ChatMemberOwner(user=CH_OWNER, status="creator", is_anonymous=False)
        return await super()._fake(method, request_timeout)

    def sent_to(self, chat_id):
        return [getattr(c, "text", None) or getattr(c, "caption", None)
                for c in self.calls if isinstance(c, (M.SendMessage, M.SendPhoto)) and c.chat_id == chat_id]

    async def group_join(self):
        self.calls.clear()
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=NEWBIE, new_chat_members=[NEWBIE])
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return self.sent_to(GROUP.id)

    async def channel_join(self):
        self.calls.clear()
        event = ChatMemberUpdated(chat=CHANNEL, from_user=NEWBIE, date=datetime.datetime.now(),
                                  old_chat_member=ChatMemberLeft(user=NEWBIE, status="left"),
                                  new_chat_member=ChatMemberMember(user=NEWBIE, status="member"))
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), chat_member=event))
        return self.sent_to(CHANNEL.id)

    async def post(self, text):
        self.calls.clear()
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=CHANNEL,
                          sender_chat=CHANNEL, text=text)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), channel_post=message))
        return self.sent_to(CHANNEL.id)

    async def test_group_toggle(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        self.assertTrue(await self.group_join())                      # مفعّل افتراضياً
        self.calls.clear()
        await self.say(owner, "تعطيل الترحيب")
        self.assertIn("⛔ تم تعطيل الترحيب", self.sent_to(GROUP.id))
        self.assertEqual(await self.group_join(), [])
        self.calls.clear()
        await self.say(owner, "تفعيل الترحيب")
        self.assertIn("✅ تم تفعيل الترحيب", self.sent_to(GROUP.id))
        self.assertTrue(await self.group_join())
        # الصيغة القديمة باقية
        self.calls.clear()
        await self.say(owner, "ترحيب ايقاف")
        self.assertEqual(await self.group_join(), [])

    async def test_member_cannot_toggle(self):
        self.calls.clear()
        await self.say(User(id=5299, is_bot=False, first_name="M"), "تعطيل الترحيب")
        self.assertIn("هذا الأمر للمدير أو الرتب الأعلى فقط.", self.sent_to(GROUP.id))
        self.assertTrue(await self.group_join())

    async def test_channel_toggle(self):
        self.assertTrue(await self.channel_join())                    # القناة ترحب افتراضياً
        self.assertEqual(await self.post("تعطيل الترحيب"), ["⛔ تم تعطيل الترحيب"])
        self.assertEqual(await self.channel_join(), [])
        self.assertEqual(await self.post("تفعيل الترحيب"), ["✅ تم تفعيل الترحيب"])
        self.assertTrue(await self.channel_join())
        await self.post("ترحيب ايقاف")
        self.assertEqual(await self.channel_join(), [])


if __name__ == "__main__":
    unittest.main()
