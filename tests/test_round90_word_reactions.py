"""الجولة 90: تفاعل الكلمات.
- يتفاعل على الكلمة لحالها أو داخل جملة (قبل: الكلمة لحالها تمسكها ميزة ثانية وما يوصل للتفاعل).
- نفس الحروف بالضبط: «اسود» ✅ «اسودد» ❌.
- الإيموجي: تيليجرام يكتب «❤» بدون حرف التنسيق والكيبورد يرسل «❤️» — الاثنين يشتغلون.
- «ضع تفاعل» بالخاص = عام لكل القروبات، والعام يغلب الافتراضي. + «التفاعلات» و«مسح تفاعل».
"""
import datetime

from aiogram import methods as M
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Chat, Message, ReactionTypeEmoji, Update, User

from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina import handlers
from zina.db import execute, one

OWNER = User(id=OWNER_ID, is_bot=False, first_name="Owner")
PM = Chat(id=OWNER_ID, type="private", first_name="Owner")
GROUP2 = Chat(id=-100779, type="supergroup", title="g2")


class Base(DispatcherHarness):
    group_reactions = None          # None = كل التفاعلات مسموحة
    invalid = frozenset()           # أشكال يرفضها «تيليجرام» بـ REACTION_INVALID

    async def asyncSetUp(self):
        handlers._available_reaction_cache.clear()
        handlers._invalid_reaction_cache.clear()
        handlers._word_reaction_cache.clear()
        handlers.pending_word_reaction.clear()
        await super().asyncSetUp()

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.GetChat) and method.chat_id in (GROUP.id, GROUP2.id):
            self.calls.append(method)
            chat = Chat(id=method.chat_id, type="supergroup", title="g")
            reactions = None if self.group_reactions is None else [
                ReactionTypeEmoji(emoji=e) for e in self.group_reactions]
            return chat.model_copy(update={"available_reactions": reactions})
        if isinstance(method, M.SetMessageReaction):
            self.calls.append(method)
            if method.reaction[0].emoji in self.invalid:
                raise TelegramBadRequest(method=method, message="Bad Request: REACTION_INVALID")
            return True
        return await super()._fake(method, request_timeout)

    async def send(self, user, text, chat=GROUP):
        self.calls.clear()
        if chat.type == "private":
            await self.say_private(user, text)
        else:
            message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=chat,
                              from_user=user, text=text)
            await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return self.replies()

    async def reacted(self, text, chat=GROUP, user=None):
        await self.send(user or self.member(), text, chat=chat)
        return [c.reaction[0].emoji for c in self.calls if isinstance(c, M.SetMessageReaction)]

    async def set_reaction(self, command, emoji, chat=GROUP):
        await self.send(OWNER, command, chat=chat)
        self.assertTrue(any("أرسل الإيموجي" in r for r in self.replies()), self.replies())
        return await self.send(OWNER, emoji, chat=chat)


class ExactWordTests(Base):
    async def test_alone_in_a_sentence_and_exact_letters(self):
        out = await self.set_reaction("ضع تفاعل #اسود", "🔥")
        self.assertTrue(any("تم ضبط التفاعل 🔥" in r for r in out), out)
        for text in ("اسود", "اسود اليوم", "اليوم اسود!", "يا اسود، تعال", "اســود"):
            self.assertEqual(await self.reacted(text), ["🔥"], text)
        for text in ("اسودد", "الاسود", "اسودين", "اسو د", "كلام عادي"):
            self.assertEqual(await self.reacted(text), [], text)

    async def test_word_alone_reacts_even_when_another_feature_answers_it(self):
        """السبب الحقيقي: «ردي» حق عضو (أو رد محفوظ) يمسك الكلمة لحالها قبل text_handler."""
        await execute("INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(?,'member_replies',1) "
                      "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=1", (GROUP.id,))
        owner = self.member()
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=owner, text="هلا 🌹")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=owner, text="اضف ردي", reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        await self.send(owner, "سمسم")
        await self.set_reaction("ضع تفاعل #سمسم", "👍")
        self.assertEqual(await self.reacted("سمسم"), ["👍"])
        texts = [getattr(c, "text", None) or getattr(c, "caption", None) or "" for c in self.calls
                 if isinstance(c, (M.SendMessage, M.SendPhoto))]
        self.assertTrue(any(f"tg://user?id={owner.id}" in t for t in texts), "ردّه لازم يطلع بعد")
        self.assertEqual(await self.reacted("وينك يا سمسم"), ["👍"])

    async def test_bot_name_alone_reacts(self):
        self.assertEqual(await self.reacted("زينا"), ["❤️"])

    async def test_one_reaction_per_message_and_not_on_the_setup_message(self):
        await self.set_reaction("ضع تفاعل #اسود", "🔥")
        self.assertEqual(await self.reacted("ضع تفاعل #اسود", user=OWNER), [])
        handlers.pending_word_reaction.clear()
        self.assertEqual(await self.reacted("اسود اسود اسود"), ["🔥"])

    async def test_laugh_words_keep_working(self):
        self.assertEqual(await self.reacted("ههههههه"), ["🤣"])
        self.assertEqual(await self.reacted("متتتت"), ["🤣"])
        self.assertEqual(await self.reacted("وو"), ["🤣"])
        self.assertEqual(await self.reacted("وووو"), [])


