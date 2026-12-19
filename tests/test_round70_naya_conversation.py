"""R70 (المرحلة 4): شخصية نايا + سالفتها مع العضو («تكلمني؟» / «ايوه» / «لا» ← «اهااا طيب»)."""
import random
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.methods import GetChatMember, SendChatAction, SendMessage

from zina.social import addressing, context, conversation, persona, service, settings, style

CHAT = -100555
MEMBER = 55
OTHER = 66
NAYA = 7000
_IDS = iter(range(1000, 100000))


def _user(uid, name):
    return SimpleNamespace(id=uid, is_bot=False, first_name=name, last_name=None, username=None)


USERS = {MEMBER: _user(MEMBER, "سالم"), OTHER: _user(OTHER, "احمد")}


def _msg(text, uid=MEMBER, reply_to=None, entities=None):
    message = SimpleNamespace(
        text=text, caption=None, message_id=next(_IDS), entities=entities,
        chat=SimpleNamespace(id=CHAT, type="supergroup"), from_user=USERS[uid],
        reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=reply_to)) if reply_to else None)
    context.add_message(message, naya_id=NAYA)          # مثل SocialObserverMiddleware
    return message


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.ENABLED.add(CHAT)
        context._BUFFERS.pop(CHAT, None)
        conversation.forget(CHAT)
        self.patches = [patch.object(service, "READY", True), patch.object(service, "ME_ID", NAYA),
                        patch.object(service, "USERNAME", "Naya_Zeena"),
                        patch.object(addressing, "_is_group_alias", AsyncMock(return_value=False)),
                        patch("zina.social.names.display", side_effect=lambda u: getattr(u, "first_name", ""))]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.discard(CHAT)
        context._BUFFERS.pop(CHAT, None)
        conversation.forget(CHAT)

    def naya_said(self, text="هلا والله"):
        context.add_naya(CHAT, text, next(_IDS))
        conversation.start(CHAT, MEMBER)


class StartAndContinueTests(Base):
    async def test_no_conversation_without_name_or_reply(self):
        self.assertIsNone(await addressing.continuation_action(_msg("كيف الحال")))
        self.assertEqual(await addressing.direct_action(_msg("نايا كيف الحال")), "reply")

    async def test_after_she_replies_his_next_message_is_for_her(self):
        _msg("نايا كيفك")
        self.naya_said("تمام الحمدلله وانت؟")
        self.assertEqual(await addressing.continuation_action(_msg("الحمدلله بخير")), "reply")

    async def test_commands_laughs_and_others_stay_out(self):
        self.naya_said()
        self.assertIsNone(await addressing.continuation_action(_msg("شغل اغنية حلوة")))
        self.assertIsNone(await addressing.continuation_action(_msg("هههههه")))
        self.assertIsNone(await addressing.continuation_action(_msg("😂😂")))
        self.assertIsNone(await addressing.continuation_action(_msg("تعال", reply_to=OTHER)))
        self.assertIsNone(await addressing.continuation_action(_msg("هلا @someone")))
        self.assertIsNone(await addressing.continuation_action(_msg("كلام", uid=OTHER)))   # مو بسالفة

    async def test_starting_with_a_present_members_name_is_not_for_her(self):
        _msg("هلا", uid=OTHER)
        self.naya_said()
        self.assertIsNone(await addressing.continuation_action(_msg("احمد وينك امس")))
        self.assertIsNone(await addressing.continuation_action(_msg("يا احمد تعال")))

    async def test_conversation_expires(self):
        conversation.start(CHAT, MEMBER, now=0.0)
        self.assertTrue(conversation.active(CHAT, MEMBER, now=10.0))
        self.assertFalse(conversation.active(CHAT, MEMBER, now=conversation.CONVERSATION_SECONDS + 1))


