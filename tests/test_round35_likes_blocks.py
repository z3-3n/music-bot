"""الجولة 35: إعجابات المطور 10,000,000,000 + «اهداء N اعجاب» + «منع زينا» من قروب + «منع من البوت»."""
import datetime
import re
from unittest.mock import patch

from aiogram import methods as M
from aiogram.types import Chat, ChatMemberAdministrator, ChatMemberLeft, ChatMemberUpdated, Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina import developer_blocks as DB_
from zina import like_gifts as L


class Base(DispatcherHarness):
    async def asyncSetUp(self):
        self._owner = [patch.object(L, "OWNER_IDS", {OWNER_ID}), patch.object(DB_, "OWNER_IDS", {OWNER_ID})]
        for p in self._owner:
            p.start()
        DB_.reset_cache()
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        for p in reversed(self._owner):
            p.stop()
        DB_.reset_cache()

    async def reply_say(self, user, text, to):
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=to, text="x")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text, reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))


class LikesTests(Base):
    async def test_owner_starts_with_ten_billion_and_gifts_reduce_it(self):
        await L.seed_owner_likes()
        await L.seed_owner_likes()                                     # مرة وحدة بس
        self.assertEqual(await L.total_likes(OWNER_ID), 10_000_000_000)
        owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")
        friend = self.member()
        await self.reply_say(owner, "اهداء ٥٠٠ اعجاب", friend)          # أرقام عربية بعد
        self.assertTrue(any("أهدى" in t and "500" in t for t in self.replies()), self.replies())
        self.assertEqual(await L.total_likes(friend.id), 500)
        self.assertEqual(await L.total_likes(OWNER_ID), 10_000_000_000 - 500)
        await L.seed_owner_likes()
        self.assertEqual(await L.total_likes(OWNER_ID), 10_000_000_000 - 500)

    async def test_member_gifts_only_from_his_own_likes(self):
        giver, other = self.member(), self.member()
        await self.reply_say(giver, "اهداء 10 اعجاب", other)
        self.assertTrue(any("ما تكفي" in t for t in self.replies()))
        await L._add_bonus(giver.id, 10)
        self.calls.clear()
        await self.reply_say(giver, "اهداء 10 اعجاب", other)
        self.assertEqual((await L.total_likes(giver.id), await L.total_likes(other.id)), (0, 10))
        self.calls.clear()
        await self.say(giver, "اعجاباتي")
        self.assertTrue(any("إعجاباتك: <b>0</b>" in t for t in self.replies()))

    async def test_cannot_gift_self(self):
        giver = self.member()
        await self.reply_say(giver, "اهداء 1 اعجاب", giver)
        self.assertIn("ما ينفع تهدي نفسك 😹", self.replies())


class ChatBlockTests(Base):
    def added(self, chat_id, adder):
        me = User(id=999, is_bot=True, first_name="Zeena")
        return Update(update_id=next(self.ids), my_chat_member=ChatMemberUpdated(
            chat=Chat(id=chat_id, type="supergroup", title="Spam"), from_user=adder, date=datetime.datetime.now(),
            old_chat_member=ChatMemberLeft(user=me, status="left"),
            new_chat_member=ChatMemberAdministrator(user=me, status="administrator", can_be_edited=False,
                                                    is_anonymous=False, can_manage_chat=True, can_delete_messages=True,
                                                    can_manage_video_chats=True, can_restrict_members=True,
                                                    can_promote_members=False, can_change_info=True,
                                                    can_invite_users=True, can_post_stories=False,
                                                    can_edit_stories=False, can_delete_stories=False)))

    async def test_blocked_group_gets_apology_and_zeena_leaves_on_every_add(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")
        await self.say_private(owner, "منع زينا -1009998887")
        self.assertTrue(any("تم منع زينا" in t for t in self.replies()), self.replies())
        adder = self.member()
        for _ in range(2):
            self.calls.clear()
            with patch.object(DB_, "owner_link", return_value='<a href="https://t.me/devx">Dev Name</a>'):
                await self.dp.feed_update(self.bot, self.added(-1009998887, adder))
            sends = [c for c in self.calls if isinstance(c, M.SendMessage)]
            self.assertEqual({c.chat_id for c in sends} - {OWNER_ID}, {-1009998887, adder.id})  # بالقروب وبخاص اللي أضافها (+تنبيه المطور)
            self.assertTrue(sends[0].text.startswith("اسفة🌹 تم منعي من الانضمام لهذه المجموعة من قبل"))
            self.assertIn('<a href="https://t.me/devx">Dev Name</a>', sends[0].text)
            self.assertIn("راسل المطور لحل المشكلة", sends[0].text)
            self.assertTrue([c for c in self.calls if isinstance(c, M.LeaveChat)])
        self.calls.clear()
        await self.say_private(owner, "الغاء منع زينا -1009998887")
        self.assertTrue(any("تم الغاء منع زينا" in t for t in self.replies()))
        self.calls.clear()
        await self.dp.feed_update(self.bot, self.added(-1009998887, adder))
        self.assertFalse([c for c in self.calls if isinstance(c, M.LeaveChat)])

    async def test_only_the_bot_owner_and_banned_words_still_work(self):
        await self.say(self.member(), "منع زينا -1009998887")
        self.assertIn(DB_.OWNER_ONLY, self.replies())
        from zina.banned_words import ADD_RE
        self.assertIsNone(ADD_RE.match("منع زينا"))
        self.assertIsNone(ADD_RE.match("منع من البوت"))
        self.assertEqual(ADD_RE.match("منع كلمة زينب").group(1), "زينب")   # R67: «منع كلمة …»
        self.assertIsNone(ADD_RE.match("منع زينب"))


class IgnoredUserTests(Base):
    async def test_ignored_member_gets_nothing_until_unblocked(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")
        bad = self.member()
        await self.reply_say(owner, "منع من البوت", bad)
        self.assertTrue(any("تم منع" in t for t in self.replies()), self.replies())
        self.calls.clear()
        with patch.object(DB_, "owner_link", return_value="Dev"):
            await self.say(bad, "ايدي")
            await self.say(bad, "ايدي")
        texts = self.replies()
        self.assertEqual(len(texts), 1)                                  # تنبيه وحد بس، وبدون تنفيذ الأمر
        self.assertIn("تم منعك من استخدام زينا", texts[0])
        self.assertFalse([c for c in self.calls if isinstance(c, (M.RestrictChatMember, M.BanChatMember))])
        self.assertTrue(DB_.is_ignored(bad.id))
        self.calls.clear()
        await self.reply_say(owner, "الغاء منع من البوت", bad)
        self.assertFalse(DB_.is_ignored(bad.id))
        self.calls.clear()
        await self.say(bad, "اعجاباتي")
        self.assertTrue(any("إعجاباتك" in t for t in self.replies()))

    async def test_owner_cannot_be_ignored(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")
        await self.reply_say(owner, "منع من البوت", owner)
        self.assertIn("ما ينفع على هذا الشخص 🙂", self.replies())
        self.assertFalse(re.search("تم منع", " ".join(self.replies())))
