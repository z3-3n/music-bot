"""نايا بالمكالمة — بعد مراجعة المرحلة 6:
اسمها بأي مكان، تكمل السالفة بدون اسم، ما تطلع إلا لو المكالمة فضت/كلهم كاتمين، «نايا ريستارت»،
مراقبة سب المكالمات صارت على حسابها (والمساعد ما يسمع)، و«نايا غادري» للأساسي وفوق."""
import asyncio
import io
import os
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from zina.social import commands, context, control, db, service, settings, talk, voice, voice_call

CHAT = -100777
MEMBER = 66
OTHER = 67
NAYA = 7000
ASSISTANT = 6718096038


def _wav(seconds=0.5, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x10\x00" * int(rate * seconds))
    return out.getvalue()


def _msg(text, user_id=MEMBER, message_id=9):
    return SimpleNamespace(text=text, caption=None, message_id=message_id, voice=None,
                           chat=SimpleNamespace(id=CHAT, type="supergroup"), reply_to_message=None,
                           entities=None, bot=MagicMock(), reply=AsyncMock(),
                           from_user=SimpleNamespace(id=user_id, is_bot=False, first_name="علي", full_name="علي"))


def _user(user_id):
    return SimpleNamespace(id=user_id, is_bot=False, first_name=f"عضو{user_id}", last_name=None, username=None)


# ═══════════════════════════ فهم الكلام ═══════════════════════════
class CallTextTests(unittest.TestCase):
    def setUp(self):
        voice_call.SESSIONS.clear()

    def tearDown(self):
        voice_call.SESSIONS.clear()

    def test_name_anywhere_in_speech(self):
        for text in ("نايا، كيفك؟", "ارحبي يانايا", "وين رحتي يانايا", "كيفنتي يانايا", "يا نايه وش رايك",
                     "هلا ناية", "والله يا نايا انك فلة", "كنت مع نايا امس", "يانايه"):
            self.assertTrue(voice_call.addressed_text(text), text)
        for text in ("وش السالفة يا جماعة", "", "ناياتي", "يانا جيت"):
            self.assertEqual(voice_call.addressed_text(text), "", text)

    def test_join_leave_restart_phrases(self):
        for text in ("نايا تعالي المكالمة", "يا نايا ادخلي الكول", "تعالي المكالمة يانايا", "نايا خشي المكالمه",
                     "نايا اصعدي المكالمة", "نايا اصعدي الكول", "نايا اصعدي راقبي", "نايا اصعدي", "نايا راقبي المكالمة",
                     "اصعدي يا نايا"):
            self.assertEqual(voice_call.command_of(CHAT, text), "join", text)
        for text in ("نايا اطلعي من المكالمة", "اخرجي من الكول يا نايا", "نايا غادري المكالمة"):
            self.assertEqual(voice_call.command_of(CHAT, text), "leave", text)
        for text in ("نايا ريستارت", "رستارت يانايا", "نايا اعادة تشغيل"):
            self.assertEqual(voice_call.command_of(CHAT, text), "restart", text)
        for text in ("نايا وش رايك بالمكالمة امس", "نايا كيفك", "نايا اطلعي", "نايا", "نايا غادري",
                     "نايا راقبي كلامك", "نايا اصعدي فوق السطح"):
            self.assertEqual(voice_call.command_of(CHAT, text), "", text)

    def test_anzili_leaves_and_silent_command(self):
        voice_call.SESSIONS[CHAT] = voice_call.Session(chat_id=CHAT, joined_at=0)
        for text in ("نايا انزلي", "انزلي يا نايا", "نايا انزلي من المكالمة", "نايا إنزلي", "يلا انزلي نايا"):
            self.assertEqual(voice_call.command_of(CHAT, text), "leave", text)
        for text in ("نايا راقبي بصمت", "راقبي بصمت", "نايا راقبي المكالمة بصمت", "نايا اصعدي راقبي بصمت",
                     "نايا اصعدي بهدوء", "نايا راقبي بدون ما تردي"):
            self.assertEqual(voice_call.command_of(CHAT, text), "silent", text)
        self.assertEqual(voice_call.command_of(CHAT, "نايا راقبي"), "join")
        voice_call.SESSIONS.clear()
        self.assertEqual(voice_call.command_of(CHAT, "نايا انزلي"), "")       # مو بالمكالمة: سوالف عادية

    def test_short_leave_only_when_in_call_and_never_bare_ghadri(self):
        voice_call.SESSIONS[CHAT] = voice_call.Session(chat_id=CHAT, joined_at=0)
        self.assertEqual(voice_call.command_of(CHAT, "نايا اطلعي"), "leave")
        self.assertEqual(voice_call.command_of(CHAT, "نايا روحي من هنا"), "leave")
        self.assertEqual(voice_call.command_of(CHAT, "نايا غادري"), "")          # = تطلع من القروب (أمر ثاني)

    def test_conversation_window_and_single_talker(self):
        session = voice_call.Session(chat_id=CHAT, joined_at=0, talkers=3)
        self.assertFalse(voice_call.in_conversation(session, MEMBER, 100.0))
        session.convo[MEMBER] = 100.0
        voice_call.REPLY_MODES[CHAT] = voice_call.REPLY_CHAT              # كتابة/كول: 45 ثانية
        self.assertTrue(voice_call.in_conversation(session, MEMBER, 100.0 + voice_call.FOLLOWUP_SECONDS - 1))
        self.assertFalse(voice_call.in_conversation(session, MEMBER, 100.0 + voice_call.FOLLOWUP_SECONDS + 1))
        voice_call.REPLY_MODES.pop(CHAT, None)                            # صوت (الأصل): تكمل أطول
        self.assertTrue(voice_call.in_conversation(session, MEMBER, 100.0 + voice_call.FOLLOWUP_VOICE_SECONDS - 1))
        self.assertFalse(voice_call.in_conversation(session, MEMBER, 100.0 + voice_call.FOLLOWUP_VOICE_SECONDS + 1))
        self.assertFalse(voice_call.in_conversation(session, OTHER, 101.0))
        session.talkers = 1                                   # حتى لو هو الوحيد اللي يتكلم: مو لها بدون اسمها
        self.assertFalse(voice_call.in_conversation(session, OTHER, 500.0))
        self.assertFalse(voice_call.in_conversation(session, 0, 500.0))

    def test_audio_goes_out_at_16k(self):
        """صوت المقطع يروح للسماع والذكاء 16kHz (أصغر بالثلث = يوصل أسرع)."""
        from array import array
        pcm = array("h", [300, 600, 900] * 1000).tobytes()            # 3000 عينة 24kHz
        out = array("h")
        out.frombytes(voice_call.to_16k(pcm))
        self.assertEqual(len(out), 2000)
        self.assertEqual(list(out[:4]), [300, 750, 300, 750])
        self.assertEqual(voice_call.to_16k(b"\x01"), b"")

    def test_feed_frame_makes_segments(self):
        session = voice_call.Session(chat_id=CHAT, joined_at=0)
        loud = (b"\x00\x10" * 480)
        quiet = b"\x00\x00" * 480
        t = 0.0
        for _ in range(60):
            voice_call.feed_frame(session, 5, loud, t)
            t += 0.02
        voice_call.feed_frame(session, 5, quiet, t + voice_call.SILENCE_GAP + 0.1)
        self.assertEqual(session.queue.qsize(), 1)
        voice_call.feed_frame(session, 6, quiet, t)
        self.assertNotIn(6, session.buffers)
        session.ignored.add(7)                                # صوت المساعد/نايا: ما نسمعه
        voice_call.feed_frame(session, 7, loud, t)
        self.assertNotIn(7, session.buffers)

    def test_word_start_before_the_loud_part_is_kept(self):
        """بداية الكلمة الواطية (مثل «نـ» بـ«نايا») ما تنقطع: نحتفظ بشوي قبل أول صوت عالي."""
        session = voice_call.Session(chat_id=CHAT, joined_at=0)
        soft = b"\x10\x00" * 480                               # واطي (تحت الحد) بس مو سكوت
        loud = b"\x00\x10" * 480
        for i in range(200):                                     # سكوت طويل قبل: نحتفظ بآخر جزء بس
            voice_call.feed_frame(session, 5, soft, i * 0.02)
        keep = int(voice_call.PRE_ROLL * voice_call.BYTES_PER_SECOND) & ~1
        self.assertEqual(len(session.preroll[5]), keep)
        voice_call.feed_frame(session, 5, loud, 5.0)
        seg = session.buffers[5]
        self.assertEqual(len(seg.data), keep + len(loud))
        self.assertTrue(seg.data.startswith(soft[:64]))
        self.assertFalse(session.preroll[5])

    def test_short_pause_does_not_cut_the_sentence(self):
        session = voice_call.Session(chat_id=CHAT, joined_at=0)
        loud, quiet = b"\x00\x10" * 480, b"\x00\x00" * 480
        for i in range(40):
            voice_call.feed_frame(session, 5, loud, i * 0.02)
        voice_call.feed_frame(session, 5, quiet, 0.8 + 0.7)      # سكتة 0.7ث وسط الجملة
        self.assertEqual(session.queue.qsize(), 0)
        self.assertIn(5, session.buffers)

    def test_trailing_silence_is_cut_before_stt(self):
        """السكوت الطويل بآخر المقطع ما يروح لـWhisper (يتخيل كلام منه) — نخلي شوي بس."""
        session = voice_call.Session(chat_id=CHAT, joined_at=0)
        loud, quiet = b"\x00\x10" * 480, b"\x00\x00" * 480
        t = 0.0
        for _ in range(60):
            voice_call.feed_frame(session, 5, loud, t)
            t += 0.01
        for _ in range(int(voice_call.SILENCE_GAP / 0.01) + 5):
            voice_call.feed_frame(session, 5, quiet, t)
            t += 0.01
        _ssrc, pcm = session.queue.get_nowait()
        tail = int(voice_call.TAIL_KEEP * voice_call.BYTES_PER_SECOND) & ~1
        self.assertEqual(len(pcm), 60 * len(loud) + tail)

    def test_speaker_who_went_silent_is_sent_right_away(self):
        """تلجرام يوقف يرسل صوته لما يسكت: أي صوت يوصل من غيره يرسل كلامه بدون ما ننتظر الفحص الدوري."""
        session = voice_call.Session(chat_id=CHAT, joined_at=0)
        voice_call.SESSIONS[CHAT] = session
        loud, quiet = b"\x00\x10" * 480, b"\x00\x00" * 480
        for i in range(60):
            voice_call.feed_frame(session, 5, loud, i * 0.01)       # كلامه وبعدين ولا إطار منه
        later = 0.6 + voice_call.SILENCE_GAP + 0.05
        update = SimpleNamespace(chat_id=CHAT, frames=[SimpleNamespace(ssrc=6, frame=quiet)])
        with patch.object(voice_call.time, "monotonic", return_value=later):
            asyncio.run(voice_call.on_frames(None, update))
        self.assertEqual(session.queue.qsize(), 1)

    def test_quiet_voice_is_boosted_loud_voice_kept(self):
        quiet = voice_call.array("h", [1000, -2000, 500] * 50).tobytes()
        out = voice_call.array("h")
        out.frombytes(voice_call.boost(quiet))
        self.assertEqual(max(abs(x) for x in out), int(2000 * voice_call.MAX_GAIN))
        loud = voice_call.array("h", [25000, -100] * 50).tobytes()
        self.assertEqual(voice_call.boost(loud), loud)
        self.assertEqual(voice_call.boost(b""), b"")

    def test_stt_minute_cap_uses_groq_capacity(self):
        voice._STT_TIMES.clear()
        cap = voice.STT_PER_MINUTE_PER_SLOT * voice.stt_slots()
        with patch.object(voice, "_groq_stt", return_value=True), patch.object(voice, "_gemini_stt", return_value=False):
            allowed = [voice.stt_minute_ok(100.0) for _ in range(cap + 3)]
            self.assertEqual(sum(allowed), cap)
            self.assertTrue(voice.stt_minute_ok(200.0))
        voice._STT_TIMES.clear()
        with patch.object(voice, "_groq_stt", return_value=True), patch.object(voice, "_gemini_stt", return_value=True):
            self.assertEqual(voice.stt_minute_cap(), cap + voice.GEMINI_STT_PER_MINUTE)   # Gemini يزيد السماع
        with patch.object(voice, "_groq_stt", return_value=False), patch.object(voice, "_gemini_stt", return_value=True):
            self.assertTrue(voice.stt_ready())
            self.assertEqual(voice.stt_minute_cap(), voice.GEMINI_STT_PER_MINUTE)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SOCIAL_STT_DAILY_LIMIT", None)
            self.assertEqual(voice.stt_daily_limit(), voice.STT_PER_DAY_PER_SLOT * voice.stt_slots())


class SttFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_groq_failure_falls_back_to_gemini(self):
        from zina import ai_pool
        from zina.social import ai as social_ai
        groq = AsyncMock(side_effect=ai_pool.AIUnavailable("مفاتيح تحويل الصوت كلها مبرّدة"))
        with patch.object(voice, "_groq_stt", return_value=True), patch.object(voice, "_gemini_stt", return_value=True), \
                patch.object(ai_pool.POOL, "transcribe", new=groq), \
                patch.object(social_ai, "transcribe", new=AsyncMock(return_value="هلا يا نايا")) as gemini:
            self.assertEqual(await voice.transcribe(b"wav"), "هلا يا نايا")
        groq.assert_awaited_once()
        gemini.assert_awaited_once()

    async def test_groq_success_does_not_touch_gemini(self):
        from zina import ai_pool
        from zina.social import ai as social_ai
        with patch.object(voice, "_groq_stt", return_value=True), patch.object(voice, "_gemini_stt", return_value=True), \
                patch.object(ai_pool.POOL, "transcribe", new=AsyncMock(return_value="كيفكم")), \
                patch.object(social_ai, "transcribe", new=AsyncMock()) as gemini:
            self.assertEqual(await voice.transcribe(b"wav"), "كيفكم")
        gemini.assert_not_awaited()

    async def test_no_groq_key_uses_gemini_only(self):
        from zina.social import ai as social_ai
        with patch.object(voice, "_groq_stt", return_value=False), patch.object(voice, "_gemini_stt", return_value=True), \
                patch.object(social_ai, "transcribe", new=AsyncMock(return_value="ايش تشتي")):
            self.assertEqual(await voice.transcribe(b"wav"), "ايش تشتي")


# ═══════════════════════════ حدود الرد بالمكالمة ═══════════════════════════
class CallLimitTests(unittest.TestCase):
    def setUp(self):
        for store in (talk._LAST_USER, talk._HOURLY, talk._CALL_HOURLY, talk._QUEUE):
            store.clear()
        talk._BUSY.clear()

    tearDown = setUp

    def test_call_replies_have_their_own_hourly_cap(self):
        now = 10_000.0
        talk._HOURLY[CHAT] = [now - 10] * 100                  # حد كتابة القروب خلص
        self.assertFalse(talk.should_reply(CHAT, MEMBER, "quiet", now))
        self.assertTrue(talk.should_reply(CHAT, MEMBER, "quiet", now, voice="call"))
        talk._CALL_HOURLY[CHAT] = [now - 10] * talk.CALL_HOURLY_REPLIES
        self.assertFalse(talk.should_reply(CHAT, MEMBER, "quiet", now, voice="call"))
        talk._CALL_HOURLY[CHAT] = [now - 4000] * talk.CALL_HOURLY_REPLIES   # أقدم من ساعة
        self.assertTrue(talk.should_reply(CHAT, MEMBER, "quiet", now, voice="call"))

    def test_call_gap_is_short(self):
        talk._LAST_USER[(CHAT, MEMBER)] = 100.0
        self.assertFalse(talk.should_reply(CHAT, MEMBER, "active", 104.0))          # كتابة: 8 ثواني
        self.assertTrue(talk.should_reply(CHAT, MEMBER, "active", 104.0, voice="call"))

    def test_reset_clears_stuck_state_for_chat_only(self):
        talk._BUSY.update({(CHAT, MEMBER), (-5, MEMBER)})
        talk._QUEUE[CHAT] = [1, 2]
        talk._CALL_HOURLY[CHAT] = [1.0]
        talk._LAST_USER[(CHAT, MEMBER)] = 1.0
        talk.reset(CHAT)
        self.assertEqual(talk._BUSY, {(-5, MEMBER)})
        self.assertNotIn(CHAT, talk._QUEUE)
        self.assertNotIn(CHAT, talk._CALL_HOURLY)
        self.assertNotIn((CHAT, MEMBER), talk._LAST_USER)

    def test_call_message_ids_are_never_quoted(self):
        self.assertIsNone(talk._reply_id(voice_call.CallMessage(CHAT, _user(MEMBER), "هلا")))
        self.assertEqual(talk._reply_id(_msg("هلا", message_id=9)), 9)


# ═══════════════════════════ الدخول والطلوع والسماع ═══════════════════════════
class CallFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        voice_call.SESSIONS.clear()
        voice_call._LEFT_AT.clear()
        voice_call._SUPPRESSED.clear()
        voice_call._LEFT_BY_COMMAND.clear()
        voice_call._RESTARTED_AT.clear()
        voice._STT_TIMES.clear()
        context._BUFFERS.clear()
        for store in (talk._LAST_USER, talk._HOURLY, talk._CALL_HOURLY, talk._QUEUE):
            store.clear()
        talk._BUSY.clear()
        settings.ENABLED.clear()
        settings.ENABLED.add(CHAT)
        self.events = []
        self.people = [(MEMBER, False, 5), (OTHER, False, 6), (NAYA, False, 9)]
        self.calls = MagicMock()
        self.calls.record = AsyncMock(side_effect=lambda chat, stream=None, *a, **k: self.events.append(
            "record" if stream is not None else "record-off"))
        self.calls.leave_call = AsyncMock()
        self.calls.play = AsyncMock()

        async def fake_send(chat_id, text, reply_to=None):
            self.events.append(("send", text))
            return 1
        self.guard = set()
        self.patches = [
            patch.object(service, "READY", True), patch.object(service, "ME_ID", NAYA),
            patch.object(service, "send", new=fake_send),
            patch.object(service, "_music_assistant_ids", return_value={ASSISTANT}),
            patch.object(voice, "stt_ready", return_value=True),
            patch.object(voice_call, "_has_call", new=AsyncMock(return_value=True)),
            patch.object(voice_call, "people", new=AsyncMock(side_effect=lambda chat: list(self.people))),
            patch.object(voice_call, "_ensure_calls", new=AsyncMock(return_value=self.calls)),
            patch.object(voice_call, "CALLS", self.calls),
            patch.object(voice_call, "music_playing", return_value=False),
            patch.object(voice_call, "guard_on", side_effect=lambda chat: chat in self.guard),
            patch.object(voice_call, "WATCH_EVERY", 0.01),
            patch.object(voice_call, "MERGE_WAIT", 0.0),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for session in list(voice_call.SESSIONS.values()):
            for task in (session.worker, session.watcher):
                if task is not None:
                    task.cancel()
        voice_call.SESSIONS.clear()
        for task in list(voice_call._TASKS):
            task.cancel()
        voice_call._TASKS.clear()
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()

    async def _until(self, check, steps=100):
        for _ in range(steps):
            await asyncio.sleep(0.01)
            if check():
                return True
        return False

    def _texts(self):
        return [e[1] for e in self.events if isinstance(e, tuple)]

    async def test_join_announces_before_listening(self):
        self.assertEqual(await voice_call.join(CHAT), "")
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.assertEqual(self.events[0][0], "send")
        self.assertIn("أسمعكم", self.events[0][1])
        self.assertIn("بأي مكان", self.events[0][1])
        self.assertEqual(self.events[1], "record")
        session = voice_call.SESSIONS[CHAT]
        self.assertIsNotNone(session.worker)
        self.assertIsNotNone(session.watcher)

    async def test_join_refused_when_music_or_no_call_or_already(self):
        with patch.object(voice_call, "music_playing", return_value=True):
            self.assertIn("أغاني", await voice_call.join(CHAT))
        with patch.object(voice_call, "_has_call", new=AsyncMock(return_value=False)):
            self.assertIn("ما فيه مكالمة", await voice_call.join(CHAT))
        with patch.dict(os.environ, {"SOCIAL_VOICE_CALLS": "0"}):
            self.assertIn("موقفة", await voice_call.join(CHAT))
        self.calls.record.assert_not_awaited()
        await voice_call.join(CHAT)
        self.assertIn("أصلاً", await voice_call.join(CHAT))

    async def test_leave_and_rejoin_gap(self):
        await voice_call.join(CHAT)
        await voice_call.leave(CHAT, note="طلعت")
        self.assertNotIn(CHAT, voice_call.SESSIONS)
        self.calls.leave_call.assert_awaited_once_with(CHAT)
        self.assertIn("طلعت", self._texts())
        self.assertIn("دقيقة", await voice_call.join(CHAT))

    async def test_does_not_leave_when_quiet_but_people_are_there(self):
        with patch.object(voice_call, "PEOPLE_EVERY", 0.0), patch.object(voice_call, "EMPTY_GRACE", 0.0):
            await voice_call.join(CHAT)
            await asyncio.sleep(0.3)                      # ما أحد تكلم أبد — بس فيه ناس مايكهم مفتوح
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.assertFalse(hasattr(voice_call, "idle_seconds"))

    async def test_leaves_when_everyone_muted_or_empty(self):
        with patch.object(voice_call, "PEOPLE_EVERY", 0.0), patch.object(voice_call, "EMPTY_GRACE", 0.05), \
                patch.object(voice_call, "MUTED_GRACE", 0.05):
            await voice_call.join(CHAT)
            self.people = [(MEMBER, True, 5), (OTHER, True, 6), (NAYA, False, 9), (ASSISTANT, False, 11)]
            self.assertTrue(await self._until(lambda: CHAT not in voice_call.SESSIONS))
        self.assertTrue(any("كاتمين" in t or "يتكلم" in t for t in self._texts()))
        voice_call._LEFT_AT.clear()
        self.people = []
        with patch.object(voice_call, "PEOPLE_EVERY", 0.0), patch.object(voice_call, "EMPTY_GRACE", 0.05):
            await voice_call.join(CHAT)
            self.assertTrue(await self._until(lambda: CHAT not in voice_call.SESSIONS))

    async def test_leaves_when_call_closed(self):
        with patch.object(voice_call, "PEOPLE_EVERY", 0.0):
            await voice_call.join(CHAT)
            voice_call.people.side_effect = lambda chat: None
            self.assertTrue(await self._until(lambda: CHAT not in voice_call.SESSIONS))

    async def test_leaves_when_music_starts_unless_guarding(self):
        playing = {"on": False}
        with patch.object(voice_call, "music_playing", side_effect=lambda chat_id: playing["on"]):
            await voice_call.join(CHAT)
            playing["on"] = True
            self.assertTrue(await self._until(lambda: CHAT not in voice_call.SESSIONS))
            self.assertTrue(any("الأغاني" in t for t in self._texts()))
            voice_call._LEFT_AT.clear()
            playing["on"] = False
            self.guard.add(CHAT)
            await voice_call.join(CHAT)
            playing["on"] = True
            await asyncio.sleep(0.1)
            self.assertIn(CHAT, voice_call.SESSIONS)          # المراقبة شغالة: تبقى وتسكت
            self.assertEqual(sum("بسكت" in t for t in self._texts()), 1)

    async def _run_speech(self, items, reply, *, one_by_one=False):
        """items: [(ssrc, user_id, text)] ← يشغّل الشغل ويرجع رسائل talk.reply.
        one_by_one: كل جملة بعد ما تخلص اللي قبلها (مثل سالفة طبيعية)."""
        texts = {ssrc_text: text for ssrc_text, text in enumerate(t for _, _, t in items)}
        order = iter(range(len(items)))
        users = {ssrc: uid for ssrc, uid, _ in items}

        async def transcribe(*_a, **_k):
            return texts[next(order)]
        with patch.object(voice, "transcribe", new=AsyncMock(side_effect=transcribe)), \
                patch.object(voice_call, "user_for_ssrc",
                             new=AsyncMock(side_effect=lambda session, ssrc: _user(users[ssrc]))), \
                patch.object(talk, "reply", new=reply):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.talkers = 2
            idle = (lambda: session.queue.empty() and session.busy_since is None and not session.pending)
            for ssrc, _uid, _t in items:
                session.queue.put_nowait((ssrc, b"\x00\x00" * 100))
                if one_by_one:
                    await asyncio.sleep(0.03)
                    await self._until(idle)
            await self._until(idle)
            await asyncio.sleep(0.05)
        return [call.args[0] for call in reply.await_args_list]

    async def test_silent_speaker_flushed_fast_without_watcher(self):
        """خلص كلامه وتلجرام وقف يرسل: الشغل نفسه يرسل كلامه خلال لحظات (مو كل ثانيتين مع الفحص)."""
        with patch.object(voice_call, "WATCH_EVERY", 60.0), \
                patch.object(voice, "transcribe", new=AsyncMock(return_value="نايا كيفك")) as transcribe, \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(MEMBER))), \
                patch.object(talk, "reply", new=AsyncMock(return_value=True)):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            loud = b"\x00\x10" * 480
            start = voice_call.time.monotonic() - voice_call.SILENCE_GAP - 1
            for i in range(60):
                voice_call.feed_frame(session, 5, loud, start + i * 0.01)
            self.assertTrue(await self._until(lambda: transcribe.await_count == 1, steps=60))

    async def test_her_reply_gets_his_voice_with_the_text(self):
        """الذكاء يوصله صوته نفسه (WAV) مع النص — يفهم اللهجة أحسن من تحويل Whisper."""
        reply = AsyncMock(return_value=True)
        got = await self._run_speech([(5, MEMBER, "كيفنتي يانايا")], reply)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].audio.startswith(b"RIFF"))
        turn = voice_call.Turn(user=_user(MEMBER), texts=["x"], first_at=0, last_at=0,
                               audio=[b"\x01\x00" * int(voice_call.BYTES_PER_SECOND * 20)])
        with wave.open(io.BytesIO(voice_call.turn_audio(turn))) as w:     # آخر 12 ثانية بس
            self.assertAlmostEqual(w.getnframes() / w.getframerate(), voice_call.CALL_AUDIO_MAX, places=2)
        self.assertEqual(voice_call.turn_audio(voice_call.Turn(user=None, texts=[], first_at=0, last_at=0)), b"")

    async def test_followup_without_name_after_she_answers(self):
        reply = AsyncMock(return_value=True)
        got = await self._run_speech([
            (5, MEMBER, "وش السالفة يا جماعة"),          # مو لها
            (5, MEMBER, "كيفنتي يانايا"),                 # لها
            (5, MEMBER, "وين كنتي امس"),                  # تكملة بدون اسم
            (6, OTHER, "انا رايح البقالة"),               # شخص ثاني ما كلمها
        ], reply, one_by_one=True)
        self.assertEqual([m.text for m in got], ["كيفنتي يانايا", "وين كنتي امس"])
        self.assertTrue(all(m.from_user.id == MEMBER and m.message_id < 0 for m in got))
        self.assertEqual(reply.await_args.kwargs["voice"], "call")
        lines = [line.text for line in context.recent(CHAT)]
        self.assertEqual(lines, ["كيفنتي يانايا", "وين كنتي امس"])   # كلام مو لها ما يتخزن

    async def test_lines_said_while_she_prepares_get_one_combined_reply(self):
        """اللي صار بالتجربة: «نايا السلام عليكم» … «كيف حالش» … «الوه» ← رد واحد على الكل، مو ثلاث ردود متأخرة."""
        reply = AsyncMock(return_value=True)
        with patch.object(voice_call, "MERGE_WAIT", 0.2):             # كمّل كلامه بنفس اللحظة
            got = await self._run_speech([
                (5, MEMBER, "نايا السلام عليكم"),
                (5, MEMBER, "كيف حالش"),
                (5, MEMBER, "الوه"),
            ], reply)
        self.assertEqual([m.text for m in got], ["نايا السلام عليكم ، كيف حالش ، الوه"])

    async def test_she_keeps_listening_while_a_reply_is_slow(self):
        gate = asyncio.Event()
        seen = []

        async def slow_reply(message, voice=""):
            seen.append(message.text)
            if len(seen) == 1:
                await gate.wait()                       # الرد الأول بطيء (ذكاء/صوت)
            return True
        texts = iter(["نايا السلام عليكم", "كيف حالش", "الوه"])
        with patch.object(voice, "transcribe", new=AsyncMock(side_effect=lambda *a, **k: next(texts))), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(MEMBER))), \
                patch.object(talk, "reply", new=slow_reply):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: len(seen) == 1))
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: session.queue.empty() and MEMBER in session.pending))
            self.assertEqual(session.pending[MEMBER].texts, ["كيف حالش", "الوه"])   # سمعتهم وهي تجهز
            gate.set()
            self.assertTrue(await self._until(lambda: len(seen) == 2))
        self.assertEqual(seen, ["نايا السلام عليكم", "كيف حالش ، الوه"])

    async def test_stale_speech_is_dropped(self):
        await voice_call.join(CHAT)
        session = voice_call.SESSIONS[CHAT]
        reply = AsyncMock(return_value=True)
        old = voice_call.time.monotonic() - voice_call.STALE_SECONDS - 5
        session.pending[MEMBER] = voice_call.Turn(user=_user(MEMBER), texts=["نايا هلا"], first_at=old, last_at=old)
        with patch.object(talk, "reply", new=reply):
            session.wake.set()
            await asyncio.sleep(0.1)
        reply.assert_not_awaited()
        self.assertFalse(session.pending)

    async def test_assistant_voice_is_ignored(self):
        reply = AsyncMock(return_value=True)
        got = await self._run_speech([(11, ASSISTANT, "نايا هلا")], reply)
        self.assertEqual(got, [])
        self.assertIn(11, voice_call.SESSIONS[CHAT].ignored)

    async def test_swear_in_call_is_punished_by_naya_when_guard_on(self):
        self.guard.add(CHAT)
        reply = AsyncMock(return_value=True)
        with patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish, \
                patch("zina.profanity.find_insult", side_effect=lambda text: "x" if "حمار" in text else ""):
            got = await self._run_speech([(5, MEMBER, "نايا انتي حمار"), (6, OTHER, "يا حمار")], reply)
            await asyncio.sleep(0.05)
        self.assertEqual(got, [])
        self.assertEqual(sorted(c.args for c in punish.await_args_list), [(CHAT, MEMBER), (CHAT, OTHER)])

    async def test_swear_while_she_speaks_is_still_caught(self):
        """قبل: وهي تتكلم كانت تترك كل المقاطع — فاللي يسب وقت كلامها يفلت."""
        self.guard.add(CHAT)
        reply = AsyncMock(return_value=True)
        texts = iter(["يا حمار", "نايا كيفك"])
        with patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish, \
                patch("zina.profanity.find_insult", side_effect=lambda text: "x" if "حمار" in text else None), \
                patch.object(voice, "transcribe", new=AsyncMock(side_effect=lambda *a, **k: next(texts))), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(OTHER))), \
                patch.object(talk, "reply", new=reply):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.speaking = True
            session.queue.put_nowait((6, b"\x00\x00" * 100))
            session.queue.put_nowait((6, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: session.queue.empty()))
            await asyncio.sleep(0.05)
        punish.assert_awaited_once_with(CHAT, OTHER)
        reply.assert_not_awaited()                    # كلام وهي تتكلم: ما ترد عليه
        self.assertFalse(session.pending)

    async def test_real_word_list_catches_joined_ya_insult_and_punishes(self):
        """اللي صار: «ياحمار» (ملزوقة) ما كانت تنمسك — لا كتم ولا تحذير. (R67: «كلب» صار مزح مو سب)"""
        self.guard.add(CHAT)
        reply = AsyncMock(return_value=True)
        with patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish:
            got = await self._run_speech([(5, MEMBER, "ياحمار اسكت"), (6, OTHER, "عندي حمار صغير")], reply)
            await asyncio.sleep(0.05)
        self.assertEqual(got, [])
        self.assertEqual([c.args for c in punish.await_args_list], [(CHAT, MEMBER)])   # «عندي حمار» مو سب

    async def test_unknown_swearer_triggers_a_fresh_lookup(self):
        self.guard.add(CHAT)
        calls = []

        async def lookup(session, ssrc):
            calls.append(session.ssrc_refreshed)
            return _user(MEMBER if len(calls) > 1 else 0)       # أول مرة ما عرفناه، بعد التحديث عرفناه
        with patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish, \
                patch.object(voice, "transcribe", new=AsyncMock(return_value="يا حمار")), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(side_effect=lookup)):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: punish.await_count == 1))
        punish.assert_awaited_once_with(CHAT, MEMBER)
        self.assertEqual(calls[-1], float("-inf"))                  # انطلب تحديث قائمة المكالمة

    async def test_single_talker_without_her_name_gets_no_reply(self):
        """هي ترد بس على اللي يكلمها — حتى لو واحد بس يتكلم بالمكالمة."""
        reply = AsyncMock(return_value=True)
        with patch.object(talk, "reply", new=reply), \
                patch.object(voice, "transcribe", new=AsyncMock(return_value="يا جماعة وين رحتوا")), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(MEMBER))):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.talkers = 1
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: session.queue.empty()))
            await asyncio.sleep(0.05)
        reply.assert_not_awaited()

    async def test_silent_monitoring_listens_but_never_replies(self):
        self.guard.add(CHAT)
        reply = AsyncMock(return_value=True)
        texts = iter(["نايا كيفك", "يا حمار", "نايا اصعدي", "نايا كيفك"])
        with patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish, \
                patch.object(voice, "transcribe", new=AsyncMock(side_effect=lambda *a, **k: next(texts))), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(MEMBER))), \
                patch.object(talk, "reply", new=reply):
            self.assertEqual(await voice_call.go_silent(CHAT, True), "")
            session = voice_call.SESSIONS[CHAT]
            self.assertTrue(session.silent)
            self.assertTrue(any("بصمت" in t for t in self._texts()))
            for _ in range(2):
                session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: punish.await_count == 1))
            await asyncio.sleep(0.05)
            reply.assert_not_awaited()                               # ساكتة: ما ترد — بس السب ينمسك
            session.queue.put_nowait((5, b"\x00\x00" * 100))       # «نايا اصعدي» ← ترجع ترد
            self.assertTrue(await self._until(lambda: not session.silent))
            self.assertTrue(any("رجعت أرد" in t for t in self._texts()))
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: reply.await_count == 1))

    async def test_anzili_by_voice_leaves(self):
        with patch.object(voice, "transcribe", new=AsyncMock(return_value="نايا انزلي")), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(MEMBER))):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: CHAT not in voice_call.SESSIONS))

    async def test_while_speaking_without_guard_segments_are_skipped(self):
        transcribe = AsyncMock(return_value="نايا كيفك")
        with patch.object(voice, "transcribe", new=transcribe):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.speaking = True
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: session.queue.empty()))
            await asyncio.sleep(0.03)
        transcribe.assert_not_awaited()               # مثل قبل: ما يصرف من حد السماع

    async def test_swear_from_unknown_speaker_is_logged_not_punished(self):
        self.guard.add(CHAT)
        with patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish, \
                patch("zina.profanity.find_insult", return_value="x"), \
                patch.object(voice, "transcribe", new=AsyncMock(return_value="يا حمار")), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(0))), \
                self.assertLogs("zina.social.voice_call", level="INFO") as logs:
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.queue.put_nowait((8, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: session.queue.empty()))
            await asyncio.sleep(0.05)
        punish.assert_not_awaited()
        self.assertTrue(any("ما عرفت مين" in line for line in logs.output))

    async def test_spoken_restart_needs_main_owner(self):
        with patch.object(voice_call, "_restart_and_say", new=AsyncMock()) as restart:
            with patch("zina.roles.power", new=AsyncMock(return_value=200)):
                await self._run_speech([(5, MEMBER, "نايا ريستارت")], AsyncMock())
            await asyncio.sleep(0.03)
            restart.assert_not_awaited()
        for session in list(voice_call.SESSIONS.values()):
            for task in (session.worker, session.watcher):
                if task is not None:
                    task.cancel()
        voice_call.SESSIONS.clear()
        with patch.object(voice_call, "_restart_and_say", new=AsyncMock()) as restart:
            with patch("zina.roles.power", new=AsyncMock(return_value=600)):
                await self._run_speech([(5, MEMBER, "نايا ريستارت")], AsyncMock())
            await asyncio.sleep(0.03)
            restart.assert_awaited_once_with(CHAT)

    async def test_swear_ignored_when_guard_off(self):
        with patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish:
            await self._run_speech([(6, OTHER, "يا حمار")], AsyncMock(return_value=True))
        punish.assert_not_awaited()

    async def test_spoken_leave_needs_main_owner_when_guarding(self):
        self.guard.add(CHAT)
        with patch("zina.roles.power", new=AsyncMock(return_value=500)):          # مالك: ما يكفي
            await self._run_speech([(5, MEMBER, "نايا اطلعي من المكالمة")], AsyncMock())
        self.assertIn(CHAT, voice_call.SESSIONS)
        with patch("zina.roles.power", new=AsyncMock(return_value=300)):
            self.assertFalse(await voice_call.may_leave(CHAT, MEMBER))
        with patch("zina.roles.power", new=AsyncMock(return_value=600)):          # مالك أساسي وفوق
            self.assertTrue(await voice_call.may_leave(CHAT, MEMBER))
        self.guard.clear()
        self.assertTrue(await voice_call.may_leave(CHAT, MEMBER))       # بدون مراقبة: أي أحد مثل قبل

    async def test_handle_command_join_and_leave(self):
        self.assertTrue(await voice_call.handle_command(_msg("نايا تعالي المكالمة")))
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.guard.add(CHAT)
        with patch("zina.roles.power", new=AsyncMock(return_value=0)):
            self.assertTrue(await voice_call.handle_command(_msg("نايا اطلعي من المكالمة")))
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.assertIn(voice_call.LEAVE_DENIED, self._texts())
        self.guard.clear()
        self.assertTrue(await voice_call.handle_command(_msg("نايا اطلعي من المكالمة")))
        self.assertNotIn(CHAT, voice_call.SESSIONS)
        self.assertFalse(await voice_call.handle_command(_msg("نايا كيفك")))
        self.assertFalse(await voice_call.handle_command(_msg("نايا ريستارت")))     # له أمر خاص

    async def test_restart_rearms_without_leaving(self):
        await voice_call.join(CHAT)
        session = voice_call.SESSIONS[CHAT]
        session.speaking = True
        session.busy_since = 1.0
        old_worker = session.worker
        talk._BUSY.add((CHAT, MEMBER))
        talk._CALL_HOURLY[CHAT] = [1.0] * 500
        text = await voice_call.restart_chat(CHAT)
        self.assertIn("رجعت", text)
        self.assertIs(voice_call.SESSIONS[CHAT], session)
        self.assertFalse(session.speaking)
        self.assertIsNone(session.busy_since)
        self.assertEqual(self.events.count("record"), 2)
        self.assertIn("record-off", self.events)
        self.calls.leave_call.assert_not_awaited()
        await asyncio.sleep(0)
        self.assertTrue(old_worker.cancelled() or old_worker.done())
        self.assertFalse(session.worker.done())
        self.assertNotIn((CHAT, MEMBER), talk._BUSY)
        self.assertNotIn(CHAT, talk._CALL_HOURLY)
        self.assertIn("ثواني", await voice_call.restart_chat(CHAT))      # ما تتكرر ورا بعض

    # ─── اللي صار بالتجربة: دخلت، طاحت من المكالمة، وظلت «مسجلة» إنها داخل ───
    async def test_go_up_when_registered_but_not_really_in_call(self):
        await voice_call.join(CHAT)
        stale = voice_call.SESSIONS[CHAT]
        self.people = [(MEMBER, False, 5)]                             # هي مو بالقائمة
        self.events.clear()
        self.assertTrue(await voice_call.handle_command(_msg("نايا اصعدي المكالمة")))
        self.assertIsNot(voice_call.SESSIONS[CHAT], stale)
        self.assertNotIn("أنا معكم بالمكالمة أصلاً 🙄", self._texts())
        self.assertIn("record", self.events)

    async def test_go_up_when_really_there_says_already_in(self):
        await voice_call.join(CHAT)
        self.assertIn("أصلاً", await voice_call.join(CHAT))           # هي بالقائمة فعلاً
        voice_call.people.side_effect = RuntimeError("network")
        self.assertIn("أصلاً", await voice_call.join(CHAT))           # ما ندري: ما نخرّب شي

    async def test_restart_rejoins_when_not_really_in_call(self):
        await voice_call.join(CHAT)
        self.people = [(MEMBER, False, 5)]
        with patch.object(voice_call, "wait_present", new=AsyncMock(return_value=False)):
            text = await voice_call.restart_chat(CHAT)
        self.assertIn("من جديد", text)
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.assertGreaterEqual(self.events.count("record"), 3)

    async def test_watcher_rejoins_when_dropped_without_new_announcement(self):
        with patch.object(voice_call, "PEOPLE_EVERY", 0.0), patch.object(voice_call, "JOIN_GRACE", 0.0):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            announcements = len(self._texts())
            self.people = [(MEMBER, False, 5), (OTHER, False, 6)]      # نايا طاحت
            self.assertTrue(await self._until(lambda: self.events.count("record") >= 2))
            self.people = [(MEMBER, False, 5), (NAYA, False, 9)]
            await asyncio.sleep(0.1)
        self.assertIs(voice_call.SESSIONS[CHAT], session)
        self.calls.leave_call.assert_awaited()
        self.assertEqual(len(self._texts()), announcements)
        self.assertEqual(session.missing, 0)

    async def test_too_many_drops_then_she_leaves_and_says(self):
        await voice_call.join(CHAT)
        session = voice_call.SESSIONS[CHAT]
        session.rejoins = [10**9] * voice_call.MAX_REJOINS
        with patch.object(voice_call.time, "monotonic", return_value=10**9 + 1):
            self.assertFalse(await voice_call.rejoin(session))
        self.assertNotIn(CHAT, voice_call.SESSIONS)
        self.assertTrue(any("تطيّحني" in t for t in self._texts()))

    async def test_left_call_updates(self):
        from pytgcalls.types import ChatUpdate

        await voice_call.join(CHAT)
        session = voice_call.SESSIONS[CHAT]
        with patch.object(voice_call, "rejoin", new=AsyncMock()) as rejoin:
            await voice_call.on_left_call(None, SimpleNamespace(chat_id=CHAT, status=ChatUpdate.Status.DISCARDED_CALL))
            rejoin.assert_awaited_once_with(session)
            session.rejoining = True
            await voice_call.on_left_call(None, SimpleNamespace(chat_id=CHAT, status=ChatUpdate.Status.DISCARDED_CALL))
            rejoin.assert_awaited_once()                               # وهي ترجع: نتجاهل
            session.rejoining = False
        await voice_call.on_left_call(None, SimpleNamespace(chat_id=CHAT, status=ChatUpdate.Status.KICKED))
        self.assertNotIn(CHAT, voice_call.SESSIONS)
        self.assertIn("انطردت من المكالمة 😑", self._texts())

    async def test_watcher_recovers_dead_or_stuck_worker(self):
        with patch.object(voice_call, "STUCK_SECONDS", 0.0):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.worker.cancel()
            self.assertTrue(await self._until(lambda: session.worker is not None and not session.worker.done()))
            session.busy_since = 0.0                      # علّقت
            self.assertTrue(await self._until(lambda: self.events.count("record") >= 2))
        self.assertIn(CHAT, voice_call.SESSIONS)

    async def test_speak_plays_wav_and_waits_for_end(self):
        await voice_call.join(CHAT)
        session = voice_call.SESSIONS[CHAT]

        async def play(chat_id, media, config=None):
            await voice_call.on_stream_end(None, SimpleNamespace(chat_id=chat_id))
        self.calls.play = AsyncMock(side_effect=play)
        with patch.object(voice, "speech_for", new=AsyncMock(return_value=(_wav(), 0.5))):
            self.assertTrue(await voice_call.speak(CHAT, "هلا"))
        self.calls.play.assert_awaited_once()
        self.assertFalse(session.speaking)
        with patch.object(voice_call, "music_playing", return_value=True):
            self.assertFalse(await voice_call.speak(CHAT, "هلا"))

    async def test_reply_timing_shows_in_status(self):
        """«حالة نايا» تبين كم أخذ آخر رد بالمكالمة لين بدأ صوتها، ووين راح الوقت (سماع/ذكاء/صوت)."""
        voice_call.TIMINGS.clear()
        await voice_call.join(CHAT)
        session = voice_call.SESSIONS[CHAT]

        async def fake_reply(message, voice=""):
            talk.CALL_TIMING["ai"] = 1.5
            session.last_tts = 0.7
            session.voice_at = voice_call.time.monotonic()
            return True

        now = voice_call.time.monotonic()
        turn = voice_call.Turn(user=SimpleNamespace(id=MEMBER, first_name="علي", last_name=None, username=None,
                                                    is_bot=False), texts=["نايا كيفك"], first_at=now - 2,
                               last_at=now - 2, stt=0.9)
        with patch.object(talk, "reply", new=fake_reply):
            await voice_call._reply_turn(session, MEMBER, turn)
        self.assertEqual(len(voice_call.TIMINGS), 1)
        total, stt, ai_seconds, tts_seconds = voice_call.TIMINGS[0]
        self.assertAlmostEqual(total, 2 + 0.9 + voice_call.SILENCE_GAP, delta=0.3)
        self.assertEqual((stt, ai_seconds, tts_seconds), (0.9, 1.5, 0.7))
        status = voice_call.status_text()
        self.assertIn("سرعة ردودها بالمكالمة", status)
        self.assertIn("ذكاء 1.5", status)
        for _ in range(5):
            voice_call.note_timing(1.0, 0.1, 0.2, 0.3)
        self.assertEqual(len(voice_call.TIMINGS), voice_call.TIMINGS_KEEP)

        async def written_reply(message, voice=""):
            return True                                 # ردت كتابة: ما فيه وقت صوت ينحسب
        voice_call.TIMINGS.clear()
        with patch.object(talk, "reply", new=written_reply):
            await voice_call._reply_turn(session, MEMBER, turn)
        self.assertEqual(voice_call.TIMINGS, [])

    async def test_guard_joins_only_with_open_mic_and_respects_leave_command(self):
        self.guard.add(CHAT)
        self.people = [(MEMBER, True, 5), (NAYA, False, 9)]
        await voice_call.check_guard(CHAT)
        self.assertNotIn(CHAT, voice_call.SESSIONS)                    # كلهم كاتمين: ما تدخل
        self.people = [(MEMBER, False, 5)]
        await voice_call.check_guard(CHAT)
        self.assertEqual(voice_call.SESSIONS[CHAT].origin, "guard")
        self.assertIn("مراقبة السب", self._texts()[0])
        await voice_call.leave(CHAT, by_command=True)                  # مدير طلّعها
        voice_call._LEFT_AT.clear()
        await voice_call.check_guard(CHAT)
        self.assertNotIn(CHAT, voice_call.SESSIONS)                    # ما ترجع بنفس المكالمة
        voice_call.on_call_ended(CHAT)
        await voice_call.check_guard(CHAT)
        self.assertIn(CHAT, voice_call.SESSIONS)                       # مكالمة جديدة: ترجع تراقب

    async def test_asked_back_after_leave_command_goes_up_and_guards_again(self):
        self.guard.add(CHAT)
        await voice_call.check_guard(CHAT)
        with patch("zina.roles.power", new=AsyncMock(return_value=600)):
            self.assertTrue(await voice_call.handle_command(_msg("نايا اطلعي من المكالمة")))
        self.assertNotIn(CHAT, voice_call.SESSIONS)
        await voice_call.check_guard(CHAT)
        self.assertNotIn(CHAT, voice_call.SESSIONS)                    # ما ترجع لحالها
        self.assertTrue(await voice_call.handle_command(_msg("نايا اصعدي راقبي")))   # بدون انتظار الدقيقة
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.assertNotIn(CHAT, voice_call._SUPPRESSED)
        self.assertIn("مراقبة السب", self._texts()[-1])
        reply = AsyncMock(return_value=True)                           # تسولف وهي تراقب
        with patch.object(voice, "transcribe", new=AsyncMock(return_value="كيفنتي يانايا")), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=_user(MEMBER))), \
                patch.object(talk, "reply", new=reply):
            voice_call.SESSIONS[CHAT].queue.put_nowait((5, b"\x00\x00" * 100))
            self.assertTrue(await self._until(lambda: reply.await_count == 1))
        voice_call.on_call_ended(CHAT)
        await asyncio.sleep(0.05)
        voice_call._LEFT_AT[CHAT] = 10**9                              # طلوع عادي (مو بأمر): الدقيقة باقية
        self.assertIn("دقيقة", await voice_call.join(CHAT))

    async def test_invite_during_music_allowed_only_when_guarding(self):
        with patch.object(voice_call, "music_playing", return_value=True):
            self.assertIn("أغاني", await voice_call.join(CHAT))
            self.guard.add(CHAT)
            self.assertEqual(await voice_call.join(CHAT), "")
            await asyncio.sleep(0.05)
            self.assertIn(CHAT, voice_call.SESSIONS)

    def test_guard_retry_after_failure_is_five_minutes(self):
        self.assertEqual(voice_call.GUARD_RETRY_AFTER_FAIL, 300)

    async def test_guard_join_failure_does_not_spam(self):
        self.guard.add(CHAT)
        self.calls.record = AsyncMock(side_effect=RuntimeError("no rights"))
        await voice_call.check_guard(CHAT)
        voice_call._LEFT_AT.clear()
        await voice_call.check_guard(CHAT)
        self.assertEqual(sum("ما قدرت أدخل" in t for t in self._texts()), 1)
        self.assertEqual(self.calls.record.await_count, 1)

    async def test_grant_call_rights_keeps_existing_rights(self):
        bot = AsyncMock()
        bot.get_chat_member = AsyncMock(return_value=SimpleNamespace(
            status="administrator", can_manage_video_chats=False, can_pin_messages=True))
        with patch.object(service, "BOT", bot):
            await voice_call._grant_call_rights(CHAT)
            kwargs = bot.promote_chat_member.await_args.kwargs
            self.assertTrue(kwargs["can_manage_video_chats"] and kwargs["can_pin_messages"])
            self.assertFalse(kwargs["can_restrict_members"])
            bot.promote_chat_member.reset_mock()
            bot.get_chat_member.return_value = SimpleNamespace(status="administrator", can_manage_video_chats=True)
            await voice_call._grant_call_rights(CHAT)
            bot.promote_chat_member.assert_not_awaited()

    async def test_guard_toggle_off_leaves_guard_session(self):
        self.guard.add(CHAT)
        await voice_call.check_guard(CHAT)
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.guard.clear()
        voice_call.on_guard_toggle(CHAT, False)
        self.assertTrue(await self._until(lambda: CHAT not in voice_call.SESSIONS))


