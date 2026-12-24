"""R83: الأغنية تشتغل على طول — رابط الصوت المباشر بالمكالمة بدل تحميل الملف كامل، و«شغل اسم» بدون خطوة بحث لحالها."""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from zina.music import engine as E

DIRECT = "https://rr1---sn-x.googlevideo.com/videoplayback?id=abc"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}


def info(**kw):
    base = {"id": "abc", "title": "فيروز - صباح", "duration": 200, "uploader": "Fairuz",
            "webpage_url": "https://www.youtube.com/watch?v=abc", "url": DIRECT, "http_headers": HEADERS}
    base.update(kw)
    return base


class FakeYDL:
    seen: list = []
    result: dict = {}

    def __init__(self, opts):
        FakeYDL.seen.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        assert download is False
        return FakeYDL.result


class Reset(unittest.TestCase):
    def setUp(self):
        self.saved = dict(E.YT_STATE)
        self.saved_sources = dict(E._SOURCE_MEMORY["sources"])
        self.saved_block = E._SOURCE_MEMORY.get("youtube_blocked_until", 0.0)
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["youtube_blocked_until"] = 0.0
        E.YT_STATE.update(blocked_until=float("-inf"), good_clients=None, good_until=float("-inf"))
        self.cookies = patch.object(E, "has_cookies", return_value=False)   # R85: بدون أثر لملف كوكيز بالجهاز
        self.cookies.start()

    def tearDown(self):
        self.cookies.stop()
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["sources"].update(self.saved_sources)
        E._SOURCE_MEMORY["youtube_blocked_until"] = self.saved_block
        E.YT_STATE.clear()
        E.YT_STATE.update(self.saved)


class ExtractTests(Reset):
    def setUp(self):
        super().setUp()
        FakeYDL.seen = []
        self.p = patch.object(E, "YoutubeDL", FakeYDL)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def test_search_and_direct_url_in_one_call_without_download(self):
        FakeYDL.result = {"entries": [None, info()]}
        got = E._extract_once("ytsearch1:فيروز صباح")
        self.assertEqual(got["url"], DIRECT)
        self.assertEqual(len(FakeYDL.seen), 1)                       # طلب واحد بس
        self.assertTrue(FakeYDL.seen[0]["skip_download"])
        self.assertEqual(FakeYDL.seen[0]["format"], E.LIVE_FORMAT)
        self.assertNotIn("outtmpl", FakeYDL.seen[0])

    def test_limits_still_apply(self):
        FakeYDL.result = info(duration=99999)
        with patch.dict(E.CFG, {"max_duration": 3600}), self.assertRaises(E.MusicError):
            E._extract_once("https://youtu.be/abc")
        FakeYDL.result = info(is_live=True)
        with self.assertRaises(E.MusicError):
            E._extract_once("https://youtu.be/abc")
        FakeYDL.result = {"entries": []}
        with self.assertRaises(E.MusicError):
            E._extract_once("ytsearch1:x")

    def test_missing_url_is_soft_error(self):
        FakeYDL.result = info(url=None)
        with self.assertRaises(RuntimeError):                       # مو MusicError ← نرجع للتحميل العادي
            E._extract_once("https://youtu.be/abc")

    def test_no_throttle_reextract(self):
        self.assertNotIn("throttledratelimit", E._ydl_opts())

    def test_stream_chain_uses_sticky_client_and_short_budget(self):
        E.YT_STATE.update(good_clients=["android_vr"], good_until=time.monotonic() + 100)
        seen = []

        def once(url, **kw):
            seen.append(((kw.get("extractor_args") or {}).get("youtube") or {}).get("player_client"))
            return info()
        with patch.object(E, "_extract_once", new=once), patch.object(E, "fast_available", return_value=False):
            self.assertEqual(E.ytdl_stream_info("ytsearch1:فيروز")["url"], DIRECT)
        self.assertEqual(seen, [["android_vr"]])

    def test_youtube_blocked_goes_to_soundcloud_with_query(self):
        E.YT_STATE["blocked_until"] = time.monotonic() + 100
        sc = info(url="https://cf-media.sndcdn.com/x.mp3", _source="SoundCloud")
        with patch.object(E, "soundcloud_stream_info", return_value=sc) as scm, \
                patch.object(E, "_extract_once", side_effect=AssertionError("no youtube")):
            self.assertIs(E.ytdl_stream_info("ytsearch1:فيروز صباح"), sc)
        scm.assert_called_once_with("فيروز صباح")


