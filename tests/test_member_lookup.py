"""«رده/رتبته/تفاعله/نقاطه…» بالرد أو اليوزر، و«اضف رده» للأساسي وفوق — والعضو ينذكر باسمه كرابط."""
import unittest

from aiogram import methods as M
from aiogram.types import User

import zina.db as zina_db
from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina.member_lookup import is_lookup_command

LINK = '<a href="tg://user?id=8">Badr</a>'


class LookupTextTests(unittest.TestCase):
    def test_only_bare_word_or_word_plus_target_is_a_command(self):
        for text in ("رتبته", "رده", ".تفاعله", "رتبته @badr_x", "رصيده 123456789", "تفاعلي"):
            self.assertTrue(is_lookup_command(text), text)
        for text in ("اسمه احمد", "رده كان حلو", "رصيده خلص", "تفاعلي @badr_x", "رتبتهم", "اسم"):
            self.assertFalse(is_lookup_command(text), text)


class MemberLookupFlowTests(DispatcherHarness):
    async def ask(self, text, reply=False):
        self.calls.clear()
        await self.say(self.member(), text, reply=reply)
        return self.replies()

    async def test_rank_by_reply_and_username(self):
        for text, reply in (("رتبته", True), ("رتبته @badr_x", False), (".رتبته @badr_x", False)):
            out = await self.ask(text, reply)
            self.assertEqual(len(out), 1, text)
            self.assertEqual(out[0], f"👑 رتبة {LINK}: <b>عضو</b>")
            self.assertNotIn("@badr_x", out[0])

    async def test_interaction_points_balance_reputation_name(self):
        out = await self.ask("تفاعله @badr_x")
        self.assertIn(LINK, out[0])
        row = await zina_db.one("SELECT messages FROM stats WHERE chat_id=? AND user_id=8", (GROUP.id,))
        self.assertIn(f"الرسائل: <b>{row[0] if row else 0}</b>", out[0])
        for text, marker in (("نقاطه", "نقاط"), ("رصيده", "رصيد"), ("سمعته", "سمعة"), ("اسمه", "اسم")):
            out = await self.ask(text, reply=True)
            self.assertEqual(len(out), 1, text)
            self.assertIn(marker, out[0])
            self.assertIn(LINK, out[0])
        self.assertIn("<b>Badr</b>", (await self.ask("اسمه @badr_x"))[0])

    async def test_my_interaction(self):
        out = await self.ask("تفاعلي")
        self.assertIn("📊 تفاعل", out[0])
        self.assertNotIn("Badr", out[0])

    async def test_normal_chat_is_not_caught(self):
        for text in ("اسمه احمد", "رده كان حلو", "رصيده خلص"):
            out = await self.ask(text, reply=True)
            self.assertFalse([r for r in out if "Badr" in r or "رد على رسالة العضو" in r], text)

    async def test_missing_target_and_unknown_username(self):
        self.assertEqual(await self.ask("رتبته"), ["رد على رسالة العضو أو اكتب يوزره، مثل: رتبته @user"])
        self.assertIn("ما لقيت صاحب اليوزر", (await self.ask("رتبته @nobody_here"))[0])

    async def test_add_reply_for_member_is_basic_plus(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        await self.say(owner, "تفعيل ردود الاعضاء")
        self.assertEqual(await self.ask("اضف رده @badr_x"), ["⛔ «اضف رده» لرتبة اساسي وفوق بس."])
        self.assertEqual(await self.ask("رده", reply=True), [f"{LINK} ما عنده رد محفوظ."])

        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, 77, "اساسي"))
        basic = User(id=77, is_bot=False, first_name="Basic")
        self.calls.clear()
        await self.say(basic, "اضف رده @badr_x")
        self.assertIn(LINK, self.replies()[0])
        self.calls.clear()
        await self.say(basic, "بدور")
        self.assertIn(f"تم حفظ رد {LINK}", self.replies()[0])
        row = await zina_db.one("SELECT user_id,keyword,content_type FROM member_replies WHERE chat_id=?", (GROUP.id,))
        self.assertEqual(row, (8, "بدور", "profile"))
        self.assertIsNone(await zina_db.one("SELECT 1 FROM member_replies WHERE user_id=77"))

        out = await self.ask("ردود الاعضاء")
        self.assertIn(f"• {LINK} — <code>بدور</code>", out[0])               # الاسم — مش الآيدي
        await self.ask("رده @badr_x")
        cards = [c.text for c in self.calls if isinstance(c, M.SendMessage) and c.chat_id == GROUP.id]
        self.assertTrue(any('href="tg://user?id=8"' in t and "يوزر:" in t for t in cards), cards)


if __name__ == "__main__":
    unittest.main()


