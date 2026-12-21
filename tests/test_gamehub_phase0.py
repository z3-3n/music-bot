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
VERSIONS = {"cloudflared": tunnel.CLOUDFLARED_VERSION, "tailscale": tunnel.TAILSCALE_VERSION,
            "tailscaled": tunnel.TAILSCALE_VERSION}


def trust(path: Path) -> None:
    """البرامج الوهمية: نسجّل بصمتها كأنها نزلت وانتحقق منها (وإلا ensure بيحاول ينزل من النت)."""
    tunnel.record_binary(path, VERSIONS[path.name])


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
    key_arg = [a for a in args if a.startswith("--auth-key")]
    info = {{"argv": sys.argv, "env_has_key": "TS_AUTHKEY" in os.environ, "env_has_token": "BOT_TOKEN" in os.environ}}
    if key_arg and key_arg[0].startswith("--auth-key=file:"):
        path = key_arg[0].split("file:", 1)[1]
        info["file_content"] = open(path).read()
        info["file_mode"] = oct(os.stat(path).st_mode & 0o777)
    open(os.path.join(data, "up_capture.json"), "w").write(json.dumps(info))
    print("up started", " ".join(sys.argv)); sys.stdout.flush()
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
            trust(path)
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
        probe.reset_limits()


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
        with patch("zina.config.BOT_TOKEN", TOKEN), patch("zina.config.OWNER_IDS", {7}), \
                patch.dict(probe.SERVER, {"on_phone": on_phone}):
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
        self.assertEqual(got, [(7, {"ws": "ok", "srv_ws": "no_tid"})])   # srv_ws يكتبه السيرفر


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
        trust(self.data / "bin" / "cloudflared")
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
        trust(self.data / "bin" / "tailscaled")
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



# ═══════════════════════════ التحصين الأمني (R81-sec) ═══════════════════════════
def owner_msg(owner: int = 9):
    from types import SimpleNamespace

    return SimpleNamespace(from_user=SimpleNamespace(id=owner), chat=SimpleNamespace(type="private", id=owner),
                           reply=AsyncMock(), answer=AsyncMock(), bot=AsyncMock())


class SecAuthOwnerTests(TunnelHarness):
    """#1 نتيجة الجوال تنقبل من المطور الأساسي بس — initData الصحيح من أي حساب ثاني = 403 وما يوصل للبوت."""

    async def test_only_owner_result_accepted(self):
        import aiohttp

        got = []

        async def on_phone(user, results, host):
            got.append(user["id"])

        def raw_for(uid):
            return signed({"auth_date": str(int(time.time())), "user": json.dumps({"id": uid, "first_name": "U"})})

        base = f"http://127.0.0.1:{self.port}"
        with patch("zina.config.BOT_TOKEN", TOKEN), patch.dict(probe.SERVER, {"on_phone": on_phone, "auth_forbidden": 0}):
            async with aiohttp.ClientSession() as s:
                with patch("zina.config.OWNER_IDS", {9, 3}):        # الأساسي = أصغر رقم (3)
                    for uid, status in ((55, 403), (9, 403), (3, 200)):
                        async with s.post(base + "/zp/auth", json={"initData": raw_for(uid), "results": {"ws": "ok"}}) as r:
                            self.assertEqual(r.status, status, uid)
                            if status == 403:
                                self.assertEqual((await r.json())["reason"], "forbidden")
                with patch("zina.config.OWNER_IDS", set()):           # بدون مطور = ما نقبل أحد
                    async with s.post(base + "/zp/auth", json={"initData": raw_for(3), "results": {}}) as r:
                        self.assertEqual(r.status, 403)
                with patch("zina.config.OWNER_IDS", {3}):
                    async with s.post(base + "/zp/auth", data="[1,2]") as r:      # جسم مو كائن
                        self.assertEqual(r.status, 400)
            await asyncio.sleep(0.05)
            self.assertEqual(probe.SERVER["auth_forbidden"], 3)
        self.assertEqual(got, [3])

    async def test_on_phone_ignores_non_owner(self):
        from zina.gamehub import router as gh

        bot = AsyncMock()
        with patch.dict(gh.RUN, {"bot": bot}), patch("zina.config.OWNER_IDS", {9}):
            await gh._on_phone({"id": 10}, {"ws": "ok"}, "h")
            bot.send_message.assert_not_awaited()
            await gh._on_phone({"id": 9}, {"ws": "ok"}, "h")
            bot.send_message.assert_awaited_once()


class SecAuthKeyTests(TunnelHarness):
    """#2 مفتاح Tailscale: ملف 600 مؤقت + ‎--auth-key=file:‎، ما يظهر بسطر الأوامر ولا البيئة ولا السجل، وينحذف."""

    async def test_key_passed_as_file_and_removed(self):
        key = "tskey-auth-kSECRET123-ABCDEFGHIJ"

        async def notify(url):
            (self.data / "fake_status.json").write_text(json.dumps({"BackendState": "Running", "Self": {}}))

        ts = tunnel.Tailscale()
        with patch.dict(os.environ, {"TS_AUTHKEY": key, "BOT_TOKEN": "123:secret"}):
            await ts.start_daemon()
            await ts.login(notify, timeout=30)
        cap = json.loads((self.data / "up_capture.json").read_text())
        argv = " ".join(cap["argv"])
        self.assertNotIn(key, argv)
        self.assertIn("--auth-key=file:", argv)
        self.assertEqual(cap["file_content"], key)
        self.assertEqual(cap["file_mode"], "0o600")
        self.assertFalse(cap["env_has_key"])                   # العمليات الفرعية ما ترث TS_AUTHKEY
        self.assertFalse(cap["env_has_token"])                 # ولا توكن البوت
        self.assertFalse(ts.temp_key.exists())                 # الملف انحذف بعد الدخول
        self.assertNotIn(key, ts.up_log.read_text() if ts.up_log.exists() else "")
        self.assertNotIn(key, tunnel.tail(ts.up_log, 50))

    async def test_redact_and_esc_hide_keys(self):
        text = "failed: tskey-auth-kAAA-BBB invalid"
        self.assertEqual(tunnel.redact(text), "failed: tskey-*** invalid")
        self.assertNotIn("kAAA", probe._esc(text))
        self.assertNotIn("kAAA", "\n".join(probe.tunnel_lines({"name": "tailscale", "ok": False, "error": text})))

    async def test_missing_key_file_rejected(self):
        with patch.dict(os.environ, {"TS_AUTHKEY_FILE": str(self.tmp / "nope")}):
            with self.assertRaises(tunnel.TunnelError):
                tunnel.Tailscale().auth_key_file()


class SecDownloadTests(unittest.IsolatedAsyncioTestCase):
    """#3 نسخ مثبّتة + التحقق من SHA256 قبل ما ينحفظ الملف، وإعادة فحص البرامج الموجودة."""

    async def asyncSetUp(self):
        from aiohttp import web

        self.payload = os.urandom(300_000)
        app = web.Application()
        app.router.add_get("/f", lambda _r: web.Response(body=self.payload))
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        port = probe.free_port()
        await web.TCPSite(self.runner, "127.0.0.1", port).start()
        self.url = f"http://127.0.0.1:{port}/f"
        self.tmp = Path(tempfile.mkdtemp())

    async def asyncTearDown(self):
        await self.runner.cleanup()

    async def test_hash_match_and_mismatch(self):
        import hashlib

        good = hashlib.sha256(self.payload).hexdigest()
        dest = self.tmp / "bin" / "x"
        self.assertEqual(await tunnel.download(self.url, dest, sha256=good), len(self.payload))
        self.assertEqual(dest.read_bytes(), self.payload)
        bad = self.tmp / "bin" / "y"
        with self.assertRaises(tunnel.TunnelError) as ctx:
            await tunnel.download(self.url, bad, sha256="0" * 64)
        self.assertIn("بصمة", str(ctx.exception))
        self.assertFalse(bad.exists())
        self.assertFalse(bad.with_suffix(".part").exists())    # الملف الغلط انحذف
        with self.assertRaises(tunnel.TunnelError):
            await tunnel.download(self.url, bad, sha256="")      # بدون بصمة = ما ننزل
        self.assertFalse(bad.exists())

    def test_pins(self):
        self.assertNotIn("latest", tunnel.CLOUDFLARED_URL)
        for table in (tunnel.CLOUDFLARED_SHA256, tunnel.TAILSCALE_SHA256):
            self.assertEqual(set(table), {"amd64", "arm64", "arm", "386"})
            for digest in table.values():
                self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(tunnel.CLOUDFLARED_VERSION, "2026.12.2")
        self.assertEqual(tunnel.TAILSCALE_VERSION, "1.106.6")

    async def test_existing_binary_rechecked(self):
        data = self.tmp / "gamehub_data"
        with patch.object(tunnel, "DATA_DIR", data), patch.object(tunnel, "BIN_DIR", data / "bin"):
            cf = tunnel.CloudflareQuick()
            cf.bin.parent.mkdir(parents=True)
            cf.bin.write_text(f"#!{sys.executable}\nprint('cloudflared version fake')\n")
            cf.bin.chmod(0o755)
            fake_dl = AsyncMock(side_effect=tunnel.TunnelError("blocked in test"))
            with patch.object(tunnel, "download", fake_dl):
                with self.assertRaises(tunnel.TunnelError):       # موجود بس ما انتحقق منه ← ينعاد تحميله
                    await cf.ensure()
                url = fake_dl.await_args.args[0]
                self.assertIn("/download/2026.12.2/", url)
                self.assertEqual(fake_dl.await_args.kwargs["sha256"], tunnel.CLOUDFLARED_SHA256[sysinfo.arch()])
                self.assertFalse(cf.bin.exists())                  # الملف اللي ما نثق فيه انحذف قبل التحميل
                cf.bin.write_text(f"#!{sys.executable}\nprint('cloudflared version fake')\n")
                cf.bin.chmod(0o755)
                tunnel.record_binary(cf.bin, tunnel.CLOUDFLARED_VERSION)
                fake_dl.reset_mock()
                self.assertIn("fake", await cf.ensure())          # موثوق ← بدون تحميل
                fake_dl.assert_not_awaited()
                with cf.bin.open("a") as fh:                       # أحد عدّل الملف بعدين
                    fh.write("# tampered\n")
                self.assertFalse(tunnel.binary_trusted(cf.bin, tunnel.CLOUDFLARED_VERSION))
                with self.assertRaises(tunnel.TunnelError):
                    await cf.ensure()
                fake_dl.assert_awaited_once()
                tunnel.record_binary(cf.bin.parent / "cloudflared", "2025.1.0") if cf.bin.exists() else None
                self.assertFalse(tunnel.binary_trusted(cf.bin, tunnel.CLOUDFLARED_VERSION))


