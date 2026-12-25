"""R86: «صاعد يغني ومافي صوت» + ذاكرة مصدر الأغنية + حظر يوتيوب الواضح.

1) الصوت: رابط مرفوض (403) كان يخلي pytgcalls يدخل المكالمة **بدون صوت** وبدون خطأ. الحين الصوت إجباري ← خطأ ← من الملف.
   وبعد البداية نتأكد إن فيه صوت يطلع فعلاً (CALLS.time) — دخول المكالمة مو دليل.
2) الذاكرة: «شغل اسم» نجحت ← صفحة المصدر تنحفظ (مو رابط البث) ← نفس الطلب بدون بحث. 30 يوم، 500 حد، آمنة مع الخيوط.
3) الحظر الواضح من العميل العادي (مو روبوت/429) ← 6 ساعات ساوندكلاود، ويكمل بعد الريستارت.
"""
from __future__ import annotations

import asyncio
import functools
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina.music import doctor
from zina.music import engine as E

DIRECT = "https://rr1---sn-x.googlevideo.com/videoplayback?id=abc"
PAGE = "https://www.youtube.com/watch?v=abc"
HEADERS = {"User-Agent": "Mozilla/5.0"}


def find_tool(name: str) -> str | None:
    return shutil.which(name) or (f"/tmp/fbin/{name}" if os.path.exists(f"/tmp/fbin/{name}") else None)


FFPROBE, FFMPEG = find_tool("ffprobe"), find_tool("ffmpeg")


class Isolated(unittest.TestCase):
    """كل اختبار بملف ذاكرة مؤقت وحالة نظيفة (ولا يلمس ملف البوت الحقيقي)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "music_sources.json"
        self.patches = [patch.object(E, "SOURCES_FILE", self.file),
                        patch.dict(E.SOURCES, {"songs": {}, "yt_block_until": 0.0, "yt_via": "", "yt_via_at": 0.0}),
                        patch.dict(E.YT_NET, {"via": "", "v6_at": float("-inf"), "v6_result": ""}),   # R88
                        patch.dict(E.YT_STATE, {"blocked_until": float("-inf"), "good_clients": None,
                                                "good_until": float("-inf"), "fast_fails": 0,
                                                "fast_off_until": float("-inf")}),
                        patch.dict(E.DIRECT_STATE, {"fails": 0, "off_until": float("-inf"), "last": ""}),
                        patch.object(E, "has_cookies", return_value=False)]
        for p in self.patches:
            p.start()
        E.SOURCES["songs"] = {}
        E._SEARCH_CACHE.clear()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        E._SEARCH_CACHE.clear()
        self.tmp.cleanup()

    def saved(self) -> dict:
        return json.loads(self.file.read_text(encoding="utf-8"))


# ═══════════════════════════ 1) الصوت بالمكالمة ═══════════════════════════
class _Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/blocked"):                  # مثل يوتيوب لما يرفض الرابط
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().do_GET()


@unittest.skipUnless(FFPROBE and FFMPEG, "ffmpeg/ffprobe غير موجود")
class RealSilenceProofTests(unittest.IsolatedAsyncioTestCase):
    """إثبات حقيقي بنفس pytgcalls و ffprobe: الرابط المرفوض كان يعطي مكالمة ساكتة، والحين يطلع خطأ."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:a", "aac",
                        os.path.join(cls.dir.name, "song.m4a")], check=True, timeout=60)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Handler, directory=cls.dir.name))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.env = patch.dict(os.environ, {"PATH": os.path.dirname(FFPROBE) + os.pathsep + os.environ.get("PATH", "")})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.dir.cleanup()

    def media(self, url, **kw):
        return E.MediaStream(url, audio_parameters=E.AudioQuality.HIGH, video_flags=E.MediaStream.Flags.IGNORE,
                             headers=dict(HEADERS), **kw)

    async def test_rejected_link_was_silent_and_now_raises(self):
        old = self.media(self.base + "/blocked/videoplayback")          # مثل الكود القديم
        await old.check_stream()
        self.assertIsNone(old.microphone)                               # ← يدخل المكالمة بدون صوت ولا خطأ
        new = self.media(self.base + "/blocked/videoplayback", audio_flags=E.MediaStream.Flags.REQUIRED)
        with self.assertRaises(Exception) as ctx:
            await new.check_stream()
        self.assertEqual(type(ctx.exception).__name__, "NoAudioSourceFound")

    async def test_working_link_still_has_audio(self):
        ok = self.media(self.base + "/song.m4a", audio_flags=E.MediaStream.Flags.REQUIRED)
        await ok.check_stream()
        self.assertIsNotNone(ok.microphone)

    def test_doctor_probe_sees_the_difference(self):
        good = {"url": self.base + "/song.m4a", "http_headers": HEADERS}
        bad = {"url": self.base + "/blocked/videoplayback", "http_headers": HEADERS}
        with patch.object(E, "_extract_once", return_value=good):
            self.assertTrue(doctor._probe_direct(None).startswith("✅ رابط التشغيل بالمكالمة: فيه صوت"))
        with patch.object(E, "_extract_once", return_value=bad):
            line = doctor._probe_direct(None)
        self.assertTrue(line.startswith("❌ رابط التشغيل بالمكالمة: ما فيه صوت"), line)
        self.assertIn("403", line)


