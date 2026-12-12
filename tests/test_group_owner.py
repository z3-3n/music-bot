"""«المالك» يعرض مالك المجموعة باسمه، و«تغير يوزر المالك» يحدد مالكها داخل البوت (مالك اساسي وفوق)."""
import datetime
import unittest

from aiogram import methods as M
from aiogram.types import Message, Update, User

import zina.db as zina_db
from dispatcher_harness import GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import roles


class GroupOwnerTests(DispatcherHarness):
    async def send(self, user, text):
        self.calls.clear()
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return [c.text for c in self.calls if isinstance(c, M.SendMessage)]

    async def test_owner_command_and_change(self):
        boss = User(id=77, is_bot=False, first_name="Boss")
        member = User(id=41, is_bot=False, first_name="Mem")
        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, 77, "مالك اساسي"))

        # عضو عادي ما يقدر
        self.assertEqual(await self.send(member, "تغير يوزر المالك"), ["⛔ «تغير يوزر المالك» للمالك الأساسي وفوق بس."])
        # «تغيير» (بياءين) مو هو الأمر
        self.assertFalse([t for t in await self.send(boss, "تغيير يوزر المالك") if "يوزر المالك الجديد" in t])

        self.assertEqual(await self.send(boss, "تغير يوزر المالك"), ["ارسل يوزر المالك الجديد (مثل @user)."])
        self.assertFalse([t for t in await self.send(boss, "سوالف عادية") if "مالك المجموعة" in t])   # ما ينمسك
        out = await self.send(boss, "@nobody_here")
        self.assertIn("ما لقيت صاحب اليوزر", out[0])
        out = await self.send(boss, "@badr_x")
        self.assertEqual(out, ['✅ صار <a href="tg://user?id=8">Badr</a> مالك المجموعة في البوت.'])

        # صار مالك المجموعة بالبوت: صلاحية المالك + «رتبتي»
        roles._MEMBER_STATUS_CACHE.clear()
        self.assertEqual(await roles.power(self.bot, GROUP.id, TARGET.id), roles.GROUP_OWNER_POWER)
        self.assertTrue(await roles.is_group_creator(self.bot, GROUP.id, TARGET.id))
        self.assertEqual(await self.send(TARGET, "رتبتي"), ["👑 رتبتك: <b>مالك المجموعة</b>"])

        # «المالك» يجيب اسمه كرابط — مش يوزر ولا آيدي
        out = await self.send(member, "المالك")
        self.assertEqual(out, ['👑 مالك المجموعة هو <a href="tg://user?id=8">Badr</a>'])
        self.assertNotIn("@badr_x", out[0])

    async def test_cancel_and_owner_shows_telegram_creator_by_default(self):
        boss = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        await self.send(boss, "تغير يوزر المالك")
        self.assertEqual(await self.send(boss, "الغاء"), ["تم إلغاء العملية الجارية."])
        self.assertFalse([t for t in await self.send(boss, "@badr_x") if "صار" in t])

    async def test_developer_command_still_separate(self):
        out = await self.send(User(id=42, is_bot=False, first_name="M"), "المطور")
        self.assertFalse([t for t in out if "مالك المجموعة هو" in t])


if __name__ == "__main__":
    unittest.main()
