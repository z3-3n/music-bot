import asyncio
import tempfile
import time
import unittest
from array import array
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.types import Chat, Message, Update, User

import zina.db as db_module
from zina.command_locks import KNOWN_COMMANDS, CommandTextMiddleware, message_content_types
from zina.gender import RESET_PATTERN, SET_PATTERN, SHOW_PATTERN, gender_note, get_gender, set_gender
from zina.music import engine as E
from zina.music import voice_guard as G
from zina.profanity import collapse_spaced_letters, find_insult, normalize

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"


class ProfanityTests(unittest.TestCase):
    def test_catches_disguised_insults(self):
        for text in ("يا حمممار", "يا ح م ا ر", "ق ح ب ه", "ق.ح.ب.ة", "ق_ح_ب_ه", "شرمووووطة",
                     "الشرموطه", "يا حيواااان", "يَا حِمَار", "يا حمـــار", "f u c k"):
            self.assertIsNotNone(find_insult(text), text)

    def test_joking_words_are_not_insults(self):
        # المرحلة 1 (R67): «لعن» بأي صيغة و«كلب/كلاب» مزح مو سب (قرار المالك)
        for text in ("يا كلب", "يا كلاب", "يلعن ابوك", "الله يلعنك", "يا ملعون", "يا لعين"):
            self.assertIsNone(find_insult(text), text)

    def test_no_false_positives_on_normal_words(self):
        for text in ("كسر الباب", "زبون جديد", "هلا والله يا شباب", "الكلام الطيب", "كسرة خبز",
                     "شغل فيروز", "ابن عمي", "", None):
            self.assertIsNone(find_insult(text), text)

    def test_normalize_helpers(self):
        self.assertEqual(normalize("أَهلاً، يا إخوان!"), "اهلا يا اخوان")
        self.assertEqual(collapse_spaced_letters("يا ك ل ب ذا"), "يا كلب ذا")

    def test_chat_insults_lock_uses_strong_list(self):
        message = SimpleNamespace(text="يا ح م ا ر", caption=None, entities=None, caption_entities=None,
                                  chat=SimpleNamespace(id=-1), from_user=SimpleNamespace(id=5))
        self.assertIn("insults", message_content_types(message))
        message.text = "كسر الباب"
        self.assertNotIn("insults", message_content_types(message))
        message.text = "يا غبي"  # الكلمات الأساسية القديمة باقية
        self.assertIn("insults", message_content_types(message))


class GenderPatternTests(unittest.TestCase):
    def test_patterns_match_whole_message_only(self):
        for text in ("انا بنت", "أنا ولد", "زينا انا بنت", "يا زينا، انا ولد", ".انا بنت", "انا شاب!"):
            self.assertTrue(SET_PATTERN.match(text), text)
        for text in ("انا بنت عمه", "قالت انا بنت", "انا ولدها", "انا بنتك يا زينا"):
            self.assertFalse(SET_PATTERN.match(text), text)
        self.assertTrue(SHOW_PATTERN.match("جنسي؟"))
        self.assertTrue(SHOW_PATTERN.match("زينا جنسي"))
        self.assertFalse(SHOW_PATTERN.match("جنسي ذكر"))
        self.assertTrue(RESET_PATTERN.match("مسح جنسي"))

    def test_gender_words_are_not_dotted_commands(self):
        # ما تنضاف لـ KNOWN_COMMANDS عشان «انا بنت عمه» تبقى كلام عادي وتوصل للذكاء
        self.assertNotIn("انا بنت", KNOWN_COMMANDS)
        self.assertIn("تفعيل سب المكالمات", KNOWN_COMMANDS)


class GenderDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db_module, "DB_PATH", str(Path(self.tmp.name) / "g.sqlite3"))
        self.db_patch.start()
        await db_module.init_db()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    async def test_set_get_reset_and_notes(self):
        user = SimpleNamespace(id=7, full_name="سارة")
        self.assertIsNone(await get_gender(7))
        note = await gender_note(user)
        self.assertIn("سارة", note)
        self.assertIn("محايدة", note)
        await set_gender(7, "f")
        self.assertEqual(await get_gender(7), "f")
        self.assertIn("المؤنث", await gender_note(user))
        await set_gender(7, "m")
        self.assertIn("المذكر", await gender_note(user))
        await set_gender(7, None)
        self.assertIsNone(await get_gender(7))

    async def test_ai_prompts_include_gender(self):
        # زينا ما عاد يسولف بالذكاء؛ «سؤال+» باقي ويعرف جنس العضو.
        from zina.extra import _answer_with_ai

        await set_gender(11, "f")
        create = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="هلا فيك"))]))
        fake_ai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        message = SimpleNamespace(
            text="سؤال+ كيف أذاكر؟", chat=SimpleNamespace(id=-100500, type="supergroup"),
            from_user=SimpleNamespace(id=11, is_bot=False, full_name="Noor"),
            reply_to_message=None, bot=SimpleNamespace(id=9000), reply=AsyncMock())
        with patch("zina.extra._ai", fake_ai), patch("zina.extra._ai_is_enabled", new=AsyncMock(return_value=True)):
            await _answer_with_ai(message, "كيف أذاكر؟")
        contents = " ".join(item["content"] for item in create.await_args.kwargs["messages"])
        self.assertIn("خاطبها بصيغة المؤنث", contents)

    async def test_gender_commands_through_dispatcher(self):
        from zina.gender import router

        bot = Bot(TOKEN)
        dp = Dispatcher()
        dp.message.outer_middleware(CommandTextMiddleware())
        dp.include_router(router)
        replies = []

        async def fake_reply(message, text, **kwargs):
            replies.append(text)

        try:
            with patch.object(Message, "reply", new=fake_reply), \
                 patch("zina.command_locks.record_group_message", new=AsyncMock()), \
                 patch("zina.command_locks._cached_rows", new=AsyncMock(return_value=[])):
                for text in ("زينا انا بنت", "انا بنت عمه", "جنسي"):
                    message = Message(message_id=1, date=datetime.now(UTC),
                                      chat=Chat(id=-100123, type="supergroup"),
                                      from_user=User(id=55, is_bot=False, first_name="T"), text=text)
                    await dp.feed_update(bot, Update(update_id=1, message=message))
        finally:
            router._parent_router = None
            await bot.session.close()
        self.assertEqual(len(replies), 2)
        self.assertIn("بنت", replies[0])
        self.assertIn("بنت", replies[1])
        self.assertEqual(await get_gender(55), "f")


