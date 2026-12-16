"""موزّع زينا الحقيقي مع بوت وهمي — قاعدة لاختبارات التدفق (مش ملف اختبار بحد ذاته)."""
import datetime
import itertools
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiogram import Bot
from aiogram import methods as M
from aiogram.types import (Chat, ChatMemberMember, ChatMemberOwner, Message, Update, User,
                           UserProfilePhotos)

import zina.db as zina_db
from zina import roles

GROUP = Chat(id=-100778, type="supergroup", title="g")
BOT_USER = User(id=999, is_bot=True, first_name="Zeena", username="z3_3nbot")
TARGET = User(id=8, is_bot=False, first_name="Badr", username="badr_x")
OWNER_ID = 55


class DispatcherHarness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        path = os.path.join(self.tmp, "z.sqlite3")
        self.patches = [
            # R55: بالاختبارات زينا مشرفة بالقروب (الفحص نفسه له اختباراته في test_round55_admin_only)
            patch.dict(os.environ, {"ZEENA_REQUIRE_ADMIN": "0"}),
        ] + [
            patch.object(module, "DB_PATH", path)
            for name, module in list(sys.modules.items())
            if (name == "zina" or name.startswith("zina.")) and hasattr(module, "DB_PATH")
        ] + [
            patch.object(roles, "OWNER_IDS", {OWNER_ID}),
            patch.object(Bot, "__call__", new=self._fake),
        ]
        import zina.handlers as handlers

        self.patches.append(patch.object(handlers, "OWNER_IDS", {OWNER_ID}))
        for p in self.patches:
            p.start()
        roles._MEMBER_STATUS_CACHE.clear()
        roles.clear_bot_owner_cache()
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
        for router in self.routers:          # لو اختبار ثاني بنى الموزّع قبلنا
            router._parent_router = None
        self.dp = main.build_dispatcher()
        self.bot = Bot("123:abc")
        self.calls = []
        self.ids = itertools.count(100)
        self.users = itertools.count(20)
        await self.say(TARGET, "هلا")          # البوت يشوف العضو ← يعرف يوزره واسمه
        self.calls.clear()

    async def asyncTearDown(self):
        await self.bot.session.close()
        for router in self.routers:
            router._parent_router = None
        for p in reversed(self.patches):
            p.stop()
        roles.clear_developer_cache()
        roles._MEMBER_STATUS_CACHE.clear()
        roles.clear_bot_owner_cache()

    async def _fake(self, method, request_timeout=None):
        self.calls.append(method)
        if isinstance(method, M.GetMe):
            return BOT_USER
        if isinstance(method, (M.SendMessage, M.SendPhoto, M.EditMessageText)):
            return Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                           from_user=BOT_USER, text=getattr(method, "text", None) or "x").as_(self.bot)
        if isinstance(method, M.GetChatMember):
            user = TARGET if method.user_id == TARGET.id else User(id=method.user_id, is_bot=False, first_name="u")
            if method.user_id == OWNER_ID:
                return ChatMemberOwner(user=user, status="creator", is_anonymous=False)
            return ChatMemberMember(user=user, status="member")
        if isinstance(method, M.GetUserProfilePhotos):
            return UserProfilePhotos(total_count=0, photos=[])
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

    async def say_private(self, user, text):
        chat = Chat(id=user.id, type="private", first_name=user.first_name)
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=chat,
                          from_user=user, text=text)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