# ═══════════════════════════ مراقبة السب انتقلت من المساعد ═══════════════════════════
class GuardMovedTests(unittest.IsolatedAsyncioTestCase):
    async def test_assistant_no_longer_listens(self):
        from zina.music import engine as E
        from zina.music import voice_guard as G

        calls = MagicMock()
        refresh = AsyncMock()
        with patch.object(E, "CALLS", calls), patch.object(G, "ACTIVE", False), \
                patch.object(G, "refresh_enabled", new=refresh), patch.object(E, "stt_ready", return_value=True), \
                patch.dict(os.environ, {"CALL_GUARD_ON_ASSISTANT": ""}):
            self.assertFalse(await G.start())
            self.assertFalse(G.ACTIVE)
        calls.on_update.assert_not_called()
        refresh.assert_awaited_once()

    async def test_toggle_routes_to_naya(self):
        from zina.music import voice_guard as G

        with patch.object(voice_call, "on_guard_toggle", return_value="⚠️ تحذير") as hook:
            note = G.on_toggle(-9, True)
            self.assertEqual(note, "⚠️ تحذير")                 # تحذير قصير بس، بدون شرح طريقة العمل
            self.assertIn(-9, G.ENABLED_CHATS)
            hook.assert_called_with(-9, True)
            hook.return_value = ""
            self.assertEqual(G.on_toggle(-9, True), "")         # كل شي تمام: ولا كلمة زيادة
            self.assertEqual(G.on_toggle(-9, False), "")
            hook.assert_called_with(-9, False)
        self.assertNotIn(-9, G.ENABLED_CHATS)

    async def test_mute_uses_naya_account_first(self):
        from zina.music import engine as E
        from zina.music import voice_guard as G

        naya, assistant = AsyncMock(), AsyncMock()
        with patch.object(service, "READY", True), patch.object(service, "CLIENT", naya), \
                patch.object(E, "ASSISTANT", assistant), \
                patch.object(G, "_input_call", new=AsyncMock(return_value=SimpleNamespace(id=1))):
            self.assertTrue(await G.mute_in_call(CHAT, MEMBER))
        naya.invoke.assert_awaited_once()
        assistant.invoke.assert_not_awaited()

    async def test_naya_is_never_punished(self):
        from zina.music import voice_guard as G

        with patch.object(service, "ME_ID", NAYA), patch.object(G, "mute_in_call", new=AsyncMock()) as mute:
            await G.punish(CHAT, NAYA)
        mute.assert_not_awaited()

    async def test_admin_swear_is_not_punished_but_logged(self):
        """المشرفين وأصحاب الرتب ما يتعاقبون (مثل قبل) — بس الحين ينكتب بالسجل عشان ما يبان إن المراقبة خربانة."""
        from zina.music import voice_guard as G

        G.LAST_PUNISH.clear()
        with patch.object(service, "ME_ID", NAYA), patch.object(G, "mute_in_call", new=AsyncMock()) as mute, \
                patch("zina.roles.has_bot_role", new=AsyncMock(return_value=False)), \
                patch("zina.roles.can_manage_group", new=AsyncMock(return_value=True)), \
                self.assertLogs("zina.music.guard", level="INFO") as logs:
            await G.punish(CHAT, MEMBER)
        mute.assert_not_awaited()
        self.assertTrue(any("ما يتعاقب" in line for line in logs.output))
        G.LAST_PUNISH.clear()

    async def test_warning_is_sent_even_if_mute_and_chat_punishment_fail(self):
        """أول سبة: لازم يطلع التحذير بالقروب حتى لو الكتم بالمكالمة أو تقييد الشات ما زبط."""
        from zina.music import engine as E
        from zina.music import voice_guard as G

        G.LAST_PUNISH.clear()
        bot = AsyncMock()
        bot.get_chat_member.return_value = SimpleNamespace(user=SimpleNamespace(full_name="سالم"))
        send = AsyncMock()
        with patch.object(service, "ME_ID", NAYA), patch.object(E, "BOT", bot), patch.object(E, "send", new=send), \
                patch.object(G, "mute_in_call", new=AsyncMock(side_effect=RuntimeError("no rights"))), \
                patch("zina.roles.has_bot_role", new=AsyncMock(return_value=False)), \
                patch("zina.roles.can_manage_group", new=AsyncMock(return_value=False)), \
                patch("zina.db.one", new=AsyncMock(return_value=None)), \
                patch("zina.protection.apply_protection_punishment", new=AsyncMock(side_effect=RuntimeError("x"))):
            await G.punish(CHAT, MEMBER)
        send.assert_awaited_once()
        self.assertIn("سبّ في المكالمة", send.await_args.args[1])
        G.LAST_PUNISH.clear()

    async def test_video_chat_hooks_reach_naya(self):
        from zina.music import voice_guard as G

        with patch.object(voice_call, "on_call_started") as started, \
                patch.object(voice_call, "on_call_ended") as ended, patch.object(G, "ENABLED_CHATS", {CHAT}):
            G.on_video_chat_started(CHAT)
            G.on_video_chat_ended(CHAT)
        started.assert_called_once_with(CHAT)
        ended.assert_called_once_with(CHAT)

    async def test_call_chat_guard_assistant_steps_back_when_naya_in_call(self):
        from pyrogram.raw import types

        from zina.music import call_chat_guard as C
        from zina.music import engine as E

        message = types.GroupCallMessage(id=3, from_id=types.PeerUser(user_id=MEMBER), date=0,
                                         message=types.TextWithEntities(text="يا حمار", entities=[]))
        call = types.InputGroupCall(id=99, access_hash=1)
        naya = AsyncMock()
        voice_call.SESSIONS[CHAT] = voice_call.Session(chat_id=CHAT, joined_at=0)
        try:
            with patch.object(C, "chat_for_call", new=AsyncMock(return_value=CHAT)), \
                    patch.object(C, "protection_enabled", new=AsyncMock(return_value=True)), \
                    patch.object(E, "ASSISTANT", AsyncMock()), patch.object(E, "BOT", AsyncMock()), \
                    patch("zina.music.voice_guard._input_call", new=AsyncMock(return_value=call)), \
                    patch("zina.music.voice_guard.punish", new=AsyncMock()) as punish, \
                    patch("zina.roles.has_bot_role", new=AsyncMock(return_value=False)), \
                    patch("zina.roles.is_exempt", new=AsyncMock(return_value=False)), \
                    patch("zina.roles.can_manage_group", new=AsyncMock(return_value=False)):
                self.assertFalse(await C.handle_call_message(call, message, E.ASSISTANT))   # المساعد يتركها
                punish.assert_not_awaited()
                self.assertTrue(await C.handle_call_message(call, message, naya))           # نايا تتعامل
                punish.assert_awaited_once_with(CHAT, MEMBER, where="chat", deleted=True)
                naya.invoke.assert_awaited_once()                                           # الحذف بحسابها
        finally:
            voice_call.SESSIONS.clear()
            C.CALL_CHATS.clear()


