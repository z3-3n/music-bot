"""ZEENA PLAY المرحلة 0: التحقق من initData، معلومات السيرفر، سيرفر الاختبار + اختبارات HTTP/WebSocket،
وتشغيل الأنفاق بعمليات حقيقية (برامج وهمية بدل cloudflared/tailscale لأن بيئة الاختبار ما توصل لهم)."""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from zina.gamehub import auth, probe, sysinfo, tunnel

TOKEN = "123456:TEST-token"


def signed(fields: dict, token: str = TOKEN) -> str:
    from urllib.parse import urlencode

    data = dict(fields)
    data["hash"] = auth.sign(data, token)
    return urlencode(data)


class InitDataTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000
        self.base = {"auth_date": str(self.now - 30), "query_id": "AAE",
                     "user": json.dumps({"id": 42, "first_name": "Ali & =x"}), "signature": "sig-stays-in"}

    def test_valid(self):
        info = auth.verify_init_data(signed(self.base), TOKEN, now=self.now)
        self.assertEqual(info["user"]["id"], 42)
        self.assertEqual(info["user"]["first_name"], "Ali & =x")

    def test_rejections(self):
        raw = signed(self.base)
        cases = {
            "bad_hash": raw.replace("Ali", "Bob"),
            "no_hash": raw.split("&hash=")[0],
            "empty": "",
            "duplicate": raw + "&user=%7B%22id%22%3A1%7D",
        }
        for reason, value in cases.items():
            with self.assertRaises(auth.InitDataError) as ctx:
                auth.verify_init_data(value, TOKEN, now=self.now)
            self.assertEqual(ctx.exception.reason, reason)
        with self.assertRaises(auth.InitDataError) as ctx:
            auth.verify_init_data(raw, "999:other", now=self.now)
        self.assertEqual(ctx.exception.reason, "bad_hash")
        with self.assertRaises(auth.InitDataError) as ctx:
            auth.verify_init_data(raw, TOKEN, now=self.now + 2 * 86400)
        self.assertEqual(ctx.exception.reason, "expired")
        future = dict(self.base, auth_date=str(self.now + 3600))
        with self.assertRaises(auth.InitDataError) as ctx:
            auth.verify_init_data(signed(future), TOKEN, now=self.now)
        self.assertEqual(ctx.exception.reason, "future")

    def test_signature_is_part_of_check_string(self):
        raw = signed(self.base)
        without = raw.replace("signature=sig-stays-in&", "").replace("&signature=sig-stays-in", "")
        with self.assertRaises(auth.InitDataError):
            auth.verify_init_data(without, TOKEN, now=self.now)


class SysinfoTests(unittest.TestCase):
    def test_snapshot_and_process_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = sysinfo.snapshot(Path(tmp))
        for key in ("arch", "cpu_count", "host_ram_mb", "bot_rss_mb", "root", "exec_ok", "disk_free_mb"):
            self.assertIn(key, snap)
        self.assertTrue(snap["exec_ok"])
        self.assertGreater(sysinfo.rss_bytes(os.getpid()), 1_000_000)
        self.assertIsNotNone(sysinfo.cpu_ticks(os.getpid()))
        self.assertGreaterEqual(sysinfo.process_age_seconds(os.getpid()), 0)
        sampler = sysinfo.CpuSampler({"me": os.getpid()})
        sum(i * i for i in range(200000))
        result = sampler.result()["me"]
        self.assertIsNotNone(result["cpu_percent"])
        self.assertGreater(result["peak_rss_mb"], 1)

    def test_lines_render(self):
        snap = sysinfo.snapshot(Path(tempfile.gettempdir()))
        text = "\n".join(probe.system_lines(snap, [{"label": "x", "target": "a:1", "ok": False, "error": "nope"}]))
        self.assertIn("الرام المسموح لك", text)
        self.assertIn("❌ x — nope", text)


FAKE_CLOUDFLARED = """#!{py}
import sys, time, os
if "--version" in sys.argv:
    print("cloudflared version 2026.11.0 (fake)"); sys.exit(0)
sys.stderr.write("INF Requesting new quick Tunnel on trycloudflare.com...\\n")
sys.stderr.write("INF |  https://fake-%d.trycloudflare.com  |\\n" % os.getpid())
sys.stderr.write("INF Registered tunnel connection connIndex=0 location=fra08 protocol=quic\\n")
sys.stderr.flush()
time.sleep(300)
"""

FAKE_TAILSCALED = """#!{py}
import sys, time
if "--version" in sys.argv:
    print("1.90.0 (fake)"); sys.exit(0)
time.sleep(300)
"""