class SecLimitTests(TunnelHarness):
    """#4 حدود /zp/blob (لكل IP وللكل، بالعدد والحجم) و /zp/ws (اتصالات، رسائل، حجم، عمر)."""

    def test_sliding_limit(self):
        lim = probe.SlidingLimit(3, 1000, window=10)
        self.assertTrue(all(lim.allow("a", 100, now=0) for _ in range(3)))
        self.assertFalse(lim.allow("a", 1, now=1))               # العدد
        self.assertTrue(lim.allow("b", 900, now=1))
        self.assertFalse(lim.allow("b", 200, now=2))             # الحجم
        self.assertTrue(lim.allow("a", 100, now=11))             # النافذة مشت
        small = probe.SlidingLimit(5, max_keys=2)
        for key in "xyz":
            small.allow(key, now=0)
        self.assertEqual(len(small.hits), 2)                      # الذاكرة محدودة

    async def test_blob_limits(self):
        import aiohttp

        base = f"http://127.0.0.1:{self.port}/zp/blob?kb=512"
        with patch.dict(probe.LIMITS, {"blob_ip": probe.SlidingLimit(2, 10 ** 9),
                                       "blob_all": probe.SlidingLimit(3, 10 ** 9)}):
            async with aiohttp.ClientSession() as s:
                codes = []
                for ip in ("1.1.1.1", "1.1.1.1", "1.1.1.1", "2.2.2.2", "3.3.3.3"):
                    async with s.get(base, headers={"X-Forwarded-For": ip, "Tailscale-Funnel-Request": "?1"}) as r:
                        await r.read()
                        codes.append(r.status)
        self.assertEqual(codes, [200, 200, 429, 200, 429])       # الثالث: حد الـ IP — الخامس: الحد الكلي
        with patch.dict(probe.LIMITS, {"blob_ip": probe.SlidingLimit(100, 700 * 1024),
                                       "blob_all": probe.SlidingLimit(100, 10 ** 9)}):
            async with aiohttp.ClientSession() as s:
                codes = []
                for _ in range(2):
                    async with s.get(base) as r:
                        await r.read()
                        codes.append(r.status)
        self.assertEqual(codes, [200, 429])                       # حد الحجم بالدقيقة

    def test_client_ip_trusts_only_tunnel_headers(self):
        from types import SimpleNamespace

        def req(headers, remote="127.0.0.1"):
            return SimpleNamespace(headers=headers, remote=remote)

        self.assertEqual(probe.client_ip(req({"Host": "a-b.trycloudflare.com", "CF-Connecting-IP": "5.5.5.5",
                                              "X-Forwarded-For": "6.6.6.6"})), "5.5.5.5")
        self.assertEqual(probe.client_ip(req({"Host": "zeena.tail1.ts.net", "Tailscale-Funnel-Request": "?1",
                                              "X-Forwarded-For": "7.7.7.7"})), "7.7.7.7")
        # بدون هيدر Funnel: X-Forwarded-For و CF-Connecting-IP من الزائر ما ينصدقون
        self.assertEqual(probe.client_ip(req({"Host": "zeena.tail1.ts.net", "X-Forwarded-For": "8.8.8.8",
                                              "CF-Connecting-IP": "9.9.9.9"})), "127.0.0.1")

    async def test_ws_caps(self):
        import aiohttp

        url = f"ws://127.0.0.1:{self.port}/zp/ws"
        async with aiohttp.ClientSession() as s:
            with patch.object(probe, "WS_MAX_OPEN_IP", 2):
                a = await s.ws_connect(url)
                b = await s.ws_connect(url)
                with self.assertRaises(aiohttp.WSServerHandshakeError) as ctx:
                    await s.ws_connect(url)
                self.assertEqual(ctx.exception.status, 429)
                await a.close()
                await b.close()
                await asyncio.sleep(0.05)
                self.assertEqual(probe.SERVER["ws_open"], 0)
                c = await s.ws_connect(url)                       # بعد ما قفلوا يرجع يسمح
                await c.close()
            with patch.object(probe, "WS_MAX_MSGS", 3):
                ws = await s.ws_connect(url)
                for i in range(3):
                    await ws.send_str(f"m{i}")
                    self.assertEqual((await ws.receive()).data, f"m{i}")
                await ws.send_str("m3")
                msg = await ws.receive()
                self.assertEqual(msg.type, aiohttp.WSMsgType.CLOSE)
                self.assertEqual(ws.close_code, 4009)
            ws = await s.ws_connect(url)
            await ws.send_str("x" * (probe.WS_MAX_MSG_SIZE + 10))
            msg = await ws.receive()
            self.assertIn(msg.type, (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED))
            self.assertEqual(ws.close_code, 1009)                 # الرسالة أكبر من المسموح
            with patch.object(probe, "WS_MAX_LIFETIME", 1):
                ws = await s.ws_connect(url)
                msg = await asyncio.wait_for(ws.receive(), 5)
                self.assertEqual(msg.type, aiohttp.WSMsgType.CLOSE)
                self.assertEqual(ws.close_code, 4010)             # عمر الاتصال خلص
            with patch.dict(probe.LIMITS, {"ws_ip": probe.SlidingLimit(1)}):
                ws = await s.ws_connect(url)
                await ws.close()
                with self.assertRaises(aiohttp.WSServerHandshakeError):
                    await s.ws_connect(url)

    async def test_self_test_fits_default_limits(self):
        # الاختبار الكامل (مرتين = نفقين) لازم يمر تحت الحدود الافتراضية بدون ما ينحظر
        base = f"http://127.0.0.1:{self.port}"
        before = probe.SERVER["limited"]
        for _ in range(2):
            check = await probe.full_check(base, ready_timeout=10, hold=1)
            self.assertTrue(probe.passed(check), check)
        self.assertEqual(probe.SERVER["limited"], before)


class SecSanitizeTests(unittest.IsolatedAsyncioTestCase):
    """#6 أرقام الجوال تتحول لأرقام محدودة وكل النصوص تتهرّب — #7 الأخطاء بالتقارير تتهرّب."""

    async def test_phone_values_sanitized(self):
        from zina.gamehub import router as gh

        bot = AsyncMock()
        evil = {"ws": "ok", "auth": "ok", "in_telegram": True, "platform": "<a href='x'>p</a>",
                "ws_median": "<b>1</b>", "ws_max": float("inf"), "dl_kb_s": -5}
        with patch.dict(gh.RUN, {"bot": bot}), patch("zina.config.OWNER_IDS", {9}):
            await gh._on_phone({"id": 9, "first_name": "<i>me</i>"}, evil, "<host>")
            text = bot.send_message.await_args.args[1]
            for raw in ("<a ", "<b>1", "<i>", "<host>", "inf"):
                self.assertNotIn(raw, text)
            self.assertIn("&lt;host&gt;", text)
            self.assertIn("متوسط الرد ?ms (أعلى ?ms)", text)
            self.assertIn("التحميل لجوالك: ? KB/ث", text)
            bot.send_message.reset_mock()
            await gh._on_phone({"id": 9}, {"ws_median": 41.6, "ws_max": 120, "dl_kb_s": 99999999, "x": True}, "h")
            text = bot.send_message.await_args.args[1]
            self.assertIn("متوسط الرد 42ms (أعلى 120ms)", text)
            self.assertIn("? KB/ث", text)                          # فوق الحد المعقول
        self.assertEqual(gh._num(True, 10), "?")
        self.assertEqual(gh._num(float("nan"), 10), "?")

    def test_report_errors_escaped(self):
        snap = {"exec_ok": False, "exec_error": "<script>alert(1)</script>" + "&" * 400}
        text = "\n".join(probe.system_lines(snap, [{"label": "<L>", "ok": False, "error": "<e>&"}]))
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;", text)
        self.assertNotIn("<L>", text)
        self.assertIn("&lt;e&gt;&amp;", text)
        self.assertNotRegex(text, r"&(?!amp;|lt;|gt;)")          # ما انقص كيان HTML بالنص
        res = {"name": "cloudflare", "ok": False, "error": "<b>x</b>", "protocol": "<q>", "key_expiry": "<k>",
               "check": {"ready": {"ok": False, "seconds": 1, "error": "<r>"}}}
        text = "\n".join(probe.tunnel_lines(res))
        for raw in ("<b>x", "<q>", "<k>", "<r>"):
            self.assertNotIn(raw, text)


