"""«رده/رتبته/تفاعله/نقاطه…» بالرد أو اليوزر، و«اضف رده» للأساسي وفوق — والعضو ينذكر باسمه كرابط."""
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
from zina.member_lookup import is_lookup_command

GROUP = Chat(id=-100778, type="supergroup", title="g")
BOT_USER = User(id=999, is_bot=True, first_name="Zeena", username="z3_3nbot")
TARGET = User(id=8, is_bot=False, first_name="Badr", username="badr_x")
OWNER_ID = 55
LINK = '<a href="tg://user?id=8">Badr</a>'


class LookupTextTests(unittest.TestCase):
    def test_only_bare_word_or_word_plus_target_is_a_command(self):
        for text in ("رتبته", "رده", ".تفاعله", "رتبته @badr_x", "رصيده 123456789", "تفاعلي"):
            self.assertTrue(is_lookup_command(text), text)
        for text in ("اسمه احمد", "رده كان حلو", "رصيده خلص", "تفاعلي @badr_x", "رتبتهم", "اسم"):
            self.assertFalse(is_lookup_command(text), text)


class MemberLookupFlowTests(unittest.IsolatedAsyncioTestCase):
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

    async def ask(self, text, reply=False):
        self.calls.clear()
        await self.say(self.member(), text, reply=reply)
        return self.replies()

    async def test_rank_by_reply_and_username(self):
        for text, reply in (("رتبته", True), ("رتبته @badr_x", False), (".رتبته @badr_x", False)):
            out = await self.ask(text, reply)
            self.assertEqual(len(out), 1, text)
            self.assertIn(LINK, out[0])
            self.assertIn("الرتبة: <b>عضو</b>", out[0])
            self.assertNotIn("@badr_x", out[0])

    async def test_interaction_points_balance_reputation_name(self):
        out = await self.ask("تفاعله @badr_x")
        self.assertIn(LINK, out[0])
        self.assertIn("الرسائل: <b>1</b>", out[0])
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
        self.assertEqual(await self.ask("اضف رده @badr_x"), ["⛔ «اضف رده» للأساسي وفوق بس."])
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
