"""أوامر الإدارة: صيغ التقييد/الإلغاء، صلاحية فريق المطورين بكل القروبات، ومالك البوت يرفع «اساسي»."""
import datetime
import itertools
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram import methods as M
from aiogram.types import Chat, ChatMemberMember, ChatMemberOwner, Message, Update, User

import zina.db as zina_db
from zina import roles
from zina.command_locks import BUILTIN_ALIASES

GROUP = Chat(id=-100777, type="supergroup", title="g")
BOT_USER = User(id=999, is_bot=True, first_name="Zeena", username="z3_3nbot")
TARGET = User(id=8, is_bot=False, first_name="Badr", username="badr_x")
OWNER_ID, DEV_ID = 55, 66


class ModerationFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        path = os.path.join(self.tmp, "z.sqlite3")
        self.patches = [
            patch.object(module, "DB_PATH", path)
            for name, module in list(sys.modules.items())
            if (name == "zina" or name.startswith("zina.")) and hasattr(module, "DB_PATH")
        ] + [
            patch.object(roles, "OWNER_IDS", {OWNER_ID}),
            patch.object(Bot, "__call__", new=self._fake),
        ]
        import zina.handlers as handlers

        self.patches.append(patch.object(handlers, "OWNER_IDS", {OWNER_ID}))
        self.patches.append(patch.dict(os.environ, {"ZEENA_REQUIRE_ADMIN": "0"}))   # R55: زينا مشرفة بالاختبار
        for p in self.patches:
            p.start()
        roles._MEMBER_STATUS_CACHE.clear()
        roles.clear_developer_cache()
        from zina.auto_clean import init_auto_clean_db
        from zina.competition_hub import init_competition_db
        from zina.contests import init_contests_db
        from zina.football import init_football_db

        await zina_db.init_db()
        await init_contests_db()
        await init_competition_db()
        await init_auto_clean_db()
        await init_football_db()
        import main

        self.routers = [v for k, v in vars(main).items() if k.endswith("_router")]
        self.dp = main.build_dispatcher()
        self.bot = Bot("123:abc")
        self.calls = []
        self.ids = itertools.count(100)
        self.users = itertools.count(20)
        self.creator = 0
        await self.say(TARGET, "هلا")          # البوت يشوف العضو ← يعرف يوزره
        self.calls.clear()

    async def asyncTearDown(self):
        await self.bot.session.close()
        for router in self.routers:
            router._parent_router = None
        for p in reversed(self.patches):
            p.stop()
        roles.clear_developer_cache()
        roles._MEMBER_STATUS_CACHE.clear()

    async def _fake(self, method, request_timeout=None):
        self.calls.append(method)
        if isinstance(method, M.GetMe):
            return BOT_USER
        if isinstance(method, (M.SendMessage, M.SendPhoto, M.EditMessageText)):
            return Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                           from_user=BOT_USER, text=getattr(method, "text", None) or "x").as_(self.bot)
        if isinstance(method, M.GetChatMember):
            user = User(id=method.user_id, is_bot=False, first_name="u")
            if method.user_id == self.creator:
                return ChatMemberOwner(user=user, status="creator", is_anonymous=False)
            return ChatMemberMember(user=user, status="member")
        if isinstance(method, M.GetChatAdministrators):
            return []
        return True

    async def say(self, user, text, reply=False):
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=TARGET, text="hi") if reply else None
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text, reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))

    def replies(self):
        return [c.text for c in self.calls if isinstance(c, M.SendMessage)]

    def member(self):
        return User(id=next(self.users), is_bot=False, first_name="Mem")

    async def test_restrict_and_cancel_forms_answer_members(self):
        for text in ("تقييد @badr_x", "فك تقييد @badr_x", "الغاء تقييد @badr_x", "الغاء حظر @badr_x",
                     "الغاء كتم @badr_x", "إلغاء الحظر 8"):
            self.calls.clear()
            await self.say(self.member(), text)
            self.assertEqual(self.replies(), ["هذا الأمر لرتبة مالك وما فوق فقط."], text)

    async def test_restrict_by_username_for_moderator(self):
        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, 77, "مدير"))
        await self.say(User(id=77, is_bot=False, first_name="Mod"), "الغاء حظر @badr_x")
        self.assertEqual(self.replies(), ["هذا الأمر لرتبة مالك وما فوق فقط."])   # الافتراضي: مالك وفوق
        self.calls.clear()
        await zina_db.execute("UPDATE roles SET role='مالك' WHERE chat_id=? AND user_id=77", (GROUP.id,))
        await self.say(User(id=77, is_bot=False, first_name="Mod"), "الغاء حظر @badr_x")
        unban = [c for c in self.calls if isinstance(c, M.UnbanChatMember)]
        self.assertEqual([c.user_id for c in unban], [TARGET.id])
        self.assertIn("تم تنفيذ الأمر بنجاح.", self.replies())

    async def test_developer_team_moderates_where_not_admin(self):
        await zina_db.execute("INSERT INTO developer_team(user_id,role,assigned_by) VALUES(?,?,?)",
                              (DEV_ID, "مطور", OWNER_ID))
        await self.say(User(id=DEV_ID, is_bot=False, first_name="Dev"), "حظر @badr_x")
        self.assertEqual([c.user_id for c in self.calls if isinstance(c, M.BanChatMember)], [TARGET.id])

    async def test_service_team_roles_get_no_group_power(self):
        await zina_db.execute("INSERT INTO developer_team(user_id,role,assigned_by) VALUES(?,?,?)",
                              (DEV_ID, "دعم", OWNER_ID))
        await self.say(User(id=DEV_ID, is_bot=False, first_name="Dev"), "حظر @badr_x")
        self.assertEqual(self.replies(), ["هذا الأمر لرتبة مالك وما فوق فقط."])

    async def test_bot_owner_raises_basic(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        await self.say(owner, "رفع اساسي", reply=True)
        self.assertEqual(await roles.get_role(GROUP.id, TARGET.id), "اساسي")
        await self.say(owner, "تنزيل اساسي @badr_x")
        self.assertIsNone(await roles.get_role(GROUP.id, TARGET.id))

    async def test_basic_stays_closed_for_others(self):
        await zina_db.execute("INSERT INTO developer_team(user_id,role,assigned_by) VALUES(?,?,?)",
                              (DEV_ID, "مطور", OWNER_ID))
        await self.say(User(id=DEV_ID, is_bot=False, first_name="Dev"), "رفع اساسي", reply=True)
        self.assertIsNone(await roles.get_role(GROUP.id, TARGET.id))
        self.creator = 44                                    # مالك القروب الأصلي يرفع مثل قبل
        await self.say(User(id=44, is_bot=False, first_name="Creator"), "رفع اساسي", reply=True)
        self.assertEqual(await roles.get_role(GROUP.id, TARGET.id), "اساسي")

    async def test_inspect_by_known_username(self):
        await self.say(self.member(), "كشف @badr_x")
        self.assertIn("<code>8</code>", self.replies()[-1])


class DeveloperPowerCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        roles.clear_developer_cache()

    async def test_cached_and_cleared(self):
        roles.clear_developer_cache()
        with patch("zina.developers.get_developer_power", new=AsyncMock(return_value=400)) as dev:
            self.assertEqual(await roles.developer_group_power(5), roles.GLOBAL_DEVELOPER_POWER)
            self.assertEqual(await roles.developer_group_power(5), roles.GLOBAL_DEVELOPER_POWER)
            self.assertEqual(dev.await_count, 1)
            roles.clear_developer_cache(5)
            dev.return_value = 0
            self.assertEqual(await roles.developer_group_power(5), 0)

    def test_aliases(self):
        self.assertEqual(BUILTIN_ALIASES["تقييد"], "كتم")
        self.assertEqual(BUILTIN_ALIASES["فك تقييد"], "فك كتم")
        self.assertEqual(BUILTIN_ALIASES["الغاء حظر"], "فك حظر")


if __name__ == "__main__":
    unittest.main()
