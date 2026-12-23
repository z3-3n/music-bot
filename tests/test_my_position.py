"""«موقعي»: بطاقة العضو بالقروب (آيدي، معرف، رتبة، رسائل، تعديلات، تفاعل) + صلاحياته المفتوحة والمقفلة.
«لقبي»: لقبك (لو مشرف) أو وسامك (لو عضو) بالقروب."""
import unittest

from aiogram import methods as M
from aiogram.types import ChatFullInfo, ChatMemberAdministrator, ChatMemberMember, ChatMemberOwner, \
    ChatMemberRestricted, User

from dispatcher_harness import GROUP, DispatcherHarness
from zina.db import execute
from zina.rank_commands import activity_level

ME = User(id=4242, is_bot=False, first_name="Zed", username="z3_3n")
RIGHTS = dict(can_be_edited=False, is_anonymous=False, can_manage_chat=True, can_delete_messages=True,
              can_manage_video_chats=False, can_restrict_members=True, can_promote_members=False,
              can_change_info=True, can_invite_users=True, can_post_stories=False, can_edit_stories=False,
              can_delete_stories=False, can_pin_messages=True)
RESTRICTED = dict(is_member=True, can_send_messages=True, can_send_audios=False, can_send_documents=False,
                  can_send_photos=False, can_send_videos=False, can_send_video_notes=False,
                  can_send_voice_notes=False, can_send_polls=False, can_send_other_messages=False,
                  can_add_web_page_previews=False, can_change_info=False, can_invite_users=False,
                  can_pin_messages=False, can_manage_topics=False, until_date=0)


class ActivityTests(unittest.TestCase):
    def test_levels(self):
        self.assertEqual([activity_level(n) for n in (0, 50, 545, 2000, 9000)],
                         ["ما بدأ", "ضعيف", "متوسط", "نشيط", "متفاعل جداً 🔥"])