class SecLockTests(TunnelHarness):
    """#8 قفل واحد: أي أمر نفق وقت الاختبار يرد «مشغول» وما يلمس شي."""

    async def test_commands_refused_while_busy(self):
        from zina.gamehub import router as gh

        self.assertTrue(await gh._try_lock("اختبار النفق"))
        try:
            with patch("zina.config.OWNER_IDS", {9}), patch.object(gh, "stop_all", AsyncMock()) as stop, \
                    patch.object(gh, "bring_up", AsyncMock()) as up, patch.object(gh, "_run_tests", AsyncMock()) as run:
                for handler in (gh.stop_cmd, gh.keep_on, gh.status_cmd, gh.full_test, gh.cf_test, gh.ts_test):
                    msg = owner_msg()
                    await handler(msg)
                    self.assertIn("فيه أمر نفق شغال", msg.reply.await_args.args[0], handler.__name__)
                    self.assertIn("اختبار النفق", msg.reply.await_args.args[0])
                stop.assert_not_awaited()
                up.assert_not_awaited()
                run.assert_not_awaited()
        finally:
            gh._unlock()
        self.assertFalse(gh.TUNNEL_LOCK.locked())

    async def test_test_task_holds_and_releases_lock(self):
        from zina.gamehub import router as gh

        gate = asyncio.Event()

        async def slow(*_a):
            await gate.wait()
            raise RuntimeError("boom")                            # حتى لو فشل، القفل يتفك

        with patch("zina.config.OWNER_IDS", {9}), patch.object(gh, "_run_tests", slow), \
                patch.object(gh, "stop_all", AsyncMock()) as stop, patch.dict(gh.RUN, {"task": None}):
            msg = owner_msg()
            await gh.cf_test(msg)
            self.assertIn("بدأ", msg.reply.await_args.args[0])
            self.assertTrue(gh.TUNNEL_LOCK.locked())
            busy = owner_msg()
            await gh.stop_cmd(busy)
            stop.assert_not_awaited()
            self.assertIn("اختبار Cloudflare", busy.reply.await_args.args[0])
            gate.set()
            await gh.RUN["task"]
            self.assertFalse(gh.TUNNEL_LOCK.locked())
            await gh.stop_cmd(owner_msg())
            stop.assert_awaited_once()
        self.assertFalse(gh.TUNNEL_LOCK.locked())

    async def test_auto_stop_waits_for_lock(self):
        from zina.gamehub import router as gh

        self.assertTrue(await gh._try_lock("اختبار"))
        sleeps = []

        async def fake_sleep(sec):
            sleeps.append(sec)
            if len(sleeps) == 2:                                  # بعد أول محاولة فاشلة نفك القفل
                gh._unlock()

        with patch.object(gh.asyncio, "sleep", fake_sleep), patch.object(gh, "stop_all", AsyncMock()) as stop:
            await gh._keep_then_stop(15)
        self.assertEqual(sleeps, [900, 60])
        stop.assert_awaited_once()
        self.assertFalse(gh.TUNNEL_LOCK.locked())


class SecTaskTests(TunnelHarness):
    """#9 مهام إرسال نتيجة الجوال محفوظة بمجموعة لين تخلص، وتنتظر/تنلغى عند إيقاف السيرفر."""

    async def test_tasks_tracked_and_drained(self):
        import aiohttp

        gate, done = asyncio.Event(), []

        async def on_phone(user, results, host):
            await gate.wait()
            done.append(user["id"])

        raw = signed({"auth_date": str(int(time.time())), "user": json.dumps({"id": 9, "first_name": "O"})})
        with patch("zina.config.BOT_TOKEN", TOKEN), patch("zina.config.OWNER_IDS", {9}), \
                patch.dict(probe.SERVER, {"on_phone": on_phone}):
            async with aiohttp.ClientSession() as s:
                base = f"http://127.0.0.1:{self.port}/zp/auth"
                codes = []
                for _ in range(probe.PHONE_MAX_PENDING + 1):
                    async with s.post(base, json={"initData": raw, "results": {"ws": "ok"}}) as r:
                        codes.append(r.status)
            self.assertEqual(codes, [200] * probe.PHONE_MAX_PENDING + [429])     # ما تتكدس بلا حد
            self.assertEqual(len(probe._TASKS), probe.PHONE_MAX_PENDING)
            gate.set()
            await probe.drain_tasks(5)
        self.assertEqual(done, [9] * probe.PHONE_MAX_PENDING)
        self.assertEqual(probe._TASKS, set())                     # done callback شالها

    async def test_drain_cancels_late_tasks(self):
        async def forever():
            await asyncio.sleep(3600)

        task = probe.track(forever())
        self.assertIn(task, probe._TASKS)
        await probe.drain_tasks(timeout=0.1)
        self.assertTrue(task.cancelled())
        self.assertEqual(probe._TASKS, set())

    async def test_failed_task_logged_and_removed(self):
        async def bad():
            raise ValueError("x")

        with self.assertLogs("zina.gamehub.probe", "WARNING"):
            task = probe.track(bad())
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.sleep(0)
        self.assertEqual(probe._TASKS, set())



class SecLifecycleTests(TunnelHarness):
    """التشغيل التلقائي بعد الريستارت + الإيقاف التلقائي بعد 15 دقيقة + مراجعة التوافق."""

    async def _restart(self, persistent: bool):
        from zina.gamehub import router as gh

        out = await gh.bring_up(prefer_ts=False)
        state = tunnel.load_state()
        state["persistent"] = persistent
        tunnel.save_state(state)
        await probe.stop_server()                       # = البوت رستر (سيرفر الاختبار مات، cloudflared عاش)
        return out

    async def _boot(self, bot):
        from zina.gamehub import router as gh

        with patch.dict(gh.RUN, {"started": False}), patch("zina.config.OWNER_IDS", {9}):
            await gh._on_startup(bot)
            await gh.RUN["startup_task"]
        self.assertFalse(gh.TUNNEL_LOCK.locked())

    async def test_boot_persistent_adopts_and_notifies(self):
        out = await self._restart(persistent=True)
        bot = AsyncMock()
        await self._boot(bot)
        text = bot.send_message.await_args.args[1]
        self.assertIn("بعد الريستارت", text)
        self.assertIn("cloudflare: العملية عاشت (نفس الرابط)", text)
        self.assertIsNotNone(probe.SERVER["runner"])                  # سيرفر الاختبار رجع
        self.assertEqual(tunnel.load_state()["cloudflare"]["pid"], out["cloudflare"]["pid"])
        self.assertTrue(tunnel.pid_alive(out["cloudflare"]["pid"], "cloudflared"))

    async def test_boot_not_persistent_stops_leftovers(self):
        out = await self._restart(persistent=False)
        pid = out["cloudflare"]["pid"]
        self.assertTrue(tunnel.pid_alive(pid, "cloudflared"))
        bot = AsyncMock()
        await self._boot(bot)
        self.assertFalse(tunnel.pid_alive(pid, "cloudflared"))        # ما نترك شي شغال بدون علم المطور
        bot.send_message.assert_not_awaited()

    async def test_boot_removes_stale_key_file(self):
        key = tunnel.Tailscale().temp_key
        key.write_text("tskey-auth-old")
        await self._boot(AsyncMock())
        self.assertFalse(key.exists())

    async def test_boot_replaces_untrusted_cloudflared(self):
        out = await self._restart(persistent=True)
        old_pid = out["cloudflare"]["pid"]
        body = (self.data / "bin" / "cloudflared").read_text()
        tunnel.record_binary(self.data / "bin" / "cloudflared", "2025.1.0")   # = نسخة قديمة من قبل التثبيت

        async def fake_download(url, dest, *, sha256, timeout=600):
            self.assertIn("/download/2026.12.2/", url)
            dest.write_text(body)
            return len(body)

        bot = AsyncMock()
        with patch.object(tunnel, "download", fake_download):
            await self._boot(bot)
        self.assertFalse(tunnel.pid_alive(old_pid, "cloudflared"))
        self.assertIn("cloudflare: انعاد تشغيلها", bot.send_message.await_args.args[1])
        self.assertTrue(tunnel.binary_trusted(self.data / "bin" / "cloudflared", tunnel.CLOUDFLARED_VERSION))

    async def test_auto_stop_after_keep_minutes(self):
        from zina.gamehub import router as gh

        out = await gh.bring_up(prefer_ts=False)
        pid = out["cloudflare"]["pid"]
        with patch.object(gh, "KEEP_MINUTES", 0.01), patch.dict(gh.RUN, {"keep": None}):
            gh._schedule_keep()
            await gh.RUN["keep"]
        self.assertFalse(tunnel.pid_alive(pid, "cloudflared"))
        self.assertIsNone(probe.SERVER["runner"])
        self.assertFalse(tunnel.load_state().get("persistent"))
        self.assertFalse(gh.TUNNEL_LOCK.locked())

    async def test_auto_stop_skips_persistent(self):
        from zina.gamehub import router as gh

        out = await gh.bring_up(prefer_ts=False)
        state = tunnel.load_state()
        state["persistent"] = True
        tunnel.save_state(state)
        with patch.object(gh, "KEEP_MINUTES", 0.01), patch.dict(gh.RUN, {"keep": None}):
            gh._schedule_keep()
            await gh.RUN["keep"]
        self.assertTrue(tunnel.pid_alive(out["cloudflare"]["pid"], "cloudflared"))
        self.assertFalse(gh.TUNNEL_LOCK.locked())

    async def test_shutdown_hook_drains_but_keeps_tunnel(self):
        from zina.gamehub import router as gh

        out = await gh.bring_up(prefer_ts=False)
        done = []

        async def slow():
            await asyncio.sleep(0.2)
            done.append(1)

        probe.track(slow())
        await gh._on_shutdown()
        self.assertEqual(done, [1])
        self.assertIsNotNone(probe.SERVER["runner"])                  # shutdown ينرسل حتى مع إعادة محاولة الـ polling
        self.assertTrue(tunnel.pid_alive(out["cloudflare"]["pid"], "cloudflared"))


