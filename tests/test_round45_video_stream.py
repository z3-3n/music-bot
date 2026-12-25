"""R45: «بث» + اسم المقطع/رابط ← فيديو (صوت وصورة) بالمكالمة."""
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram import Bot, Dispatcher
from aiogram.types import Chat, Message, Update, User

from zina import command_menu
from zina.command_locks import KNOWN_COMMANDS, CommandTextMiddleware
from zina.music import commands as R
from zina.music import engine as E


# R86: ذاكرة المصادر وحالة الحظر الواضح تنحفظ بملف — بالاختبارات بملف مؤقت (ولا تلمس ملف البوت الحقيقي)
_SOURCES_PATCH = []


def setUpModule():
    import tempfile as _tf
    from pathlib import Path as _P
    tmp = _tf.TemporaryDirectory()
    _SOURCES_PATCH.extend([tmp, patch.object(E, "SOURCES_FILE", _P(tmp.name) / "music_sources.json"),
                           patch.dict(E.SOURCES, {"songs": {}, "yt_block_until": 0.0})])
    for item in _SOURCES_PATCH[1:]:
        item.start()


def tearDownModule():
    for item in reversed(_SOURCES_PATCH[1:]):
        item.stop()
    _SOURCES_PATCH[0].cleanup()
    _SOURCES_PATCH.clear()


def _fresh_music_state():
    """R87: كل اختبار يبدأ بدون حظر يوتيوب/ذاكرة من الاختبار اللي قبله. بدونها: اختبار يسجّل حظر ← اللي بعده
    يروح لساوندكلاود الحقيقي ويبدأ فحص يوتيوب حقيقي بالخلفية (محلياً النت مقطوع فيمر بالصدفة، وبـGitHub يفشل)."""
    E.SOURCES["songs"] = {}
    E.SOURCES["yt_block_until"] = 0.0
    E._PROBE.update(at=float("-inf"), running=False)
    E.DIRECT_STATE.update(fails=0, off_until=float("-inf"))

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
GROUP = Chat(id=-100123, type="supergroup", title="G")


def make_message(text, message_id=1):
    return Message(message_id=message_id, date=datetime.now(UTC), chat=GROUP,
                   from_user=User(id=55, is_bot=False, first_name="Tester"), text=text)


class VideoCommandRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _fresh_music_state()
        self.bot = Bot(TOKEN)
        self.dp = Dispatcher()
        self.dp.message.outer_middleware(CommandTextMiddleware())
        self.dp.include_router(R.router)
        self.replies, self.spawned = [], []

        async def fake_reply(message, text, **kwargs):
            self.replies.append(text)
            return SimpleNamespace(message_id=99, chat=message.chat)

        def fake_spawn(coro):
            self.spawned.append((coro.cr_code.co_name, coro.cr_frame.f_locals.get("video")))
            coro.close()

        self.patches = [
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks._cached_rows", new=AsyncMock(return_value=[])),
            patch.object(Message, "reply", new=fake_reply),
            patch.object(R, "spawn", new=fake_spawn),
            patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True)),
            patch.object(E, "ENABLED", True),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        R.router._parent_router = None
        await self.bot.session.close()

    async def feed(self, text):
        await self.dp.feed_update(self.bot, Update(update_id=1, message=make_message(text)))

    async def test_bth_plays_video(self):
        await self.feed("بث فيروز")
        self.assertEqual(self.spawned, [("_play_flow", True)])
        self.assertEqual(self.replies, ["📺 جاري البحث عن المقطع ..."])

    async def test_play_stays_audio(self):
        await self.feed("شغل فيروز")
        self.assertEqual(self.spawned, [("_play_flow", False)])

    async def test_bth_only_at_start_and_silent_alone(self):
        for text in ("بث", "ابي احد بث فيروز", "البث مباشر"):
            await self.feed(text)
        self.assertEqual((self.spawned, self.replies), ([], []))
        await self.feed("زينا بث فيروز")
        self.assertEqual(self.spawned, [("_play_flow", True)])

    def test_listed_everywhere(self):
        self.assertIn("بث", KNOWN_COMMANDS)
        self.assertIn("بث", R.MUSIC_BARE_COMMANDS)
        self.assertIn("<code>بث</code>", R.HELP_TEXT)
        self.assertIn("<code>بث</code>", str(command_menu.NODES["g_music"]))


class VideoEngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _fresh_music_state()

    async def _stream(self, track):
        calls = SimpleNamespace(play=AsyncMock())
        built = []

        def fake_media(path, **kwargs):
            built.append(kwargs)
            return "media"

        fake_media.Flags = E.MediaStream.Flags

        st = SimpleNamespace(chat_id=-100123, ignore_end_until=0)
        # الرابط المباشر يفشل ← تحميل (مموّه) — بدون طلبات نت حقيقية من الاختبار
        with patch.object(E, "prepare", new=AsyncMock(return_value="/tmp/x.mp4")), \
                patch.object(E, "resolve_stream", new=AsyncMock(side_effect=RuntimeError("no stream"))), \
                patch.object(E, "CALLS", calls), patch.object(E, "MediaStream", new=fake_media), \
                patch.object(E, "GroupCallConfig", new=MagicMock()):
            await E.stream(st, track)
        return built[0]

    async def test_video_track_streams_picture(self):
        kwargs = await self._stream(E.Track(title="x", url="u", video=True))
        self.assertEqual(kwargs["video_parameters"], E.VideoQuality.HD_720p)
        self.assertEqual(kwargs["video_flags"], E.MediaStream.Flags.AUTO_DETECT)

    async def test_audio_track_ignores_picture(self):
        kwargs = await self._stream(E.Track(title="x", url="u"))
        self.assertEqual(kwargs["video_flags"], E.MediaStream.Flags.IGNORE)
        self.assertNotIn("video_parameters", kwargs)

    def test_video_download_uses_video_format_and_own_file(self):
        seen = []

        def fake_once(url, fmt="bestaudio", tag="", **extra):
            seen.append((fmt, tag, extra.get("merge_output_format")))
            return {"title": "t"}, "/tmp/f.mp4"

        with patch.object(E, "_download_once", new=fake_once):
            E.ytdl_download("https://youtu.be/a", video=True)
            E.ytdl_download("https://youtu.be/a")
        self.assertIn("bestvideo[height<=720]", seen[0][0])
        self.assertEqual(seen[0][1:], ("_v", "mp4"))
        self.assertEqual(seen[1], ("bestaudio", "", None))

    def test_blocked_video_does_not_fall_back_to_soundcloud(self):
        def blocked(*a, **k):
            raise Exception("Sign in to confirm you're not a bot")

        sc = MagicMock()
        with patch.object(E, "_download_once", new=blocked), patch.object(E, "soundcloud_download", new=sc):
            with self.assertRaises(E.MusicError):
                E.ytdl_download("https://youtu.be/a", "x", video=True)
        sc.assert_not_called()

    def test_quality_env(self):
        with patch.dict("os.environ", {"MUSIC_VIDEO_HEIGHT": "480"}):
            self.assertEqual(E.video_quality(), E.VideoQuality.SD_480p)
            self.assertIn("height<=480", E.video_format())

    def test_copy_and_panel_keep_video(self):
        track = E.Track(title="x", url="u", video=True)
        self.assertTrue(track.copy_for("A", 1).video)
        st = E.ChatState(-100123)
        st.current = track
        self.assertIn("📺 يتم البث الآن", E.panel_text(st))


if __name__ == "__main__":
    unittest.main()