class EmojiTests(Base):
    async def test_emoji_telegram_does_not_allow_is_refused_at_setup(self):
        out = await self.set_reaction("ضع تفاعل #ورد", "🌹")
        self.assertTrue(any("ما يسمح للبوتات" in r for r in out), out)
        self.assertIsNone(await one("SELECT 1 FROM word_reactions WHERE keyword='ورد'"))

    async def test_heart_with_variation_selector_falls_back_to_telegram_form(self):
        self.invalid = frozenset({"❤️"})
        out = await self.set_reaction("ضع تفاعل #قلبي", "❤️")
        self.assertTrue(any("تم ضبط" in r for r in out), out)
        self.assertEqual(await self.reacted("قلبي"), ["❤️", "❤"])
        self.assertEqual(await self.reacted("قلبي"), ["❤"])        # الشكل المرفوض انحفظ فما يتكرر


class RestrictedGroupTests(Base):
    group_reactions = ("❤", "🔥", "👍")

    async def test_keyboard_heart_matches_the_groups_heart(self):
        out = await self.set_reaction("ضع تفاعل #قلبي", "❤️")
        self.assertTrue(any("تم ضبط" in r for r in out), out)        # قبل: «غير متاح» لأن ❤️ ≠ ❤
        self.assertEqual(await self.reacted("قلبي"), ["❤"])

    async def test_emoji_not_enabled_in_the_group(self):
        out = await self.set_reaction("ضع تفاعل #قلبي", "😍")
        self.assertTrue(any("غير متاح" in r for r in out), out)


class GeneralReactionTests(Base):
    async def test_private_setup_is_general_and_beats_the_default(self):
        out = await self.set_reaction("ضع تفاعل #اسود", "😎", chat=PM)
        self.assertTrue(any("🌐 بكل القروبات" in r for r in out), out)
        self.assertEqual(await one("SELECT chat_id,emoji FROM word_reactions WHERE keyword='اسود' AND chat_id=0"),
                         (0, "😎"))
        self.assertEqual(await self.reacted("اسود"), ["😎"])          # الافتراضي ❤️‍🔥 كان يغطي عليه
        self.assertEqual(await self.reacted("اسود", chat=GROUP2), ["😎"])

    async def test_group_choice_beats_general(self):
        await self.set_reaction("ضع تفاعل عام #صباح", "🔥", chat=PM)
        await self.set_reaction("ضع تفاعل #صباح", "👍")
        self.assertEqual(await self.reacted("صباح الخير"), ["👍"])
        self.assertEqual(await self.reacted("صباح الخير", chat=GROUP2), ["🔥"])

    async def test_members_cannot_set_or_delete(self):
        member = self.member()
        out = await self.send(member, "ضع تفاعل #اسود")
        self.assertTrue(any("لصاحب المجموعة والمطورين" in r for r in out), out)
        out = await self.send(member, "مسح تفاعل عام #اسود")
        self.assertTrue(any("لصاحب المجموعة والمطورين" in r for r in out), out)


class ManageTests(Base):
    async def test_list_and_delete(self):
        await self.set_reaction("ضع تفاعل عام #مساء", "🔥", chat=PM)
        await self.set_reaction("ضع تفاعل #نور", "👍")
        out = await self.send(OWNER, "التفاعلات")
        self.assertTrue(out and "نور ← 👍" in out[0] and "مساء ← 🔥" in out[0], out)
        out = await self.send(OWNER, "مسح تفاعل #نور")
        self.assertTrue(any("تم مسح" in r for r in out), out)
        self.assertEqual(await self.reacted("نور"), [])
        out = await self.send(OWNER, "مسح تفاعل عام #مساء", chat=PM)
        self.assertTrue(any("من كل القروبات" in r for r in out), out)
        self.assertEqual(await self.reacted("مساء"), [])
        out = await self.send(OWNER, "مسح تفاعل #غير_موجود")
        self.assertTrue(any("ما فيه تفاعل" in r for r in out), out)

    async def test_deleted_default_word_stays_deleted(self):
        self.assertEqual(await self.reacted("اسود"), ["❤️‍🔥"])
        await self.send(OWNER, "مسح تفاعل #اسود")
        handlers._word_reaction_cache.clear()
        self.assertEqual(await self.reacted("اسود"), [])
        self.assertEqual(await self.reacted("اسود", chat=GROUP2), ["❤️‍🔥"])   # بس بهالقروب


class RegistrationTests(Base):
    async def test_reaction_middleware_registered_exactly_once(self):
        """الدمج مع main سجّله مرتين (تفاعلين لكل رسالة) — لازم يكون مرة وحدة."""
        found = [mw for mw in self.dp.message.outer_middleware._middlewares
                 if isinstance(mw, handlers.WordReactionMiddleware)]
        self.assertEqual(len(found), 1)
        self.assertEqual(await self.reacted("زينا"), ["❤️"])
