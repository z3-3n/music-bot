"""أوامر البوت بالقناة: المنشور اللي هو أمر معروف يمشي كأنه رسالة من مالك القناة، وغيره ما ينلمس."""
import datetime
import unittest

from aiogram import methods as M
from aiogram.types import (
    CallbackQuery, Chat, ChatMemberAdministrator, ChatMemberOwner, Message, Update, User,
)

from dispatcher_harness import DispatcherHarness
from zina import channel_bridge, judgment_game, roles

CHANNEL = Chat(id=-1007770001, type="channel", title="قناة")
CH_OWNER = User(id=5150, is_bot=False, first_name="Boss")
CH_ADMIN = User(id=5160, is_bot=False, first_name="Admin")   # مشرف بالقناة (مو صاحبها)
CH_ADMIN2 = User(id=5161, is_bot=False, first_name="Admin2")
SUB = User(id=5170, is_bot=False, first_name="Sub")          # مشترك (مو مشرف)


def _admin(user):
    flags = {name: True for name in (
        "can_be_edited", "can_manage_chat", "can_delete_messages", "can_manage_video_chats",
        "can_restrict_members", "can_promote_members", "can_change_info", "can_invite_users",
        "can_post_stories", "can_edit_stories", "can_delete_stories", "can_post_messages", "can_edit_messages")}
    return ChatMemberAdministrator(user=user, status="administrator", is_anonymous=False, **flags)


