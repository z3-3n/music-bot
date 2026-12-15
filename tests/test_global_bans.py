"""الجولة 31: «رفع مطور» رتبة حقيقية عامة + الحظر/الكتم العام للمطور الثانوي ومالك البوت."""
import datetime

from aiogram import methods as M
from aiogram.types import Chat, Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import command_menu, global_bans, roles
from zina.db import execute, one

OTHER = Chat(id=-100779, type="supergroup", title="Other")


class GlobalRankAndBanTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        global_bans.reset_cache()
        global_bans.APPLY_DELAY = 0
        from unittest.mock import patch

        self.patches.append(patch.object(global_bans, "OWNER_IDS", {OWNER_ID}))
        self.patches[-1].start()
        self.owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")

    async def asyncTearDown(self):
        global_bans.reset_cache()
        await super().asyncTearDown()

    async def say_in(self, chat, user, text, reply_to=None):
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=chat,
                          from_user=reply_to, text="hi") if reply_to else None
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=chat,
                          from_user=user, text=text, reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))

    async def raise_rank(self, user, rank):
        await self.say_in(GROUP, self.owner, f"رفع {rank}", reply_to=user)
        roles.clear_developer_cache()

    async def drain(self):
        for task in list(global_bans._tasks):
            await task

    async def test_raised_developer_is_a_real_rank_everywhere(self):
        dev = self.member()
        await self.raise_rank(dev, "مطور")
        self.assertTrue(any("مطور" in (t or "") for t in self.replies()), self.replies())
        self.assertEqual(await roles.power(self.bot, OTHER.id, dev.id), roles.ROLE_POWER["مطور"])  # بقروب ثاني
        self.assertTrue(await command_menu.is_developer(dev.id))                                     # أزرار Dev

    async def test_developer_kept_as_extra_rank_still_counts(self):
        dev = self.member()
        await execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, dev.id, "مطور ثانوي"))
        await execute("INSERT INTO extra_roles(chat_id,user_id,role) VALUES(?,?,?)", (OTHER.id, dev.id, "مطور"))
        await execute("DELETE FROM roles WHERE user_id=?", (dev.id,))
        roles.clear_developer_cache()
        self.assertEqual(await roles.group_developer_role(dev.id), "مطور")

    async def test_only_secondary_developer_and_owner_can_global_ban(self):
        dev, second = self.member(), self.member()
        await self.raise_rank(dev, "مطور")
        await self.raise_rank(second, "مطور ثانوي")
        self.calls.clear()
        await self.say_in(GROUP, dev, "حظر عام", reply_to=TARGET)
        self.assertTrue(any("للمطور الثانوي ومالك البوت" in (t or "") for t in self.replies()), self.replies())
        self.assertIsNone(await one("SELECT 1 FROM global_sanctions"))
        self.calls.clear()
        await self.say_in(GROUP, second, "حظر عام", reply_to=TARGET)
        await self.drain()
        self.assertTrue(any("تم حظر عام" in (t or "") for t in self.replies()), self.replies())
        bans = [c for c in self.calls if isinstance(c, M.BanChatMember)]
        self.assertEqual([(c.chat_id, c.user_id) for c in bans], [(GROUP.id, TARGET.id)])
        # يكتب بقروب ثاني ← ينحذف وينحظر، وما توصل رسالته للأوامر
        self.calls.clear()
        await self.say_in(OTHER, TARGET, "ايدي")
        self.assertTrue([c for c in self.calls if isinstance(c, M.DeleteMessage)])
        self.assertEqual([(c.chat_id, c.user_id) for c in self.calls if isinstance(c, M.BanChatMember)],
                         [(OTHER.id, TARGET.id)])
        self.assertFalse(self.replies())
        # ما يقدر على المطور الثانوي (نفس رتبته) ولا على مالك البوت
        self.calls.clear()
        other_second = self.member()
        await self.raise_rank(other_second, "مطور ثانوي")
        self.calls.clear()
        await self.say_in(GROUP, second, "حظر عام", reply_to=other_second)
        self.assertTrue(any("مثلك أو أعلى" in (t or "") for t in self.replies()), self.replies())
        self.calls.clear()
        await self.say_in(GROUP, second, "حظر عام", reply_to=self.owner)
        self.assertTrue(any("ما ينفع" in (t or "") for t in self.replies()), self.replies())

    async def test_owner_global_mute_list_and_unmute(self):
        victim = self.member()          # عضو جديد (عدّاد حماية التكرار يتجمع بين الاختبارات)
        await self.say_in(GROUP, self.owner, "كتم عام", reply_to=victim)
        await self.drain()
        self.assertTrue([c for c in self.calls if isinstance(c, M.RestrictChatMember)])
        self.calls.clear()
        await self.say_in(GROUP, victim, "السلام")
        self.assertTrue([c for c in self.calls if isinstance(c, M.DeleteMessage)])
        self.assertFalse([c for c in self.calls if isinstance(c, M.RestrictChatMember)])   # انكتم من قبل
        self.calls.clear()
        await self.say_in(GROUP, self.owner, "المكتومين عام")
        self.assertTrue(any("قائمة كتم عام" in (t or "") and str(victim.id) in t for t in self.replies()),
                        self.replies())
        self.calls.clear()
        await self.say_in(GROUP, self.owner, "الغاء كتم عام", reply_to=victim)
        await self.drain()
        self.assertTrue(any("تم الغاء كتم عام" in (t or "") for t in self.replies()), self.replies())
        self.assertIsNone(await one("SELECT 1 FROM global_sanctions"))
        self.calls.clear()
        await self.say_in(GROUP, victim, "رجعت اتكلم")          # نص مختلف (عشان حماية التكرار)
        self.assertFalse([c for c in self.calls if isinstance(c, M.DeleteMessage)])

    async def test_banned_member_joining_any_group_is_banned(self):
        await self.say_in(GROUP, self.owner, "حظر عام", reply_to=TARGET)
        await self.drain()
        self.calls.clear()
        join = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=OTHER,
                       from_user=TARGET, new_chat_members=[TARGET])
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=join))
        self.assertIn((OTHER.id, TARGET.id),
                      [(c.chat_id, c.user_id) for c in self.calls if isinstance(c, M.BanChatMember)])

    async def test_developer_can_set_word_reactions(self):
        dev = self.member()
        await self.raise_rank(dev, "مطور")
        self.calls.clear()
        await self.say_in(GROUP, dev, "ضع تفاعل #هلا")
        self.assertTrue(any("الإيموجي" in (t or "") for t in self.replies()), self.replies())