# ═══════════════════════════ «نايا غادري» و«نايا ريستارت» ═══════════════════════════
class LeaveGroupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3")})
        self.env.start()
        await db.init()
        control.LEAVE_OPEN.clear()
        control._FLAGS_LOADED["done"] = False
        settings.ENABLED.clear()
        settings.ENABLED.add(CHAT)

    async def asyncTearDown(self):
        control.LEAVE_OPEN.clear()
        control._FLAGS_LOADED["done"] = False
        settings.ENABLED.clear()
        self.env.stop()

    async def test_members_cannot_make_her_leave_by_default(self):
        message = _msg("نايا غادري")
        with patch.object(control, "can_control", new=AsyncMock(return_value=False)), \
                patch.object(control, "disable", new=AsyncMock(return_value="❌")) as disable:
            await commands.leave_group_command(message)
        disable.assert_not_awaited()
        self.assertIn("للأساسي", message.reply.await_args.args[0])

    async def test_basic_and_above_can_make_her_leave(self):
        message = _msg("نايا غادري")
        with patch.object(control, "can_control", new=AsyncMock(return_value=True)), \
                patch.object(control, "disable", new=AsyncMock(return_value="❌ تم")) as disable:
            await commands.leave_group_command(message)
        disable.assert_awaited_once_with(CHAT, MEMBER)

    async def test_owner_opens_and_closes_it_for_members_and_it_survives_restart(self):
        with patch.object(control, "can_control", new=AsyncMock(return_value=True)):
            await commands.leave_lock_command(_msg("فتح نايا غادري"))
        self.assertTrue(await control.leave_open(CHAT))
        control.LEAVE_OPEN.clear()
        control._FLAGS_LOADED["done"] = False                 # كأن السيرفر رجع اشتغل
        self.assertTrue(await control.leave_open(CHAT))
        message = _msg("نايا غادري")
        with patch.object(control, "can_control", new=AsyncMock(return_value=False)), \
                patch.object(control, "disable", new=AsyncMock(return_value="❌")) as disable:
            await commands.leave_group_command(message)
            disable.assert_awaited_once()
            await commands.leave_lock_command(_msg("قفل نايا غادري"))     # عضو ما يقدر يقفل/يفتح
        self.assertTrue(await control.leave_open(CHAT))
        with patch.object(control, "can_control", new=AsyncMock(return_value=True)):
            await commands.leave_lock_command(_msg("قفل نايا غادري"))
        self.assertFalse(await control.leave_open(CHAT))

    async def test_commands_are_registered_and_known(self):
        from zina.command_locks import KNOWN_COMMANDS

        for group in (commands.LEAVE_GROUP_COMMANDS, commands.LEAVE_OPEN_COMMANDS, commands.LEAVE_CLOSE_COMMANDS,
                      commands.RESTART_COMMANDS):
            self.assertTrue(set(group) <= set(commands.SOCIAL_COMMANDS))
            self.assertTrue(set(group) <= set(KNOWN_COMMANDS))

    async def test_she_never_leaves_groups_on_her_own(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent / "zina" / "social"
        callers = sorted(str(p.relative_to(root)) for p in root.rglob("*.py")
                         if "service.leave(" in p.read_text(encoding="utf-8")
                         or "leave_chat(" in p.read_text(encoding="utf-8"))
        self.assertEqual(callers, ["control.py", "service.py"])

    async def test_restart_command_for_main_owner_and_above(self):
        sent = AsyncMock(return_value=1)
        with patch.object(service, "send", new=sent), \
                patch.object(voice_call, "restart_chat", new=AsyncMock(return_value="رجعت 🔄")) as restart:
            for role_power in (0, 200, 500):                   # عضو / ادمن / مالك: ما يكفي
                with patch("zina.roles.power", new=AsyncMock(return_value=role_power)):
                    member = _msg("نايا ريستارت")
                    await commands.restart_command(member)
                self.assertIn("للمالك الأساسي", member.reply.await_args.args[0])
            restart.assert_not_awaited()
            with patch("zina.roles.power", new=AsyncMock(return_value=600)):
                await commands.restart_command(_msg("نايا ريستارت"))
        restart.assert_awaited_once_with(CHAT)
        self.assertEqual(sent.await_args.args[1], "رجعت 🔄")



# ═══════════════════════════ «نايا ردي صوت/كتابة/كول» ═══════════════════════════
class CallReplyModeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3")})
        self.env.start()
        await db.init()
        voice_call.REPLY_MODES.clear()
        voice_call._REPLY_LOADED["done"] = False
        voice_call.SPEAK_FAIL.clear()
        voice_call._NOTICED.clear()
        for store in (talk._LAST_USER, talk._HOURLY, talk._CALL_HOURLY, talk._QUEUE):
            store.clear()
        talk._BUSY.clear()
        settings.ENABLED.clear()
        settings.ENABLED.add(CHAT)
        self.sent = []

        async def fake_send(chat_id, text, reply_to=None):
            self.sent.append(text)
            return 55
        self.client = MagicMock()
        self.client.invoke = AsyncMock()
        self.patches = [patch.object(service, "send", new=fake_send), patch.object(service, "READY", True),
                        patch.object(service, "CLIENT", self.client),
                        patch.object(voice_call, "_input_call", new=AsyncMock(return_value="CALL"))]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        voice_call.REPLY_MODES.clear()
        voice_call._REPLY_LOADED["done"] = False
        settings.ENABLED.clear()
        self.env.stop()

    def test_command_words(self):
        self.assertEqual(commands.call_reply_mode_of("نايا ردي صوت"), voice_call.REPLY_VOICE)
        self.assertEqual(commands.call_reply_mode_of(".نايا ردي كتابه"), voice_call.REPLY_CHAT)
        self.assertEqual(commands.call_reply_mode_of("نايا ردي كول"), voice_call.REPLY_CALL_CHAT)
        self.assertIsNone(commands.call_reply_mode_of("نايا ردي بدردشة المكالمة"))     # الاسم القديم ما عاد أمر
        self.assertIsNone(commands.call_reply_mode_of("نايا ردي علي"))

    async def test_default_is_voice(self):
        self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_VOICE)

    async def test_admin_switches_mode_and_it_survives_restart(self):
        with patch("zina.roles.power", new=AsyncMock(return_value=600)):
            await commands.call_reply_command(_msg("نايا ردي كتابة"))
        self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_CHAT)
        self.assertEqual(self.sent, [])                         # ما ترد بشي بعد الأمر
        voice_call.REPLY_MODES.clear()
        voice_call._REPLY_LOADED["done"] = False              # كأن السيرفر رجع اشتغل
        self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_CHAT)
        with patch("zina.roles.power", new=AsyncMock(return_value=600)):
            await commands.call_reply_command(_msg("نايا ردي كول"))
            self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_CALL_CHAT)
            await commands.call_reply_command(_msg("نايا ردي صوت"))
        self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_VOICE)
        self.assertEqual(self.sent, [])

    async def test_below_main_owner_cannot_switch_and_command_is_still_hidden(self):
        for role_power in (100, 200, 500):                       # مميز / ادمن / مالك
            message = _msg("نايا ردي كتابة")
            message.delete = AsyncMock()
            with patch("zina.roles.power", new=AsyncMock(return_value=role_power)):
                await commands.call_reply_command(message)
            message.delete.assert_awaited_once()
            self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_VOICE)
            self.assertEqual(self.sent, [])                     # ولا رفض: الأمر يختفي بس

    async def test_command_is_deleted_before_it_runs(self):
        order = []
        message = _msg("نايا ردي كول")
        message.delete = AsyncMock(side_effect=lambda: order.append("delete"))
        real_set = voice_call.set_reply_mode

        async def tracked_set(chat_id, mode):
            order.append("run")
            await real_set(chat_id, mode)
        with patch("zina.roles.power", new=AsyncMock(return_value=600)), \
                patch.object(voice_call, "set_reply_mode", new=tracked_set), \
                patch.object(service, "send", new=AsyncMock(return_value=5)) as send:
            await commands.call_reply_command(message)
        self.assertEqual(order, ["delete", "run"])
        send.assert_not_awaited()                                       # بدون «🎙 تمام...»
        message.reply.assert_not_awaited()
        self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_CALL_CHAT)

    async def test_naya_deletes_when_zeena_cannot(self):
        message = _msg("نايا ردي صوت")
        message.delete = AsyncMock(side_effect=RuntimeError("no rights"))
        self.client.delete_messages = AsyncMock()
        with patch("zina.roles.power", new=AsyncMock(return_value=800)):
            await commands.call_reply_command(message)
        self.client.delete_messages.assert_awaited_once_with(CHAT, 9)

    async def test_silent_even_when_it_could_not_be_deleted(self):
        message = _msg("نايا ردي كتابة")
        message.delete = AsyncMock(side_effect=RuntimeError("no rights"))
        self.client.delete_messages = AsyncMock(side_effect=RuntimeError("no rights"))
        with patch("zina.roles.power", new=AsyncMock(return_value=600)), \
                patch.object(service, "send", new=AsyncMock(return_value=5)) as send:
            await commands.call_reply_command(message)
        send.assert_not_awaited()
        message.reply.assert_not_awaited()
        self.assertEqual(await voice_call.reply_mode(CHAT), voice_call.REPLY_CHAT)

    async def test_voice_mode_speaks(self):
        with patch.object(voice_call, "speak", new=AsyncMock(return_value=True)) as speak:
            self.assertTrue(await voice_call.deliver(CHAT, "هلا والله"))
        speak.assert_awaited_once_with(CHAT, "هلا والله")
        self.assertEqual(self.sent, [])

    async def test_chat_mode_writes_in_group_chat_without_voice(self):
        await voice_call.set_reply_mode(CHAT, voice_call.REPLY_CHAT)
        with patch.object(voice_call, "speak", new=AsyncMock()) as speak:
            self.assertEqual(await voice_call.deliver(CHAT, "هلا والله"), 55)
        speak.assert_not_awaited()
        self.assertEqual(self.sent, ["🎙 هلا والله"])

    async def test_call_chat_mode_writes_in_call_chat(self):
        from pyrogram.raw import functions

        await voice_call.set_reply_mode(CHAT, voice_call.REPLY_CALL_CHAT)
        with patch.object(voice_call, "speak", new=AsyncMock()) as speak:
            self.assertTrue(await voice_call.deliver(CHAT, "هلا والله"))
        speak.assert_not_awaited()
        self.assertEqual(self.sent, [])
        request = self.client.invoke.await_args.args[0]
        self.assertIsInstance(request, functions.phone.SendGroupCallMessage)
        self.assertEqual(request.call, "CALL")
        self.assertEqual(request.message.text, "هلا والله")
        self.assertIn("هلا والله", [line.text for line in context.recent(CHAT)])

    async def test_call_chat_falls_back_to_group_chat(self):
        await voice_call.set_reply_mode(CHAT, voice_call.REPLY_CALL_CHAT)
        self.client.invoke.side_effect = RuntimeError("messages disabled")
        await voice_call.deliver(CHAT, "هلا")
        self.assertEqual(self.sent, ["🎙 هلا"])
        self.client.invoke.reset_mock(side_effect=True)
        long_text = "كلام " * 40                                    # أطول من حد دردشة المكالمة
        await voice_call.deliver(CHAT, long_text)
        self.client.invoke.assert_not_awaited()
        self.assertEqual(self.sent[-1], "🎙 " + long_text)

    async def test_talk_reply_uses_chosen_mode(self):
        await voice_call.set_reply_mode(CHAT, voice_call.REPLY_CHAT)
        msg = voice_call.CallMessage(CHAT, _user(MEMBER), "نايا كيفك")
        msg.audio = b"RIFF-his-voice"
        chat = AsyncMock(return_value="بخير")
        with patch("zina.social.ai.chat", new=chat), \
                patch.object(voice_call, "speak", new=AsyncMock()) as speak, \
                patch.object(service, "typing", new=AsyncMock()):
            self.assertTrue(await talk.reply(msg, voice="call"))
        speak.assert_not_awaited()
        self.assertEqual(chat.await_args.kwargs["audio"], b"RIFF-his-voice")   # صوته يوصل للذكاء مع النص
        self.assertEqual(chat.await_args.kwargs["timeout"], talk.CALL_AI_TIMEOUT)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0].startswith("🎙 "))

    # ═══ الجولة 23: «ردي صوت» ← كلامه بالصوت يترد بالصوت بس، مو كتابة بالقروب ═══
    async def test_voice_mode_retries_patiently_when_voice_was_slow(self):
        async def fake_speak(chat_id, text, patient=False):
            if not patient:
                voice_call.SPEAK_FAIL[chat_id] = "كل مزودين الصوت مو متاحين الحين"
            return patient
        with patch.object(voice_call, "speak", new=fake_speak):
            self.assertTrue(await voice_call.deliver(CHAT, "هلا والله"))
        self.assertEqual(self.sent, [])
        self.client.invoke.assert_not_awaited()

    async def test_voice_mode_never_writes_in_group_when_voice_fails(self):
        from pyrogram.raw import functions

        calls = []

        async def fake_speak(chat_id, text, patient=False):
            calls.append(patient)
            voice_call.SPEAK_FAIL[chat_id] = "خلص حد الصوت اليومي"
            return False
        with patch.object(voice_call, "speak", new=fake_speak):
            self.assertIsNone(await voice_call.deliver(CHAT, "هلا والله"))
            self.assertIsNone(await voice_call.deliver(CHAT, "ثاني"))
        self.assertEqual(calls, [False, True, False, True])
        self.assertEqual(self.sent, [])                                  # ولا كلمة بدردشة القروب
        self.assertEqual(self.client.invoke.await_count, 1)              # تنبيه وحيد بدردشة المكالمة (كل 5 دقايق)
        request = self.client.invoke.await_args.args[0]
        self.assertIsInstance(request, functions.phone.SendGroupCallMessage)
        self.assertIn("خلص حد الصوت اليومي", request.message.text)

    async def test_voice_mode_with_music_does_not_retry_or_write(self):
        calls = []

        async def fake_speak(chat_id, text, patient=False):
            calls.append(patient)
            voice_call.SPEAK_FAIL[chat_id] = "الأغاني شغالة بالمكالمة"
            return False
        with patch.object(voice_call, "speak", new=fake_speak):
            self.assertIsNone(await voice_call.deliver(CHAT, "هلا"))
        self.assertEqual(calls, [False])
        self.assertEqual(self.sent, [])

    async def test_typed_in_call_chat_gets_call_chat_text(self):
        voice_call.SPEAK_FAIL[CHAT] = "الأغاني شغالة بالمكالمة"
        with patch.object(voice_call, "speak", new=AsyncMock(return_value=False)):
            self.assertTrue(await voice_call.deliver(CHAT, "هلا والله", typed=True))
        self.assertEqual(self.client.invoke.await_args.args[0].message.text, "هلا والله")
        self.assertEqual(self.sent, [])

    async def test_talk_reply_spoken_in_voice_mode_is_not_written(self):
        msg = voice_call.CallMessage(CHAT, _user(MEMBER), "نايا كيفك")
        with patch("zina.social.ai.chat", new=AsyncMock(return_value="بخير")), \
                patch.object(voice_call, "deliver", new=AsyncMock(return_value=None)), \
                patch.object(service, "typing", new=AsyncMock()):
            self.assertFalse(await talk.reply(msg, voice="call"))
        self.assertEqual(self.sent, [])

    async def test_talk_reply_typed_still_falls_back_to_text(self):
        msg = voice_call.CallMessage(CHAT, _user(MEMBER), "نايا كيفك")
        msg.typed = True
        with patch("zina.social.ai.chat", new=AsyncMock(return_value="بخير")), \
                patch.object(voice_call, "deliver", new=AsyncMock(return_value=None)), \
                patch.object(service, "typing", new=AsyncMock()):
            self.assertTrue(await talk.reply(msg, voice="call"))
        self.assertEqual(len(self.sent), 1)

    async def test_speak_records_why_it_failed(self):
        voice_call.SESSIONS[CHAT] = SimpleNamespace(last_tts=0.0)
        try:
            with patch.object(voice_call, "CALLS", new=MagicMock()), \
                    patch.object(voice_call, "music_playing", return_value=False), \
                    patch.object(voice, "speech_for", new=AsyncMock(return_value=None)):
                voice.LAST_TTS_ERROR["reason"] = "خلص حد الصوت اليومي"
                self.assertFalse(await voice_call.speak(CHAT, "هلا"))
            self.assertEqual(voice_call.SPEAK_FAIL[CHAT], "خلص حد الصوت اليومي")
            with patch.object(voice_call, "CALLS", new=MagicMock()), \
                    patch.object(voice_call, "music_playing", return_value=True):
                self.assertFalse(await voice_call.speak(CHAT, "هلا"))
            self.assertEqual(voice_call.SPEAK_FAIL[CHAT], "الأغاني شغالة بالمكالمة")
        finally:
            voice_call.SESSIONS.pop(CHAT, None)

    async def test_status_shows_mode_and_guard(self):
        await voice_call.set_reply_mode(CHAT, voice_call.REPLY_CALL_CHAT)
        with patch.object(voice_call, "guard_on", return_value=True):
            line = await commands._call_status(CHAT)
        self.assertIn("دردشة المكالمة", line)
        self.assertIn("مراقبة السب ✅", line)

    async def test_commands_are_registered_and_known(self):
        from zina.command_locks import KNOWN_COMMANDS

        for command in commands.CALL_REPLY_COMMANDS:
            self.assertIn(command, KNOWN_COMMANDS)
            self.assertIn(command, commands.SOCIAL_COMMANDS)


if __name__ == "__main__":
    unittest.main()