class ChannelBridgeTests(DispatcherHarness):
    async def asyncSetUp(self):
        channel_bridge._CREATOR_CACHE.clear()
        channel_bridge._ADMIN_CACHE.clear()
        roles.CHANNEL_IDS.clear()
        judgment_game.GAMES.clear()
        from zina.online_games.core import GAMES as OG
        OG.clear()
        await super().asyncSetUp()

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetChatAdministrators) and method.chat_id == CHANNEL.id:
            self.calls.append(method)
            return [ChatMemberOwner(user=CH_OWNER, status="creator", is_anonymous=False)]
        if isinstance(method, M.GetChatMember) and method.chat_id == CHANNEL.id and method.user_id == CH_OWNER.id:
            self.calls.append(method)
            return ChatMemberOwner(user=CH_OWNER, status="creator", is_anonymous=False)
        if isinstance(method, M.GetChatMember) and method.chat_id == CHANNEL.id and method.user_id in (CH_ADMIN.id, CH_ADMIN2.id):
            self.calls.append(method)
            return _admin(CH_ADMIN if method.user_id == CH_ADMIN.id else CH_ADMIN2)
        if isinstance(method, M.GetChatMember) and method.chat_id == CHANNEL.id and method.user_id == SUB.id:
            self.calls.append(method)
            from aiogram.types import ChatMemberMember
            return ChatMemberMember(user=SUB, status="member")
        if isinstance(method, M.GetChat) and method.chat_id == CHANNEL.id:
            self.calls.append(method)
            from aiogram.types import ChatFullInfo
            return ChatFullInfo(id=CHANNEL.id, type="channel", title="قناة", accent_color_id=0, max_reaction_count=11,
                                accepted_gift_types={"unlimited_gifts": False, "limited_gifts": False,
                                                     "unique_gifts": False, "premium_subscription": False})
        return await super()._fake(method, request_timeout)

    async def press(self, user, data, message_id=1):
        self.calls.clear()
        msg = Message(message_id=message_id, date=datetime.datetime.now(), chat=CHANNEL, sender_chat=CHANNEL, text="menu")
        query = CallbackQuery(id=str(next(self.ids)), from_user=user, chat_instance="ci", message=msg, data=data)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), callback_query=query))
        return [c for c in self.calls if isinstance(c, M.AnswerCallbackQuery)]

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

    async def test_posts_never_deleted_or_punished(self):
        for text in ["صباح الخير يا جماعة", "منشور جديد 🔥 https://example.com", *["خبر"] * 10]:
            self.calls.clear()
            await self.post(text)
            touched = [c for c in self.calls if isinstance(c, (M.DeleteMessage, M.RestrictChatMember, M.BanChatMember))]
            self.assertEqual(touched, [], text)

    async def test_bot_name_calls_reply(self):
        self.assertTrue(await self.post("بوت"))
        self.assertTrue(await self.post("زينا"))

    async def test_channel_admin_is_owner_and_can_press_owner_buttons(self):
        roles.remember_channel(CHANNEL.id)
        self.assertEqual(await roles.power(self.bot, CHANNEL.id, CH_ADMIN.id), roles.GROUP_OWNER_POWER)
        sent = await self.post("المسابقات")
        data = sent[0].reply_markup.inline_keyboard[0][0].callback_data
        self.assertTrue(data.startswith(f"comp:owner:{CH_OWNER.id}:"))
        answers = await self.press(CH_ADMIN, data)
        self.assertFalse([a for a in answers if a.text and "تخص صاحب الأمر" in a.text], answers)
        # عضو مو مشرف ← ما ينحسب للمالك
        answers = await self.press(User(id=5170, is_bot=False, first_name="Sub"), data)
        self.assertTrue([a for a in answers if a.text and "تخص صاحب الأمر" in a.text])

    async def test_channel_admin_full_contest_setup(self):
        roles.remember_channel(CHANNEL.id)
        owner = CH_OWNER.id
        await self.post("المسابقات")
        await self.press(CH_ADMIN, f"comp:owner:{owner}:section:votes")
        answers = await self.press(CH_ADMIN, f"comp:owner:{owner}:new:like")
        self.assertIn("تم إنشاء مسودة التصويت.", [a.text for a in answers])
        answers = await self.press(CH_ADMIN, "comp:settings:1")
        self.assertFalse([a for a in answers if a.text and "لا تملك" in a.text])
        await self.press(CH_ADMIN, "comp:ad:1")
        out = await self.post("إعلان المسابقة الكبرى 🎉")
        self.assertIn("✅ حُفظ مرجع الإعلان الأصلي بتنسيقه وكياناته.", [c.text for c in out])
        await self.press(CH_ADMIN, f"comp:owner:{owner}:draw:new")
        out = await self.post("جوال")
        self.assertIn("أرسل مدة السحب بالدقائق (1 إلى 10080).", [c.text for c in out])

    async def test_channel_admin_can_open_contest_setup_link(self):
        roles.remember_channel(CHANNEL.id)
        self.calls.clear()
        await self.say_private(CH_ADMIN, f"/start contest_manual_{CHANNEL.id}_{CH_OWNER.id}")
        texts = [c.text for c in self.calls if isinstance(c, M.SendMessage)]
        self.assertTrue([t for t in texts if "إعداد مسابقة جديدة" in t], texts)
        self.calls.clear()
        await self.say_private(User(id=5171, is_bot=False, first_name="Sub"), f"/start contest_manual_{CHANNEL.id}_{CH_OWNER.id}")
        self.assertIn("رابط إعداد المسابقة يخص صاحب الأمر الذي فتحه في المجموعة.",
                      [c.text for c in self.calls if isinstance(c, M.SendMessage)])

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


    async def test_challenge_game_in_channel_every_admin_joins_by_name(self):
        """«المشابه» بالقناة: كل مشرف يدخل باسمه (قبل: كلهم ينحسبون المالك ← «أنت داخل ✅» وما ينضافون)،
        وأي مشرف يدير اللعبة (الجولات/ابدأ)، والمشترك يلعب بس ما يدير."""
        from zina.online_games.core import GAMES as OG

        sent = await self.post("المشابه")
        self.assertTrue(sent)
        game = next(iter(OG.values()))
        self.assertEqual(game.players, [])                              # ما ندري مين نشر ← محد ينضاف تلقائي
        join = f"og:{game.gid}:j"
        for user in (CH_ADMIN, CH_ADMIN2, CH_OWNER, SUB):
            answers = await self.press(user, join)
            self.assertIn("✅ دخلت اللعبة", [a.text for a in answers], user.first_name)
        self.assertEqual([p.id for p in game.players], [CH_ADMIN.id, CH_ADMIN2.id, CH_OWNER.id, SUB.id])
        self.assertIn("أنت داخل ✅", [a.text for a in await self.press(CH_ADMIN, join)])
        self.assertIn("بس اللي بدأ اللعبة يختار عدد الجولات 🙂",
                      [a.text for a in await self.press(SUB, f"og:{game.gid}:n:15")])
        self.assertIn("✅ 15 جولة", [a.text for a in await self.press(CH_ADMIN2, f"og:{game.gid}:n:15")])
        self.assertIn("بس اللي بدأ اللعبة يبدأها.", [a.text for a in await self.press(SUB, f"og:{game.gid}:s")])
        self.assertEqual(game.phase, "lobby")
        await self.press(CH_ADMIN, f"og:{game.gid}:s")
        self.assertEqual((game.phase, game.total), ("play", 15))
        target = game.target
        answers = await self.press(CH_ADMIN2, f"og:{game.gid}:c:{game.round}.{target}")
        self.assertFalse([a for a in answers if a.text and "مو باللعبة" in a.text])
        self.assertEqual(game.player(CH_ADMIN2.id).score, 1)            # النقطة للمشرف نفسه (مو للمالك)
        self.assertEqual(game.player(CH_OWNER.id).score, 0)
        for g in list(OG.values()):
            await g.cancel("test")

    async def test_channel_admin_leaves_or_cancels_challenge_lobby(self):
        from zina.online_games.core import GAMES as OG

        await self.post("المشابه")
        game = next(iter(OG.values()))
        await self.press(CH_ADMIN, f"og:{game.gid}:j")
        await self.press(SUB, f"og:{game.gid}:j")
        self.assertIn("طلعت من اللعبة.", [a.text for a in await self.press(CH_ADMIN, f"og:{game.gid}:x")])
        self.assertEqual([p.id for p in game.players], [SUB.id])     # اللاعب المشرف يطلع بس
        await self.press(SUB, f"og:{game.gid}:x")
        self.assertIn(game.phase, ("lobby",))
        self.assertIn("انلغت.", [a.text for a in await self.press(CH_ADMIN2, f"og:{game.gid}:x")])   # مشرف مو لاعب ← يلغي
        self.assertNotIn(game.gid, OG)

    def test_only_game_buttons_keep_own_identity(self):
        self.assertEqual(channel_bridge.OWN_IDENTITY_PREFIXES, ("og:", "ogm:"))


if __name__ == "__main__":
    unittest.main()