class StreamFallbackTests(Isolated, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = SimpleNamespace(play=AsyncMock(), time=AsyncMock(return_value=0))
        self.prepare = AsyncMock(return_value="/tmp/song.m4a")
        self.p2 = [patch.object(E, "CALLS", self.calls), patch.object(E, "prepare", new=self.prepare)]
        for p in self.p2:
            p.start()
        self.st = E.get_state(-86)

    async def asyncTearDown(self):
        for task in list(E._AUDIO_WATCH):
            task.cancel()
        await E.cancel_background()
        for p in reversed(self.p2):
            p.stop()
        E.STATES.pop(-86, None)

    def ready(self):
        t = E.Track(title="فيروز", url=PAGE)
        t.stream_url, t.stream_headers, t.stream_at = DIRECT, dict(HEADERS), time.monotonic()
        return t

    async def test_direct_link_requires_audio(self):
        t = self.ready()
        await E.stream(self.st, t)
        self.assertTrue(t.direct_live)
        media = self.calls.play.await_args.args[1]
        self.assertTrue(media._audio_flags & E.MediaStream.Flags.REQUIRED)
        self.assertEqual(media._media_path, DIRECT)

    async def test_file_requires_audio_too(self):
        t = E.Track(title="x", url=PAGE, video=False, file_id="F")
        await E.stream(self.st, t)
        self.assertTrue(self.calls.play.await_args.args[1]._audio_flags & E.MediaStream.Flags.REQUIRED)

    async def test_no_audio_in_link_falls_back_to_file(self):
        t = self.ready()
        self.calls.play.side_effect = [RuntimeError("NoAudioSourceFound: blocked"), None]
        await E.stream(self.st, t)
        self.assertEqual(self.calls.play.await_args.args[1]._media_path, "/tmp/song.m4a")
        self.assertTrue(t.direct_failed)
        self.assertFalse(t.direct_live)
        self.assertFalse(E.streamable(t))                                 # هالأغنية من الملف لين تخلص
        self.assertEqual(E.DIRECT_STATE["fails"], 1)

    async def test_two_rejections_pause_direct_links(self):
        for _ in range(2):
            self.calls.play.side_effect = [RuntimeError("no audio"), None]
            await E.stream(self.st, self.ready())
        self.assertFalse(E.direct_available())
        self.assertFalse(E.streamable(E.Track(title="y", url=PAGE)))     # الجاية من الملف على طول
        self.calls.play.reset_mock(side_effect=True)
        self.prepare.reset_mock()
        with patch.object(E, "resolve_stream", new=AsyncMock(side_effect=AssertionError("no direct"))):
            await E.stream(self.st, E.Track(title="y", url=PAGE))
        self.prepare.assert_awaited()
        E.DIRECT_STATE["off_until"] = time.monotonic() - 1                 # بعد 20 دقيقة يرجع
        self.assertTrue(E.direct_available())

    async def test_stale_link_plays_file_and_is_not_marked_direct(self):
        t = self.ready()
        t.stream_at = time.monotonic() - E.STREAM_TTL - 10            # الرابط قديم ← make_ready يجدده
        with patch.object(E, "make_ready", new=AsyncMock()), patch.object(E, "stream_fresh", return_value=False):
            await E.stream(self.st, t)
        self.assertEqual(self.calls.play.await_args.args[1]._media_path, "/tmp/song.m4a")
        self.assertFalse(t.direct_live)

    async def test_call_problems_are_not_hidden(self):
        self.calls.play.side_effect = E.NoActiveGroupCall() if hasattr(E, "NoActiveGroupCall") else RuntimeError
        with self.assertRaises(Exception):
            await E.stream(self.st, self.ready())
        self.prepare.assert_not_awaited()


class AudioWatchTests(Isolated, unittest.IsolatedAsyncioTestCase):
    """دخول المكالمة مو دليل إن الصوت يطلع: نسأل المكالمة كم ثانية صوت طلعت."""

    async def asyncSetUp(self):
        self.calls = SimpleNamespace(play=AsyncMock(), time=AsyncMock(return_value=0))
        self.prepare = AsyncMock(return_value="/tmp/song.m4a")
        self.p2 = [patch.object(E, "CALLS", self.calls), patch.object(E, "prepare", new=self.prepare),
                   patch.object(E, "AUDIO_CHECK_DELAY", 0.01), patch.object(E, "AUDIO_CHECK_STEP", 0.01),
                   patch.object(E, "AUDIO_CHECK_MAX", 0.05), patch.object(E, "notify", new=AsyncMock()),
                   patch.object(E, "play_next", new=AsyncMock())]
        for p in self.p2:
            p.start()
        self.st = E.get_state(-87)
        self.t = E.Track(title="x", url=PAGE)
        self.t.stream_url, self.t.stream_at, self.t.direct_live = DIRECT, time.monotonic(), True
        self.st.current = self.t

    async def asyncTearDown(self):
        for p in reversed(self.p2):
            p.stop()
        E.STATES.pop(-87, None)

    async def test_silent_direct_link_restarts_from_file_once(self):
        await E._audio_watch(self.st, self.t)
        self.assertTrue(self.t.direct_failed)
        self.prepare.assert_awaited()                                       # من الملف
        self.assertEqual(self.calls.play.await_args.args[1]._media_path, "/tmp/song.m4a")
        self.assertEqual(E.DIRECT_STATE["fails"], 1)
        self.calls.play.reset_mock()
        await E._audio_watch(self.st, self.t)                             # الملف ما ينعاد (ما فيه رابط مباشر)
        self.calls.play.assert_not_awaited()

    async def test_audio_flowing_does_nothing(self):
        self.calls.time.return_value = 6
        E.DIRECT_STATE["fails"] = 1
        await E._audio_watch(self.st, self.t)
        self.calls.play.assert_not_awaited()
        self.assertEqual(E.DIRECT_STATE["fails"], 0)

    async def test_unknown_or_changed_state_does_nothing(self):
        self.calls.time.side_effect = RuntimeError("not in call")
        await E._audio_watch(self.st, self.t)
        self.calls.time.side_effect = None
        self.calls.time.return_value = None
        await E._audio_watch(self.st, self.t)
        self.st.paused = True
        await E._audio_watch(self.st, self.t)
        self.st.paused = False
        self.st.current = E.Track(title="other", url=PAGE)               # الأغنية تغيّرت
        await E._audio_watch(self.st, self.t)
        self.calls.play.assert_not_awaited()
        self.assertFalse(self.t.direct_failed)

    async def test_file_playback_is_not_checked_as_direct(self):
        self.t.direct_live = False                        # عنده رابط جاهز بس اشتغل من الملف (قديم/موقف مؤقتاً)
        await E._audio_watch(self.st, self.t)
        self.calls.time.assert_not_awaited()
        self.calls.play.assert_not_awaited()

    async def test_restart_failure_skips_with_message(self):
        self.prepare.side_effect = E.MusicError("فشل التحميل.")
        await E._audio_watch(self.st, self.t)
        E.notify.assert_awaited()
        E.play_next.assert_awaited_once_with(-87, skip=True)


# ═══════════════════════════ 2) ذاكرة المصدر ═══════════════════════════
class SourceMemoryTests(Isolated):
    def track(self, url=PAGE, **kw):
        return E.Track(title=kw.pop("title", "فيروز - صباح"), url=url, duration=200, performer="Fairuz", **kw)

    def test_remember_and_recall_page_not_stream(self):
        self.assertTrue(E.remember_source("فيروز صباح", self.track()))
        hit = E.recall_source("  فيروز   صباح ")
        self.assertEqual((hit["url"], hit["source"], hit["duration"]), (PAGE, "YouTube", 200))
        self.assertEqual(self.saved()["songs"]["فيروز صباح"]["url"], PAGE)
        self.assertNotIn("googlevideo", self.file.read_text(encoding="utf-8"))
        self.assertFalse(E.remember_source("x", self.track(url=DIRECT)))                # رابط بث مؤقت ← لا
        self.assertFalse(E.remember_source("x", self.track(url="https://cf-media.sndcdn.com/a.mp3")))
        self.assertFalse(E.remember_source("x", self.track(url="ytsearch1:x")))
        self.assertFalse(E.remember_source("x", E.Track(title="f", file_id="F")))

    def test_arabic_spelling_variants_hit_the_same_song(self):
        E.remember_source("أغنية الحياة", self.track())
        for variant in ("اغنيه الحياه", "إغنية الحياة!", "أغْنِيَة   الحياة"):
            self.assertIsNotNone(E.recall_source(variant), variant)
        self.assertIsNone(E.recall_source("أغنية ثانية"))

    def test_ttl_and_limit(self):
        E.remember_source("قديمة", self.track())
        E.SOURCES["songs"][E.source_key("قديمة")]["at"] = time.time() - E.SOURCE_TTL - 1
        self.assertIsNone(E.recall_source("قديمة"))
        self.assertNotIn(E.source_key("قديمة"), self.saved()["songs"])
        now = time.time()
        E.SOURCES["songs"] = {f"song {i}": {"url": f"{PAGE}{i}", "at": now - 1000 + i} for i in range(5)}
        with patch.object(E, "SOURCE_MAX", 5):
            E.remember_source("song new", self.track(url=PAGE + "new"))
            self.assertEqual(E.sources_count(), 5)
            self.assertIsNone(E.recall_source("song 0"))                                 # الأقدم ينشال
            self.assertIsNotNone(E.recall_source("song 1"))
            self.assertIsNotNone(E.recall_source("song new"))
            self.assertEqual(len(self.saved()["songs"]), 5)

    def test_survives_restart_and_ignores_broken_file(self):
        E.remember_source("فيروز", self.track())
        E.SOURCES["songs"] = {}
        E.load_sources()                                                                  # «ريستارت»
        self.assertEqual(E.recall_source("فيروز")["url"], PAGE)
        self.file.write_text("{broken", encoding="utf-8")
        E.load_sources()
        self.assertEqual(E.sources_count(), 0)
        self.file.write_text(json.dumps({"songs": {"x": {"url": DIRECT, "at": time.time()}}}), encoding="utf-8")
        E.load_sources()
        self.assertIsNone(E.recall_source("x"))                                           # رابط بث بالملف ← ينرفض

    def test_concurrent_threads_keep_file_valid(self):
        errors = []

        def work(i):
            try:
                for j in range(15):
                    E.remember_source(f"song {i}-{j}", self.track(url=f"{PAGE}{i}x{j}"))
                    E.recall_source(f"song {i}-{j}")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.saved()["songs"]), 180)
        self.assertEqual(E.sources_count(), 180)

    def test_search_track_uses_memory_without_search(self):
        self.assertTrue(E.search_track("فيروز صباح").url.startswith(E.SEARCH_PREFIX))
        E.remember_source("فيروز صباح", self.track())
        t = E.search_track("فيروز صباح")
        self.assertEqual((t.url, t.title, t.query, t.from_memory), (PAGE, "فيروز - صباح", "فيروز صباح", True))
        E.remember_source("اغنية سي", self.track(url="https://soundcloud.com/a/b"))
        self.assertEqual(E.search_track("اغنية سي").source, "SoundCloud")
        self.assertTrue(E.search_track("اغنية سي", video=True).url.startswith(E.SEARCH_PREFIX))   # «بث» ← فيديو

    def test_memory_page_resolves_without_ytsearch(self):
        E.remember_source("فيروز صباح", self.track())
        seen = []

        def once(url, **kw):
            seen.append(url)
            return {"url": DIRECT, "webpage_url": PAGE, "title": "فيروز - صباح"}
        with patch.object(E, "_extract_once", new=once), patch.object(E, "fast_available", return_value=False):
            E.ytdl_stream_info(E.search_track("فيروز صباح").url)
        self.assertEqual(seen, [PAGE])


