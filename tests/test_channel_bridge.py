"""أوامر البوت بالقناة: المنشور اللي هو أمر معروف يمشي كأنه رسالة من مالك القناة، وغيره ما ينلمس."""
import datetime
import unittest

from aiogram import methods as M
from aiogram.types import Chat, ChatMemberOwner, Message, Update, User

from dispatcher_harness import DispatcherHarness
from zina import channel_bridge, judgment_game

CHANNEL = Chat(id=-1007770001, type="channel", title="قناة")
CH_OWNER = User(id=5150, is_bot=False, first_name="Boss")


class ChannelBridgeTests(DispatcherHarness):
    async def asyncSetUp(self):
        channel_bridge._CREATOR_CACHE.clear()
        judgment_game.GAMES.clear()
        await super().asyncSetUp()

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetChatAdministrators) and method.chat_id == CHANNEL.id:
            self.calls.append(method)
            return [ChatMemberOwner(user=CH_OWNER, status="creator", is_anonymous=False)]
        if isinstance(method, M.GetChatMember) and method.chat_id == CHANNEL.id and method.user_id == CH_OWNER.id:
            self.calls.append(method)
            return ChatMemberOwner(user=CH_OWNER, status="creator", is_anonymous=False)
        return await super()._fake(method, request_timeout)

    async def post(self, text):
        self.calls.clear()
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=CHANNEL,
                          sender_chat=CHANNEL, text=text)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), channel_post=message))
        return [c for c in self.calls if isinstance(c, (M.SendMessage, M.SendPhoto)) and c.chat_id == CHANNEL.id]

    async def test_commands_reply_in_channel(self):
        for text in ("ايدي", "الاوامر", "احكام", "شبيهي", "س", "اكس او", "نكتة", "الالعاب", "توب",
                     "رتبتي", "المالك", "المطور", "الردود", "قوانين", "صلاحياتي", "تحدي", "زينا الاوامر"):
            self.assertTrue(await self.post(text), f"no reply in channel for {text!r}")
        out = await self.post("رتبتي")
        self.assertEqual(out[0].text, "👑 رتبتك: <b>مالك المجموعة</b>")

    async def test_normal_posts_untouched(self):
        for text in ("صباح الخير يا جماعة", "هلا", "منشور جديد 🔥", "شبيهي اليوم كان حلو"):
            self.calls.clear()
            await self.post(text)
            touched = [c for c in self.calls if isinstance(c, (M.SendMessage, M.SendPhoto, M.DeleteMessage,
                                                               M.RestrictChatMember, M.BanChatMember))]
            self.assertEqual(touched, [], text)

    async def test_judgment_game_in_channel(self):
        sent = await self.post("احكام")
        url = sent[0].reply_markup.inline_keyboard[0][0].url
        payload = url.split("start=")[1]
        for uid, name in ((91, "Ali"), (92, "Huda")):
            await self.say_private(User(id=uid, is_bot=False, first_name=name), f"/start {payload}")
        joined = [c.text for c in self.calls if isinstance(c, M.SendMessage) and c.chat_id == CHANNEL.id]
        self.assertIn('🎮 <a href="tg://user?id=92">Huda</a> دخل في اللعبة', joined)
        out = await self.post("نعم")
        self.assertTrue(out and out[0].text.startswith("⚖️ تم اختيار "), out)
        self.assertEqual(await self.post("نعم يا جماعة"), [])


if __name__ == "__main__":
    unittest.main()