class TunnelPrimaryTests(TunnelHarness):
    """Tailscale هو النفق الأساسي والوحيد لو نجح، و Cloudflare احتياط بس — والرابط الثابت وملفات ts-state محفوظة،
    والنفق يرجع لحاله بعد ريستارت لوحة الاستضافة (اللي يقتل كل العمليات) لو وضع الاستمرار مفعّل."""

    TS_URL = "https://zeena-play.tail1.ts.net"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from zina.gamehub import router as gh

        self.gh = gh
        self.ts_state = self.data / "ts-state"
        self.ts_state.mkdir()
        (self.ts_state / "tailscaled.state").write_text('{"_machinekey": "privkey:keep-me"}')   # = هوية الجهاز
        self.identity = self._identity()
        self.funnel_ports = []
        real_funnel = tunnel.Tailscale.funnel
        ports = self.funnel_ports

        async def spy(ts, port, on_url, **kw):
            ports.append(port)
            return await real_funnel(ts, port, on_url, **kw)

        self.spy = patch.object(tunnel.Tailscale, "funnel", spy)
        self.spy.start()
        self.addCleanup(self.spy.stop)

    def _identity(self) -> dict:
        return {p.name: p.read_bytes() for p in sorted(self.ts_state.iterdir())}

    def _ts(self, backend: str = "Running") -> None:
        (self.data / "fake_status.json").write_text(json.dumps({
            "BackendState": backend, "Self": {"DNSName": "zeena-play.tail1.ts.net.", "KeyExpiry": None}}))

    def _persist(self, on: bool = True) -> None:
        state = tunnel.load_state()
        state["persistent"] = on
        tunnel.save_state(state)

    async def _boot(self) -> AsyncMock:
        bot = AsyncMock()
        with patch.dict(self.gh.RUN, {"started": False}), patch("zina.config.OWNER_IDS", {9}):
            await self.gh._on_startup(bot)
            await self.gh.RUN["startup_task"]
        self.assertFalse(self.gh.TUNNEL_LOCK.locked())
        return bot

    def assertIdentityKept(self):
        self.assertEqual(self._identity(), self.identity)       # ts-state ما انمسح ولا تغيّر

    # ─── التشغيل: نفق واحد ───
    async def test_tailscale_primary_and_only(self):
        self._ts()
        out = await self.gh.bring_up()
        self.assertEqual(out["tailscale"]["url"], self.TS_URL)
        self.assertNotIn("cloudflare", out)
        self.assertTrue(out["cloudflare_standby"])
        self.assertFalse(tunnel.CloudflareQuick().adopt())          # Cloudflare ما اشتغل أبداً
        self.assertNotIn("cloudflare", tunnel.load_state())
        self.assertTrue(tunnel.pid_alive(out["tailscale"]["pid"], "tailscaled"))
        self.assertIn("احتياط", "\n".join(self.gh._up_lines(out)))
        self.assertIdentityKept()

    async def test_running_cloudflare_stopped_when_tailscale_up(self):
        cf = tunnel.CloudflareQuick()
        await cf.start(self.port)                                   # = الوضع القديم: النفقين مع بعض
        old_cf = cf.pid
        self._ts()
        out = await self.gh.bring_up()
        self.assertEqual(out["tailscale"]["url"], self.TS_URL)
        self.assertFalse(tunnel.pid_alive(old_cf, "cloudflared"))
        self.assertFalse(tunnel.CloudflareQuick().adopt())

    # ─── Cloudflare احتياط بس لو Tailscale فشل ───
    async def test_fallback_when_tailscale_needs_login(self):
        out = await self.gh.bring_up()                              # بدون fake_status = NeedsLogin
        self.assertIn("تسجيل دخول", out["tailscale_error"])
        self.assertNotIn("tailscale", out)
        self.assertRegex(out["cloudflare"]["url"], r"https://fake-\d+\.trycloudflare\.com")
        self.assertFalse(out.get("cloudflare_standby"))
        self.assertFalse(tunnel.Tailscale().adopt())                # tailscaled وقف — نفق واحد بس
        self.assertEqual(self.funnel_ports, [])
        self.assertIdentityKept()

    async def test_fallback_when_tailscale_unreachable(self):
        self._ts()
        dead = tunnel_free_port()
        probe.URL_REWRITE[self.TS_URL] = f"http://127.0.0.1:{dead}"  # Funnel انفعّل بس ما يوصل من الإنترنت
        with patch.object(self.gh, "TS_REACH_SECONDS", 1):
            out = await self.gh.bring_up()
        self.assertIn("ما وصل من الإنترنت", out["tailscale_error"])
        self.assertIn("cloudflare", out)
        self.assertFalse(tunnel.Tailscale().adopt())
        self.assertEqual(tunnel.load_state()["tailscale"]["url"], self.TS_URL)    # الرابط محفوظ للمرة الجاية
        self.assertIdentityKept()

    async def test_no_tailscale_setup_uses_cloudflare(self):
        import shutil

        shutil.rmtree(self.ts_state)                                # Tailscale ما تجهز أبداً بهالسيرفر
        out = await self.gh.bring_up()
        self.assertIn("cloudflare", out)
        self.assertNotIn("tailscale_error", out)

    # ─── الريستارت ───
    async def test_bot_restart_adopts_without_touching_funnel(self):
        self._ts()
        out1 = await self.gh.bring_up()
        await probe.stop_server()                                   # = «اعادة تشغيل البوت» (os.execv): tailscaled عاش
        out2 = await self.gh.bring_up()
        self.assertTrue(out2["tailscale"]["adopted"])
        self.assertEqual(out2["tailscale"]["pid"], out1["tailscale"]["pid"])
        self.assertEqual(out2["tailscale"]["url"], self.TS_URL)
        self.assertEqual(len(self.funnel_ports), 1)                 # Funnel الشغال ما انلمس
        self.assertFalse(tunnel.CloudflareQuick().adopt())

    async def test_panel_restart_brings_tailscale_back_same_url(self):
        # «تشغيل النفق»
        self._ts()
        msg = owner_msg()
        msg.reply = AsyncMock(return_value=AsyncMock())
        with patch("zina.config.OWNER_IDS", {9}):
            await self.gh.keep_on(msg)
        self.assertTrue(tunnel.load_state()["persistent"])
        self.assertIn(self.TS_URL, msg.reply.return_value.edit_text.await_args.args[0])
        old_pid = tunnel.load_state()["tailscale"]["pid"]
        # ريستارت من لوحة Pterodactyl = الحاوية كلها تموت (بدون أي تنظيف) + tailscaled يقوم بطيء
        await tunnel.kill_pid(old_pid, "tailscaled")
        await probe.stop_server()
        self._ts("Starting")

        async def comes_up():
            await asyncio.sleep(2)
            self._ts("Running")

        later = asyncio.create_task(comes_up())
        bot = await self._boot()
        await later
        text = bot.send_message.await_args.args[1]
        self.assertIn("tailscale: انعاد تشغيلها (نفس الرابط)", text)
        self.assertIn("cloudflare: احتياط", text)
        state = tunnel.load_state()
        self.assertTrue(state["persistent"])                        # وضع الاستمرار باقي
        self.assertEqual(state["tailscale"]["url"], self.TS_URL)
        self.assertNotEqual(state["tailscale"]["pid"], old_pid)
        self.assertTrue(tunnel.pid_alive(state["tailscale"]["pid"], "tailscaled"))
        self.assertEqual(self.funnel_ports, [self.port, self.port])  # Funnel رجع على نفس الجهاز ونفس المنفذ
        self.assertFalse(tunnel.CloudflareQuick().adopt())
        self.assertIsNotNone(probe.SERVER["runner"])
        self.assertIdentityKept()

    async def test_panel_restart_tailscale_fails_cloudflare_takes_over(self):
        self._ts()
        await self.gh.bring_up()
        self._persist()
        await tunnel.kill_pid(tunnel.load_state()["tailscale"]["pid"], "tailscaled")
        await probe.stop_server()
        self._ts("NeedsLogin")                                      # مثلاً مفتاح الجهاز انتهى
        bot = await self._boot()
        text = bot.send_message.await_args.args[1]
        self.assertIn("tailscale: فشل — يحتاج تسجيل دخول", text)
        self.assertIn("cloudflare: انعاد تشغيلها", text)
        self.assertTrue(tunnel.CloudflareQuick().adopt())
        self.assertFalse(tunnel.Tailscale().adopt())
        self.assertIdentityKept()

    async def test_start_after_stop_reapplies_funnel(self):
        self._ts()
        await self.gh.bring_up()
        await self.gh.stop_all()                                    # «ايقاف النفق» يصفّر Funnel
        self.assertIdentityKept()
        out = await self.gh.bring_up()                              # «تشغيل النفق» من جديد
        self.assertEqual(out["tailscale"]["url"], self.TS_URL)
        self.assertEqual(len(self.funnel_ports), 2)                 # Funnel انعاد تفعيله (مو بس «شغال» بالاسم)
        self.assertIdentityKept()

    # ─── بعد الاختبارات بوضع الاستمرار ───
    async def test_keep_timer_returns_to_single_tunnel(self):
        self._ts()
        out = await self.gh.bring_up()
        self._persist()
        cf = tunnel.CloudflareQuick()
        await cf.start(self.port)                                   # = «اختبار كلاودفلير» خلّاه 15 دقيقة للجوال
        with patch.object(self.gh, "KEEP_MINUTES", 0.01), patch.dict(self.gh.RUN, {"keep": None}):
            self.gh._schedule_keep()
            await self.gh.RUN["keep"]
        self.assertFalse(tunnel.pid_alive(cf.pid, "cloudflared"))
        self.assertTrue(tunnel.pid_alive(out["tailscale"]["pid"], "tailscaled"))
        self.assertTrue(tunnel.load_state()["persistent"])

    async def _run_tests(self, result: dict, which=("cloudflare",)):
        msg = owner_msg()
        msg.answer = AsyncMock(return_value=AsyncMock())
        msg.answer_document = AsyncMock()
        name = "test_cloudflare" if which == ("cloudflare",) else "test_tailscale"
        with patch.object(self.gh.sysinfo, "connectivity", AsyncMock(return_value=[])), \
                patch.object(probe, name, AsyncMock(return_value=result)), patch.dict(self.gh.RUN, {"keep": None}):
            await self.gh._run_tests(msg, which)
            keep = self.gh.RUN["keep"]
            if keep is not None:
                keep.cancel()
        return [c.args[0] for c in msg.answer.await_args_list if c.args]

    async def test_failed_test_keeps_persistent_tunnel(self):
        self._ts()
        out = await self.gh.bring_up()
        self._persist()
        texts = await self._run_tests({"name": "cloudflare", "ok": False, "error": "boom"})
        self.assertIn("النفق رجع", texts[-1])
        self.assertIn(self.TS_URL, texts[-1])
        self.assertTrue(tunnel.load_state()["persistent"])
        self.assertTrue(tunnel.pid_alive(out["tailscale"]["pid"], "tailscaled"))
        self.assertIsNotNone(probe.SERVER["runner"])

    async def test_failed_test_without_persistence_still_stops_everything(self):
        self._ts()
        out = await self.gh.bring_up()
        await self._run_tests({"name": "cloudflare", "ok": False, "error": "boom"})
        self.assertFalse(tunnel.pid_alive(out["tailscale"]["pid"], "tailscaled"))
        self.assertIsNone(probe.SERVER["runner"])
        self.assertIdentityKept()

    async def test_tailscale_test_success_explains_persistence(self):
        texts = await self._run_tests({"name": "tailscale", "ok": True, "url": self.TS_URL}, ("tailscale",))
        self.assertIn("وضع الاستمرار مو مفعّل", texts[-1])
        self.assertIn("تشغيل النفق", texts[-1])
        self._persist()
        texts = await self._run_tests({"name": "tailscale", "ok": True, "url": self.TS_URL}, ("tailscale",))
        self.assertIn("وضع الاستمرار مفعّل", texts[-1])

    # ─── حالة النفق ───
    async def test_status_shows_standby_and_persistence_hint(self):
        cf = tunnel.CloudflareQuick()
        await cf.start(self.port)                                   # رابط Cloudflare قديم محفوظ بالحالة
        self._ts()
        await self.gh.bring_up()
        msg = owner_msg()
        msg.reply = AsyncMock(return_value=AsyncMock())
        await self.gh._status(msg)
        text = msg.reply.return_value.edit_text.await_args.args[0]
        self.assertIn("بدونه ما يرجع النفق بعد ريستارت لوحة الاستضافة", text)
        self.assertIn(self.TS_URL, text)
        self.assertIn("cloudflare</b>: ⏸ احتياط", text)
        self.assertNotIn("واقفة ❌", text)
        self._persist()
        await self.gh._status(msg)
        self.assertNotIn("بدونه", msg.reply.return_value.edit_text.await_args.args[0])