class StartTrackMemoryTests(Isolated, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.st = E.get_state(-88)
        self.p2 = [patch.object(E, "show_panel", new=AsyncMock()), patch.object(E, "record_play"),
                   patch.object(E, "prefetch_next"), patch.object(E, "cancel_auto_leave"),
                   patch.object(E, "_stats_bump"), patch.object(E, "notify", new=AsyncMock()),
                   patch.object(E, "watch_audio")]
        for p in self.p2:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.p2):
            p.stop()
        E.STATES.pop(-88, None)

    async def test_success_remembers_page(self):
        t = E.search_track("فيروز صباح")

        async def fake_stream(st, track, seek=0):
            track.url, track.title = PAGE, "فيروز - صباح"      # _apply_info: رابط الصفحة بعد الاستخراج
            track.stream_url, track.direct_live = DIRECT, True
        with patch.object(E, "stream", new=fake_stream):
            self.assertEqual(await E.start_track(self.st, t), "ok")
        self.assertEqual(E.recall_source("فيروز صباح")["url"], PAGE)
        E.watch_audio.assert_called_once()                     # تشغيل مباشر ← نتأكد من الصوت

    async def test_failed_memory_page_is_forgotten(self):
        E.remember_source("فيروز صباح", E.Track(title="x", url=PAGE))
        t = E.search_track("فيروز صباح")
        with patch.object(E, "stream", new=AsyncMock(side_effect=E.MusicError("المقطع انحذف"))):
            self.assertEqual(await E.start_track(self.st, t), "skip")
        self.assertIsNone(E.recall_source("فيروز صباح"))

    async def test_links_and_favorites_are_not_touched(self):
        t = E.Track(title="x", url=PAGE)                       # رابط مباشر من العضو (مو «شغل اسم»)
        with patch.object(E, "stream", new=AsyncMock()):
            await E.start_track(self.st, t)
        self.assertEqual(E.sources_count(), 0)
        self.assertFalse(self.file.exists())