class PositionTests(DispatcherHarness):
    me_member = None
    permissions = {"can_send_messages": True, "can_send_photos": True, "can_send_videos": False,
                   "can_send_audios": True, "can_send_voice_notes": True, "can_send_video_notes": True,
                   "can_send_documents": False, "can_send_other_messages": True, "can_send_polls": True,
                   "can_add_web_page_previews": False, "can_invite_users": True, "can_pin_messages": False,
                   "can_change_info": False, "can_manage_topics": False}

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetChatMember) and method.user_id == ME.id and self.me_member is not None:
            self.calls.append(method)
            return self.me_member
        if isinstance(method, M.GetChat) and method.chat_id == GROUP.id:
            self.calls.append(method)
            return ChatFullInfo.model_validate({
                "id": GROUP.id, "type": "supergroup", "title": "g", "accent_color_id": 0, "max_reaction_count": 11,
                "accepted_gift_types": {"unlimited_gifts": True, "limited_gifts": True, "unique_gifts": True,
                                        "premium_subscription": True},
                "permissions": self.permissions})
        return await super()._fake(method, request_timeout)

    async def ask(self, text):
        self.calls.clear()
        await self.say(ME, text)
        return self.replies()

    def lines(self, out):
        self.assertEqual(len(out), 1, out)
        return out[0].split("\n")

    async def test_admin_card_shows_open_and_closed_rights(self):
        self.me_member = ChatMemberAdministrator(status="administrator", user=ME, **RIGHTS)
        await execute("INSERT OR REPLACE INTO stats(chat_id,user_id,messages) VALUES(?,?,545)", (GROUP.id, ME.id))
        await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,'حظر',1),(?,?,'كتم',2)",
                      (GROUP.id, ME.id, GROUP.id, ME.id))
        lines = self.lines(await self.ask("موقعي"))
        self.assertEqual(lines[:3], [f"• ايديك : <code>{ME.id}</code>", "• معرفك : @z3_3n", "• رتبتك : مشرف"])
        self.assertEqual(lines[3], "• رتبتك بالمجموعه : مشرف المجموعه")
        self.assertRegex(lines[4], r"^• رسائلك : 54\d$")          # +رسالة الأمر نفسها لو انحسبت
        self.assertEqual(lines[5:9], ["• تعديلاتك : 2", "• تفاعلك : متوسط", "• صلاحيات المستخدم :", "━━━━━━━━━━━━"])
        rights = lines[9:]
        for line in ("• تغيير المعلومات : 〖  نعم 〗", "• تثبيت الرسائل : 〖  نعم 〗", "• اضافه مستخدمين : 〖  نعم 〗",
                     "• مسح الرسائل : 〖  نعم 〗", "• حظر المستخدمين : 〖  نعم 〗", "• اضافه المشرفين : 〖  لا 〗",
                     "• ادارة المكالمات : 〖  لا 〗", "• مشرف مخفي : 〖  لا 〗"):
            self.assertIn(line, rights)
        self.assertFalse([r for r in rights if "المواضيع" in r or "الاوسمة" in r])   # تلجرام ما رجّعها ← ما تنعرض

    async def test_owner_has_everything(self):
        self.me_member = ChatMemberOwner(status="creator", user=ME, is_anonymous=False)
        lines = self.lines(await self.ask("موقعي"))
        self.assertIn("• رتبتك بالمجموعه : مالك المجموعه", lines)
        self.assertEqual(lines[-1], "• مالك المجموعه — كل الصلاحيات مفتوحة : 〖  نعم 〗")

    async def test_member_gets_group_permissions(self):
        self.me_member = ChatMemberMember(status="member", user=ME)
        lines = self.lines(await self.ask(".موقعي"))
        self.assertIn("• رتبتك : عضو", lines)
        self.assertIn("• رتبتك بالمجموعه : عضو", lines)
        for line in ("• ارسال الرسائل : 〖  نعم 〗", "• ارسال الصور : 〖  نعم 〗", "• ارسال الفيديو : 〖  لا 〗",
                     "• ارسال الملفات : 〖  لا 〗", "• معاينة الروابط : 〖  لا 〗", "• اضافه مستخدمين : 〖  نعم 〗",
                     "• تثبيت الرسائل : 〖  لا 〗", "• انشاء المواضيع : 〖  لا 〗"):
            self.assertIn(line, lines)

    async def test_restricted_member_and_tag_permission(self):
        self.me_member = ChatMemberRestricted.model_validate(
            {"status": "restricted", "user": ME.model_dump(exclude_none=True), **RESTRICTED, "can_edit_tag": True})
        lines = self.lines(await self.ask("موقعي"))
        self.assertIn("• رتبتك بالمجموعه : مقيّد", lines)
        self.assertIn("• ارسال الرسائل : 〖  نعم 〗", lines)
        self.assertIn("• ارسال الصور : 〖  لا 〗", lines)
        self.assertIn("• تعديل وسامه : 〖  نعم 〗", lines)
        self.assertFalse([line for line in lines if "التقييد لين" in line])         # 0 = دائم

    async def test_no_username(self):
        self.me_member = ChatMemberMember(status="member", user=ME)
        self.calls.clear()
        await self.say(User(id=ME.id, is_bot=False, first_name="Zed"), "موقعي")
        self.assertIn("• معرفك : ما عندك معرف", self.replies()[0])

    async def test_private_chat(self):
        self.calls.clear()
        await self.say_private(ME, "موقعي")
        self.assertEqual(self.replies(), ["هذا الأمر يعمل داخل المجموعة."])

    # ─────────── «لقبي» ───────────
    async def test_my_title_admin_and_member_tag(self):
        self.me_member = ChatMemberAdministrator(status="administrator", user=ME, custom_title="الزعيم", **RIGHTS)
        self.assertEqual(await self.ask("لقبي"), ["🏷 لقبك بالقروب: <b>الزعيم</b>"])
        self.me_member = ChatMemberAdministrator(status="administrator", user=ME, **RIGHTS)
        self.assertEqual(await self.ask("لقبي"), ["🛡 أنت مشرف بس ما عندك لقب."])
        self.me_member = ChatMemberMember.model_validate(
            {"status": "member", "user": ME.model_dump(exclude_none=True), "tag": "مبرمج"})
        self.assertEqual(await self.ask(".لقبي"), ["🎖 وسامك: <b>مبرمج</b>"])
        self.me_member = ChatMemberMember(status="member", user=ME)
        self.assertEqual(await self.ask("لقبي"), ["👤 أنت عضو وما عندك وسام."])
        self.calls.clear()
        await self.say_private(ME, "لقبي")
        self.assertEqual(self.replies(), ["لقبك يبان داخل القروب — اكتب «لقبي» هناك 👀"])

    async def test_my_name_unchanged(self):
        self.assertEqual(await self.ask("اسمي"), ["👤 الاسم: <b>Zed</b>"])


if __name__ == "__main__":
    unittest.main()