def pcm(level: int, seconds: float) -> bytes:
    samples = int(G.SAMPLE_RATE * seconds)
    return array("h", [level, -level] * (samples // 2)).tobytes()


class VoiceGuardSegmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        G.BUFFERS.clear()
        self.queue_patch = patch.object(G, "_QUEUE", asyncio.Queue(maxsize=5))
        self.queue_patch.start()

    async def asyncTearDown(self):
        self.queue_patch.stop()
        G.BUFFERS.clear()

    def feed(self, level, seconds, start, step=0.01):
        t = start
        chunk = pcm(level, step)
        for _ in range(int(seconds / step)):
            G.feed_frame(-1, 99, chunk, t)
            t += step
        return t

    async def test_speech_then_silence_makes_one_segment(self):
        t = self.feed(3000, 1.5, 100.0)
        self.feed(0, 1.0, t)
        self.assertEqual(G._QUEUE.qsize(), 1)
        chat_id, ssrc, data = G._QUEUE.get_nowait()
        self.assertEqual((chat_id, ssrc), (-1, 99))
        self.assertGreater(len(data), G.BYTES_PER_SECOND)

    async def test_silence_or_short_noise_is_ignored(self):
        self.feed(0, 2.0, 100.0)
        t = self.feed(3000, 0.2, 200.0)
        self.feed(0, 1.0, t)
        self.assertEqual(G._QUEUE.qsize(), 0)

    async def test_long_speech_is_split_and_stale_flushed(self):
        t = self.feed(3000, G.MAX_SEGMENT + 1, 100.0)
        self.assertEqual(G._QUEUE.qsize(), 1)       # انقسم عند الحد
        G.flush_stale(t + 5)                         # المتكلم سكت وتلجرام وقف يرسل
        self.assertEqual(G._QUEUE.qsize(), 2)       # الثانية الباقية (أطول من حد الكلام) تنضاف
        self.assertEqual(G.BUFFERS, {})

    def test_wav_and_level(self):
        self.assertGreater(G.frame_level(pcm(2000, 0.01)), 1500)
        self.assertEqual(G.frame_level(b""), 0)
        self.assertEqual(G.to_wav(pcm(1, 0.1))[:4], b"RIFF")


class VoiceGuardPunishTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        G.LAST_PUNISH.clear()
        self.punish = AsyncMock()
        self.patches = [
            patch.object(E, "BOT", SimpleNamespace(get_chat_member=AsyncMock(
                return_value=SimpleNamespace(user=SimpleNamespace(full_name="Ali"))))),
            patch.object(E, "ASSISTANT_ID", 1),
            patch.object(E, "send", new=AsyncMock()),
            patch.object(G, "mute_in_call", new=AsyncMock(return_value=True)),
            patch("zina.protection.apply_protection_punishment", new=self.punish),
            patch("zina.db.one", new=AsyncMock(return_value=None)),
            patch("zina.roles.has_bot_role", new=AsyncMock(return_value=False)),
            patch("zina.roles.can_manage_group", new=AsyncMock(return_value=False)),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()

    async def test_punish_member_once_with_cooldown(self):
        await G.punish(-5, 42)
        await G.punish(-5, 42)
        self.punish.assert_awaited_once()
        G.mute_in_call.assert_awaited_once_with(-5, 42)
        self.assertIn("انكتم بالمكالمة", E.send.await_args.args[1])

    async def test_first_offender_punished_right_after_server_boot(self):
        # بعد تشغيل السيرفر مباشرة time.monotonic() تكون صغيرة (أقل من مهلة الـ60 ثانية)
        with patch.object(G.time, "monotonic", return_value=5.0):
            await G.punish(-5, 44)
        self.punish.assert_awaited_once()

    async def test_admins_and_assistant_are_exempt(self):
        with patch("zina.roles.can_manage_group", new=AsyncMock(return_value=True)):
            await G.punish(-5, 43)
        await G.punish(-5, 1)  # حساب المساعد نفسه
        self.punish.assert_not_awaited()

    async def test_worker_transcribes_and_punishes(self):
        queue = asyncio.Queue()
        await queue.put((-5, 7, b"x"))
        with patch.object(G, "_QUEUE", queue), patch.object(G, "LISTENING", {-5}), \
             patch.object(G, "transcribe", new=AsyncMock(side_effect=["يا ح م ا ر"])), \
             patch.object(G, "user_for_ssrc", new=AsyncMock(return_value=42)), \
             patch.object(G, "punish", new=AsyncMock()) as punish:
            task = asyncio.create_task(G.worker())
            await asyncio.wait_for(queue.join(), 2)
            task.cancel()
        punish.assert_awaited_once_with(-5, 42)

    async def test_rate_limit_daily_cap(self):
        with patch.dict(G._DAY, {"day": time.strftime("%Y-%m-%d", time.gmtime()), "count": G.MAX_PER_DAY}):
            self.assertFalse(await G._rate_limit())


class VoiceGuardIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_toggle_note_and_keep_in_call(self):
        # مراجعة المرحلة 6: المراقبة صارت على حساب نايا — الملاحظة تحذّر من حالة نايا (مو المساعد)
        from zina.social import service as naya_service

        with patch.object(G, "ACTIVE", False), patch.object(naya_service, "READY", False), \
             patch.object(naya_service, "REASON", "ناقص SOCIAL_SESSION_STRING"):
            note = G.on_toggle(-9, True)
        self.assertIn("SOCIAL_SESSION_STRING", note)
        self.assertIn(-9, G.ENABLED_CHATS)
        with patch.object(G, "ACTIVE", True), patch.object(G, "LISTENING", {-9}):
            self.assertTrue(G.keep_in_call(-9))
        G.on_toggle(-9, False)
        self.assertNotIn(-9, G.ENABLED_CHATS)

    async def test_engine_leave_keeps_assistant_when_guarding(self):
        calls = SimpleNamespace(play=AsyncMock(), leave_call=AsyncMock())
        with patch.object(E, "CALLS", calls), patch.object(E, "KEEP_IN_CALL", lambda chat_id: True):
            await E.leave(-9)
            calls.play.assert_awaited_once_with(-9, None)
            calls.leave_call.assert_not_awaited()
            await E.leave(-9, force=True)
            calls.leave_call.assert_awaited_once()

    async def test_call_reset_hook_forgets_listening(self):
        G.LISTENING.add(-8)
        with patch.object(E, "CALL_RESET_HOOKS", [G.forget]):
            E._call_reset(-8)
        self.assertNotIn(-8, G.LISTENING)

    async def test_toggle_command_routes_to_group_controls(self):
        from zina.group_controls import FEATURE_DEFAULTS, TEXT_CONTROLS

        self.assertEqual(TEXT_CONTROLS["تفعيل سب المكالمات"], ("call_swear_monitor", True))
        self.assertFalse(FEATURE_DEFAULTS["call_swear_monitor"])


if __name__ == "__main__":
    unittest.main()
