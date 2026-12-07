"""نايا — المرحلة 6: الصوت (بصمات بصوتها لما أحد يطلب، سماع البصمات، والمكالمة)."""
import asyncio
import base64
import io
import json
import os
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

import zina.db as zina_db
from zina.social import commands, context, service, settings, style, talk, tts, voice, voice_call

CHAT = -100777
MEMBER = 66
NAYA = 7000


def _wav(seconds=0.5, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x10\x00" * int(rate * seconds))
    return out.getvalue()


def _client_factory(handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)
    return factory


def _reset_tts():
    tts._USAGE.update(day="", count=0)
    tts._COOLED.clear()
    tts.LAST_OK["provider"] = ""


# ═══════════════════════════ تجهيز النص والصوت ═══════════════════════════
class TextAndAudioTests(unittest.TestCase):
    def test_speakable_strips_emoji_links_and_symbols(self):
        out = tts.speakable("هلا والله 😂🌚 شوف https://x.com/a و @someone **مرة**")
        self.assertNotIn("😂", out)
        self.assertNotIn("http", out)
        self.assertNotIn("@", out)
        self.assertNotIn("*", out)
        self.assertIn("هلا والله", out)

    def test_speakable_cuts_long_text_at_sentence(self):
        text = ("جملة طويلة شوية عشان نجرب. " * 40).strip()
        out = tts.speakable(text)
        self.assertLessEqual(len(out), tts.MAX_TEXT)
        self.assertTrue(out.endswith("."))

    def test_split_for_groq_respects_200_chars_and_two_parts(self):
        text = "كلام عادي، " * 60
        parts = tts.split_for_groq(text)
        self.assertLessEqual(len(parts), tts.GROQ_MAX_PARTS)
        self.assertTrue(all(len(p) <= tts.GROQ_MAX_CHARS for p in parts))
        self.assertEqual(tts.split_for_groq("قصير"), ["قصير"])

    def test_find_audio_in_interactions_response(self):
        payload = {"steps": [{"content": [{"type": "text", "text": "x"},
                                          {"type": "audio", "data": base64.b64encode(b"RIFFabc").decode()}]}]}
        self.assertEqual(tts.find_audio(payload), b"RIFFabc")
        self.assertIsNone(tts.find_audio({"steps": []}))

    def test_raw_pcm_is_wrapped_as_wav_and_wavs_join(self):
        wav = tts._as_wav(b"\x00\x00" * 24000)
        self.assertEqual(wav[:4], b"RIFF")
        self.assertAlmostEqual(tts.wav_seconds(wav), 1.0, places=2)
        joined = tts.join_wavs([_wav(0.5), _wav(0.25)])
        self.assertAlmostEqual(tts.wav_seconds(joined), 0.75, places=2)

    def test_wants_voice_only_on_explicit_request(self):
        for text in ("نايا قولي بصوتك وش رايك", "نايا فويس", "نايا ابعثي بصمة", "نايا رسالة صوتية لو سمحتي"):
            self.assertTrue(voice.wants_voice(text), text)
        for text in ("نايا كيفك", "نايا وش رايك بالقات", "", None):
            self.assertFalse(voice.wants_voice(text), text)

    def test_name_variants_cover_whisper_spellings(self):
        self.assertEqual(set(voice.name_variants()), {"نايا", "نايه", "ناية"})


# ═══════════════════════════ مزودين الصوت ═══════════════════════════
class SynthesizeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_tts()

    async def test_gemini_first_with_voice_and_style(self):
        seen = []

        def handler(request):
            seen.append(request)
            body = json.loads(request.content)
            self.assertEqual(body["model"], "gemini-3.8-flash-lite-tts")
            self.assertEqual(body["generation_config"]["speech_config"], [{"voice": "Leda"}])
            self.assertEqual(body["input"][0]["content"][0]["annotations"][0]["type"], "speech_metadata")
            data = base64.b64encode(_wav()).decode()
            return httpx.Response(200, json={"steps": [{"content": [{"type": "audio", "data": data}]}]})

        env = {"GEMINI_API_KEY": "g1", "GROQ_API_KEY": "q1"}
        with patch.object(tts.httpx, "AsyncClient", _client_factory(handler)):
            wav = await tts.synthesize("هلا والله 😂", env)
        self.assertEqual(wav[:4], b"RIFF")
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].headers["x-goog-api-key"], "g1")
        self.assertIn("Gemini", tts.LAST_OK["provider"])
        self.assertEqual(tts.used_today(), 1)

    async def test_falls_back_to_groq_when_gemini_limited(self):
        calls = []

        def handler(request):
            calls.append(str(request.url))
            if "generativelanguage" in str(request.url):
                return httpx.Response(429, json={"error": "quota"})
            body = json.loads(request.content)
            self.assertEqual(body["model"], tts.GROQ_MODEL)
            self.assertEqual(body["voice"], "noura")
            self.assertLessEqual(len(body["input"]), 200)
            return httpx.Response(200, content=_wav(0.3))

        env = {"GEMINI_API_KEY": "g1", "GROQ_API_KEY": "q1"}
        with patch.object(tts.httpx, "AsyncClient", _client_factory(handler)):
            wav = await tts.synthesize("كلام نايا " * 30, env)
        self.assertGreater(tts.wav_seconds(wav), 0.5)              # جزئين انلصقوا
        self.assertEqual(tts.LAST_OK["provider"], "Groq (Orpheus)")
        self.assertTrue(any("groq" in url for url in calls))
        # Gemini مبرّد الحين: الطلب الجاي يروح Groq على طول
        calls.clear()
        with patch.object(tts.httpx, "AsyncClient", _client_factory(handler)):
            await tts.synthesize("ثاني", env)
        self.assertFalse(any("generativelanguage" in url for url in calls))

    async def test_daily_limit_and_no_keys(self):
        with patch.dict(os.environ, {"SOCIAL_TTS_DAILY_LIMIT": "0"}):
            with self.assertRaises(tts.TTSUnavailable):
                await tts.synthesize("هلا", {"GEMINI_API_KEY": "g1"})
        with self.assertRaises(tts.TTSUnavailable):
            await tts.synthesize("هلا", {})
        self.assertFalse(tts.configured({}))
        self.assertTrue(tts.configured({"GROQ_API_KEY": "q"}))

    async def test_order_can_be_changed(self):
        self.assertEqual(tts.order({"SOCIAL_TTS_ORDER": "groq"}), ["groq"])
        self.assertEqual(tts.order({}), ["gemini", "groq"])