class SecCompatTests(unittest.TestCase):
    def test_foreign_zombie_not_reaped(self):
        import subprocess

        proc = subprocess.Popen(["sleep", "0"])                       # = عملية ثانية للبوت (مثل ffmpeg)
        for _ in range(100):
            if Path(f"/proc/{proc.pid}/stat").read_text().split(") ")[1].startswith("Z"):
                break
            time.sleep(0.02)
        self.assertFalse(tunnel.pid_alive(proc.pid, "cloudflared"))
        self.assertTrue(Path(f"/proc/{proc.pid}").exists())          # ما سرقنا حالة خروجها
        self.assertEqual(proc.wait(timeout=5), 0)                     # صاحبها يحصدها عادي

    def test_exec_check_env_has_no_secrets(self):
        import subprocess

        real = subprocess.run
        seen = {}

        def spy(*args, **kwargs):
            seen.update(kwargs.get("env") or {"__inherited__": "1"})
            return real(*args, **kwargs)

        with patch.dict(os.environ, {"BOT_TOKEN": "1:x", "GROQ_API_KEY": "g"}), patch("subprocess.run", spy):
            ok, _err = sysinfo.can_exec(Path(tempfile.mkdtemp()))
        self.assertTrue(ok)
        self.assertEqual(set(seen), {"PATH"})

    def test_child_env_and_redact(self):
        with patch.dict(os.environ, {"BOT_TOKEN": "1:x", "TS_AUTHKEY": "tskey-a", "SESSION_STRING": "s",
                                     "GROQ_API_KEY": "g", "GEMINI_API_KEY": "m", "PATH": "/usr/bin"}):
            env = tunnel.child_env()
        self.assertTrue(set(env) <= {"PATH", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "HOME"})
        token = "1234567890:AAH" + "x" * 32
        self.assertNotIn(token, tunnel.redact(f"url https://api.telegram.org/bot{token}/getMe"))
        self.assertNotIn(token, probe._esc(token))



# ═══ R81-fix: قراءة السجل كامل (الرابط يطلع بدري وبعده أسطر طويلة) ═══
LONG_INF = "INF " + "x" * 220      # سطر طويل مثل أسطر Settings/GOOS/metrics الحقيقية

REAL_ORDER_CLOUDFLARED = """#!{py}
import sys, time, os
if "--version" in sys.argv:
    print("cloudflared version 2026.12.2 (fake)"); sys.exit(0)
w = sys.stderr.write
w("INF Thank you for trying Cloudflare Tunnel. " + "d" * 300 + "\\n")
w("INF Requesting new quick Tunnel on trycloudflare.com...\\n")
w("INF +" + "-" * 92 + "+\\n")
w("INF |  Your quick Tunnel has been created! Visit it at (it may take some time to be reachable):  |\\n")
w("INF |  https://real-order-%d.trycloudflare.com" % os.getpid() + " " * 40 + "|\\n")
w("INF +" + "-" * 92 + "+\\n")
for _ in range(12):
    w({long!r} + "\\n")
sys.stderr.flush()
time.sleep(1.5)                     # البوت يفحص قبل التسجيل: الرابط لازم يكون انقرا من بدري
w("INF Registered tunnel connection connIndex=0 location=fra07 protocol=quic\\n")
sys.stderr.flush()
time.sleep(300)
"""