class AskTests(Base):
    async def test_unclear_asks_then_yes_replies_to_first_message(self):
        self.naya_said()
        _msg("شباب مين جاي المباراة", uid=OTHER)          # أحد ثاني تكلم بالنص
        first = _msg("انا رايح بكرة")
        self.assertEqual(await addressing.continuation_action(first), "ask")
        sent = []
        with patch.object(service, "send", AsyncMock(side_effect=lambda c, t, **k: sent.append(t) or True)), \
                patch("zina.social.talk.spawn_reply") as spawn:
            await conversation.act(first, "ask")
            self.assertIn(sent[-1], conversation.ASK_TEXTS)
            yes = _msg("ايوه")
            self.assertEqual(await addressing.continuation_action(yes), "yes")
            await conversation.act(yes, "yes")
            spawn.assert_called_once_with(first)

    async def test_no_and_talking_to_someone_else(self):
        for answer in ("لا", "لا اكلم احمد", "اكلم احمد", "مو انتي", "لا شكرا"):
            conversation.forget(CHAT)
            self.naya_said()
            _msg("هلا", uid=OTHER)
            first = _msg("وش رايك")
            self.assertEqual(await addressing.continuation_action(first), "ask", answer)
            sent = []
            with patch.object(service, "send", AsyncMock(side_effect=lambda c, t, **k: sent.append(t) or True)):
                await conversation.act(first, "ask")
                reply = _msg(answer)
                self.assertEqual(await addressing.continuation_action(reply), "no", answer)
                await conversation.act(reply, "no")
            expected = {"العفو"} if "شكر" in answer else set(conversation.NO_TEXTS)
            self.assertIn(sent[-1], expected, answer)
            self.assertFalse(conversation.active(CHAT, MEMBER), answer)

    async def test_reply_to_her_question_with_no_is_no(self):
        self.naya_said()
        _msg("هلا", uid=OTHER)
        conversation.mark_asked(CHAT, MEMBER, _msg("طيب"))
        self.assertEqual(await addressing.direct_action(_msg("لا", reply_to=NAYA)), "no")

    async def test_asks_only_once_per_conversation(self):
        self.naya_said()
        _msg("هلا", uid=OTHER)
        first = _msg("وش رايك")
        conversation.mark_asked(CHAT, MEMBER, first)
        conversation.start(CHAT, MEMBER)            # ردت بعد «ايوه»
        conversation._ASKED[(CHAT, MEMBER)] = 1e18  # (لو ما ردت) ما تعيد السؤال
        conversation._PENDING.pop((CHAT, MEMBER), None)
        _msg("هلا", uid=OTHER)
        self.assertIsNone(await addressing.continuation_action(_msg("طيب وبعدين")))

    async def test_other_talk_after_question_ends_conversation(self):
        self.naya_said()
        _msg("هلا", uid=OTHER)
        conversation.mark_asked(CHAT, MEMBER, _msg("وش رايك"))
        self.assertIsNone(await addressing.continuation_action(_msg("المباراة بكرة الساعة 8")))
        self.assertFalse(conversation.active(CHAT, MEMBER))

    def test_answer_kinds(self):
        for text in ("ايوه", "ايوة", "اي", "نعم", "اكيد", "انتي", "ايوه انتي", "اكلمك"):
            self.assertEqual(conversation.answer_kind(text), "yes", text)
        for text in ("لا", "لاء", "لا لا", "مو انتي", "مش لك", "اكلم سالم", "قصدي احمد", "شكرا"):
            self.assertEqual(conversation.answer_kind(text), "no", text)
        for text in ("ايش السالفة", "بكرة"):
            self.assertIsNone(conversation.answer_kind(text), text)


class ZeenaFirstTests(Base):
    async def test_middleware_only_acts_when_zeena_stayed_silent(self):
        self.naya_said()
        middleware = conversation.ConversationMiddleware()
        with patch.object(conversation, "act", AsyncMock()) as act, \
                patch("zina.developer_blocks.is_ignored", return_value=False):
            async def zeena_replies(event, data):
                conversation.note_bot_call(SendMessage(chat_id=CHAT, text="رد زينا"))
            await middleware(zeena_replies, _msg("السلام عليكم"), {})
            act.assert_not_called()

            async def zeena_reads_only(event, data):
                conversation.note_bot_call(GetChatMember(chat_id=CHAT, user_id=MEMBER))
                conversation.note_bot_call(SendChatAction(chat_id=CHAT, action="typing"))
                conversation.note_bot_call(SendMessage(chat_id=-1009, text="سجل"))   # قروب ثاني
            message = _msg("طيب وانتي كيفك")
            await middleware(zeena_reads_only, message, {})
            act.assert_awaited_once_with(message, "reply")

    async def test_note_outside_handling_is_harmless(self):
        conversation.note_bot_call(SendMessage(chat_id=CHAT, text="x"))


class PersonaTests(unittest.TestCase):
    def test_polite_fun_persona(self):
        prompt = persona.system_prompt("normal", random.Random(1))
        self.assertIn("مؤدبة ومحترمة", prompt)
        self.assertLess(len(prompt), 2500)
        self.assertIn("خفيفة دم", prompt)
        self.assertNotIn("صديه بقوة", prompt)
        self.assertIn("لا تدّعي أبداً إنك إنسانة", prompt)          # الحدود باقية
        self.assertIn("سياسية", prompt)
        self.assertIn("ولا خاص", prompt)

    def test_rude_and_firm_hints_are_polite(self):
        for tone in ("rude", "firm"):
            self.assertIn("بأدب", style.TONE_HINTS[tone])
            self.assertNotIn("بقوة", style.TONE_HINTS[tone])
        self.assertNotIn("confident", persona._EXAMPLE_MIX["rude"])


if __name__ == "__main__":
    unittest.main()
