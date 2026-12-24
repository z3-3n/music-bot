"""R82: سرعة تشغيل الأغاني — نبدأ بالطريقة اللي اشتغلت، حد زمني ليوتيوب، خيوط خاصة للموسيقى، تجهيز الجاية مسبقاً."""
import asyncio
import threading
import time
import unittest
from unittest.mock import AsyncMock, patch

from zina.music import engine as E
from zina.social.events import song


class Reset(unittest.TestCase):
    def setUp(self):
        self.saved = dict(E.YT_STATE)
        self.saved_sources = dict(E._SOURCE_MEMORY["sources"])
        self.saved_block = E._SOURCE_MEMORY.get("youtube_blocked_until", 0.0)
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["youtube_blocked_until"] = 0.0
        E.YT_STATE.update(blocked_until=float("-inf"), good_clients=None, good_until=float("-inf"))
        self.fast = patch.object(E, "fast_available", return_value=False)   # R84: السريعة لها اختباراتها
        self.fast.start()
        self.cookies = patch.object(E, "has_cookies", return_value=False)   # R85: بدون أثر لملف كوكيز بالجهاز
        self.cookies.start()

    def tearDown(self):
        self.cookies.stop()
        self.fast.stop()
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["sources"].update(self.saved_sources)
        E._SOURCE_MEMORY["youtube_blocked_until"] = self.saved_block
        E.YT_STATE.clear()
        E.YT_STATE.update(self.saved)


def fake_once(ok_for, calls, extras=None, fail="ERROR: something new from youtube"):
    def once(url, fmt="bestaudio", tag="", max_seconds=0, **extra):
        clients = ((extra.get("extractor_args") or {}).get("youtube") or {}).get("player_client")
        calls.append(clients)
        if extras is not None:
            extras.append(extra)
        if clients == ok_for:
            return {"title": "ok"}, "/tmp/ok.m4a"
        raise Exception(fail)
    return once


