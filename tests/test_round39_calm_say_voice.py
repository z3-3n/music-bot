"""الجولة 39: «نايا صوت / صوت+» ← بصوت هادي وبالهداوة (أسلوب ناعم + أبطأ 10% بنفس طبقة الصوت)."""
import unittest
from unittest.mock import AsyncMock, patch

from zina.social import service, tts, voice


class CalmVoiceTests(unittest.IsolatedAsyncioTestCase):
    def test_gemini_style_is_calm_only_for_say(self):
        token = tts._CALM.set(True)
        try:
            self.assertTrue(tts._CALM.get())
        finally:
            tts._CALM.reset(token)
        self.assertIn("calmly", tts.CALM_STYLE)
        self.assertIn("slow", tts.CALM_STYLE)
        self.assertNotIn("calm", tts.DEFAULT_STYLE)

    async def test_gemini_request_uses_calm_style(self):
        seen = []

        async def fake_gemini(client, text, env):
            seen.append(tts._CALM.get())
            return tts.pcm_to_wav(b"\x00\x00" * 24000)
        with patch.object(tts, "_gemini", new=fake_gemini), patch.object(tts, "order", return_value=["gemini"]):
            await tts.synthesize("هلا والله", env={"GEMINI_API_KEY": "x"}, calm=True)
            await tts.synthesize("هلا والله", env={"GEMINI_API_KEY": "x"})
        self.assertEqual(seen, [True, False])

    def test_tempo_bounds(self):
        self.assertEqual(tts.say_tempo({}), 0.9)
        self.assertEqual(tts.say_tempo({"SOCIAL_SAY_TEMPO": "0.5"}), 0.7)
        self.assertEqual(tts.say_tempo({"SOCIAL_SAY_TEMPO": "bad"}), 0.9)

    async def test_send_voice_reply_slows_down_only_when_calm(self):
        wav = tts.pcm_to_wav(b"\x00\x00" * 24000)                       # ثانية وحدة
        with patch.object(tts, "ffmpeg_ready", return_value=True), \
                patch.object(voice, "speech_for", new=AsyncMock(return_value=(wav, 1.0))) as speech, \
                patch.object(tts, "to_ogg", new=AsyncMock(return_value=b"ogg")) as to_ogg, \
                patch.object(service, "send_voice", new=AsyncMock(return_value=5)) as send:
            await voice.send_voice_reply(1, "هلا", calm=True)
            speech.assert_awaited_with("هلا", calm=True)
            to_ogg.assert_awaited_with(wav, 0.9)
            await voice.send_voice_reply(1, "هلا")
            to_ogg.assert_awaited_with(wav)
        self.assertEqual(send.await_count, 2)

    async def test_ffmpeg_gets_atempo_filter(self):
        with patch.object(tts, "_ffmpeg", new=AsyncMock(return_value=b"o")) as ff:
            await tts.to_ogg(b"w", 0.9)
            self.assertIn("atempo=0.90", ff.await_args.args[0])
            await tts.to_ogg(b"w")
            self.assertFalse([a for a in ff.await_args.args[0] if "atempo" in a])


class OneVoiceTests(unittest.TestCase):
    """«كل تسجيل بصوت مختلف» ← صوت واحد: مزود واحد بس (Gemini «Leda» افتراضياً)، بالبصمات والمكالمة."""

    def test_only_one_provider_for_voice_notes(self):
        env = {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"}
        self.assertEqual(tts.order(env), ["gemini"])                    # «نايا صوت» صوت واحد ثابت
        self.assertEqual(tts.call_order(env), ["groq"])                 # R60: المكالمة بصوت Groq (طلب المالك)
        self.assertEqual(tts.call_order({**env, "SOCIAL_CALL_VOICE": "gemini"}), ["gemini"])

    def test_uses_the_provider_that_has_keys(self):
        self.assertEqual(tts.order({"GROQ_API_KEY": "q"}), ["groq"])
        self.assertEqual(tts.order({"SOCIAL_TTS_ORDER": "groq,gemini", "GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"}),
                         ["groq"])

    def test_switching_can_be_turned_back_on(self):
        env = {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "SOCIAL_TTS_ONE_VOICE": "0"}
        self.assertEqual(tts.order(env), ["gemini", "groq"])
