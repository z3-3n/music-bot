"""الجولة 42: «اضف ردي مميز» — نفس «اضف ردي» بس كلمة الرد تشتغل حتى داخل جملة (لحالها). + بميزات زينا."""
import datetime
from unittest.mock import patch

from aiogram import methods as M
from aiogram.types import Message, Update

from dispatcher_harness import GROUP, DispatcherHarness
from zina import command_menu as cm
from zina.db import execute, one


class MySpecialReplyTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await execute("INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(?,'member_replies',1) "
                      "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=1", (GROUP.id,))

    async def reply_say(self, user, text, to_text):
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=user,
                          text=to_text)
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=user,
                          text=text, reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))

    def got_reply(self, text):
        return any(text in t for t in self.replies())

    def got_card(self, owner):
        """R68: «اضف ردي» يتجاهل الرسالة المردود عليها ← الرد بطاقة صاحبه (رابط باسمه)."""
        texts = [getattr(c, "text", None) or getattr(c, "caption", None) or "" for c in self.calls
                 if isinstance(c, (M.SendMessage, M.SendPhoto))]
        return any(f"tg://user?id={owner.id}" in t and "يوزر" in t for t in texts)

    async def test_special_keyword_works_inside_a_sentence(self):
        owner = self.member()
        await self.reply_say(owner, "اضف ردي مميز", "هلا هلا بعبود 🌹")
        self.assertTrue(self.got_reply("داخل كلام"), self.replies())
        self.calls.clear()
        await self.say(owner, "عبود")
        self.assertTrue(self.got_reply("المميز"), self.replies())
        row = await one("SELECT keyword,special FROM member_replies WHERE chat_id=? AND user_id=?", (GROUP.id, owner.id))
        self.assertEqual(row, ("عبود", 1))
        other = self.member()
        for text in ("وينك يا عبود؟", "عبود", "يا عبود، تعال"):
            self.calls.clear()
            with patch("zina.member_replies._notify_reply_owner"):
                await self.say(other, text)
            self.assertTrue(self.got_card(owner), (text, self.calls))
        for text in ("عبودي وينك", "كيفكم"):
            self.calls.clear()
            await self.say(other, text)
            self.assertFalse(self.got_card(owner), text)

    async def test_normal_reply_still_needs_the_exact_message(self):
        owner = self.member()
        await self.reply_say(owner, "اضف ردي", "رد عادي 👋")
        self.calls.clear()
        await self.say(owner, "سمسم")
        other = self.member()
        self.calls.clear()
        await self.say(other, "وينك يا سمسم")
        self.assertFalse(self.got_card(owner))
        self.calls.clear()
        with patch("zina.member_replies._notify_reply_owner"):
            await self.say(other, "سمسم")
        self.assertTrue(self.got_card(owner), self.calls)

    async def test_saving_has_no_toggle_buttons(self):
        """«اضف ردي» و«اضف ردي مميز» يحفظون وبس — بدون أزرار «تفعيل ردي» و«ردي بالصورة»."""
        for command, word in (("اضف ردي", "سمسم"), ("اضف ردي مميز", "عبود")):
            owner = self.member()
            await self.say(owner, command)
            self.calls.clear()
            await self.say(owner, word)
            saved = [c for c in self.calls if isinstance(c, M.SendMessage) and "تم حفظ ردك" in c.text]
            self.assertEqual(len(saved), 1, command)
            self.assertIsNone(saved[0].reply_markup, command)
            self.assertIn(word, saved[0].text)
        self.calls.clear()
        await self.say(owner, "إعدادات ردي")                       # الإعدادات لسا موجودة لمن يبغاها
        self.assertTrue([c for c in self.calls if isinstance(c, M.SendMessage) and c.reply_markup])

    async def test_listed_in_zeena_features(self):
        self.assertIn("f_myspecial", await cm.current_features())
        text, _markup = await cm.node_view("f_myspecial", 1, 0, GROUP.id)
        self.assertIn("اضف ردي مميز", text)
        self.assertFalse([c for c in self.calls if isinstance(c, M.SendMessage) and "Traceback" in c.text])