# ═══════════════════════════ الرد بالصوت ═══════════════════════════
def _msg(text, user_id=MEMBER, message_id=9, reply_to=None, voice_obj=None, caption=None):
    return SimpleNamespace(text=text, caption=caption, message_id=message_id, voice=voice_obj,
                           chat=SimpleNamespace(id=CHAT, type="supergroup"), reply_to_message=reply_to,
                           entities=None, bot=MagicMock(),
                           from_user=SimpleNamespace(id=user_id, is_bot=False, first_name="علي", full_name="علي"))


class VoiceTalkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"),
                                    "SOCIAL_HUMAN_DELAY": "0"}),
            patch.object(service, "READY", True), patch.object(service, "ME_ID", NAYA),
            patch.object(service, "typing", new=AsyncMock()),
            patch.object(talk, "_sleep", new=AsyncMock()),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        for store in (talk._LAST_USER, talk._HOURLY, talk._LAST_FALLBACK, style._FLIRT_LOG, context._BUFFERS,
                      talk._QUEUE):
            store.clear()
        talk._BUSY.clear()
        settings.ENABLED.clear()
        await settings.set_enabled(CHAT, True, 1)
        self.send = AsyncMock(return_value=55)
        self.send_patch = patch.object(service, "send", new=self.send)
        self.send_patch.start()
        voice_call.SESSIONS.clear()
        voice._STT_USAGE.update(day="", count=0)

    async def asyncTearDown(self):
        self.send_patch.stop()
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()
        voice_call.SESSIONS.clear()

    async def test_voice_note_reply_when_asked(self):
        chat = AsyncMock(return_value="هلا والله، القات زين بس باعتدال 🌚")
        send_voice = AsyncMock(return_value=77)
        with patch("zina.social.ai.chat", new=chat), patch.object(voice, "send_voice_reply", new=send_voice):
            ok = await talk.reply(_msg("نايا قولي بصوتك وش رايك بالقات"), voice="note")
        self.assertTrue(ok)
        send_voice.assert_awaited_once()
        self.assertEqual(send_voice.await_args.kwargs["reply_to"], 9)
        self.send.assert_not_awaited()                                   # ما انكتب نص
        self.assertIn("بصمة صوتية", chat.await_args.args[0][-1]["content"])
        service.typing.assert_any_await(CHAT, "record")                 # «تسجل صوت...»

    async def test_voice_failure_falls_back_to_text(self):
        with patch("zina.social.ai.chat", new=AsyncMock(return_value="تمام")), \
                patch.object(voice, "send_voice_reply", new=AsyncMock(return_value=None)):
            ok = await talk.reply(_msg("نايا فويس"), voice="note")
        self.assertTrue(ok)
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.kwargs["reply_to"], 9)

    async def test_normal_reply_unchanged_without_voice(self):
        with patch("zina.social.ai.chat", new=AsyncMock(return_value="تمام")) as chat, \
                patch.object(voice, "send_voice_reply", new=AsyncMock()) as send_voice:
            await talk.reply(_msg("نايا كيفك"))
        send_voice.assert_not_awaited()
        self.send.assert_awaited_once()
        self.assertNotIn("بصمة صوتية", chat.await_args.args[0][-1]["content"])
        service.typing.assert_awaited_with(CHAT)

    async def test_call_reply_speaks_in_call(self):
        speak = AsyncMock(return_value=True)
        msg = voice_call.CallMessage(CHAT, SimpleNamespace(id=MEMBER, is_bot=False, first_name="علي"), "نايا كيفك")
        with patch("zina.social.ai.chat", new=AsyncMock(return_value="بخير")), \
                patch.object(voice_call, "speak", new=speak):
            ok = await talk.reply(msg, voice="call")
        self.assertTrue(ok)
        speak.assert_awaited_once()
        self.send.assert_not_awaited()
        service.typing.assert_not_awaited()                              # بالمكالمة ما فيه «يكتب»

    # ─── البصمات اللي توصلها ───
    def _voice_msg(self, to_naya=True, duration=5, caption=None):
        reply = SimpleNamespace(from_user=SimpleNamespace(id=NAYA if to_naya else 5)) if to_naya is not None else None
        return _msg(None, reply_to=reply, voice_obj=SimpleNamespace(file_id="f1", duration=duration), caption=caption)

    async def test_is_voice_for_naya_conditions(self):
        self.assertTrue(voice.is_voice_for_naya(self._voice_msg()))
        self.assertFalse(voice.is_voice_for_naya(self._voice_msg(to_naya=False)))
        self.assertFalse(voice.is_voice_for_naya(self._voice_msg(duration=200)))
        self.assertTrue(voice.is_voice_for_naya(self._voice_msg(to_naya=None, caption="نايا اسمعي")))
        with patch.dict(os.environ, {"SOCIAL_VOICE": "0"}):
            self.assertFalse(voice.is_voice_for_naya(self._voice_msg()))
        settings.ENABLED.clear()
        self.assertFalse(voice.is_voice_for_naya(self._voice_msg()))

    async def test_voice_note_is_transcribed_and_answered_in_text(self):
        reply = AsyncMock(return_value=True)
        with patch.object(voice, "stt_ready", return_value=True), \
                patch.object(voice, "_download", new=AsyncMock(return_value=b"OggS...")), \
                patch.object(tts, "ffmpeg_ready", return_value=False), \
                patch.object(voice, "transcribe", new=AsyncMock(return_value=" نايا  كيفك اليوم ")), \
                patch.object(talk, "reply", new=reply):
            self.assertTrue(await voice.handle_voice_note(self._voice_msg()))
        proxy = reply.await_args.args[0]
        self.assertEqual(proxy.text, "نايا كيفك اليوم")
        self.assertEqual(proxy.message_id, 9)                            # تقتبس البصمة نفسها
        self.assertEqual(reply.await_args.kwargs["voice"], "")           # كتابة

    async def test_voice_note_asking_for_voice_gets_voice(self):
        reply = AsyncMock(return_value=True)
        with patch.object(voice, "stt_ready", return_value=True), \
                patch.object(voice, "_download", new=AsyncMock(return_value=b"OggS")), \
                patch.object(tts, "ffmpeg_ready", return_value=False), \
                patch.object(voice, "transcribe", new=AsyncMock(return_value="ردي علي بصوتك")), \
                patch.object(talk, "reply", new=reply):
            await voice.handle_voice_note(self._voice_msg())
        self.assertEqual(reply.await_args.kwargs["voice"], "note")

    async def test_voice_note_ignored_when_voice_locked(self):
        await zina_db.execute("INSERT INTO content_locks (chat_id, content_type, enabled) VALUES (?, 'voice', 1)",
                              (CHAT,))
        download = AsyncMock(return_value=b"x")
        with patch.object(voice, "stt_ready", return_value=True), patch.object(voice, "_download", new=download):
            self.assertFalse(await voice.handle_voice_note(self._voice_msg()))
        download.assert_not_awaited()

    async def test_stt_daily_limit(self):
        from zina import ai_pool

        with patch.dict(os.environ, {"SOCIAL_STT_DAILY_LIMIT": "1"}), patch.object(voice, "stt_ready", return_value=True), \
                patch.object(ai_pool.POOL, "transcribe", new=AsyncMock(return_value="هلا")) as tr:
            self.assertEqual(await voice.transcribe(b"wav"), "هلا")
            self.assertEqual(await voice.transcribe(b"wav"), "")
        self.assertEqual(tr.await_count, 1)

    # ─── التوجيه بأوامر نايا ───
    async def test_addressed_routes_voice_and_call_commands(self):
        with patch.object(talk, "spawn_reply") as spawn, \
                patch.object(voice_call, "handle_command", new=AsyncMock(return_value=False)):
            await commands.addressed(_msg("نايا قولي بصوتك نكتة"))
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.kwargs.get("voice"), "note")
            spawn.reset_mock()
            await commands.addressed(_msg("نايا كيفك"))
            self.assertEqual(spawn.call_args.kwargs, {})
        with patch.object(talk, "spawn_reply") as spawn, \
                patch.object(voice_call, "handle_command", new=AsyncMock(return_value=True)):
            await commands.addressed(_msg("نايا تعالي المكالمة"))
            spawn.assert_not_called()
        with patch.dict(os.environ, {"SOCIAL_VOICE": "0"}), patch.object(talk, "spawn_reply") as spawn:
            await commands.addressed(_msg("نايا قولي بصوتك"))
            self.assertEqual(spawn.call_args.kwargs, {})              # الصوت موقف: رد عادي

    async def test_send_voice_uses_naya_account_and_limits(self):
        client = MagicMock()
        client.send_voice = AsyncMock(return_value=SimpleNamespace(id=88))
        with patch.object(service, "CLIENT", client), patch.object(service, "PAUSED_UNTIL", 0.0):
            mid = await service.send_voice(CHAT, b"OggS", duration=3, reply_to=9, transcript="هلا")
        self.assertEqual(mid, 88)
        args, kwargs = client.send_voice.await_args
        self.assertEqual(args[0], CHAT)
        self.assertEqual(args[1].name, "naya.ogg")
        self.assertEqual(kwargs["reply_to_message_id"], 9)
        self.assertTrue(any(line.text == "هلا" and line.is_naya for line in context.recent(CHAT)))


