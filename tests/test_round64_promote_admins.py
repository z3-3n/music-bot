"""R64: «رفع المشرفين» يرفع كل مشرفين القروب لرتبة «مالك اساسي»."""
from aiogram import methods as M
from aiogram.types import ChatMemberAdministrator, ChatMemberOwner, User

from dispatcher_harness import BOT_USER, GROUP, OWNER_ID, DispatcherHarness
from zina.roles import add_member_role, member_roles

ADMIN_A = User(id=301, is_bot=False, first_name="Ali")
ADMIN_B = User(id=302, is_bot=False, first_name="Sara")
ADMIN_C = User(id=303, is_bot=False, first_name="Omar")
OTHER_BOT = User(id=304, is_bot=True, first_name="OtherBot")
CREATOR = User(id=OWNER_ID, is_bot=False, first_name="Owner")
TG_ADMINS = {ADMIN_A.id, ADMIN_B.id, ADMIN_C.id, OTHER_BOT.id}


def _admin(user):
    return ChatMemberAdministrator(user=user, status="administrator", can_be_edited=False, is_anonymous=False,
                                   can_manage_chat=True, can_delete_messages=True, can_manage_video_chats=True,
                                   can_restrict_members=True, can_promote_members=False, can_change_info=True,
                                   can_invite_users=True, can_post_stories=False, can_edit_stories=False,
                                   can_delete_stories=False)


class PromoteAdminsTests(DispatcherHarness):
    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetChatAdministrators):
            self.calls.append(method)
            return [ChatMemberOwner(user=CREATOR, status="creator", is_anonymous=False),
                    _admin(ADMIN_A), _admin(ADMIN_B), _admin(ADMIN_C), _admin(OTHER_BOT), _admin(BOT_USER)]
        if isinstance(method, M.GetChatMember) and method.user_id in TG_ADMINS:
            self.calls.append(method)
            return _admin(User(id=method.user_id, is_bot=False, first_name="a"))
        return await super()._fake(method, request_timeout)

    async def test_creator_promotes_all_admins(self):
        await add_member_role(GROUP.id, ADMIN_B.id, "مالك اساسي")   # عنده الرتبة من قبل
        await add_member_role(GROUP.id, ADMIN_C.id, "مدير")
        await self.say(CREATOR, "رفع المشرفين")
        text = self.replies()[-1]
        self.assertIn("✅ تم رفع 2 مشرف لرتبة <b>مالك اساسي</b>", text)
        self.assertIn('tg://user?id=301">Ali</a>', text)
        self.assertIn('tg://user?id=303">Omar</a>', text)
        self.assertIn("وعندهم الرتبة أصلاً: <a href=\"tg://user?id=302\">Sara</a>", text)
        self.assertNotIn("OtherBot", text)
        self.assertNotIn("Zeena", text)
        self.assertIn("مالك اساسي", await member_roles(GROUP.id, ADMIN_A.id))
        # رتبته القديمة محفوظة
        self.assertEqual(await member_roles(GROUP.id, ADMIN_C.id), ["مالك اساسي", "مدير"])
        self.assertEqual(await member_roles(GROUP.id, OTHER_BOT.id), [])
        self.assertEqual(await member_roles(GROUP.id, OWNER_ID), [])

    async def test_second_time_says_already(self):
        await self.say(CREATOR, "رفع المشرفين")
        await self.say(CREATOR, "رفع المشرفين")
        self.assertIn("كل المشرفين عندهم رتبة <b>مالك اساسي</b> أصلاً", self.replies()[-1])

    async def test_normal_admin_and_member_refused(self):
        await self.say(ADMIN_A, "رفع المشرفين")
        self.assertIn("لمالك القروب والأساسي", self.replies()[-1])
        await self.say(self.member(), "رفع المشرفين")
        self.assertIn("لمالك القروب والأساسي", self.replies()[-1])
        self.assertEqual(await member_roles(GROUP.id, ADMIN_A.id), [])

    async def test_basic_rank_can_use_it(self):
        await add_member_role(GROUP.id, 401, "اساسي")
        await self.say(User(id=401, is_bot=False, first_name="Basic"), "رفع المشرفين")
        self.assertIn("✅ تم رفع 3 مشرف", self.replies()[-1])

    async def test_normal_raise_still_works(self):
        await self.say(CREATOR, "رفع مدير", reply=True)
        self.assertIn("تم تعيين رتبة <b>مدير</b>", self.replies()[-1])


class Round65Tests(DispatcherHarness):
    async def test_basic_list_without_hamza(self):
        await add_member_role(GROUP.id, 401, "اساسي")
        for command in ("الاساسي", "الأساسي", "الاساسيين"):
            self.calls.clear()
            await self.say(CREATOR, command)
            text = self.replies()[-1]
            self.assertIn("tg://user?id=401", text, command)

    async def test_tag_all_three_messages_max(self):
        for index in range(40):
            await self.say(User(id=5000 + index, is_bot=False, first_name=f"m{index}"), "هلا")
        self.calls.clear()
        await self.say(CREATOR, "تاك للكل")
        replies = [t for t in self.replies() if t.startswith("📢")]
        self.assertEqual(len(replies), 3)
        self.assertIn("(1/3)", replies[0])
        self.assertIn("تنبيه: يشمل النداء", replies[-1])
        self.assertFalse(any(t.startswith("تنبيه") for t in self.replies()))   # ما فيه رسالة تنبيه لحالها
        self.assertEqual(sum(t.count("tg://user?id=") for t in replies), 42)   # 40 + Badr + المالك