NO_URL_CLOUDFLARED = """#!{py}
import sys, time
if "--version" in sys.argv:
    print("v"); sys.exit(0)
w = sys.stderr.write
w("INF leaked 1234567890:AAH" + "s" * 32 + " tskey-auth-SECRET123\\n")
for _ in range(30):
    w({long!r} + "\\n")
w("INF last line tskey-auth-SECRET999 1234567890:AAH" + "z" * 32 + "\\n")
sys.stderr.flush()
time.sleep(300)
"""

LATE_TAILSCALE = """#!{py}
import json, os, sys, time
data = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
status_file = os.path.join(data, "fake_status.json")
args = [a for a in sys.argv[1:] if not a.startswith("--socket=")]
long = {long!r}
if args[:1] == ["version"]:
    print("1.106.6 (fake)"); sys.exit(0)
if args[:2] == ["status", "--json"]:
    print(open(status_file).read() if os.path.exists(status_file) else json.dumps({{"BackendState": "NeedsLogin"}}))
    sys.exit(0)
if args[:1] == ["up"]:
    print("To authenticate, visit:\\n\\n\\thttps://login.tailscale.com/a/early42\\n")
    for _ in range(15):
        print(long)
    sys.stdout.flush(); time.sleep(300)
if args[:2] == ["funnel", "reset"]:
    sys.exit(0)
if args[:2] == ["funnel", "status"]:
    print("No serve config"); sys.exit(0)     # الإثبات الوحيد: «Available on the internet» بأول سجل funnel
if args[:1] == ["funnel"]:
    print("Available on the internet:\\n\\nhttps://zeena-play.tail1.ts.net/")
    for _ in range(15):
        print(long)
    sys.exit(0)
print("unknown", args); sys.exit(1)
"""


class LogScanTests(TunnelHarness):
    def install(self, name: str, body: str) -> None:
        path = self.data / "bin" / name
        path.write_text(body.format(py=sys.executable, long=LONG_INF))
        path.chmod(0o755)
        trust(path)

    async def test_cloudflare_url_found_after_long_lines(self):
        self.install("cloudflared", REAL_ORDER_CLOUDFLARED)
        cf = tunnel.CloudflareQuick()
        url = await cf.start(self.port, timeout=20)
        self.assertRegex(url, r"^https://real-order-\d+\.trycloudflare\.com$")
        # هذا بالضبط اللي صار على السيرفر: آخر 900 حرف ما فيها الرابط
        self.assertIsNone(tunnel.QUICK_URL_RE.search(tunnel.tail(cf.log, 400)))
        self.assertEqual(cf.protocol(), "quic")
        self.assertEqual(cf.connections(), 1)

    async def test_cloudflare_full_test_passes_with_real_order(self):
        self.install("cloudflared", REAL_ORDER_CLOUDFLARED)
        res = await probe.test_cloudflare(self.progress, hold=1)
        self.assertTrue(res["ok"], res)
        self.assertNotEqual(res["url"], res["restart_url"])

    async def test_failure_message_still_trimmed_and_redacted(self):
        self.install("cloudflared", NO_URL_CLOUDFLARED)
        cf = tunnel.CloudflareQuick()
        with self.assertRaises(tunnel.TunnelError) as ctx:
            await cf.start(self.port, timeout=3)
        msg = str(ctx.exception)
        self.assertTrue(msg.startswith("ما وصلنا رابط"))
        self.assertLessEqual(len(msg), len("ما وصلنا رابط:\n") + 900)    # نفس قص tail() للرسالة
        for secret in ("SECRET123", "SECRET999", "AAH" + "z" * 32, "AAH" + "s" * 32):
            self.assertNotIn(secret, msg)
            self.assertNotIn(secret, tunnel.log_text(cf.log))           # حتى البحث الداخلي منقّى
        self.assertNotIn("SECRET", probe._esc(msg))
        self.assertFalse(tunnel.pid_alive(cf.pid, "cloudflared"))        # انوقف بعد المهلة

    async def test_tailscale_login_url_and_funnel_proof_found_early(self):
        self.install("tailscale", LATE_TAILSCALE)
        ts = tunnel.Tailscale()
        urls = []

        async def notify(url):
            urls.append(url)
            (self.data / "fake_status.json").write_text(json.dumps({
                "BackendState": "Running", "Self": {"DNSName": "zeena-play.tail1.ts.net."}}))

        st = await ts.login(notify, timeout=20)
        self.assertEqual(st["BackendState"], "Running")
        self.assertEqual(urls, ["https://login.tailscale.com/a/early42"])
        self.assertNotIn("early42", tunnel.tail(ts.up_log, 50))             # كان بيضيع مع tail()
        url = await ts.funnel(self.port, AsyncMock(), timeout=20)
        self.assertEqual(url, "https://zeena-play.tail1.ts.net")
        self.assertNotIn("Available on the internet", tunnel.tail(ts.funnel_log, 60))

    def test_log_text_bounds(self):
        self.assertEqual(tunnel.log_text(self.tmp / "missing.log"), "")
        big = self.tmp / "big.log"
        big.write_text("START https://head-1.trycloudflare.com\n" + "y" * 5000 + "\nEND tskey-auth-ZZZ\n")
        text = tunnel.log_text(big, max_bytes=1000)
        self.assertLessEqual(len(text), 1001)
        self.assertIn("https://head-1.trycloudflare.com", text)              # أول السجل محفوظ
        self.assertIn("END tskey-***", text)                                  # وآخره، ومنقّى
        self.assertNotIn("ZZZ", text)
        small = self.tmp / "small.log"
        small.write_text("a\nb\n")
        self.assertEqual(tunnel.log_text(small), "a\nb\n")



