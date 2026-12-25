"""R74 (المرحلة 7): تحميل الأغاني بالسيرفر — بدائل يوتيوب، ساوندكلاود، «فحص التحميل» وملف الكوكيز."""
import datetime
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import methods as M
from aiogram.types import Chat, Document, Message, Update, User
from dispatcher_harness import OWNER_ID, DispatcherHarness

from zina.music import commands as C
from zina.music import doctor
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

COOKIES = (b"# Netscape HTTP Cookie File\n"
           b".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tabc\n"
           b"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1999999999\tHSID\tdef\n"
           b".example.com\tTRUE\t/\tFALSE\t1999999999\tx\ty\n")


class Reset(unittest.TestCase):
    def setUp(self):
        _fresh_music_state()
        self.saved = dict(E.YT_STATE)
        E.YT_STATE["blocked_until"] = float("-inf")
        self.fast = patch.object(E, "fast_available", return_value=False)   # R84: هنا نختبر البدائل بعد السريعة
        self.fast.start()

    def tearDown(self):
        self.fast.stop()
        E.YT_STATE.clear()
        E.YT_STATE.update(self.saved)


class DownloadFallbackTests(Reset):
    def setUp(self):
        super().setUp()
        self.cookies = patch.object(E, "has_cookies", return_value=False)   # R85: بدون أثر لملف كوكيز بالجهاز
        self.cookies.start()

    def tearDown(self):
        self.cookies.stop()
        super().tearDown()

    def fake_once(self, fail_with, ok_for=None):
        calls = []

        def once(url, fmt="bestaudio", tag="", max_seconds=0, **extra):
            clients = ((extra.get("extractor_args") or {}).get("youtube") or {}).get("player_client")
            calls.append(clients)
            if ok_for is not None and clients == ok_for:
                return {"title": "ok"}, "/tmp/ok.m4a"
            raise Exception(fail_with)
        return once, calls

    def test_unknown_youtube_error_tries_other_clients(self):
        once, calls = self.fake_once("ERROR: something new from youtube", ok_for=["tv"])
        with patch.object(E, "_download_once", new=once), patch.object(E, "has_cookies", return_value=False):
            info, _ = E.ytdl_download("https://youtu.be/a", "x")
        self.assertEqual(info["title"], "ok")
        self.assertEqual(calls, [["ios_producer"], None, ["tv"]])
        self.assertFalse(E.youtube_blocked())

    def test_all_blocked_goes_to_soundcloud_then_skips_youtube(self):
        once, calls = self.fake_once("Sign in to confirm you're not a bot")
        sc = lambda q: ({"title": q, "_source": "SoundCloud"}, "/tmp/sc.mp3")  # noqa: E731
        with patch.object(E, "_download_once", new=once), patch.object(E, "soundcloud_download", side_effect=sc), \
             patch.object(E, "has_cookies", return_value=False):
            info, _ = E.ytdl_download("https://youtu.be/a", "اغنية")
            self.assertEqual(info["_source"], "SoundCloud")
            # R86: العميل العادي نفسه قال «مو روبوت» ← حظر واضح ← ما نضيع وقت على باقي العملاء
            self.assertEqual(calls, [["ios_producer"], None])
            self.assertTrue(E.youtube_blocked())
            calls.clear()
            info, _ = E.ytdl_download("https://youtu.be/b", "ثانية")      # الحظر الواضح: ساوندكلاود على طول
            self.assertEqual(info["title"], "ثانية")
            self.assertEqual(calls, [])
        self.assertIn("Sign in", E.YT_STATE["last_error"])

    def test_cookies_use_cookie_clients(self):
        once, calls = self.fake_once("HTTP Error 403", ok_for=["tv"])
        with patch.object(E, "_download_once", new=once), patch.object(E, "has_cookies", return_value=True):
            E.ytdl_download("https://youtu.be/a", "x")
        self.assertEqual(calls, [None, ["tv"]])

    def test_gone_video_skips_clients_but_tries_soundcloud(self):
        once, calls = self.fake_once("ERROR: [youtube] a: Video unavailable")
        with patch.object(E, "_download_once", new=once), \
             patch.object(E, "soundcloud_download", return_value=({"title": "s"}, "/tmp/s")) as sc:
            E.ytdl_download("https://youtu.be/a", "اسم")
        self.assertEqual(calls, [["ios_producer"], None])               # R85: «مو متاح» نصدقه من العادي بس
        sc.assert_called_once_with("اسم")
        with patch.object(E, "_download_once", new=once), patch.object(E, "soundcloud_download") as sc:
            with self.assertRaises(E.MusicError):
                E.ytdl_download("https://youtu.be/a")                     # رابط بدون اسم
        sc.assert_not_called()

    def test_video_never_soundcloud(self):
        once, _ = self.fake_once("HTTP Error 403")
        E.YT_STATE["blocked_until"] = time.monotonic() + 100
        with patch.object(E, "_download_once", new=once), patch.object(E, "soundcloud_download") as sc:
            with self.assertRaises(E.MusicError):
                E.ytdl_download("https://youtu.be/a", "x", video=True)
        sc.assert_not_called()

    def test_short_error(self):
        raw = ("\x1b[0;31mERROR:\x1b[0m [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser "
               "or --cookies for the authentication. See https://github.com/yt-dlp/yt-dlp/wiki/FAQ")
        self.assertEqual(E.short_error(Exception(raw)), "[youtube] abc: Sign in to confirm you’re not a bot.")
        self.assertEqual(E.short_error(Exception("x: TLS closed (caused by SSLError('...'))")), "x: TLS closed")

    def test_ydl_opts_challenge_solver(self):
        with patch.object(E, "DENO_PATH", "/bin/deno"), patch.object(E, "has_cookies", return_value=False):
            opts = E._ydl_opts()
        self.assertEqual(opts["js_runtimes"], {"deno": {"path": "/bin/deno"}})
        self.assertIn("ejs:github", opts["remote_components"])
        with patch.object(E, "DENO_PATH", None):
            self.assertNotIn("remote_components", E._ydl_opts())

    def test_soundcloud_links_skip_previews(self):
        seen = {}

        class FakeYDL:
            def __init__(self, opts):
                seen.update(opts)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                raise RuntimeError("stop")
        with patch.object(E, "YoutubeDL", FakeYDL):
            with self.assertRaises(RuntimeError):
                E._download_once("https://soundcloud.com/a/b")
        self.assertEqual(seen["format"], E.SC_FORMAT)


class SearchFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _fresh_music_state()

    async def test_search_falls_back_to_soundcloud(self):
        E._SEARCH_CACHE.clear()
        sc = [{"id": "1", "title": "t", "duration": 100, "channel": "c", "url": "https://soundcloud.com/c/t"}]
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": ""}), \
             patch.object(E, "ytdl_search", side_effect=Exception("HTTP Error 429")), \
             patch.object(E, "soundcloud_search", return_value=sc):
            self.assertEqual(await E.search_youtube("حلا", 1), sc)
        E._SEARCH_CACHE.clear()


class CookiesTests(Reset):
    def test_parse(self):
        self.assertEqual(doctor.parse_cookies(COOKIES)[:2], (3, 2))
        self.assertTrue(doctor.parse_cookies(b"")[2])
        self.assertTrue(doctor.parse_cookies(b"hello world")[2])
        self.assertTrue(doctor.parse_cookies(b".example.com\tTRUE\t/\tFALSE\t1\tx\ty\n")[2])
        self.assertTrue(doctor.parse_cookies(b"a" * (doctor.MAX_COOKIES_BYTES + 1))[2])

    def test_save_and_delete(self):
        path = os.path.join(tempfile.mkdtemp(), "cookies.txt")
        E.YT_STATE["blocked_until"] = time.monotonic() + 999
        with patch.dict(E.CFG, {"cookies": path}):
            ok, _ = doctor.save_cookies(b"nonsense")
            self.assertFalse(ok)
            self.assertFalse(os.path.exists(path))
            ok, text = doctor.save_cookies(COOKIES)
            self.assertTrue(ok, text)
            self.assertTrue(E.has_cookies())
            self.assertFalse(E.youtube_blocked())
            self.assertIn("2 كوكيز يوتيوب", doctor.cookies_line())
            self.assertTrue(doctor.delete_cookies())
            self.assertFalse(E.has_cookies())
            self.assertFalse(doctor.delete_cookies())

    def test_verdicts(self):
        self.assertIn("شغال", doctor.verdict(True, False, [], True))
        # R87: بدون طلب كوكيز (قرار المالك) — يقول إن البوت يشغّل من ساوندكلاود ويرجع ليوتيوب بنفسه
        self.assertNotIn("cookies", doctor.verdict(False, True, ["Sign in to confirm"], True))
        self.assertIn("يرجع ليوتيوب", doctor.verdict(False, True, ["Sign in to confirm"], True))
        self.assertIn("ساوندكلاود", doctor.verdict(False, True, ["Sign in to confirm"], True))
        self.assertIn("إنترنت", doctor.verdict(False, False, ["x"], False))


class CommandTests(DispatcherHarness):
    async def asyncSetUp(self):
        _fresh_music_state()
        await super().asyncSetUp()
        owner = patch.object(C, "OWNER_IDS", {OWNER_ID})
        owner.start()
        self.patches.append(owner)
        self.owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")

    async def test_diagnose_owner_only(self):
        with patch.object(doctor, "diagnose", new=AsyncMock(return_value=["✅ deno 2.9.8", "🟢 الخلاصة: شغال"])) as d:
            await self.say(self.member(), "فحص التحميل")
            self.assertTrue(any("لمطور البوت الأساسي" in r for r in self.replies()))
            d.assert_not_called()
            self.calls.clear()
            await self.say(self.owner, "فحص التحميل")
        d.assert_awaited_once()
        edits = [c.text for c in self.calls if isinstance(c, M.EditMessageText)]
        self.assertTrue(any("فحص التحميل" in t and "deno 2.9.8" in t for t in edits), edits)

    async def document(self, user, chat, caption):
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=chat, from_user=user,
                          caption=caption, document=Document(file_id="f", file_unique_id="u",
                                                             file_name="cookies.txt", file_size=300))
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))

    async def test_cookies_upload_private_only(self):
        path = os.path.join(tempfile.mkdtemp(), "cookies.txt")
        private = Chat(id=OWNER_ID, type="private", first_name="Dev")
        group = Chat(id=-100778, type="supergroup", title="g")
        with patch.dict(E.CFG, {"cookies": path}), \
             patch.object(doctor, "read_document", new=AsyncMock(return_value=COOKIES)):
            await self.document(self.owner, group, "كوكيز")
            self.assertFalse(os.path.exists(path))
            self.assertTrue(any(isinstance(c, M.DeleteMessage) for c in self.calls))
            self.assertTrue(any("بالخاص" in r for r in self.replies()))
            self.calls.clear()
            await self.document(self.member(), private, "كوكيز")          # عضو عادي: ولا شي
            self.assertFalse(os.path.exists(path))
            await self.document(self.owner, private, "كوكيز")
            self.assertTrue(os.path.exists(path))
            self.assertTrue(any("انحفظ ملف الكوكيز" in r for r in self.replies()), self.replies())
            await self.say_private(self.owner, "حذف الكوكيز")
            self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
