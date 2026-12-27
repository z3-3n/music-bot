"""الجولة 89:
1) «ايدي» / «ا» = آيديك أنت حتى لو راد على أحد، و«ايده» = آيدي اللي راد عليه.
   «صورتي» / «اا» / «افتاري» = صورتك أنت، و«صورته» / «افتاره» (+ رقم: «صورته 3») = صورة اللي راد عليه.
2) النداء بالرد أو بكلمة «ردي» ما يرسل لصاحبه خاص — الخاص بس لـ«صيح» (بالرد أو باليوزر).
"""
import datetime

from aiogram import methods as M
from aiogram.types import Message, PhotoSize, Update, User, UserProfilePhotos

from dispatcher_harness import GROUP, TARGET, DispatcherHarness
from zina.db import execute


def _photo(user_id, n):
    return [PhotoSize(file_id=f"p{user_id}_{n}", file_unique_id=f"u{user_id}_{n}", width=10, height=10)]


class Harness(DispatcherHarness):
    PHOTOS = 4

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetUserProfilePhotos):
            self.calls.append(method)
            start = method.offset or 0
            items = [_photo(method.user_id, n + 1) for n in range(start, min(self.PHOTOS, start + (method.limit or 1)))]
            return UserProfilePhotos(total_count=self.PHOTOS, photos=items)
        if isinstance(method, M.GetChat):
            self.calls.append(method)
            return await super()._fake(method, request_timeout)
        return await super()._fake(method, request_timeout)

    def photo_requests(self):
        return [(c.user_id, c.offset or 0) for c in self.calls if isinstance(c, M.GetUserProfilePhotos)]

    def sent_photos(self):
        return [c for c in self.calls if isinstance(c, M.SendPhoto)]

    def texts(self):
        return [getattr(c, "text", None) or getattr(c, "caption", None) or ""
                for c in self.calls if isinstance(c, (M.SendMessage, M.SendPhoto))]

    def dms_to(self, user_id):
        return [c for c in self.calls if isinstance(c, (M.SendMessage, M.SendPhoto)) and c.chat_id == user_id]


class IdSelfVsTargetTests(Harness):
    async def test_my_id_even_when_replying(self):
        for word in ("ايدي", "ا"):
            me = self.member()
            self.calls.clear()
            await self.say(me, word, reply=True)
            joined = "\n".join(self.texts())
            self.assertIn(str(me.id), joined, word)
            self.assertNotIn(f"tg://user?id={TARGET.id}", joined, word)
            self.assertNotIn(f"<code>{TARGET.id}</code>", joined, word)

    async def test_his_id_with_ayduh(self):
        me = self.member()
        await self.say(me, "ايده", reply=True)
        joined = "\n".join(self.texts())
        self.assertIn(str(TARGET.id), joined)
        self.assertNotIn(f"<code>{me.id}</code>", joined)

    async def test_ayduh_without_reply_explains(self):
        await self.say(self.member(), "ايده")
        self.assertTrue(any("ايده" in t and "رد" in t for t in self.replies()), self.replies())

    async def test_ayduh_in_normal_talk_is_not_a_command(self):
        await self.say(self.member(), "ايده حلوة")
        self.assertFalse([t for t in self.replies() if "ايده" in t or "آيدي" in t], self.replies())


class AvatarSelfVsTargetTests(Harness):
    async def test_my_photo_words_ignore_the_reply(self):
        for word in ("صورتي", "اا", "افتاري", ".اا"):
            me = self.member()
            self.calls.clear()
            await self.say(me, word, reply=True)
            self.assertEqual(self.photo_requests()[-1:], [(me.id, 0)], word)
            self.assertEqual(len(self.sent_photos()), 1, word)
            self.assertIn(f"tg://user?id={me.id}", self.sent_photos()[0].caption, word)

    async def test_his_photo_words_use_the_reply(self):
        for word in ("صورته", "افتاره", "افتار"):
            self.calls.clear()
            await self.say(self.member(), word, reply=True)
            self.assertIn((TARGET.id, 0), self.photo_requests(), word)
            self.assertEqual(self.sent_photos()[0].photo, f"p{TARGET.id}_1", word)

    async def test_photo_number(self):
        await self.say(self.member(), "صورته 3", reply=True)
        self.assertIn((TARGET.id, 2), self.photo_requests())
        photo = self.sent_photos()[0]
        self.assertEqual(photo.photo, f"p{TARGET.id}_3")
        self.assertIn("رقم 3", photo.caption)
        self.calls.clear()
        me = self.member()
        await self.say(me, "صورتي 2", reply=True)
        self.assertEqual(self.sent_photos()[0].photo, f"p{me.id}_2")

    async def test_photo_number_past_the_end(self):
        await self.say(self.member(), "صورته 9", reply=True)
        self.assertFalse(self.sent_photos())
        self.assertTrue(any("4" in t and "1 لين 4" in t for t in self.replies()), self.replies())

    async def test_his_photo_without_reply_explains(self):
        await self.say(self.member(), "صورته")
        self.assertFalse(self.photo_requests())
        self.assertTrue(any("رد على رسالة" in t for t in self.replies()), self.replies())

    async def test_his_photo_in_normal_talk_is_not_a_command(self):
        await self.say(self.member(), "صورته حلوة")
        self.assertFalse(self.photo_requests())
        self.assertFalse(self.sent_photos())

    async def test_long_number_is_still_a_user_id(self):
        await self.say(self.member(), "افتار 123456789")
        self.assertIn((123456789, 0), self.photo_requests())


class NoPrivateMessageOnCallTests(Harness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await execute("INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(?,'member_replies',1) "
                      "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=1", (GROUP.id,))

    async def test_plain_reply_sends_no_private_message(self):
        for text in ("هلا", "وينك", "تعال"):
            await self.say(self.member(), text, reply=True)
        self.assertFalse(self.dms_to(TARGET.id), self.calls)

    async def test_calling_by_reply_keyword_sends_no_private_message(self):
        owner = self.member()
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=owner, text="هلا والله 🌹")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=owner, text="اضف ردي", reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        await self.say(owner, "سمسم")
        self.calls.clear()
        caller = self.member()
        await self.say(caller, "سمسم")
        self.assertTrue(any(f"tg://user?id={owner.id}" in t for t in self.texts()), "ردّه لازم يطلع بالقروب")
        self.assertFalse(self.dms_to(owner.id), self.calls)
        self.assertFalse([t for t in self.replies() if "صاحب هذا الرد" in t or "ناداك" in t])

    async def test_shout_by_reply_still_sends_a_private_message(self):
        await self.say(self.member(), "صيح", reply=True)
        self.assertEqual(len(self.dms_to(TARGET.id)), 1, self.calls)
        self.assertIn("يصيح لك", self.dms_to(TARGET.id)[0].text)

    async def test_shout_by_username_still_sends_a_private_message(self):
        await self.say(self.member(), f"صيح @{TARGET.username}")
        self.assertEqual(len(self.dms_to(TARGET.id)), 1, self.calls)

    async def test_shout_to_self_is_refused(self):
        me = User(id=TARGET.id, is_bot=False, first_name="Badr", username="badr_x")
        self.calls.clear()
        await self.say(me, "صيح", reply=True)
        self.assertFalse(self.dms_to(TARGET.id))
