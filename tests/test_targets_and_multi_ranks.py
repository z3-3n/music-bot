"""«حظر/كتم @يوزر» حتى لو البوت ما شافه + أكثر من رتبة للعضو مع حفظ الرتبة السابقة."""
import datetime
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import methods as M
from aiogram.types import Message, Update, User

import zina.db as zina_db
from dispatcher_harness import GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import member_targets, roles

OWNER = User(id=OWNER_ID, is_bot=False, first_name="Owner")


class Base(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        member_targets._REMOTE_CACHE.clear()

    async def send(self, user, text):
        self.calls.clear()
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return self.replies()


class UnknownUsernameTests(Base):
    async def test_ban_never_seen_username_via_assistant_account(self):
        found = SimpleNamespace(id=5550001, first_name="Stranger", last_name=None, username="ahhsggjsh",
                                is_bot=False)
        account = SimpleNamespace(get_users=AsyncMock(return_value=found))
        with patch.object(member_targets, "_user_accounts", return_value=[account]):
            out = await self.send(OWNER, "حظر @ahhsggjsh")
        bans = [c for c in self.calls if isinstance(c, M.BanChatMember)]
        self.assertEqual([b.user_id for b in bans], [5550001])
        self.assertIn("تم تنفيذ الأمر بنجاح.", out)
        account.get_users.assert_awaited_once_with("ahhsggjsh")
        out = await self.send(OWNER, "المحظورين")
        self.assertIn("tg://user?id=5550001", out[-1])
        self.assertIn("Stranger", out[-1])
        out = await self.send(self.member(), "المحظورين")
        self.assertEqual(out, ["هذا الأمر لرتبة مالك وما فوق فقط."])
        await self.send(OWNER, "فك حظر 5550001")
        out = await self.send(OWNER, "المحظورين")
        self.assertEqual(out, ["ما فيه أحد محظور بزينا في القروب ذا."])

    async def test_clear_banned_list_unbans_everyone(self):
        await self.send(OWNER, "حظر 5550010")
        await self.send(OWNER, "حظر 5550011")
        out = await self.send(OWNER, "مسح المحظورين")
        self.assertEqual(out, ["✅ تم مسح قائمة المحظورين وفك الحظر عن 2 عضو."])
        self.assertEqual(sorted(c.user_id for c in self.calls if isinstance(c, M.UnbanChatMember)),
                         [5550010, 5550011])
        self.assertFalse([c for c in self.calls if isinstance(c, M.DeleteMessage)])

    async def test_username_seen_in_another_group(self):
        await zina_db.execute("INSERT INTO user_group_directory(chat_id,user_id,username,display_name) "
                              "VALUES(-100999,5550002,'other_grp','Other')")
        with patch.object(member_targets, "_user_accounts", return_value=[]):
            await self.send(OWNER, "حظر @other_grp")
        self.assertEqual([c.user_id for c in self.calls if isinstance(c, M.BanChatMember)], [5550002])

    async def test_mute_and_restrict_alias_resolve_too(self):
        found = SimpleNamespace(id=5550003, first_name="S", username="mute_me1", is_bot=False)
        account = SimpleNamespace(get_users=AsyncMock(return_value=found))
        import zina.handlers as handlers

        with patch.object(member_targets, "_user_accounts", return_value=[account]), \
                patch.object(handlers, "save_mute_permission_snapshot", new=AsyncMock(return_value=False)):
            await self.send(OWNER, "تقييد @mute_me1")
        self.assertEqual([c.user_id for c in self.calls if isinstance(c, M.RestrictChatMember)], [5550003])

    async def test_missing_username_clear_message_and_member_gets_permission_message(self):
        account = SimpleNamespace(get_users=AsyncMock(side_effect=RuntimeError("USERNAME_NOT_OCCUPIED")))
        with patch.object(member_targets, "_user_accounts", return_value=[account]):
            out = await self.send(OWNER, "حظر @nobody_xyz1")
        self.assertIn("ما لقيت صاحب اليوزر ذا", out[-1])
        out = await self.send(self.member(), "حظر @nobody_xyz1")
        self.assertEqual(out, ["هذا الأمر لرتبة مالك وما فوق فقط."])

    async def test_moderation_default_is_owner_and_group_can_change_it(self):
        admin = User(id=777201, is_bot=False, first_name="Adm")
        await self.send(admin, "هلا")
        await self.send(OWNER, "رفع مدير 777201")
        for text in ("حظر 5550020", "كتم 5550020", "تقييد 5550020", "طرد 5550020", "فك حظر 5550020", "المحظورين"):
            self.assertEqual(await self.send(admin, text), ["هذا الأمر لرتبة مالك وما فوق فقط."], text)
        await zina_db.execute("INSERT INTO command_locks(chat_id,command,min_role) VALUES(?,?,?)",
                              (GROUP.id, "حظر", "مدير"))                  # القروب نزّلها بـ «قفل امر حظر»
        await self.send(admin, "حظر 5550020")
        self.assertEqual([c.user_id for c in self.calls if isinstance(c, M.BanChatMember)], [5550020])
        self.assertEqual(await self.send(admin, "كتم 5550020"), ["هذا الأمر لرتبة مالك وما فوق فقط."])

    async def test_clear_banned_list_needs_main_owner(self):
        owner_member = User(id=777202, is_bot=False, first_name="Own")
        await self.send(owner_member, "هلا")
        await self.send(OWNER, "رفع مالك 777202")
        out = await self.send(owner_member, "مسح المحظورين")
        self.assertEqual(out, ["هذا الأمر للمالك الأساسي والرتب الأعلى فقط."])
        self.assertEqual(await self.send(owner_member, "المحظورين"), ["ما فيه أحد محظور بزينا في القروب ذا."])
        await self.send(OWNER, "رفع مالك اساسي 777202")
        out = await self.send(owner_member, "مسح المحظورين")
        self.assertIn("تم مسح قائمة المحظورين", out[-1])

    async def test_raise_by_unknown_username(self):
        found = SimpleNamespace(id=5550004, first_name="New", username="new_adm1", is_bot=False)
        account = SimpleNamespace(get_users=AsyncMock(return_value=found))
        with patch.object(member_targets, "_user_accounts", return_value=[account]):
            out = await self.send(OWNER, "رفع مدير @new_adm1")
        self.assertIn("تم تعيين رتبة <b>مدير</b>", out[-1])
        self.assertEqual(await roles.get_role(GROUP.id, 5550004), "مدير")


class MultiRankTests(Base):
    async def test_basic_can_give_bot_owner_a_lower_rank(self):
        """الحالة اللي صارت: رفعت شخص اساسي، وهو رفعك مالك اساسي ← لازم ينفذ (رتبتك الأعلى تبقى)."""
        await self.send(OWNER, "رفع اساسي @badr_x")
        self.calls.clear()
        own = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=OWNER, text="x")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=TARGET,
                          text="رفع مالك اساسي", reply_to_message=own)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        out = self.replies()
        self.assertIn("تم تعيين رتبة <b>مالك اساسي</b>", out[-1])
        self.assertEqual(await roles.member_roles(GROUP.id, OWNER_ID), ["مالك اساسي"])
        self.assertEqual(await roles.power(self.bot, GROUP.id, OWNER_ID), 1100)      # ما نزل

    async def test_ranks_stack_and_previous_is_kept(self):
        member = User(id=777101, is_bot=False, first_name="Mem")
        await self.send(member, "هلا")
        await self.send(OWNER, "رفع مدير 777101")
        out = await self.send(OWNER, "رفع مالك 777101")
        self.assertIn("ورتبته السابقة محفوظة: مدير", out[-1])
        self.assertEqual(await roles.member_roles(GROUP.id, 777101), ["مالك", "مدير"])
        self.assertEqual(await roles.power(self.bot, GROUP.id, 777101), 500)
        out = await self.send(OWNER, "المدراء")
        self.assertIn("tg://user?id=777101", out[-1])                     # يطلع بقائمة المدراء بعد
        await self.send(OWNER, "رفع ادمن 777101")                          # أقل: تنضاف وتبقى الأعلى
        self.assertEqual(await roles.power(self.bot, GROUP.id, 777101), 500)
        out = await self.send(OWNER, "تنزيل مالك 777101")
        self.assertIn("وباقي له: مدير، ادمن", out[-1])
        self.assertEqual(await roles.get_role(GROUP.id, 777101), "مدير")
        self.assertEqual(await roles.power(self.bot, GROUP.id, 777101), 300)
        out = await self.send(OWNER, "تنزيل منشئ 777101")
        self.assertIn("وما فيها منشئ", out[-1])
        out = await self.send(OWNER, "رفع مدير 777101")
        self.assertIn("عنده رتبة <b>مدير</b> أصلاً", out[-1])

    async def test_cannot_give_rank_equal_or_above_own(self):
        manager = User(id=777102, is_bot=False, first_name="Mgr")
        await self.send(manager, "هلا")
        await self.send(OWNER, "رفع مدير 777102")
        out = await self.send(manager, "رفع مالك @badr_x")
        self.assertIn("لا يمكنك تعديل رتبة مساوية لرتبتك أو أعلى منها.", out[-1])
        out = await self.send(manager, "رفع ادمن @badr_x")
        self.assertIn("تم تعيين رتبة <b>ادمن</b>", out[-1])

    async def test_lower_needs_higher_rank_and_clear_list_keeps_other_ranks(self):
        manager = User(id=777103, is_bot=False, first_name="Mgr2")
        await self.send(manager, "هلا")
        await self.send(OWNER, "رفع مدير 777103")
        await self.send(OWNER, "رفع مالك @badr_x")
        await self.send(manager, "رفع ادمن @badr_x")                        # الرفع يضيف رتبة أقل منه
        out = await self.send(manager, "تنزيل ادمن @badr_x")                # بس ما ينزّل اللي فوقه
        self.assertIn("لا يمكنك تعديل رتبة", out[-1])
        await self.send(OWNER, "رفع اساسي 777103")
        out = await self.send(OWNER, "مسح المالكين")
        self.assertIn("السجلات المحذوفة: 1", out[-1])
        self.assertEqual(await roles.member_roles(GROUP.id, TARGET.id), ["ادمن"])
        self.assertEqual(await roles.member_roles(GROUP.id, 777103), ["اساسي", "مدير"])

    async def test_developer_rank_removed_everywhere_keeps_other_ranks(self):
        await self.send(OWNER, "رفع مالك @badr_x")
        await self.send(OWNER, "رفع مطور @badr_x")
        self.assertEqual(await roles.member_roles(GROUP.id, TARGET.id), ["مطور", "مالك"])
        out = await self.send(OWNER, "تنزيل مطور @badr_x")
        self.assertIn("من كل القروبات", out[-1])
        self.assertEqual(await roles.get_role(GROUP.id, TARGET.id), "مالك")


if __name__ == "__main__":
    unittest.main()
