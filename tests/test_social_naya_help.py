"""نايا تساعد وتجاوب · «تعطيل تنشيط القروب» · بصمة ← بصمة · «نايا احكي صوت» يستمر · دردشة المكالمة."""
import asyncio
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pyrogram.raw import types

import zina.db as zina_db
from zina.music import call_chat_guard as G
from zina.music import engine as E
from zina.social import activity, ai, commands, persona, service, settings, style, voice, voice_call
from zina.social import initiative

CHAT = -100888
MEMBER = 66
NAYA = 7000
ASSISTANT = 6718096038
NOW = 1_800_000_000.0


def _msg(text, user_id=MEMBER):
    return SimpleNamespace(text=text, caption=None, message_id=9, voice=None,
                           chat=SimpleNamespace(id=CHAT, type="supergroup"), reply_to_message=None,
                           entities=None, bot=MagicMock(), reply=AsyncMock(),
                           from_user=SimpleNamespace(id=user_id, is_bot=False, first_name="علي", full_name="علي"))


# ═══════════════════════════ عقل يساعد ═══════════════════════════
class HelpfulBrainTests(unittest.TestCase):
    def test_detects_real_questions(self):
        for text in ("مين هو المتنبي", "نايا من هو كريستيانو رونالدو؟", "ايش معنى كلمة سرنديب",
                     "اشرحي لي الذكاء الاصطناعي", "ترجمي لي good morning", "تعرفي عن صلاح الدين؟",
                     "كيف اسوي كيكة", "متى ولد ابن خلدون"):
            self.assertTrue(style.wants_help(text), text)

    def test_small_talk_is_not_help(self):
        for text in ("هههه صح", "كيفك؟", "نايا", "صباح الخير", "وينك"):
            self.assertFalse(style.wants_help(text), text)

    def test_prompt_tells_her_to_help(self):
        prompt = persona.system_prompt("normal")
        self.assertIn("المساعدة", prompt)
        self.assertIn("شخصية مشهورة", prompt)
        self.assertLess(len(prompt), 2500)
        self.assertIn("ولا تألفي", prompt)                  # ما تخترع معلومات

    def test_longer_limits_only_when_asked(self):
        long = "سطر فيه معلومة مفيدة.\n" * 6
        self.assertEqual(style.clean_reply(long).count("\n"), 2)                       # السوالف: 3 أسطر
        self.assertEqual(style.clean_reply(long, max_chars=900, max_lines=8).count("\n"), 5)