class StickyClientTests(Reset):
    def test_working_clients_are_tried_first_next_time(self):
        calls, extras = [], []
        with patch.object(E, "_download_once", new=fake_once(["tv"], calls, extras)), \
                patch.object(E, "has_cookies", return_value=False):
            E.ytdl_download("https://youtu.be/a", "song")
            self.assertEqual(calls, [["ios_producer"], None, ["tv"]])   # R84: بدون deno أول، بعدين العادي والبدائل
            self.assertEqual(extras[2]["retries"], 1)                 # البدائل: محاولة سريعة
            self.assertEqual(extras[2]["extractor_retries"], 0)
            calls.clear()
            E.ytdl_download("https://youtu.be/b", "song")
        self.assertEqual(calls, [["tv"]])                            # الأغنية الثانية: على طول بالطريقة الشغالة
        self.assertEqual(E.YT_STATE["last_source"], "YouTube (tv)")

    def test_sticky_failure_falls_back_to_default_then_others(self):
        E.YT_STATE.update(good_clients=["android_vr"], good_until=time.monotonic() + 100)
        calls = []
        with patch.object(E, "_download_once", new=fake_once(None, calls)), \
                patch.object(E, "has_cookies", return_value=False):
            E.ytdl_download("https://youtu.be/a", "song")
        self.assertEqual(calls, [["android_vr"], ["ios_producer"], None])
        self.assertIsNone(E.YT_STATE["good_clients"])

    def test_sticky_expires(self):
        E.YT_STATE.update(good_clients=["android_vr"], good_until=time.monotonic() - 1)
        calls = []
        with patch.object(E, "_download_once", new=fake_once(None, calls)):
            E.ytdl_download("https://youtu.be/a", "song")
        self.assertEqual(calls, [["ios_producer"], None])            # R85: بدون deno أول

    def test_time_budget_goes_to_soundcloud_fast(self):
        calls = []
        clock = [1000.0]

        def slow_once(url, fmt="bestaudio", tag="", max_seconds=0, **extra):
            calls.append(extra.get("extractor_args"))
            clock[0] += E.YT_BUDGET + 1                              # كل محاولة يوتيوب طوّلت
            raise Exception("ERROR: timed out")

        with patch.object(E, "_download_once", new=slow_once), \
                patch.object(E.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(E, "soundcloud_download", return_value=({"_source": "SoundCloud"}, "/tmp/sc")) as sc:
            info, _path = E.ytdl_download("https://youtu.be/a", "song")
        self.assertEqual(len(calls), 1)                              # قبل: 4 محاولات يوتيوب كاملة
        self.assertEqual(info["_source"], "SoundCloud")
        sc.assert_called_once()

    def test_no_throttle_reextract(self):
        # R83: انشال (على سيرفر بطيء كان ممكن يعيد استخراج الرابط مرة ورا مرة)
        self.assertNotIn("throttledratelimit", E._ydl_opts())


class PoolAndPrepareTests(unittest.IsolatedAsyncioTestCase):
    async def test_music_runs_on_own_threads(self):
        name = await E.run_music(lambda: threading.current_thread().name)
        self.assertTrue(name.startswith("music-dl"))
        name = await E.run_background(lambda: threading.current_thread().name)
        self.assertTrue(name.startswith("music-bg"))
        self.assertFalse(E.music_busy())

    async def test_busy_while_member_download_runs(self):
        gate = threading.Event()
        task = asyncio.ensure_future(E.run_music(gate.wait, 5))
        await asyncio.sleep(0.05)
        self.assertTrue(E.music_busy())
        gate.set()
        await task
        self.assertFalse(E.music_busy())

    async def test_same_track_downloads_once(self):
        track = E.Track(title="x", url="https://youtu.be/x")
        count = []

        def download(url, fallback, video):
            count.append(url)
            time.sleep(0.1)
            return {"title": "x"}, "/tmp/x.m4a"

        with patch.object(E, "ytdl_download", side_effect=download):
            paths = await asyncio.gather(E.prepare(track), E.prepare(track))
        self.assertEqual(paths, ["/tmp/x.m4a"] * 2)
        self.assertEqual(len(count), 1)
        self.assertNotIn(track.uid, E._PREPARING)

    async def test_prefetch_next_prepares_queue_head(self):
        st = E.ChatState(-1)
        nxt = E.Track(title="n", url="https://youtu.be/n")
        st.queue.append(nxt)
        # الرابط المباشر يفشل (بدون نت حقيقي بالاختبار) ← ينزل للتحميل العادي
        with patch.object(E, "_prepare", new=AsyncMock(return_value="/tmp/n")) as prep, \
                patch.object(E, "resolve_stream", new=AsyncMock(side_effect=RuntimeError("no stream"))):
            E.prefetch_next(st)
            await asyncio.sleep(0)
            await asyncio.gather(*E._BG_TASKS)
        prep.assert_awaited_once_with(nxt)

    async def test_stream_never_hangs_forever(self):
        st = E.ChatState(-1)
        track = E.Track(title="slow", url="https://youtu.be/s")

        async def slow(_track):
            await asyncio.sleep(5)

        # الرابط المباشر بعد يعلق (بدون نت حقيقي: كان يخلّي خيط yt-dlp شغال بعد الاختبار ويغيّر حالة اللي بعده)
        with patch.object(E, "PREPARE_TIMEOUT", 0.05), patch.object(E, "_prepare", new=slow), \
                patch.object(E, "resolve_stream", new=slow):
            with self.assertRaises(E.MusicError):
                await E.stream(st, track)


class WarmupYieldsTests(unittest.IsolatedAsyncioTestCase):
    async def test_warmup_waits_for_member_downloads(self):
        order = []
        busy = [True, True, False]

        def music_busy():
            value = busy.pop(0) if busy else False
            order.append(("busy", value))
            return value

        async def fetch(item, background=False):
            order.append(("fetch", background))
            return b"x"

        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(seconds)

        with patch.object(song, "songs", return_value=[{"name": "a", "query": "a"}]), \
                patch.object(song, "is_cached", return_value=False), \
                patch.object(song, "fetch_clip", side_effect=fetch), \
                patch.object(E, "music_busy", side_effect=music_busy), \
                patch.object(song.asyncio, "sleep", side_effect=fake_sleep), \
                patch("shutil.which", return_value="/usr/bin/ffmpeg"):
            await song._warm(0)
        self.assertEqual(order, [("busy", True), ("busy", True), ("busy", False), ("fetch", True)])
        self.assertIn(5, sleeps)