FAKE_TAILSCALE = """#!{py}
import json, os, sys, time
data = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
status_file = os.path.join(data, "fake_status.json")
args = [a for a in sys.argv[1:] if not a.startswith("--socket=")]
if args[:1] == ["version"]:
    print("1.90.0 (fake)"); sys.exit(0)
if args[:2] == ["status", "--json"]:
    if os.path.exists(status_file):
        print(open(status_file).read())
    else:
        print(json.dumps({{"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/fake123"}}))
    sys.exit(0)
if args[:1] == ["up"]:
    time.sleep(300)
if args[:2] == ["funnel", "reset"]:
    sys.exit(0)
if args[:2] == ["funnel", "status"]:
    print("# Funnel on:\\n#     - https://zeena-play.tail1.ts.net\\n"); sys.exit(0)
if args[:1] == ["funnel"]:
    print("Available on the internet:\\n\\nhttps://zeena-play.tail1.ts.net/\\n|-- / proxy " + args[-1]); sys.exit(0)
print("unknown", args); sys.exit(1)
"""


class TunnelHarness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        data = self.tmp / "gamehub_data"
        self.patches = [
            patch.object(tunnel, "DATA_DIR", data), patch.object(tunnel, "BIN_DIR", data / "bin"),
            patch.object(tunnel, "STATE_FILE", data / "tunnel_state.json"),
            patch.object(probe, "REPORT_FILE", data / "probe_report.json"),
            patch.dict(probe.URL_REWRITE, {}, clear=True),
        ]
        for p in self.patches:
            p.start()
        (data / "bin").mkdir(parents=True)
        for name, body in (("cloudflared", FAKE_CLOUDFLARED), ("tailscaled", FAKE_TAILSCALED),
                           ("tailscale", FAKE_TAILSCALE)):
            path = data / "bin" / name
            path.write_text(body.format(py=sys.executable))
            path.chmod(0o755)
        self.data = data
        self.port = await probe.start_server()
        probe.URL_REWRITE["*"] = f"http://127.0.0.1:{self.port}"
        self.progress = AsyncMock()

    async def asyncTearDown(self):
        await tunnel.CloudflareQuick().stop()
        await tunnel.Tailscale().stop(reset_funnel=False)
        await probe.stop_server()
        for p in reversed(self.patches):
            p.stop()


class ProbeServerTests(TunnelHarness):
    async def test_full_check_local(self):
        check = await probe.full_check(f"http://127.0.0.1:{self.port}", ready_timeout=10, hold=2,
                                       pids={"bot": os.getpid()})
        self.assertTrue(probe.passed(check), check)
        self.assertEqual(check["ws_concurrent"]["connected"], probe.CONCURRENT)
        self.assertEqual(check["http"]["download_bytes"], 512 * 1024)
        self.assertIn("bot", check["load_usage"])

    async def test_auth_endpoint_and_phone_callback(self):
        import aiohttp

        got = []

        async def on_phone(user, results, host):
            got.append((user["id"], results))

        raw = signed({"auth_date": str(int(time.time())), "user": json.dumps({"id": 7, "first_name": "S"})})
        with patch("zina.config.BOT_TOKEN", TOKEN), patch.dict(probe.SERVER, {"on_phone": on_phone}):
            async with aiohttp.ClientSession() as s:
                base = f"http://127.0.0.1:{self.port}"
                async with s.post(base + "/zp/auth", json={"initData": raw, "results": {"ws": "ok"}}) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual((await r.json())["id"], 7)
                async with s.post(base + "/zp/auth", json={"initData": raw.replace("S", "X")}) as r:
                    self.assertEqual(r.status, 401)
                async with s.get(base + "/zp/") as r:
                    self.assertIn("ZEENA PLAY", await r.text())
            await asyncio.sleep(0.05)
        self.assertEqual(got, [(7, {"ws": "ok"})])


class CloudflareTests(TunnelHarness):
    async def test_quick_tunnel_flow(self):
        res = await probe.test_cloudflare(self.progress, hold=1)
        self.assertTrue(res["ok"], res)
        self.assertRegex(res["url"], r"https://fake-\d+\.trycloudflare\.com")
        self.assertEqual(res["protocol"], "quic")
        self.assertTrue(res["restart"]["ok"])
        self.assertFalse(res["restart"]["same_url"])          # Quick Tunnel: رابط جديد بعد إعادة التشغيل
        self.assertIn("cloudflared", res["check"]["load_usage"])
        text = "\n".join(probe.tunnel_lines(res))
        self.assertIn("نجح ✅", text)
        self.assertIn("الرابط تغيّر", text)

    async def test_adopt_after_restart_and_stop(self):
        cf = tunnel.CloudflareQuick()
        url = await cf.start(self.port)
        pid = cf.pid
        fresh = tunnel.CloudflareQuick()                        # = البوت بعد os.execv (نفس العملية، كائنات جديدة)
        self.assertTrue(fresh.adopt())
        self.assertEqual((fresh.pid, fresh.url), (pid, url))
        await fresh.stop()
        self.assertFalse(tunnel.pid_alive(pid, "cloudflared"))
        self.assertFalse(tunnel.CloudflareQuick().adopt())

    async def test_crash_reported(self):
        (self.data / "bin" / "cloudflared").write_text(f"#!{sys.executable}\nimport sys\n"
                                                       "if '--version' in sys.argv: print('v'); sys.exit(0)\n"
                                                       "print('ERR failed to request quick Tunnel'); sys.exit(1)\n")
        res = await probe.test_cloudflare(self.progress, hold=1)
        self.assertFalse(res["ok"])
        self.assertIn("failed to request quick Tunnel", res["error"])


