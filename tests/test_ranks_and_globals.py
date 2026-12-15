"""«رتبتي» طوالي، مالك البوت يرفع نفسه، «رفع مطور» عام لكل القروبات، والأوامر «العامة» تشتغل بكل القروبات."""
import datetime
import unittest

from aiogram.types import Chat, Message, Update, User

import zina.db as zina_db
from dispatcher_harness import GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import roles

OWNER = User(id=OWNER_ID, is_bot=False, first_name="Owner")
GROUP2 = Chat(id=-100779, type="supergroup", title="g2")      # قروب جديد ما انجهز


class RanksAndGlobalsTests(DispatcherHarness):
    async def send_reply_to_self(self, user, text):
        self.calls.clear()
        own = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=user, text="x")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text, reply_to_message=own)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return self.replies()

    async def send(self, user, text, chat=GROUP):
        self.calls.clear()
        if chat.type == "private":
            await self.say_private(user, text)
        else:
            message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=chat,
                              from_user=user, text=text)
            await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return self.replies()

    async def test_my_rank_is_one_word(self):
        self.assertEqual(await self.send(OWNER, "رتبتي"), ["👑 رتبتك: <b>المطور</b>"])
        self.assertEqual(await self.send(User(id=31, is_bot=False, first_name="M"), "رتبتي"),
                         ["👑 رتبتك: <b>عضو</b>"])

    async def test_bot_owner_raises_himself(self):
        out = await self.send_reply_to_self(OWNER, "رفع مالك")
        self.assertIn("تم تعيين رتبة <b>مالك</b> للعضو.", out)
        self.assertEqual(await self.send(OWNER, "رتبتي"), ["👑 رتبتك: <b>مالك</b>"])
        await self.send_reply_to_self(OWNER, "رفع اساسي")
        self.assertEqual(await self.send(OWNER, "رتبتي"), ["👑 رتبتك: <b>اساسي</b>"])
        await self.send_reply_to_self(OWNER, "تنزيل اساسي")
        self.assertEqual(await self.send(OWNER, "رتبتي"), ["👑 رتبتك: <b>مالك</b>"])   # رتبته السابقة محفوظة
        await self.send_reply_to_self(OWNER, "تنزيل مالك")
        self.assertEqual(await self.send(OWNER, "رتبتي"), ["👑 رتبتك: <b>المطور</b>"])

    async def test_group_raised_developer_works_in_every_group(self):
        await self.send(OWNER, "رفع مطور @badr_x")
        self.assertEqual(await roles.get_role(GROUP.id, TARGET.id), "مطور")
        self.assertEqual(await roles.power(self.bot, GROUP2.id, TARGET.id), 900)      # قروب ثاني جديد
        self.assertEqual(await self.send(TARGET, "رتبتي", chat=GROUP2), ["👑 رتبتك: <b>مطور</b>"])
        out = await self.send(TARGET, "حظر 4444444", chat=GROUP2)
        self.assertNotIn("هذا الأمر لرتبة ادمن وما فوق فقط.", out)
        out = await self.send(OWNER, "تنزيل مطور @badr_x", chat=GROUP2)                       # من أي قروب
        self.assertIn("تمت إزالة رتبة مطور عن العضو من كل القروبات.", out)
        self.assertEqual(await roles.power(self.bot, GROUP.id, TARGET.id), 0)

    async def test_global_word_reaction(self):
        await self.send(OWNER, "ضع تفاعل عام #صباح")
        out = await self.send(OWNER, "🔥")
        self.assertIn("🌐 بكل القروبات", out[0])
        row = await zina_db.one("SELECT chat_id,emoji FROM word_reactions WHERE keyword='صباح'")
        self.assertEqual(row, (0, "🔥"))
        from zina.handlers import _select_word_reaction, _word_reactions_for_chat

        rows = await _word_reactions_for_chat(GROUP2.id)
        self.assertEqual(_select_word_reaction("صباح الخير", rows), "🔥")

    async def test_global_word_reaction_from_private(self):
        pm = Chat(id=OWNER_ID, type="private")
        await self.send(OWNER, "ضع تفاعل عام #مساء", chat=pm)
        out = await self.send(OWNER, "❤️", chat=pm)
        self.assertTrue(out and "🌐 بكل القروبات" in out[0], out)
        self.assertEqual((await zina_db.one("SELECT chat_id FROM word_reactions WHERE keyword='مساء'"))[0], 0)

    async def test_global_command_alias(self):
        out = await self.send(OWNER, "اضف امر عام")
        self.assertIn("عام لكل القروبات", out[0])
        await self.send(OWNER, "ايدي")
        out = await self.send(OWNER, "هويتي")
        self.assertIn("🌐 بكل القروبات", out[0])
        self.assertEqual(await zina_db.one("SELECT chat_id,command FROM command_aliases WHERE alias='هويتي'"), (0, "ايدي"))
        out = await self.send(User(id=32, is_bot=False, first_name="M"), "الاختصارات", chat=GROUP2)
        self.assertTrue(any("🌐 هويتي" in t for t in out), out)

    async def test_member_cannot_make_global_alias(self):
        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, 77, "مالك اساسي"))
        boss = User(id=77, is_bot=False, first_name="Boss")
        out = await self.send(boss, "اضف امر عام")
        self.assertIn("للمطورين بس", out[0])
        await self.send(boss, "ايدي")
        await self.send(boss, "هويه")
        self.assertEqual((await zina_db.one("SELECT chat_id FROM command_aliases WHERE alias='هويه'"))[0], GROUP.id)

    async def test_global_reply_from_private_reaches_every_group(self):
        await self.send(OWNER, "اضف رد عام", chat=Chat(id=OWNER_ID, type="private"))
        await self.send(OWNER, "هلا والله", chat=Chat(id=OWNER_ID, type="private"))
        out = await self.send(OWNER, "يا هلا وغلا", chat=Chat(id=OWNER_ID, type="private"))
        self.assertIn("لكل المجموعات 🌐", out[0])
        self.assertEqual(await self.send(User(id=33, is_bot=False, first_name="M"), "هلا والله", chat=GROUP2),
                         ["يا هلا وغلا"])
        out = await self.send(User(id=34, is_bot=False, first_name="M"), "اضف رد عام",
                              chat=Chat(id=34, type="private"))
        self.assertEqual(out, ["بالخاص تقدر تضيف/تحذف الرد العام بس (للمطورين): اضف رد عام"])


if __name__ == "__main__":
    unittest.main()