# ═══════════════════════════ 3) حظر يوتيوب الواضح ═══════════════════════════
class HardBlockTests(Isolated):
    def chain(self, errors):
        calls = []

        def once(url, **kw):
            mode = ((kw.get("extractor_args") or {}).get("youtube") or {}).get("player_client")
            calls.append(mode)
            err = errors(mode)
            if err:
                raise RuntimeError(err)
            return {"url": DIRECT, "webpage_url": PAGE}
        return once, calls

    def test_normal_client_bot_check_blocks_six_hours_and_survives_restart(self):
        once, calls = self.chain(lambda m: "ERROR: Sign in to confirm you're not a bot")
        sc = {"url": "https://cf-media.sndcdn.com/x.mp3", "_source": "SoundCloud", "webpage_url": "https://soundcloud.com/a/b"}
        with patch.object(E, "_extract_once", new=once), patch.object(E, "soundcloud_stream_info", return_value=sc), \
                patch.object(E, "fast_available", return_value=False):
            self.assertIs(E.ytdl_stream_info("ytsearch1:فيروز"), sc)
        self.assertEqual(calls, [["ios_producer"], None])                    # بدون باقي العملاء
        self.assertTrue(E.youtube_blocked())
        self.assertGreater(E.hard_block_left(), 6 * 3600 - 60)
        self.assertGreater(self.saved()["yt_block_until"], time.time() + 6 * 3600 - 60)
        E.YT_STATE["blocked_until"] = float("-inf")                         # «ريستارت»
        E.load_sources()
        self.assertTrue(E.youtube_blocked())

    def test_fast_or_ios_bot_check_alone_is_not_a_block(self):
        once, calls = self.chain(lambda m: "ERROR: Sign in to confirm you're not a bot" if m in ("x", ["visionos"],
                                                                                              ["ios_producer"]) else None)
        with patch.object(E, "_extract_once", new=once):
            E.ytdl_stream_info("ytsearch1:فيروز")
        self.assertEqual(E.hard_block_left(), 0)
        self.assertFalse(E.youtube_blocked())
        self.assertIn(None, calls)

    def test_plain_403_is_not_a_six_hour_block(self):
        once, _calls = self.chain(lambda m: "ERROR: HTTP Error 403: Forbidden")
        with patch.object(E, "_extract_once", new=once), patch.object(E, "soundcloud_stream_info", return_value=None), \
                patch.object(E, "fast_available", return_value=False), self.assertRaises(E.MusicError):
            E.ytdl_stream_info("ytsearch1:فيروز")
        self.assertEqual(E.hard_block_left(), 0)
        self.assertLess(E.YT_STATE["blocked_until"] - time.monotonic(), E.YT_BLOCK_COOLDOWN + 1)   # الـ15 دقيقة القديمة

    def test_youtube_working_again_clears_block(self):
        E.mark_hard_block("HTTP Error 429")
        E._youtube_ok(None)
        self.assertEqual(E.hard_block_left(), 0)
        self.assertEqual(self.saved()["yt_block_until"], 0.0)

    def test_search_goes_to_soundcloud_during_block(self):
        E.mark_hard_block("Too Many Requests")
        with patch.object(E, "youtube_api_search", new=AsyncMock(return_value=None)), \
                patch.object(E, "ytdl_search", side_effect=AssertionError("no youtube search")), \
                patch.object(E, "soundcloud_search", return_value=[{"title": "s", "url": "https://soundcloud.com/a/b"}]):
            results = asyncio.run(E.search_youtube("فيروز"))
        self.assertEqual(results[0]["url"], "https://soundcloud.com/a/b")

    def test_doctor_shows_state(self):
        E.remember_source("x", E.Track(title="x", url=PAGE))
        E.mark_hard_block("HTTP Error 429")
        E.DIRECT_STATE["off_until"] = time.monotonic() + 600
        text = "\n".join(doctor._state_lines())
        self.assertIn("ذاكرة المصادر: 1", text)
        self.assertIn("حظر يوتيوب واضح", text)
        self.assertIn("الرابط المباشر متوقف", text)


if __name__ == "__main__":
    unittest.main()