# ═══════════ «لقبه»: لقب المشرف، أو وسام العضو (member tags — Bot API 9.5) ═══════════
import datetime  # noqa: E402

from aiogram.exceptions import TelegramBadRequest  # noqa: E402
from aiogram.types import (ChatMemberAdministrator, ChatMemberLeft, ChatMemberMember, ChatMemberOwner,  # noqa: E402
                           Message, Update)

from dispatcher_harness import TARGET  # noqa: E402

ADMIN_RIGHTS = dict(can_be_edited=False, is_anonymous=False, can_manage_chat=True, can_delete_messages=True,
                    can_manage_video_chats=True, can_restrict_members=True, can_promote_members=False,
                    can_change_info=True, can_invite_users=True, can_post_stories=False, can_edit_stories=False,
                    can_delete_stories=False)


class TitleTests(DispatcherHarness):
    member_of_target = None                         # اللي يرجّعه getChatMember للعضو المطلوب

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetChatMember) and method.user_id == TARGET.id and self.member_of_target is not None:
            self.calls.append(method)
            if self.member_of_target == "error":
                raise TelegramBadRequest(method=method, message="Bad Request: user not found")
            return self.member_of_target
        return await super()._fake(method, request_timeout)

    async def ask(self, text="لقبه", reply=True):
        self.calls.clear()
        await self.say(self.member(), text, reply=reply)
        return self.replies()

    async def test_admin_title(self):
        self.member_of_target = ChatMemberAdministrator(status="administrator", user=TARGET,
                                                        custom_title="ملك <الحفلات>", **ADMIN_RIGHTS)
        self.assertEqual(await self.ask(), [f"🏷 لقب المشرف {LINK}: <b>ملك &lt;الحفلات&gt;</b>"])
        self.assertEqual(await self.ask("لقبه @badr_x", reply=False), [f"🏷 لقب المشرف {LINK}: <b>ملك &lt;الحفلات&gt;</b>"])

    async def test_owner_title_and_admin_without_title(self):
        self.member_of_target = ChatMemberOwner(status="creator", user=TARGET, is_anonymous=False, custom_title="المؤسس")
        self.assertEqual(await self.ask(), [f"🏷 لقب المالك {LINK}: <b>المؤسس</b>"])
        self.member_of_target = ChatMemberAdministrator(status="administrator", user=TARGET, **ADMIN_RIGHTS)
        self.assertEqual(await self.ask(), [f"🛡 {LINK} مشرف بس ما عنده لقب."])
        self.member_of_target = ChatMemberOwner(status="creator", user=TARGET, is_anonymous=False)
        self.assertEqual(await self.ask(), [f"🛡 {LINK} مالك القروب بس ما عنده لقب."])

    async def test_member_tag_from_telegram(self):
        # نفس شكل رد تلجرام الحقيقي (الحقل tag جديد — aiogram الحالية تقراه كحقل إضافي)
        self.member_of_target = ChatMemberMember.model_validate(
            {"status": "member", "user": TARGET.model_dump(exclude_none=True), "tag": "مصمم القروب"})
        self.assertEqual(await self.ask(), [f"🎖 وسام {LINK}: <b>مصمم القروب</b>"])

    async def test_member_without_tag_and_left_member(self):
        self.member_of_target = ChatMemberMember(status="member", user=TARGET)
        self.assertEqual(await self.ask(), [f"👤 {LINK} عضو وما عنده وسام."])
        self.member_of_target = ChatMemberLeft(status="left", user=TARGET)
        self.assertEqual(await self.ask(), [f"{LINK} مو موجود بالقروب."])

    async def test_falls_back_to_sender_tag_of_replied_message(self):
        self.member_of_target = "error"
        replied = Message.model_validate({"message_id": 900, "date": 0, "chat": GROUP.model_dump(exclude_none=True),
                                          "from": TARGET.model_dump(exclude_none=True), "text": "hi",
                                          "sender_tag": "VIP"})
        message = Message(message_id=901, date=datetime.datetime.now(), chat=GROUP, from_user=self.member(),
                          text="لقبه", reply_to_message=replied)
        self.calls.clear()
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        self.assertEqual(self.replies(), [f"🎖 وسام {LINK}: <b>VIP</b>"])
        self.assertEqual(await self.ask(), [f"ما قدرت أعرف لقب {LINK} الحين 🤷‍♀️"])

    async def test_hint_and_chat_not_caught(self):
        self.assertEqual(await self.ask(reply=False), ["رد على رسالة العضو أو اكتب يوزره، مثل: لقبه @user"])
        out = await self.ask("لقبه حلو")
        self.assertFalse([r for r in out if "Badr" in r])
