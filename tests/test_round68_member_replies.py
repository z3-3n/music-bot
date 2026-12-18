"""R68 — المرحلة 2 «الردود»: «اضف ردي/مميز» يتجاهل الرسالة المردود عليها، «اضف رده/ضف رده مميز» بالرد
يحفظ الرد لصاحب الرسالة، والرتبة تمشي حسب قفل الأمر (أي رتبة)."""
import datetime

from aiogram.types import Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import member_replies
from zina.command_locks import invalidate_command_lock_cache
from zina.db import execute, one

OWNER = User(id=OWNER_ID, is_bot=False, first_name="Owner")


class Round68MemberReplyTests(DispatcherHarness):
    async def asyncSetUp(self):
        from zina import handlers

        handlers.flood.clear()
        member_replies.pending_replies.clear()
        member_replies.SPECIAL_PENDING.clear()
        await super().asyncSetUp()
        await execute("INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(?,'member_replies',1) "
                      "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=1", (GROUP.id,))

    async def reply_to(self, user, text, replied_user=TARGET, replied_text="رسالة العضو"):
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=replied_user, text=replied_text)
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text, reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))

    async def give_role(self, user_id, role):
        await execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, user_id, role))

    async def lock(self, command, role):
        await execute("INSERT OR REPLACE INTO command_locks(chat_id,command,min_role) VALUES(?,?,?)",
                      (GROUP.id, command, role))
        invalidate_command_lock_cache(GROUP.id)

    async def saved(self, user_id):
        return await one("SELECT keyword,content_type,content,special FROM member_replies WHERE chat_id=? AND user_id=?",
                         (GROUP.id, user_id))

    # ── «اضف ردي» ───────────────────────────────────────────
    async def test_add_my_reply_ignores_the_replied_message(self):
        me = self.member()
        await self.reply_to(me, "اضف ردي", replied_text="كلام عضو ثاني")
        self.assertTrue(any("كلمة الرد" in t for t in self.replies()), self.replies())
        await self.say(me, "سمسم")
        self.assertEqual(await self.saved(me.id), ("سمسم", "profile", str(me.id), 0))
        self.assertIsNone(await self.saved(TARGET.id))

    async def test_joined_special_spellings(self):
        for spelling in ("اضفرديمميز", "اضف رديمميز", "ضف ردي مميز"):
            me = self.member()
            await self.reply_to(me, spelling)
            await self.say(me, "بطوط")
            self.assertEqual(await self.saved(me.id), ("بطوط", "profile", str(me.id), 1), spelling)

    async def test_short_spelling_normal(self):
        me = self.member()
        await self.say(me, "ضف ردي")
        await self.say(me, "زوزو")
        self.assertEqual(await self.saved(me.id), ("زوزو", "profile", str(me.id), 0))

    # ── «اضف رده» ───────────────────────────────────────────
    async def test_add_his_reply_by_reply_saves_for_that_member(self):
        await self.give_role(77, "اساسي")
        basic = User(id=77, is_bot=False, first_name="Basic")
        await self.reply_to(basic, "اضف رده")
        await self.say(basic, "بدور")
        self.assertEqual(await self.saved(TARGET.id), ("بدور", "profile", str(TARGET.id), 0))
        self.assertIsNone(await self.saved(77))

    async def test_special_his_reply_short_and_joined(self):
        await self.give_role(77, "اساسي")
        basic = User(id=77, is_bot=False, first_name="Basic")
        for spelling in ("ضف رده مميز", "اضف رده مميز", "اضفردهمميز"):
            await execute("DELETE FROM member_replies")
            self.calls.clear()
            await self.reply_to(basic, spelling)
            await self.say(basic, "بدر")
            self.assertEqual(await self.saved(TARGET.id), ("بدر", "profile", str(TARGET.id), 1), spelling)
            self.assertTrue(any("مميز" in t for t in self.replies()), self.replies())

    async def test_owner_rank_blocked_by_default_but_allowed_when_lock_is_owner(self):
        await self.give_role(66, "مالك")
        owner_rank = User(id=66, is_bot=False, first_name="Malek")
        self.calls.clear()
        await self.reply_to(owner_rank, "اضف رده")
        self.assertTrue(any("اساسي" in t for t in self.replies()), self.replies())
        self.assertNotIn((GROUP.id, 66), member_replies.pending_replies)

        await self.lock("اضف رده", "مالك")
        self.calls.clear()
        await self.reply_to(owner_rank, "ضف رده مميز")        # عضو بدون رتبة
        await self.say(owner_rank, "بدوري")
        self.assertEqual(await self.saved(TARGET.id), ("بدوري", "profile", str(TARGET.id), 1))

    async def test_any_lower_rank_lock_works(self):
        await self.give_role(55_5, "مميز")
        vip = User(id=555, is_bot=False, first_name="Vip")
        await self.lock("اضف رده", "مميز")
        await self.reply_to(vip, "اضف رده")
        await self.say(vip, "كلمه")
        self.assertEqual((await self.saved(TARGET.id))[:2], ("كلمه", "profile"))

    async def test_higher_lock_blocks_basic(self):
        await self.give_role(77, "اساسي")
        basic = User(id=77, is_bot=False, first_name="Basic")
        await self.lock("اضف رده", "مطور")
        self.calls.clear()
        await self.reply_to(basic, "ضف رده")
        self.assertTrue(any("مطور" in t for t in self.replies()), self.replies())
        self.assertNotIn((GROUP.id, 77), member_replies.pending_replies)

    async def test_group_owner_can_still_use_it(self):
        await self.reply_to(OWNER, "اضف رده")
        await self.say(OWNER, "باتمان")
        self.assertEqual((await self.saved(TARGET.id))[0], "باتمان")

    async def test_listed_in_zeena_features(self):
        from zina import command_menu as cm

        self.assertIn("f_hisspecial", await cm.current_features())
        text, _markup = await cm.node_view("f_hisspecial", 1, 0, GROUP.id)
        self.assertIn("اضف رده مميز", text)