class SearchTrackTests(unittest.TestCase):
    def setUp(self):
        self.saved_sources = dict(E._SOURCE_MEMORY["sources"])
        self.saved_block = E._SOURCE_MEMORY.get("youtube_blocked_until", 0.0)
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["youtube_blocked_until"] = 0.0
        E._SEARCH_CACHE.clear()

    def tearDown(self):
        E._SEARCH_CACHE.clear()
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["sources"].update(self.saved_sources)
        E._SOURCE_MEMORY["youtube_blocked_until"] = self.saved_block

    def test_no_separate_search(self):
        t = E.search_track("  فيروز   صباح ")
        self.assertEqual(t.url, "ytsearch1:فيروز صباح")
        self.assertEqual(t.title, "فيروز صباح")

    def test_cached_result_used_directly(self):
        E._SEARCH_CACHE[("فيروز", 5)] = (time.monotonic(), [
            {"title": "Fairuz", "url": "https://www.youtube.com/watch?v=q", "duration": 90, "channel": "F"}])
        t = E.search_track("فيروز")
        self.assertEqual((t.url, t.title, t.duration), ("https://www.youtube.com/watch?v=q", "Fairuz", 90))

    def test_title_comes_from_result(self):
        t = E.search_track("فيروز")
        E._apply_info(t, info())
        self.assertEqual(t.title, "فيروز - صباح")
        self.assertEqual(t.url, "https://www.youtube.com/watch?v=abc")
        self.assertEqual(t.duration, 200)
        t2 = E.Track(title="عنوان من البحث", url="https://youtu.be/abc")
        E._apply_info(t2, info())
        self.assertEqual(t2.title, "عنوان من البحث")                 # العنوان المعروف ما يتغير

    def test_streamable(self):
        self.assertTrue(E.streamable(E.Track(title="x", url="ytsearch1:x")))
        self.assertFalse(E.streamable(E.Track(title="x", url="https://youtu.be/a", video=True)))   # «بث» ← تحميل
        self.assertFalse(E.streamable(E.Track(title="x", file_id="F")))                           # ملف تلجرام


class AsyncStreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = SimpleNamespace(play=AsyncMock(), pause=AsyncMock(), resume=AsyncMock(), leave_call=AsyncMock())
        self.prepare = AsyncMock(return_value="/tmp/x.m4a")
        self.patches = [patch.object(E, "CALLS", self.calls), patch.object(E, "prepare", new=self.prepare)]
        for p in self.patches:
            p.start()
        self.st = E.get_state(-83)

    async def asyncTearDown(self):
        await E.cancel_background()
        for p in reversed(self.patches):
            p.stop()
        E.STATES.pop(-83, None)

    def ready_track(self, **kw):
        t = E.Track(title="x", url="https://youtu.be/abc", **kw)
        t.stream_url, t.stream_headers, t.stream_at = DIRECT, dict(HEADERS), time.monotonic()
        return t

    async def test_plays_direct_url_without_download(self):
        t = self.ready_track()
        await E.stream(self.st, t, seek=30)
        self.prepare.assert_not_awaited()
        media = self.calls.play.await_args.args[1]
        self.assertEqual(media._media_path, DIRECT)
        self.assertEqual(media._headers, HEADERS)
        self.assertEqual(media._ffmpeg_parameters, "-ss 30")
        self.assertTrue(media._video_flags & E.MediaStream.Flags.IGNORE)

    async def test_direct_failure_falls_back_to_file(self):
        t = self.ready_track()
        self.calls.play.side_effect = [RuntimeError("ffprobe 403"), None]
        await E.stream(self.st, t)
        self.prepare.assert_awaited_once()
        self.assertEqual(self.calls.play.await_args.args[1]._media_path, "/tmp/x.m4a")
        self.assertEqual(t.stream_url, "")

    async def test_call_problem_is_not_hidden(self):
        t = self.ready_track()
        self.calls.play.side_effect = RuntimeError("CHAT_ADMIN_REQUIRED")
        with self.assertRaises(RuntimeError):
            await E.stream(self.st, t)
        self.prepare.assert_not_awaited()

    async def test_old_url_is_resolved_again(self):
        t = self.ready_track()
        t.stream_at = time.monotonic() - E.STREAM_TTL - 1
        fresh = DIRECT + "&new=1"
        with patch.object(E, "run_music", new=AsyncMock(return_value=info(url=fresh))):
            await E.stream(self.st, t)
        self.assertEqual(self.calls.play.await_args.args[1]._media_path, fresh)

    async def test_resolve_is_shared(self):
        t = E.Track(title="فيروز", url="ytsearch1:فيروز")
        gate = asyncio.Event()
        calls = []

        async def slow(func, *args):
            calls.append(args)
            await gate.wait()
            return info()
        with patch.object(E, "run_music", new=slow):
            a = asyncio.ensure_future(E.make_ready(t))
            b = asyncio.ensure_future(E.make_ready(t))
            await asyncio.sleep(0)
            gate.set()
            await asyncio.gather(a, b)
        self.assertEqual(calls, [("ytsearch1:فيروز", "فيروز")])
        self.assertEqual(t.stream_url, DIRECT)
        self.assertEqual(t.title, "فيروز - صباح")
        self.prepare.assert_not_awaited()

    async def test_slow_direct_url_never_starts_second_download(self):
        # R84: قبل: بعد 25 ثانية يبدأ تحميل ثاني والأول بعده شغال (عمليتين deno تتزاحم). الحين ننتظر نفس الطلب
        async def never(*a):
            await asyncio.sleep(60)
        with patch.object(E, "run_music", new=never), self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(E.make_ready(E.Track(title="x", url="https://youtu.be/a")), 0.1)
        self.prepare.assert_not_awaited()

    async def test_missing_direct_url_falls_back_to_download(self):
        with patch.object(E, "run_music", new=AsyncMock(side_effect=RuntimeError("no direct audio url"))):
            await E.make_ready(E.Track(title="x", url="https://youtu.be/a"))
        self.prepare.assert_awaited_once()

    async def test_not_found_is_reported_not_downloaded(self):
        with patch.object(E, "run_music", new=AsyncMock(side_effect=E.MusicError("ما لقيت نتائج."))), \
                self.assertRaises(E.MusicError):
            await E.make_ready(E.Track(title="x", url="ytsearch1:zzzz"))
        self.prepare.assert_not_awaited()

    async def test_video_still_downloads(self):
        run = AsyncMock()
        with patch.object(E, "run_music", new=run):
            await E.make_ready(E.Track(title="x", url="https://youtu.be/a", video=True))
        run.assert_not_awaited()
        self.prepare.assert_awaited_once()

    async def test_prefetch_resolves_next_link_only(self):
        nxt = E.Track(title="B", url="ytsearch1:B")
        self.st.queue = [nxt]
        with patch.object(E, "run_music", new=AsyncMock(return_value=info())):
            E.prefetch_next(self.st)
            await asyncio.wait_for(asyncio.gather(*list(E._BG_TASKS)), 2)
        self.assertTrue(E.stream_fresh(nxt))
        self.prepare.assert_not_awaited()


class PlayFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved_sources = dict(E._SOURCE_MEMORY["sources"])
        self.saved_block = E._SOURCE_MEMORY.get("youtube_blocked_until", 0.0)
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["youtube_blocked_until"] = 0.0
        E._SEARCH_CACHE.clear()

    async def asyncTearDown(self):
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["sources"].update(self.saved_sources)
        E._SOURCE_MEMORY["youtube_blocked_until"] = self.saved_block
        E._SEARCH_CACHE.clear()

    async def test_play_name_has_no_search_step(self):
        from zina.music import commands as C
        msg = MagicMock()
        msg.chat.id, msg.chat.type, msg.message_id = -100, "supergroup", 7
        msg.from_user = SimpleNamespace(id=5, first_name="A", last_name=None, full_name="A", username=None)
        here = AsyncMock()
        with patch.object(E, "search_youtube", new=AsyncMock(side_effect=AssertionError("no search"))), \
                patch.object(C, "play_here", new=here), patch.object(E, "register", new=lambda t: None):
            await C._play_flow(msg, None, "فيروز صباح", MagicMock())
        track = here.await_args.args[2]
        self.assertEqual(track.url, "ytsearch1:فيروز صباح")


if __name__ == "__main__":
    unittest.main()