# ═══════════════════════════ المكالمة ═══════════════════════════
class CallCommandTests(unittest.TestCase):
    def setUp(self):
        voice_call.SESSIONS.clear()

    def tearDown(self):
        voice_call.SESSIONS.clear()

    def test_join_and_leave_phrases(self):
        for text in ("نايا تعالي المكالمة", "يا نايا ادخلي الكول", "نايا اطلعي على المكالمة", "نايا خشي المكالمه"):
            self.assertEqual(voice_call.command_of(CHAT, text), "join", text)
        for text in ("نايا اطلعي من المكالمة", "نايا اخرجي من الكول"):
            self.assertEqual(voice_call.command_of(CHAT, text), "leave", text)
        for text in ("نايا وش رايك بالمكالمة امس", "نايا كيفك", "نايا اطلعي", "نايا"):
            self.assertEqual(voice_call.command_of(CHAT, text), "", text)

    def test_short_leave_only_when_in_call(self):
        voice_call.SESSIONS[CHAT] = voice_call.Session(chat_id=CHAT, joined_at=0, last_addressed=0)
        self.assertEqual(voice_call.command_of(CHAT, "نايا اطلعي"), "leave")
        self.assertEqual(voice_call.command_of(CHAT, "نايا روحي من هنا"), "leave")

    def test_addressed_text_in_speech(self):
        self.assertEqual(voice_call.addressed_text("نايا، كيفك؟"), "نايا، كيفك؟")
        self.assertTrue(voice_call.addressed_text("يا نايه وش رايك"))
        self.assertTrue(voice_call.addressed_text("هلا ناية"))
        self.assertTrue(voice_call.addressed_text("يانايا تعالي"))
        self.assertEqual(voice_call.addressed_text("كنت مع نايا امس"), "")
        self.assertEqual(voice_call.addressed_text("وش السالفة يا جماعة"), "")
        self.assertEqual(voice_call.addressed_text(""), "")

    def test_feed_frame_makes_segments(self):
        session = voice_call.Session(chat_id=CHAT, joined_at=0, last_addressed=0)
        loud = (b"\x00\x10" * 480)          # مستوى عالي
        quiet = b"\x00\x00" * 480
        t = 0.0
        for _ in range(60):
            voice_call.feed_frame(session, 5, loud, t)
            t += 0.02
        voice_call.feed_frame(session, 5, quiet, t + voice_call.SILENCE_GAP + 0.1)
        self.assertEqual(session.queue.qsize(), 1)
        voice_call.feed_frame(session, 6, quiet, t)          # سكوت بس: ما يبدأ مقطع
        self.assertNotIn(6, session.buffers)

    def test_stt_per_minute_cap(self):
        session = voice_call.Session(chat_id=CHAT, joined_at=0, last_addressed=0)
        allowed = [voice_call._stt_allowed(session, 100.0) for _ in range(voice_call.MAX_STT_PER_MINUTE + 3)]
        self.assertEqual(sum(allowed), voice_call.MAX_STT_PER_MINUTE)
        self.assertTrue(voice_call._stt_allowed(session, 200.0))


class CallFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        voice_call.SESSIONS.clear()
        voice_call._LEFT_AT.clear()
        settings.ENABLED.clear()
        settings.ENABLED.add(CHAT)
        self.events = []
        self.calls = MagicMock()
        self.calls.record = AsyncMock(side_effect=lambda *a, **k: self.events.append("record"))
        self.calls.leave_call = AsyncMock()
        self.calls.play = AsyncMock()

        async def fake_send(chat_id, text, reply_to=None):
            self.events.append(("send", text))
            return 1
        self.patches = [
            patch.object(service, "READY", True), patch.object(service, "ME_ID", NAYA),
            patch.object(service, "send", new=fake_send),
            patch.object(voice, "stt_ready", return_value=True),
            patch.object(voice_call, "_has_call", new=AsyncMock(return_value=True)),
            patch.object(voice_call, "_ensure_calls", new=AsyncMock(return_value=self.calls)),
            patch.object(voice_call, "CALLS", self.calls),
            patch.object(voice_call, "music_playing", return_value=False),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for chat_id in list(voice_call.SESSIONS):
            for task in voice_call.SESSIONS[chat_id].tasks:
                task.cancel()
        voice_call.SESSIONS.clear()
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()

    async def test_join_announces_before_listening(self):
        self.assertEqual(await voice_call.join(CHAT), "")
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.assertEqual(self.events[0][0], "send")
        self.assertIn("أسمعكم", self.events[0][1])
        self.assertEqual(self.events[1], "record")                    # السماع بعد الإعلان
        self.assertEqual(len(voice_call.SESSIONS[CHAT].tasks), 2)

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
        self.assertIn(("send", "طلعت"), self.events)
        self.assertIn("دقيقة", await voice_call.join(CHAT))

    async def test_leaves_when_music_starts(self):
        playing = {"on": False}
        with patch.object(voice_call, "WATCH_EVERY", 0.01), \
                patch.object(voice_call, "music_playing", side_effect=lambda chat_id: playing["on"]):
            await voice_call.join(CHAT)
            playing["on"] = True
            for _ in range(50):
                await asyncio.sleep(0.01)
                if CHAT not in voice_call.SESSIONS:
                    break
        self.assertNotIn(CHAT, voice_call.SESSIONS)
        self.assertTrue(any(isinstance(e, tuple) and "الأغاني" in e[1] for e in self.events))

    async def test_leaves_when_idle(self):
        with patch.object(voice_call, "WATCH_EVERY", 0.01), patch.object(voice_call, "idle_seconds", return_value=0.0):
            await voice_call.join(CHAT)
            for _ in range(50):
                await asyncio.sleep(0.01)
                if CHAT not in voice_call.SESSIONS:
                    break
        self.assertNotIn(CHAT, voice_call.SESSIONS)

    async def test_worker_replies_only_when_named(self):
        reply = AsyncMock(return_value=True)
        texts = iter(["وش السالفة يا جماعة", "نايا كيفك"])
        user = SimpleNamespace(id=MEMBER, is_bot=False, first_name="علي")
        with patch.object(voice, "transcribe", new=AsyncMock(side_effect=lambda *a, **k: next(texts))), \
                patch.object(voice_call, "user_for_ssrc", new=AsyncMock(return_value=user)), \
                patch.object(talk, "reply", new=reply):
            await voice_call.join(CHAT)
            session = voice_call.SESSIONS[CHAT]
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            session.queue.put_nowait((5, b"\x00\x00" * 100))
            for _ in range(50):
                await asyncio.sleep(0.01)
                if reply.await_count:
                    break
        reply.assert_awaited_once()
        message = reply.await_args.args[0]
        self.assertEqual(message.text, "نايا كيفك")
        self.assertEqual(message.from_user.id, MEMBER)
        self.assertEqual(reply.await_args.kwargs["voice"], "call")

    async def test_handle_command_join_and_leave(self):
        self.assertTrue(await voice_call.handle_command(_msg("نايا تعالي المكالمة")))
        self.assertIn(CHAT, voice_call.SESSIONS)
        self.assertTrue(await voice_call.handle_command(_msg("نايا اطلعي من المكالمة")))
        self.assertNotIn(CHAT, voice_call.SESSIONS)
        self.assertFalse(await voice_call.handle_command(_msg("نايا كيفك")))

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


if __name__ == "__main__":
    unittest.main()