# ═══ R81-ws: تشخيص WebSocket من الجوال (الصفحة + السيرفر + التقرير) ═══
def _node_cmd():
    """node فيه WebSocket (22+ مباشرة، 20 بعلم تجريبي) — وإلا نتخطى اختبارات الصفحة."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        return None
    for extra in ([], ["--experimental-websocket"]):
        try:
            done = subprocess.run([node, *extra, "-e", "process.exit(typeof WebSocket === 'function' ? 0 : 1)"],
                                  capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode == 0:
            return [node, *extra]
    return None


NODE = _node_cmd()
PAGE = Path(tunnel.__file__).parent / "static" / "probe.html"


def ws_test_js() -> str:
    html = PAGE.read_text(encoding="utf-8")
    return html.split("/*WSTEST-BEGIN*/", 1)[1].split("/*WSTEST-END*/", 1)[0]


@unittest.skipUnless(NODE, "node with WebSocket not available")
class PhoneWsPageTests(TunnelHarness):
    """نشغّل wsTest الحقيقية من probe.html (نفس كود الجوال) بـ node ضد سيرفرات محلية."""

    async def run_page(self, url: str, **opts) -> dict:
        script = ws_test_js() + "\nwsTest(%s, %s).then(r => { console.log(JSON.stringify(r)); process.exit(0); });" % (
            json.dumps(url), json.dumps(opts))
        proc = await asyncio.create_subprocess_exec(*NODE, "-e", script, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 60)
        self.assertEqual(proc.returncode, 0, err.decode())
        return json.loads(out.decode().strip().splitlines()[-1])

    async def custom_server(self, handler):
        from aiohttp import web

        app = web.Application()
        app.router.add_get("/ws", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        port = tunnel_free_port()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        self.addAsyncCleanup(runner.cleanup)
        return f"ws://127.0.0.1:{port}/ws"

    async def test_success_and_server_trace(self):
        r = await self.run_page(f"ws://127.0.0.1:{self.port}/zp/ws?t=abcdef1234567890")
        self.assertIsNone(r["err"])
        self.assertEqual((r["stage"], r["count"], len(r["rtts"])), ("done", 20, 20))
        self.assertIsInstance(r["open_ms"], int)
        await asyncio.sleep(0.2)
        srv = probe.server_ws_fields("abcdef1234567890")
        self.assertEqual((srv["srv_ws"], srv["srv_ws_open"], srv["srv_ws_in"], srv["srv_ws_out"]), ("seen", True, 20, 20))
        self.assertTrue(srv["srv_ws_closed"])
        self.assertEqual(srv["srv_ws_end"], "client")
        self.assertEqual(probe.server_ws_fields("abcdef1234567890"), {"srv_ws": "none"})   # يُقرأ مرة وحدة

    async def test_slow_but_within_limits(self):
        from aiohttp import web

        async def slow(request):
            sock = web.WebSocketResponse()
            await sock.prepare(request)
            async for msg in sock:
                await asyncio.sleep(0.15)
                await quiet_send(sock, msg.data)
            return sock

        r = await self.run_page(await self.custom_server(slow), count=5, msgMs=2000)
        self.assertIsNone(r["err"])
        self.assertEqual(r["count"], 5)
        self.assertGreaterEqual(min(r["rtts"]), 140)

    async def test_too_slow_stops_with_details(self):
        from aiohttp import web

        async def stalls(request):
            sock = web.WebSocketResponse()
            await sock.prepare(request)
            n = 0
            async for msg in sock:
                n += 1
                if n > 3:
                    await asyncio.sleep(5)        # الرسالة الرابعة ما ترجع بالوقت
                await quiet_send(sock, msg.data)
            return sock

        r = await self.run_page(await self.custom_server(stalls), msgMs=800, totalMs=10000)
        self.assertEqual((r["err"], r["stage"], r["count"]), ("msg_timeout", "echo", 3))
        self.assertIsInstance(r["open_ms"], int)
        self.assertEqual(len(r["rtts"]), 3)                  # الأزمنة محفوظة حتى مع الفشل

    async def test_total_limit(self):
        from aiohttp import web

        async def steady(request):
            sock = web.WebSocketResponse()
            await sock.prepare(request)
            async for msg in sock:
                await asyncio.sleep(0.3)
                await quiet_send(sock, msg.data)
            return sock

        r = await self.run_page(await self.custom_server(steady), msgMs=2000, totalMs=1500)
        self.assertEqual((r["err"], r["stage"]), ("total_timeout", "echo"))
        self.assertLess(r["count"], 20)

    async def test_connection_refused(self):
        r = await self.run_page(f"ws://127.0.0.1:{tunnel_free_port()}/zp/ws", openMs=5000)
        self.assertEqual((r["err"], r["stage"], r["open_ms"], r["count"]), ("error", "connect", None, 0))

    async def test_open_timeout(self):
        async def silent(reader, writer):          # يقبل TCP وما يرد أبد
            try:
                while await reader.read(65536):        # لين الجوال (node) يقطع بعد المهلة
                    pass
            finally:
                writer.close()

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        port = server.sockets[0].getsockname()[1]
        r = await self.run_page(f"ws://127.0.0.1:{port}/ws", openMs=800)
        self.assertEqual((r["err"], r["stage"], r["open_ms"]), ("open_timeout", "connect", None))

    async def test_rejected_by_limits_seen_by_server(self):
        with patch.object(probe, "WS_MAX_OPEN", 0):
            r = await self.run_page(f"ws://127.0.0.1:{self.port}/zp/ws?t=rejected123", openMs=5000)
        self.assertEqual((r["err"], r["stage"]), ("error", "connect"))
        srv = probe.server_ws_fields("rejected123")
        self.assertEqual((srv["srv_ws"], srv["srv_ws_open"], srv["srv_ws_end"]), ("seen", False, "ws_full"))

    async def test_disconnect_mid_test(self):
        with patch.object(probe, "WS_MAX_MSGS", 5):
            r = await self.run_page(f"ws://127.0.0.1:{self.port}/zp/ws?t=dropped12345")
        self.assertEqual((r["err"], r["stage"], r["count"], r["close_code"]), ("closed", "echo", 5, 4009))
        await asyncio.sleep(0.2)
        srv = probe.server_ws_fields("dropped12345")
        self.assertEqual((srv["srv_ws_in"], srv["srv_ws_out"], srv["srv_ws_end"], srv["srv_ws_code"]),
                         (6, 5, "too_many", 4009))


# صفحة الاختبار كاملة (مو wsTest بس): نشغّل سكربت probe.html كما هو بـ node مع DOM بسيط وinitData موقّع،
# ونضغط «إعادة الاختبار» بنداء onclick مباشرة (يعني نختبر الحماية بالكود نفسه، مو بس إن المتصفح يتجاهل الزر المعطّل).
PAGE_DRIVER = r"""
const fs = require("fs");
const cfg = JSON.parse(process.argv[process.argv.length - 1]);
const js = fs.readFileSync(cfg.page, "utf8").split("<script>")[1].split("</script>")[0];
const els = {};
function el(id){ return els[id] || (els[id] = {textContent: id === "again" ? "🔁 إعادة الاختبار" : "…", className: "", disabled: false, onclick: null}); }
// cfg.busyClicks: ضغطة أول ما يبدأ التشغيل (قبل WebSocket) + ضغطة بنص WebSocket (لما توصل 5/20) — مربوطة بحالة الصفحة مو بالوقت
let wsText = "…", midClicked = false;
Object.defineProperty(el("ws"), "textContent", {get(){ return wsText; }, set(v){ wsText = v;
  if (cfg.busyClicks && !midClicked && v.indexOf("5/20") !== -1) { midClicked = true; click("busy-ws"); } }});
