"""نايا — المرحلة 6: الصوت (بصمات بصوتها لما أحد يطلب، سماع البصمات، والمكالمة)."""
import asyncio
import base64
import io
import json
import os
import time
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
    tts._SLOW.clear()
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

        env = {"SOCIAL_TTS_ONE_VOICE": "0", "GEMINI_API_KEY": "g1", "GROQ_API_KEY": "q1"}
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

    def test_call_order_defaults_to_normal_order_and_can_be_changed(self):
        mix = {"SOCIAL_TTS_ONE_VOICE": "0"}
        self.assertEqual(tts.call_order(mix), tts.order(mix))
        self.assertEqual(tts.call_order({**mix, "SOCIAL_CALL_TTS_ORDER": "groq,gemini"}), ["groq", "gemini"])
        self.assertEqual(tts.call_order({**mix, "SOCIAL_CALL_TTS_ORDER": "x"}), tts.order(mix))

    async def test_slow_gemini_is_skipped_for_a_while(self):
        def handler(request):
            if "googleapis" in str(request.url):
                raise httpx.ReadTimeout("slow")
            return httpx.Response(200, content=_wav())
        env = {"SOCIAL_TTS_ONE_VOICE": "0", "GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "SOCIAL_GEMINI_TTS_MODELS": "m1",
               "SOCIAL_CALL_VOICE": "gemini"}
        with patch("httpx.AsyncClient", side_effect=_client_factory(handler)):
            self.assertTrue(await tts.synthesize("هلا", env, fast=True))
        self.assertEqual(tts.LAST_OK["provider"], "Groq (Orpheus)")
        self.assertTrue(any(key.startswith("gemini#1/m1") for key in tts._SLOW))     # ما ننتظره المرة الجاية
        self.assertTrue(tts._cooled("gemini#1/m1", time.monotonic()))
        token = tts._PATIENT.set(True)                  # المحاولة الثانية (مهلة أطول) تجربه عادي
        try:
            self.assertFalse(tts._cooled("gemini#1/m1", time.monotonic()))
        finally:
            tts._PATIENT.reset(token)

    async def test_patient_retry_uses_slow_gemini_and_call_order(self):
        tts._SLOW["gemini#1/m1"] = time.monotonic() + 120
        seen = []

        def handler(request):
            seen.append(str(request.url))
            data = base64.b64encode(_wav()).decode()
            return httpx.Response(200, json={"steps": [{"content": [{"type": "audio", "data": data}]}]})
        env = {"GEMINI_API_KEY": "g", "SOCIAL_GEMINI_TTS_MODELS": "m1"}
        with patch("httpx.AsyncClient", side_effect=_client_factory(handler)):
            wav = await tts.synthesize("هلا", env, timeout=tts.PATIENT_TIMEOUT, patient=True)
        self.assertEqual(wav[:4], b"RIFF")
        self.assertTrue(seen and "googleapis" in seen[0])

    async def test_call_does_not_wait_for_slow_gemini(self):
        """بالمكالمة: Gemini تأخر ← Groq يبدأ معه وناخذ اللي يخلص أول (ما ننتظر مهلة Gemini كاملة)."""
        started = []

        async def slow_gemini(client, text, env):
            started.append("gemini")
            await asyncio.sleep(5)
            return _wav()

        async def quick_groq(client, text, env):
            started.append("groq")
            return _wav(0.7)

        env = {"SOCIAL_TTS_ONE_VOICE": "0", "GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "SOCIAL_CALL_VOICE": "gemini"}
        with patch.object(tts, "_gemini_call", new=slow_gemini), patch.object(tts, "_groq", new=quick_groq), \
                patch.object(tts, "CALL_HEDGE_AFTER", 0.05):
            begin = asyncio.get_running_loop().time()
            audio = await tts.synthesize("هلا", env, fast=True)
            took = asyncio.get_running_loop().time() - begin
        self.assertEqual(started, ["gemini", "groq"])
        self.assertAlmostEqual(tts.wav_seconds(audio), 0.7, places=2)
        self.assertLess(took, 1.0)

    async def test_voice_providers_reuse_one_open_connection(self):
        """اتصال واحد مفتوح لمزودين الصوت بدل اتصال جديد (TLS) مع كل رد — وكل طلب بمهلته."""
        clients, timeouts = [], []

        async def groq(client, text, env):
            clients.append(client._client)
            timeouts.append(client._timeout)
            return _wav(0.5)

        env = {"GROQ_API_KEY": "q", "SOCIAL_TTS_ORDER": "groq"}
        tts._CLIENTS.clear()
        with patch.object(tts, "_groq", new=groq), patch.object(tts, "order", return_value=["groq"]):
            await tts.synthesize("هلا", env, fast=True)
            await tts.synthesize("هلا مرة ثانية", env)
        self.assertIs(clients[0], clients[1])
        self.assertEqual(timeouts, [tts.CALL_REQUEST_TIMEOUT, 40.0])   # R52: الطلب ما ينقطع بعد 5 ثواني
        await clients[0].aclose()
        tts._CLIENTS.clear()

    async def test_call_uses_gemini_when_it_is_quick_and_falls_through_failures(self):
        calls = []

        async def gemini(client, text, env):
            calls.append("gemini")
            return _wav()

        async def groq(client, text, env):
            calls.append("groq")
            return _wav(0.7)

        async def broken(client, text, env):
            calls.append("broken")
            return None

        env = {"SOCIAL_TTS_ONE_VOICE": "0", "GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "SOCIAL_CALL_VOICE": "gemini"}
        with patch.object(tts, "_gemini_call", new=gemini), patch.object(tts, "_groq", new=groq):
            self.assertAlmostEqual(tts.wav_seconds(await tts.synthesize("هلا", env, fast=True)), 0.5, places=2)
        self.assertEqual(calls, ["gemini"])                                  # Gemini أسرع: Groq ما اشتغل
        calls.clear()
        with patch.object(tts, "_gemini_call", new=broken), patch.object(tts, "_groq", new=groq):
            self.assertAlmostEqual(tts.wav_seconds(await tts.synthesize("هلا", env, fast=True)), 0.7, places=2)
        self.assertEqual(calls, ["broken", "groq"])
        with patch.object(tts, "_gemini_call", new=broken), patch.object(tts, "_groq", new=broken):
            with self.assertRaises(tts.TTSUnavailable):
                await tts.synthesize("هلا", env, fast=True)

    def test_transcript_junk_is_dropped_real_speech_kept(self):
        for junk in ("اشتركوا في القناة", "ترجمة نانسي قنقر", "شكرا للمشاهدة", "[موسيقى]", "♪♪", "  ", voice.STT_PROMPT):
            self.assertEqual(voice.clean_transcript(junk), "", junk)
        for real in ("نايا كيف حالش", "كيف حالش؟", "السلام عليكم يا نايا", "اشترك بالمسابقة يا نايا", "شكرا يا نايا"):
            self.assertEqual(voice.clean_transcript(real), real)

    async def test_transcribe_uses_accurate_model_and_dialect_hint(self):
        from zina import ai_pool

        with patch.object(voice, "_groq_stt", return_value=True), patch.object(voice, "_gemini_stt", return_value=False), \
                patch.object(ai_pool.POOL, "transcribe", new=AsyncMock(return_value=" نايا  كيف حالش ")) as tr:
            self.assertEqual(await voice.transcribe(b"wav"), "نايا كيف حالش")
            self.assertEqual(tr.await_args.kwargs["prefer"], ["whisper-large-v3"])
            self.assertIn("نايا", tr.await_args.kwargs["prompt"])
            with patch.dict(os.environ, {"SOCIAL_STT_MODEL": "whisper-large-v3-turbo"}):
                await voice.transcribe(b"wav")
            self.assertEqual(tr.await_args.kwargs["prefer"], ["whisper-large-v3-turbo"])

    async def test_pool_tries_preferred_stt_model_first(self):
        from zina import ai_pool

        pool = ai_pool.Pool(providers=[ai_pool.Provider("groq#1", "https://x", "k"),
                                       ai_pool.Provider("groq#2", "https://x", "k2")],
                            models=["m"], stt_models=["whisper-large-v3-turbo", "whisper-large-v3"])
        tried = []

        async def post(provider, path, timeout, data=None, files=None):
            tried.append(data["model"])
            return httpx.Response(200, json={"text": "هلا"})
        with patch.object(pool, "_post", new=post):
            self.assertEqual(await pool.transcribe(b"wav", prefer=["whisper-large-v3"]), "هلا")
            self.assertEqual(tried, ["whisper-large-v3"])
            tried.clear()
            await pool.transcribe(b"wav")                       # زينا (بدون تفضيل) ما تغير
            self.assertEqual(tried, ["whisper-large-v3-turbo"])

    async def test_order_can_be_changed(self):
        self.assertEqual(tts.order({"SOCIAL_TTS_ORDER": "groq"}), ["groq"])
        self.assertEqual(tts.order({"SOCIAL_TTS_ONE_VOICE": "0"}), ["gemini", "groq"])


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

    async def test_help_question_gets_a_full_answer(self):
        """«مين هو المتنبي؟» ← جواب كامل (حد أطول من السوالف) ومش جملتين ويقطع."""
        answer = ("المتنبي شاعر عربي كبير من القرن العاشر، اسمه أحمد بن الحسين وولد بالكوفة. "
                  "اشتهر بالحكمة والفخر ومدح سيف الدولة الحمداني، وشعره لليوم ينحفظ ويتردد. "
                  "ومات مقتول سنة 965 وهو راجع من فارس مع ابنه وغلمانه قرب دير العاقول. "
                  "وأشهر بيت له: الخيل والليل والبيداء تعرفني، والسيف والرمح والقرطاس والقلم. "
                  "ولو تشتي تقرا له ابدأ بقصائده في سيف الدولة لأنها أحلى شي كتبه.")
        chat = AsyncMock(return_value=answer)
        with patch("zina.social.ai.chat", new=chat):
            ok = await talk.reply(_msg("نايا مين هو المتنبي؟"))
        self.assertTrue(ok)
        self.assertEqual(chat.await_args.kwargs.get("max_tokens"), style.HELP_MAX_TOKENS)
        sent = self.send.await_args.args[1]
        self.assertGreater(len(sent), 320)                               # ما انقص على حد السوالف
        self.assertIn("الخيل والليل", sent)
        self.assertIn("المساعدة", chat.await_args.args[0][0]["content"])  # قاعدة المساعدة بالبرومبت

    async def test_small_talk_keeps_the_short_limit(self):
        chat = AsyncMock(return_value="تمام")
        with patch("zina.social.ai.chat", new=chat):
            await talk.reply(_msg("نايا هههه"))
        self.assertNotIn("max_tokens", chat.await_args.kwargs)

    async def test_voice_note_question_gets_full_spoken_answer_hint(self):
        chat = AsyncMock(return_value="هو شاعر كبير")
        with patch("zina.social.ai.chat", new=chat), \
                patch.object(voice, "send_voice_reply", new=AsyncMock(return_value=77)):
            await talk.reply(_msg("نايا مين هو المتنبي"), voice="note")
        self.assertIn("سؤال يحتاج جواب", chat.await_args.args[0][-1]["content"])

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

    async def test_call_reply_does_not_wait_for_text_replies(self):
        """رد المكالمة ما ينتظر ردود الكتابة اللي قبله (كان يتأخر لين يجي كلام ثاني)."""
        speak = AsyncMock(return_value=True)
        talk._QUEUE[CHAT] = [10**9]                                    # رد كتابة عالق قبله
        msg = voice_call.CallMessage(CHAT, SimpleNamespace(id=MEMBER, is_bot=False, first_name="علي"), "نايا السلام")
        with patch("zina.social.ai.chat", new=AsyncMock(return_value="وعليكم السلام")) as chat, \
                patch.object(voice_call, "speak", new=speak):
            ok = await asyncio.wait_for(talk.reply(msg, voice="call"), 2)
        self.assertTrue(ok)
        self.assertEqual(talk._QUEUE[CHAT], [10**9])                   # ما دخل طابور الكتابة
        self.assertIn("ai", talk.CALL_TIMING)
        self.assertIn("ردي عليهم كلهم برد واحد", chat.await_args.args[0][-1]["content"])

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

    async def test_voice_note_is_transcribed_and_answered_with_voice(self):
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
        self.assertEqual(reply.await_args.kwargs["voice"], "note")       # كلمها ببصمة ← ترد ببصمة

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

        with patch.dict(os.environ, {"SOCIAL_STT_DAILY_LIMIT": "1"}), patch.object(voice, "_groq_stt", return_value=True), \
                patch.object(voice, "_gemini_stt", return_value=False), \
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

    # ─── «صوت+ الكلام»: تقوله حرفياً ───
    def test_say_text_parsing(self):
        self.assertEqual(commands.say_text("صوت+ هلا والله بالجميع"), "هلا والله بالجميع")
        self.assertEqual(commands.say_text("صوت + هلا"), "هلا")
        self.assertEqual(commands.say_text("صوت+هلا"), "هلا")
        self.assertEqual(commands.say_text("نايا صوت+ صباح الخير"), "صباح الخير")
        self.assertEqual(commands.say_text("يا نايا، صوت+ صباح الخير"), "صباح الخير")
        self.assertEqual(commands.say_text(".صوت+ هلا"), "هلا")
        self.assertEqual(commands.say_text("صوت+"), "")
        for text in ("صوتي له", "صوت حلو", "نايا قولي بصوتك هلا", "", None):
            self.assertIsNone(commands.say_text(text), text)

    def test_say_with_her_name_works_without_plus(self):
        """اللي صار: «نايا صوت ...» (بدون +) راح للذكاء وردت كتابة."""
        said = "نايا صوت كيف حالك يا صاحب مؤسسة بن عبادي للسموم عساك طيب،\n\nكيف الشغل معاك"
        self.assertEqual(commands.say_text(said),
                         "كيف حالك يا صاحب مؤسسة بن عبادي للسموم عساك طيب، كيف الشغل معاك")
        self.assertEqual(commands.say_text("يا نايا، صوت: هلا والله"), "هلا والله")
        self.assertEqual(commands.say_text("نايا صوت، هلا"), "هلا")
        self.assertEqual(commands.say_text("نايا صوت"), "")                  # بالرد على رسالة تقرأها
        for text in ("نايا صوتك حلو", "نايا صوتي", "صوت هلا", "صوت الاغنية عالي", "اضف صوت هلا", "نايا كيفك"):
            self.assertIsNone(commands.say_text(text), text)

    async def test_say_with_name_sends_voice_not_text(self):
        commands._SAY_LAST.clear()
        message = _msg("نايا صوت كيف حالك عساك طيب")
        self.assertTrue(await commands.SayCommand()(message))
        with patch.object(voice, "send_voice_reply", new=AsyncMock(return_value=90)) as send_voice, \
                patch.object(talk.ai, "chat", new=AsyncMock()) as ai_chat:
            await commands.say_command(message)
        send_voice.assert_awaited_once_with(CHAT, "كيف حالك عساك طيب", reply_to=9, calm=True)
        ai_chat.assert_not_awaited()
        self.send.assert_not_awaited()

    async def test_say_command_speaks_exact_words_without_ai(self):
        commands._SAY_LAST.clear()
        message = _msg("صوت+ هلا والله بالجميع، كيفكم اليوم؟")
        self.assertTrue(await commands.SayCommand()(message))
        with patch.object(voice, "send_voice_reply", new=AsyncMock(return_value=90)) as send_voice, \
                patch.object(talk.ai, "chat", new=AsyncMock()) as ai_chat:
            await commands.say_command(message)
        send_voice.assert_awaited_once_with(CHAT, "هلا والله بالجميع، كيفكم اليوم؟", reply_to=9, calm=True)
        ai_chat.assert_not_awaited()                                    # بدون ذكاء
        self.send.assert_not_awaited()

    async def test_say_command_reads_replied_message(self):
        commands._SAY_LAST.clear()
        replied = SimpleNamespace(text="مبروك يا عروسة 🎉", caption=None)
        message = _msg("صوت+", reply_to=replied)
        with patch.object(voice, "send_voice_reply", new=AsyncMock(return_value=90)) as send_voice:
            await commands.say_command(message)
        self.assertEqual(send_voice.await_args.args[1], "مبروك يا عروسة")

    async def test_say_command_refuses_only_insults_and_limits(self):
        commands._SAY_LAST.clear()
        from zina.social import tts as _tts

        _tts.LAST_QUOTA.update(kind="", until=0.0)                   # (اختبارات ثانية تخلّي «خلص الرصيد» محفوظ)
        with patch.object(voice, "send_voice_reply", new=AsyncMock(return_value=90)) as send_voice:
            await commands.say_command(_msg("صوت+ انت حمار"))
            self.assertIn("سب", self.send.await_args.args[1])
            await commands.say_command(_msg("صوت+ " + "كلام " * 120))
            self.assertIn("طويل", self.send.await_args.args[1])
            await commands.say_command(_msg("صوت+ 🎉🎉"))
            self.assertIn("اكتب الكلام", self.send.await_args.args[1])
            send_voice.assert_not_awaited()
            await commands.say_command(_msg("صوت+ هلا"))
            await commands.say_command(_msg("صوت+ هلا مرة ثانية"))          # نفس العضو بسرعة: تتجاهل
            await commands.say_command(_msg("صوت+ هلا", user_id=MEMBER + 1))
        self.assertEqual(send_voice.await_count, 2)
        with patch.object(voice, "send_voice_reply", new=AsyncMock(return_value=None)):
            await commands.say_command(_msg("صوت+ هلا", user_id=MEMBER + 2))
        self.assertIn("ما قدرت أسجل", self.send.await_args.args[1])

    async def test_say_command_only_where_naya_and_voice_are_on(self):
        self.assertTrue(await commands.SayCommand()(_msg("صوت+ هلا")))
        with patch.dict(os.environ, {"SOCIAL_VOICE": "0"}):
            self.assertFalse(await commands.SayCommand()(_msg("صوت+ هلا")))
        settings.ENABLED.clear()
        self.assertFalse(await commands.SayCommand()(_msg("صوت+ هلا")))  # نايا مو مفعّلة: يكمل لزينا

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


# المكالمة: اختبارات المكالمة (بعد مراجعة المرحلة 6) في tests/test_social_call.py


if __name__ == "__main__":
    unittest.main()
