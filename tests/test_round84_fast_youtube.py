"""R84: التشغيل أسرع — الطريقة السريعة (عميل visionos بدون deno ولا ملف المشغّل) أول، وبدائل تناسب yt-dlp الحالي،
وأوقات آخر التشغيلات تطلع بـ«فحص التحميل»."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina.music import doctor
from zina.music import engine as E

DIRECT = "https://rr1---sn-x.googlevideo.com/videoplayback?id=abc"


def info(**kw):
    base = {"id": "abc", "title": "t", "duration": 100, "webpage_url": "https://www.youtube.com/watch?v=abc",
            "url": DIRECT, "http_headers": {}}
    base.update(kw)
    return base


class Reset(unittest.TestCase):
    def setUp(self):
        self.saved = dict(E.YT_STATE)
        self.saved_sources = dict(E._SOURCE_MEMORY["sources"])
        self.saved_block = E._SOURCE_MEMORY.get("youtube_blocked_until", 0.0)
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["youtube_blocked_until"] = 0.0
        E.YT_STATE.update(blocked_until=float("-inf"), good_clients=None, good_until=float("-inf"),
                          fast_fails=0, fast_off_until=float("-inf"))
        self.seen = []

    def tearDown(self):
        E._SOURCE_MEMORY["sources"].clear()
        E._SOURCE_MEMORY["sources"].update(self.saved_sources)
        E._SOURCE_MEMORY["youtube_blocked_until"] = self.saved_block
        E.YT_STATE.clear()
        E.YT_STATE.update(self.saved)

    def once(self, ok=lambda opts: True, error="ERROR: timed out"):
        def run(url, **opts):
            self.seen.append(opts)
            if ok(opts):
                return info()
            raise Exception(error)
        return run


def is_fast(opts) -> bool:
    return (opts.get("extractor_args") or {}).get("youtube", {}).get("player_client") == ["visionos"]


class FastModeTests(Reset):
    def test_fast_mode_is_first_and_skips_js_player_and_cookies(self):
        with patch.object(E, "_extract_once", new=self.once()):
            self.assertEqual(E.ytdl_stream_info("ytsearch1:فيروز")["url"], DIRECT)
        self.assertEqual(len(self.seen), 1)                               # طلب واحد
        opts = self.seen[0]
        self.assertTrue(is_fast(opts))
        self.assertEqual(set(opts["extractor_args"]["youtube"]["player_skip"]), {"configs", "js"})   # بدون deno
        self.assertIsNone(opts["cookiefile"])                             # visionos ما يقبل الكوكيز
        self.assertEqual(opts["retries"], 1)                              # محاولة قصيرة
        self.assertEqual(E.YT_STATE["last_source"], "YouTube (سريع)")
        self.assertIsNone(E.YT_STATE["good_clients"])

    def test_fast_failure_tries_jsless_client_then_normal(self):
        def clients(o):
            return (o.get("extractor_args") or {}).get("youtube", {}).get("player_client")

        with patch.object(E, "_extract_once", new=self.once(ok=lambda o: clients(o) is None)), \
                patch.object(E, "has_cookies", return_value=False):
            E.ytdl_stream_info("https://youtu.be/abc", "x")
        self.assertEqual([clients(o) for o in self.seen], [["visionos"], ["ios_producer"], None])   # deno آخر شي
        self.assertNotIn("retries", self.seen[1])                         # أول محاولة بعد السريعة: كاملة
        self.assertFalse(E.youtube_blocked())

    def test_jsless_fallback_works_without_deno(self):
        with patch.object(E, "_extract_once", new=self.once(ok=lambda o: not is_fast(o))), \
                patch.object(E, "has_cookies", return_value=False):
            E.ytdl_stream_info("https://youtu.be/abc", "x")
        self.assertEqual(len(self.seen), 2)
        self.assertEqual(E.YT_STATE["good_clients"], ["ios_producer"])   # الأغنية الجاية تبدأ فيه بعد السريعة

    def test_fast_gone_error_does_not_skip_normal(self):
        # «للأطفال» مثلاً: السريعة تقول مو متاح، والعادي يشغّله ← ما نروح لساوندكلاود على طول
        with patch.object(E, "_extract_once", new=self.once(ok=lambda o: not is_fast(o),
                                                             error="ERROR: Video unavailable")), \
                patch.object(E, "soundcloud_stream_info") as sc, patch.object(E, "has_cookies", return_value=False):
            E.ytdl_stream_info("https://youtu.be/abc", "x")
        sc.assert_not_called()
        self.assertEqual(len(self.seen), 2)

    def test_two_fast_failures_pause_it(self):
        with patch.object(E, "_extract_once", new=self.once(ok=lambda o: not is_fast(o))):
            E.ytdl_stream_info("https://youtu.be/a", "x")
            self.assertTrue(E.fast_available())
            E.ytdl_stream_info("https://youtu.be/b", "x")
            self.assertFalse(E.fast_available())                          # فشلت مرتين ← نوقفها فترة
            self.seen.clear()
            E.ytdl_stream_info("https://youtu.be/c", "x")
        self.assertEqual([is_fast(o) for o in self.seen], [False])
        E.YT_STATE["fast_off_until"] = time.monotonic() - 1
        self.assertTrue(E.fast_available())

    def test_fast_time_not_counted_against_budget(self):
        clock = [100.0]

        def run(url, **opts):
            self.seen.append(opts)
            if is_fast(opts):
                clock[0] += E.STREAM_BUDGET + 5                           # السريعة طوّلت وفشلت
                raise Exception("ERROR: timed out")
            return info()

        with patch.object(E, "_extract_once", new=run), patch.object(E.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertEqual(E.ytdl_stream_info("https://youtu.be/a", "x")["url"], DIRECT)
        self.assertEqual(len(self.seen), 2)                               # العادي انجرب بعدها

    def test_video_does_not_use_fast_mode(self):
        calls = []

        def once(url, **opts):
            calls.append(opts)
            return {"title": "v"}, "/tmp/v.mp4"

        with patch.object(E, "_download_once", new=once):
            E.ytdl_download("https://youtu.be/a", "x", video=True)
        self.assertFalse(is_fast(calls[0]))

    def test_download_also_uses_fast_mode(self):
        calls = []

        def once(url, **opts):
            calls.append(opts)
            return {"title": "a"}, "/tmp/a.m4a"

        with patch.object(E, "_download_once", new=once):
            E.ytdl_download("https://youtu.be/a", "x")
        self.assertTrue(is_fast(calls[0]))

    def test_soundcloud_links_unchanged(self):
        with patch.object(E, "_extract_once", new=self.once()):
            E.ytdl_stream_info("https://soundcloud.com/a/b")
        self.assertEqual(self.seen, [{}])


class ClientListTests(unittest.TestCase):
    def test_no_dead_or_po_token_clients(self):
        from yt_dlp.extractor.youtube._base import INNERTUBE_CLIENTS

        for pool in (E.YT_ALT_CLIENTS, E.YT_ALT_CLIENTS_COOKIES):
            for clients in pool:
                for name in clients:
                    self.assertIn(name, INNERTUBE_CLIENTS)
                    self.assertNotIn(name, {"android_vr", "web_embedded", "tv_simply", "web_safari", "mweb"})
                    policy = INNERTUBE_CLIENTS[name].get("GVS_PO_TOKEN_POLICY") or {}
                    self.assertFalse(any(p.required for p in policy.values()), name)
        self.assertIn("visionos", INNERTUBE_CLIENTS)
        self.assertFalse(INNERTUBE_CLIENTS["visionos"].get("REQUIRE_JS_PLAYER", True))   # بدون deno
        for name in E.YT_ALT_CLIENTS_COOKIES[0] + E.YT_ALT_CLIENTS_COOKIES[1]:
            self.assertTrue(INNERTUBE_CLIENTS[name].get("SUPPORTS_COOKIES"), name)

    def test_unknown_clients_are_filtered(self):
        with patch.object(E, "_known_clients", return_value={"tv"}), patch.object(E, "has_cookies", return_value=False):
            self.assertEqual(E.alt_clients(), [["tv"]])
        with patch.object(E, "_known_clients", return_value=None), patch.object(E, "has_cookies", return_value=True):
            self.assertEqual(E.alt_clients(), [list(c) for c in E.YT_ALT_CLIENTS_COOKIES])

    def test_real_yt_dlp_accepts_fast_options(self):
        from yt_dlp import YoutubeDL

        with YoutubeDL(E._ydl_opts(skip_download=True, **E._clients_args(E.FAST_MODE))) as ydl:
            self.assertIsNone(ydl.params.get("cookiefile"))
            self.assertEqual(ydl.params["extractor_args"]["youtube"]["player_client"], ["visionos"])


class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = SimpleNamespace(play=AsyncMock(), pause=AsyncMock(), resume=AsyncMock(), leave_call=AsyncMock())
        self.p = patch.object(E, "CALLS", self.calls)
        self.p.start()
        self.st = E.get_state(-84)
        E.PLAY_TIMES.clear()

    async def asyncTearDown(self):
        await E.cancel_background()
        self.p.stop()
        E.STATES.pop(-84, None)
        E.PLAY_TIMES.clear()

    async def test_start_track_records_timing_without_personal_data(self):
        t = E.Track(title="عنوان خاص", url="https://youtu.be/abc", requester="Badr", requester_id=8)
        t.stream_url, t.stream_at = DIRECT, time.monotonic()
        with patch.object(E, "show_panel", new=AsyncMock()), patch.object(E, "record_play"), \
                patch.object(E, "_stats_bump"):
            self.assertEqual(await E.start_track(self.st, t, waited=2.34), "ok")
        item = E.PLAY_TIMES[-1]
        self.assertEqual(item["prepare"], 2.3)
        self.assertTrue(item["direct"])
        self.assertEqual(set(item), {"prepare", "call", "source", "direct", "at"})
        self.assertNotIn("Badr", str(item))
        self.assertNotIn("عنوان خاص", str(item))

    async def test_doctor_shows_last_play_times(self):
        E.PLAY_TIMES.append({"prepare": 1.5, "call": 0.8, "source": "YouTube (سريع)", "direct": True, "at": 0})
        with patch.object(E, "ytdl_search", return_value=[{"id": "x"}]), \
                patch.object(doctor, "_try_download", return_value=(True, "10 KB بـ1.0 ثانية")), \
                patch.object(doctor, "_time_link", return_value="1.0 ث"), \
                patch.object(E, "soundcloud_search", return_value=[]):
            lines = doctor.diagnose_sync()
        text = "\n".join(lines)
        self.assertIn("⚡ السريع", text)
        self.assertIn("2.3 ث = تجهيز 1.5 + دخول المكالمة 0.8", text)
        self.assertIn("رابط الصوت للمقارنة", text)


if __name__ == "__main__":
    unittest.main()