# ═══════════════════════════ «تعطيل تنشيط القروب» ═══════════════════════════
class ActivationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"), "SOCIAL_HUMAN_DELAY": "0",
                                    "SOCIAL_INITIATIVES": ""}),
            patch.object(service, "READY", True),
            patch.object(service, "send", new=AsyncMock(return_value=77)),
            patch.object(service, "typing", new=AsyncMock()),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        self._clear()
        await settings.set_enabled(CHAT, True, 1)

    def _clear(self):
        for store in (initiative._STATE, activity.LAST_HUMAN, initiative.ACTIVATION_OFF):
            store.clear()
        initiative._RUNNING.clear()
        initiative._ACTIVATION_LOADED["done"] = False
        settings.ENABLED.clear()

    async def asyncTearDown(self):
        await asyncio.gather(*list(initiative._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        self._clear()

    def _decide(self):
        return initiative.decide(CHAT, settings.GroupSettings(CHAT, True, "medium"), NOW,
                                 ai_left=400, ai_limit=400, rng=SimpleNamespace(uniform=lambda a, b: b))

    async def test_command_stops_and_restarts_activation(self):
        with patch.object(commands.control, "can_control", new=AsyncMock(return_value=True)):
            message = _msg("ايقاف تنشيط القروب")
            await commands.activation_command(message)
            message.reply.assert_awaited_once_with("⛔ تم تعطيل تنشيط القروب")
            self.assertEqual(self._decide(), "paused")
            line = await initiative.status_line(CHAT, settings.GroupSettings(CHAT, True, "medium"), NOW)
            self.assertIn("⛔", line)
            # يبقى بعد إعادة التشغيل
            initiative.ACTIVATION_OFF.clear()
            initiative._ACTIVATION_LOADED["done"] = False
            await initiative.load_activation()
            self.assertEqual(self._decide(), "paused")
            message = _msg("تفعيل تنشيط القروب")
            await commands.activation_command(message)
            message.reply.assert_awaited_once_with("✅ تم تفعيل تنشيط القروب")
        self.assertNotEqual(self._decide(), "paused")

    async def test_tick_skips_paused_group_but_naya_stays_enabled(self):
        await initiative.set_activation(CHAT, False)
        initiative._ACTIVATION_LOADED["done"] = False                 # tick يقراها من القاعدة
        chat = AsyncMock(return_value="مين صاحي؟")
        with patch.object(ai, "chat", new=chat), patch("zina.social.events.auto_due",
                                                       new=AsyncMock(return_value=True)) as due:
            started = await initiative.tick(NOW)
        self.assertEqual(started, 0)
        chat.assert_not_awaited()
        due.assert_not_awaited()                                      # ولا فعالية تلقائية
        self.assertTrue(settings.is_enabled_cached(CHAT))             # نايا نفسها شغالة وترد

    async def test_members_cannot_use_it(self):
        message = _msg("تعطيل تنشيط القروب")
        with patch.object(commands.control, "can_control", new=AsyncMock(return_value=False)):
            await commands.activation_command(message)
        self.assertTrue(initiative.activation_on(CHAT))

    def test_commands_registered(self):
        from zina.command_locks import KNOWN_COMMANDS

        for command in (*commands.ACTIVATION_OFF_COMMANDS, *commands.ACTIVATION_ON_COMMANDS):
            self.assertIn(command, commands.SOCIAL_COMMANDS)
            self.assertIn(command, KNOWN_COMMANDS)


# ═══════════════════════════ بصمة ← بصمة / «سجلي» ═══════════════════════════
class VoiceAskTests(unittest.TestCase):
    def test_record_requests(self):
        for text in ("نايا سجلي لي", "نايا سجلي", "نايا سجّلي صوت", "نايا ابعثي لي صوتك", "نايا قولي بصوتك هلا"):
            self.assertTrue(voice.wants_voice(text), text)
        self.assertFalse(voice.wants_voice("نايا كيفك"))

    def test_new_call_mode_words(self):
        self.assertEqual(commands.call_reply_mode_of("نايا احكي صوت"), voice_call.REPLY_VOICE)
        self.assertEqual(commands.call_reply_mode_of("نايا ردي بالمحادثة"), voice_call.REPLY_CHAT)
        from zina.command_locks import KNOWN_COMMANDS

        self.assertIn("نايا احكي صوت", KNOWN_COMMANDS)


# ═══════════════════════════ المكالمة: الصوت يستمر + دردشة المكالمة ═══════════════════════════
class CallChatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        voice_call.SESSIONS.clear()
        voice_call.REPLY_MODES.clear()
        voice_call._REPLY_LOADED["done"] = True
        settings.ENABLED.clear()
        settings.ENABLED.add(CHAT)
        self.session = voice_call.Session(chat_id=CHAT, joined_at=time.monotonic())
        voice_call.SESSIONS[CHAT] = self.session
        self.patches = [patch.object(service, "ME_ID", NAYA),
                        patch.object(service, "_music_assistant_ids", return_value={ASSISTANT})]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        voice_call.SESSIONS.clear()
        voice_call.REPLY_MODES.clear()
        voice_call._REPLY_LOADED["done"] = False
        settings.ENABLED.clear()

    def test_voice_mode_keeps_the_conversation_going(self):
        self.session.talkers = 3
        now = time.monotonic()
        self.session.convo[MEMBER] = now - 50                 # ردت عليه قبل 50 ثانية
        self.assertTrue(voice_call.in_conversation(self.session, MEMBER, now))      # صوت (الأصل): تكمل دقيقة
        self.session.convo[MEMBER] = now - 120                # قبل دقيقتين: خلاص، لازم يناديها باسمها
        self.assertFalse(voice_call.in_conversation(self.session, MEMBER, now))
        self.session.convo[MEMBER] = now - 50
        voice_call.REPLY_MODES[CHAT] = voice_call.REPLY_CHAT
        self.assertFalse(voice_call.in_conversation(self.session, MEMBER, now))     # كتابة: 45ث مثل قبل
        voice_call.REPLY_MODES[CHAT] = voice_call.REPLY_CALL_CHAT
        self.assertFalse(voice_call.in_conversation(self.session, MEMBER, now))

    async def test_call_chat_ignores_talk_not_for_her(self):
        """دردشة المكالمة: ترد بس على اللي يناديها أو يكمل سالفته معها — مو على كل رسالة."""
        self.assertFalse(await voice_call.handle_call_chat(CHAT, MEMBER, "هلا شباب وش الاخبار"))
        self.assertNotIn(MEMBER, self.session.pending)
        self.assertTrue(await voice_call.handle_call_chat(CHAT, MEMBER, "هلا نايا"))
        self.session.pending.clear()
        self.assertTrue(await voice_call.handle_call_chat(CHAT, MEMBER, "وش سويتي اليوم"))   # تكملة معها
        self.assertFalse(await voice_call.handle_call_chat(CHAT, 77, "ههههه"))              # واحد ثاني

    async def test_call_chat_silent_mode(self):
        self.session.silent = True
        self.assertFalse(await voice_call.handle_call_chat(CHAT, MEMBER, "نايا كيفك"))
        self.assertFalse(self.session.pending)
        with patch.object(service, "send", new=AsyncMock(return_value=True)) as send:
            self.assertFalse(await voice_call.handle_call_chat(CHAT, MEMBER, "نايا اصعدي"))
        self.assertFalse(self.session.silent)
        self.assertIn("رجعت أرد", send.await_args.args[1])

    async def test_text_silent_command_inside_call(self):
        message = _msg("نايا راقبي بصمت")
        with patch.object(service, "send", new=AsyncMock(return_value=True)) as send:
            self.assertTrue(await voice_call.handle_command(message))
        self.assertTrue(self.session.silent)
        self.assertIn("بصمت", send.await_args.args[1])

    async def test_typed_call_chat_goes_to_reply_queue(self):
        users = {MEMBER: SimpleNamespace(first_name="سالم", last_name=None, username=None, bot=False)}
        self.assertTrue(await voice_call.handle_call_chat(CHAT, MEMBER, "نايا مين هو المتنبي؟", users))
        turn = self.session.pending[MEMBER]
        self.assertTrue(turn.typed)
        self.assertEqual(turn.texts, ["نايا مين هو المتنبي؟"])
        self.assertEqual(turn.user.first_name, "سالم")
        self.assertTrue(self.session.wake.is_set())
        self.assertFalse(await voice_call.handle_call_chat(CHAT, NAYA, "هلا"))       # رسايلها هي
        self.assertFalse(await voice_call.handle_call_chat(-1, MEMBER, "هلا"))       # مو داخل المكالمة

    async def test_typed_turn_reaches_talk_marked_typed(self):
        self.session.pending.clear()
        seen = {}

        async def fake_reply(message, voice=""):
            seen["typed"], seen["voice"], seen["text"] = message.typed, voice, message.text
            return True
        with patch("zina.social.talk.reply", new=fake_reply), patch("zina.social.context.add"):
            await voice_call._reply_turn(self.session, MEMBER, voice_call.Turn(
                user=SimpleNamespace(id=MEMBER, first_name="سالم"), texts=["هلا"], first_at=0.0, last_at=0.0,
                typed=True))
        self.assertEqual(seen, {"typed": True, "voice": "call", "text": "هلا"})

    async def test_delivery_follows_the_mode(self):
        speak = AsyncMock(return_value=True)
        call_chat = AsyncMock(return_value=True)
        send = AsyncMock(return_value=5)
        with patch.object(voice_call, "speak", new=speak), patch.object(voice_call, "send_call_chat", new=call_chat), \
                patch.object(service, "send", new=send):
            self.assertEqual(await voice_call.deliver(CHAT, "هلا", typed=True), 1)          # صوت
            speak.assert_awaited_once()
            call_chat.assert_not_awaited()
            speak.return_value = False                                                     # الأغاني شغالة
            self.assertEqual(await voice_call.deliver(CHAT, "هلا", typed=True), 1)
            call_chat.assert_awaited_once_with(CHAT, "هلا")                                # ترد بدردشة المكالمة
            voice_call.REPLY_MODES[CHAT] = voice_call.REPLY_CALL_CHAT
            await voice_call.deliver(CHAT, "اهلين", typed=True)
            call_chat.assert_awaited_with(CHAT, "اهلين")
            voice_call.REPLY_MODES[CHAT] = voice_call.REPLY_CHAT
            await voice_call.deliver(CHAT, "يا هلا", typed=True)
            send.assert_awaited_once_with(CHAT, voice_call.CHAT_PREFIX + "يا هلا")

    async def test_guard_hands_call_chat_to_naya(self):
        call = types.InputGroupCall(id=99, access_hash=1)
        naya_client = MagicMock()
        handled = AsyncMock(return_value=True)

        def message(text, from_admin=None):
            return types.GroupCallMessage(id=1, from_id=types.PeerUser(user_id=MEMBER), date=0,
                                          message=types.TextWithEntities(text=text, entities=[]),
                                          from_admin=from_admin)
        with patch.object(E, "ASSISTANT", MagicMock()), patch.object(E, "ASSISTANT_ID", ASSISTANT), \
                patch.object(G, "_naya_id", return_value=NAYA), \
                patch.object(G, "_naya_chat_for_call", new=AsyncMock(return_value=CHAT)), \
                patch.object(voice_call, "handle_call_chat", new=handled):
            self.assertFalse(await G.handle_call_message(call, message("نايا كيفك"), naya_client, {}))
            handled.assert_awaited_once_with(CHAT, MEMBER, "نايا كيفك", {})
            await G.handle_call_message(call, message("هلا", from_admin=True), naya_client)  # المشرف بعد
            self.assertEqual(handled.await_count, 2)
            await G.handle_call_message(call, message("هلا"), E.ASSISTANT)                  # المساعد: لا
            self.assertEqual(handled.await_count, 2)


if __name__ == "__main__":
    unittest.main()