class TailscaleTests(TunnelHarness):
    async def test_funnel_flow_with_login(self):
        urls = []

        async def notify(url):
            urls.append(url)
            (self.data / "fake_status.json").write_text(json.dumps({
                "BackendState": "Running", "Self": {"DNSName": "zeena-play.tail1.ts.net.", "KeyExpiry": "2027-06-01T00:00:00Z"}}))

        res = await probe.test_tailscale(self.progress, notify, hold=1)
        self.assertTrue(res["ok"], res)
        self.assertEqual(urls, ["https://login.tailscale.com/a/fake123"])
        self.assertEqual(res["url"], "https://zeena-play.tail1.ts.net")
        self.assertTrue(res["restart"]["ok"])
        self.assertTrue(res["restart"]["same_url"])            # Tailscale: نفس الرابط بعد إعادة التشغيل
        self.assertFalse(res["restart"]["needed_login"])
        text = "\n".join(probe.tunnel_lines(res))
        self.assertIn("نفس الرابط ✅", text)
        self.assertIn("Key expiry", text)

    async def test_daemon_crash_reported(self):
        (self.data / "bin" / "tailscaled").write_text(
            f"#!{sys.executable}\nimport sys\nif '--version' in sys.argv: print('v'); sys.exit(0)\n"
            "print('wgengine.NewUserspaceEngine: permission denied'); sys.exit(1)\n")
        res = await probe.test_tailscale(self.progress, AsyncMock(), hold=1)
        self.assertFalse(res["ok"])
        self.assertIn("permission denied", res["error"])


class RouterTests(TunnelHarness):
    async def test_owner_private_only(self):
        from types import SimpleNamespace

        from zina.gamehub import router as gh

        reply = AsyncMock()
        msg = SimpleNamespace(from_user=SimpleNamespace(id=5), chat=SimpleNamespace(type="private"), reply=reply)
        with patch("zina.config.OWNER_IDS", {9}):
            self.assertFalse(await gh._allowed(msg))
            self.assertIn("لمطور البوت", reply.await_args.args[0])
            msg.from_user.id = 9
            msg.chat.type = "supergroup"
            self.assertFalse(await gh._allowed(msg))
            msg.chat.type = "private"
            self.assertTrue(await gh._allowed(msg))

    async def test_summary_and_persistent_bring_up(self):
        from zina.gamehub import router as gh

        res = await probe.test_cloudflare(self.progress, hold=1)
        snap = sysinfo.snapshot(self.data)
        text = "\n".join(gh._summary(snap, [res]))
        self.assertIn("2) Cloudflare Tunnel كبديل: ✅", text)
        self.assertIn("3) WebSocket عبر النفق: Cloudflare ✅", text)
        self.assertIn("6) بدون صلاحيات خاصة", text)
        # وضع الاستمرار: البوت «يرستر» ← النفق الحي يتبنّى بنفس الرابط
        out1 = await gh.bring_up(prefer_ts=False)
        await probe.stop_server()                                  # = سيرفر الاختبار مات مع الريستارت
        out2 = await gh.bring_up(prefer_ts=False)
        self.assertTrue(out2["cloudflare"]["adopted"])
        self.assertEqual(out1["cloudflare"]["url"], out2["cloudflare"]["url"])
        await gh.stop_all()
        self.assertFalse(tunnel.CloudflareQuick().adopt())


from dispatcher_harness import DispatcherHarness, OWNER_ID  # noqa: E402
from aiogram import methods as M  # noqa: E402
from aiogram.types import User  # noqa: E402


class DispatcherTests(DispatcherHarness):
    async def test_host_check_reaches_gamehub(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        with patch("zina.config.OWNER_IDS", {OWNER_ID}), \
                patch("zina.gamehub.sysinfo.connectivity", AsyncMock(return_value=[])):
            await self.say_private(owner, "فحص الاستضافة")
        texts = [getattr(c, "text", "") or "" for c in self.calls if isinstance(c, (M.SendMessage, M.EditMessageText))]
        self.assertTrue(any("فحص الاستضافة (ZEENA PLAY)" in t for t in texts), texts)


if __name__ == "__main__":
    unittest.main()