// نعدّ كم تشغيل خلص (سطر «الإرسال للبوت» أخذ قيمته النهائية) — ننتظر كل تشغيل بدأ، بغض النظر عن حالة الزر
let sendText = "…", finished = 0;
Object.defineProperty(el("send"), "textContent", {get(){ return sendText; }, set(v){ sendText = v; finished++; }});
global.document = {getElementById: el};
global.location = {origin: cfg.origin, hash: ""};
global.window = {Telegram: {WebApp: {initData: cfg.initData, platform: "android", version: "8.0", ready(){}, expand(){}}}};
global.Telegram = window.Telegram;
const RealWS = WebSocket, log = {ws: [], clicks: []};
global.WebSocket = function(url){ log.ws.push(url); return new RealWS(url); };
function click(kind){ const b = el("again"); log.clicks.push({kind, disabled: b.disabled, text: b.textContent}); b.onclick(); }
(0, eval)(js);
if (cfg.busyClicks) click("busy-start");
const started = Date.now();
let idleClicks = 0;
const timer = setInterval(() => {
  const b = el("again"), late = Date.now() - started;
  if (late > 40000) { log.timeout = true; } else if (b.disabled || !log.ws.length || finished < log.ws.length) return;
  else if (idleClicks < (cfg.idleClicks || 0)) { idleClicks++; click("idle"); return; }
  clearInterval(timer);
  log.finished = finished;
  log.end = {disabled: b.disabled, text: b.textContent, send: el("send").textContent, ws_row: el("ws").textContent};
  console.log(JSON.stringify(log));
  process.exit(0);
}, 20);
"""


@unittest.skipUnless(NODE, "node with WebSocket not available")
class PhonePageRunTests(TunnelHarness):
    """تشغيلين للاختبار ما يختلطون: ضغط الزر والاختبار شغال يتجاهَل، والزر معطّل لين يخلص، وكل تشغيل نتيجته له."""

    async def run_page(self, origin=None, **cfg) -> tuple[dict, list[dict]]:
        got = []

        async def on_phone(user, results, host):
            got.append(results)

        init = signed({"auth_date": str(int(time.time())), "user": json.dumps({"id": 3, "first_name": "U"})})
        cfg.update(page=str(PAGE), origin=origin or f"http://127.0.0.1:{self.port}", initData=init)
        with patch("zina.config.BOT_TOKEN", TOKEN), patch("zina.config.OWNER_IDS", {3}), \
                patch.dict(probe.SERVER, {"on_phone": on_phone}):
            proc = await asyncio.create_subprocess_exec(*NODE, "-e", PAGE_DRIVER, "--", json.dumps(cfg),
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await asyncio.wait_for(proc.communicate(), 60)
            await probe.drain_tasks(5)
        self.assertEqual(proc.returncode, 0, err.decode())
        log = json.loads(out.decode().strip().splitlines()[-1])
        self.assertNotIn("timeout", log)
        return log, got

    def assert_seen_20(self, results: dict):
        self.assertEqual((results["ws"], results["ws_count"]), ("ok", 20))
        self.assertEqual((results["srv_ws"], results["srv_ws_open"], results["srv_ws_in"], results["srv_ws_out"]),
                         ("seen", True, 20, 20))

    async def test_click_while_running_is_ignored(self):
        # ضغطات «إعادة الاختبار» والاختبار شغال (قبل WebSocket وبنصه) — قبل الإصلاح هذا يعطي رسالتين، الثانية «ما وصله أي اتصال»
        log, got = await self.run_page(busyClicks=True)
        self.assertEqual([c["kind"] for c in log["clicks"]], ["busy-start", "busy-ws"])
        # العَرَض الأصلي: قبل الإصلاح تطلع هنا ['seen', 'none', ...] — نتيجة «WebSocket ✅ 20/20» والسيرفر «ما وصله أي اتصال»
        self.assertEqual([r.get("srv_ws") for r in got], ["seen"])
        self.assertEqual(len(log["ws"]), 1)                       # اتصال WebSocket واحد بس
        self.assert_seen_20(got[0])                               # والسيرفر شاف نفس الاتصال (مو «none»)
        self.assertTrue(all(c["disabled"] for c in log["clicks"]))          # الزر كان معطّل وقت كل ضغطة
        self.assertTrue(all("شغال" in c["text"] for c in log["clicks"]))
        self.assertEqual((log["end"]["disabled"], log["end"]["text"]), (False, "🔁 إعادة الاختبار"))   # ورجع بعد ما خلص
        self.assertIn("وصلت النتيجة", log["end"]["send"])

    async def test_two_runs_keep_separate_results(self):
        # تشغيل ثاني بعد ما يخلص الأول (الزر رجع): كل تشغيل برقمه ونتيجته، والسيرفر شاف الاثنين
        log, got = await self.run_page(idleClicks=1)
        self.assertEqual([c["kind"] for c in log["clicks"]], ["idle"])
        self.assertFalse(log["clicks"][0]["disabled"])
        tids = [url.split("?t=", 1)[1] for url in log["ws"]]
        self.assertEqual(len(tids), 2)
        self.assertNotEqual(tids[0], tids[1])                     # كل تشغيل برقم اختبار مختلف
        self.assertEqual(len(got), 2)
        for results in got:                                       # ولا وحدة طلعت «ما وصله أي اتصال»
            self.assert_seen_20(results)
        self.assertEqual(probe.WS_TRACES, {})                     # والسجلين انقروا وانمسحوا (ما بقى شي معلّق)

    async def test_button_comes_back_after_network_failure(self):
        # السيرفر ما يرد أبد (منفذ مسكّر): كل الطلبات تفشل — بس الزر لازم يرجع يشتغل، وما ينقفل للأبد
        log, got = await self.run_page(origin=f"http://127.0.0.1:{tunnel_free_port()}")
        self.assertEqual(got, [])
        self.assertEqual((log["end"]["disabled"], log["end"]["text"]), (False, "🔁 إعادة الاختبار"))
        self.assertIn("شبكة", log["end"]["send"])
        self.assertIn("❌", log["end"]["ws_row"])


def tunnel_free_port() -> int:
    return probe.free_port()


async def quiet_send(sock, data) -> None:
    try:
        await sock.send_str(data)
    except ConnectionResetError:
        pass


class PhoneWsServerTests(TunnelHarness):
    async def test_client_gone_before_reply_is_not_server_error(self):
        import aiohttp

        real_send = aiohttp.web.WebSocketResponse.send_str

        async def broken_send(self_, data, *a, **kw):
            raise aiohttp.ClientConnectionResetError("Cannot write to closing transport")

        with patch.object(aiohttp.web.WebSocketResponse, "send_str", broken_send):
            async with aiohttp.ClientSession() as s:
                async with s.ws_connect(f"ws://127.0.0.1:{self.port}/zp/ws?t=gone12345678") as ws:
                    await ws.send_str("m0")
                    msg = await ws.receive(timeout=5)
                    self.assertIn(msg.type, (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING))
            await asyncio.sleep(0.2)
        self.assertIs(aiohttp.web.WebSocketResponse.send_str, real_send)
        srv = probe.server_ws_fields("gone12345678")
        self.assertEqual((srv["srv_ws_in"], srv["srv_ws_out"], srv["srv_ws_end"]), (1, 0, "client_gone"))

    def test_trace_rules_no_ip_bounded(self):
        self.assertIsNone(probe.ws_trace_start("bad!id"))
        self.assertIsNone(probe.ws_trace_start("short"))
        self.assertIsNone(probe.ws_trace_start(None))
        self.assertEqual(probe.server_ws_fields("bad!id"), {"srv_ws": "no_tid"})
        self.assertEqual(probe.server_ws_fields("unknown123"), {"srv_ws": "none"})
        trace = probe.ws_trace_start("first12345")
        self.assertEqual(set(trace), {"t", "opened", "in", "out", "closed", "code", "end"})   # ما فيه IP ولا هوية
        for i in range(probe.WS_TRACE_MAX + 5):
            probe.ws_trace_start(f"fill{i:08d}")
        self.assertEqual(len(probe.WS_TRACES), probe.WS_TRACE_MAX)
        self.assertNotIn("first12345", probe.WS_TRACES)                  # الأقدم ينشال
        probe.WS_TRACES[f"fill{probe.WS_TRACE_MAX + 4:08d}"]["t"] -= probe.WS_TRACE_TTL + 1
        self.assertEqual(probe.server_ws_fields(f"fill{probe.WS_TRACE_MAX + 4:08d}"), {"srv_ws": "none"})   # منتهي
        probe.reset_limits()
        self.assertEqual(probe.WS_TRACES, {})

    async def test_phone_cannot_forge_server_fields(self):
        import aiohttp

        got = []

        async def on_phone(user, results, host):
            got.append(results)

        probe.ws_trace_start("realtest1234")["opened"] = True
        raw = signed({"auth_date": str(int(time.time())), "user": json.dumps({"id": 7, "first_name": "S"})})
        fake = {"ws": "ok", "ws_tid": "realtest1234", "srv_ws": "seen", "srv_ws_in": 999, "srv_ws_open": True}
        with patch("zina.config.BOT_TOKEN", TOKEN), patch("zina.config.OWNER_IDS", {7}), \
                patch.dict(probe.SERVER, {"on_phone": on_phone}):
            async with aiohttp.ClientSession() as s:
                async with s.post(f"http://127.0.0.1:{self.port}/zp/auth", json={"initData": raw, "results": fake}) as r:
                    self.assertEqual(r.status, 200)
            await asyncio.sleep(0.05)
        res = got[0]
        self.assertEqual((res["srv_ws"], res["srv_ws_in"], res["srv_ws_open"]), ("seen", 0, True))   # من السيرفر مو الجوال
        self.assertNotIn("ws_tid", res)
        self.assertNotIn("realtest1234", probe.WS_TRACES)

    async def test_report_file_never_gets_traces(self):
        probe.ws_trace_start("persist12345")
        self.assertFalse(probe.REPORT_FILE.exists())                    # التتبع بالذاكرة بس


class PhoneWsReportTests(unittest.TestCase):
    def lines(self, results):
        from zina.gamehub import router
        return "\n".join(router._ws_lines(results))

    def test_success(self):
        text = self.lines({"ws": "ok", "ws_stage": "done", "ws_open_ms": 850, "ws_count": 20, "ws_median": 410,
                           "ws_max": 900, "ws_ms": 9100, "ws_close": None, "srv_ws": "seen", "srv_ws_open": True,
                           "srv_ws_in": 20, "srv_ws_out": 20, "srv_ws_closed": True, "srv_ws_end": "client", "srv_ws_code": 1000})
        self.assertIn("انفتح بعد 850ms", text)
        self.assertIn("20/20", text)
        self.assertIn("متوسط الرد 410ms (أعلى 900ms)", text)
        self.assertIn("استلم 20 رسالة وردّ على 20", text)
        self.assertIn("✅ WebSocket شغال", text)

    def test_never_reached_server(self):
        text = self.lines({"ws": "fail:open_timeout", "ws_stage": "connect", "ws_open_ms": None, "ws_count": 0,
                           "ws_ms": 20003, "srv_ws": "none"})
        self.assertIn("ما انفتح خلال 20 ثانية", text)
        self.assertIn("الفتح: ما انفتح", text)
        self.assertIn("ما وصله أي اتصال", text)
        self.assertIn("ما وصل السيرفر أبد", text)

    def test_slow_reply_lost_on_way_back(self):
        text = self.lines({"ws": "fail:msg_timeout", "ws_stage": "echo", "ws_open_ms": 2100, "ws_count": 7,
                           "ws_median": 1800, "ws_max": 4000, "ws_ms": 27000, "srv_ws": "seen", "srv_ws_open": True,
                           "srv_ws_in": 8, "srv_ws_out": 8, "srv_ws_closed": True, "srv_ws_end": "client"})
        self.assertIn("رسالة ما رجعت خلال 10 ثواني", text)
        self.assertIn("وقف عند الرسالة 8 من 20", text)
        self.assertIn("الرد ما وصل الجوال", text)

    def test_disconnect_with_code(self):
        text = self.lines({"ws": "fail:closed", "ws_stage": "echo", "ws_open_ms": 500, "ws_count": 5, "ws_close": 1006,
                           "ws_ms": 3000, "srv_ws": "seen", "srv_ws_open": True, "srv_ws_in": 5, "srv_ws_out": 5,
                           "srv_ws_closed": True, "srv_ws_end": "client", "srv_ws_code": 1006})
        self.assertIn("الاتصال انقطع", text)
        self.assertIn("كود الإغلاق: 1006", text)
        self.assertIn("الرسالة ما وصلت السيرفر", text)

    def test_hostile_values_not_injected(self):
        text = self.lines({"ws": "fail:<b>x</b>", "ws_stage": "<i>", "ws_open_ms": "<script>", "ws_count": -5,
                           "ws_close": 99999, "srv_ws": "seen", "srv_ws_end": "<u>", "srv_ws_closed": True})
        self.assertNotIn("<", text)
        self.assertIn("❌ فشل", text)


if __name__ == "__main__":
    unittest.main()
