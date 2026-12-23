"""اختبارات المرحلة 0 الحقيقية: سيرفر اختبار على 127.0.0.1 ← النفق ← الإنترنت ← نرجع نتصل فيه من برا.

كل اختبار يمر فعلياً من شبكة Cloudflare/Tailscale (مو محلي): HTTP، تحميل 512KB، WebSocket صدى،
25 اتصال WebSocket بنفس الوقت، اتصال يبقى مفتوح 60 ثانية، إعادة تشغيل النفق، واستهلاك الرام والمعالج.
صفحة /zp/ تنفتح كـ Mini App من الجوال: تتحقق من initData بالسيرفر وتقيس WebSocket من جوالك أنت.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import socket
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Awaitable, Callable

from zina.gamehub import auth, sysinfo, tunnel

log = logging.getLogger("zina.gamehub.probe")

STATIC = Path(__file__).resolve().parent / "static"
REPORT_FILE = tunnel.DATA_DIR / "probe_report.json"
HOLD_SECONDS = int(os.getenv("ZP_HOLD_SECONDS", "60") or 60)
CONCURRENT = 25
READY_TIMEOUT = 240                      # Tailscale: DNS الرابط العام ممكن ياخذ لين 10 دقايق أول مرة
BLOB = os.urandom(2048 * 1024)

Progress = Callable[[str], Awaitable[None]]
# للاختبارات: تحويل الرابط العام لرابط محلي (بالسيرفر الحقيقي فاضي)
URL_REWRITE: dict[str, str] = {}

SERVER: dict = {"runner": None, "port": 0, "ws": 0, "ws_open": 0, "auth_ok": 0, "auth_forbidden": 0,
                "limited": 0, "on_phone": None}

# ─── حدود الحماية (تكفي الاختبار الذاتي: 25 اتصال + اتصال ساكت + تحميلين لكل نفق، وتوقف أي إغراق) ───
BLOB_IP_REQS, BLOB_IP_BYTES = 10, 8 * 1024 * 1024            # لكل IP بالدقيقة
BLOB_ALL_REQS, BLOB_ALL_BYTES = 30, 24 * 1024 * 1024         # للكل بالدقيقة
AUTH_IP_REQS = 20                                             # /zp/auth لكل IP بالدقيقة
WS_MAX_OPEN, WS_MAX_OPEN_IP = 40, 30                          # اتصالات مفتوحة بنفس الوقت (الكل / لكل IP)
WS_NEW_IP_PER_MIN = 60                                        # اتصالات جديدة لكل IP بالدقيقة
WS_MAX_MSGS = 500                                             # رسائل لكل اتصال (الاختبار يحتاج 20 بالكثير)
WS_MAX_MSG_SIZE = 4 * 1024                                    # حجم الرسالة
WS_RATE_PER_SEC = 50                                          # رسائل بالثانية لكل اتصال
WS_MAX_LIFETIME = max(180, HOLD_SECONDS + 60)                 # عمر الاتصال بالثواني
# تتبّع مؤقت لاختبار WebSocket من الجوال: بالذاكرة بس، مربوط برقم عشوائي من الصفحة (?t=…)،
# بدون IP ولا أي بيانات شخصية، ينمسح أول ما تُقرأ النتيجة أو بعد WS_TRACE_TTL، وما ينحفظ بأي ملف.
WS_TRACE_MAX = 32
WS_TRACE_TTL = 15 * 60
WS_TID_RE = re.compile(r"[A-Za-z0-9]{8,32}")
WS_TRACES: dict[str, dict] = {}
PHONE_MAX_PENDING = 3                                         # مهام إرسال نتيجة الجوال اللي تنتظر بنفس الوقت
WINDOW = 60.0

# مهام الخلفية (إرسال نتيجة الجوال): نحتفظ بمرجع لين تخلص عشان ما يمسحها جامع القمامة بالنص (#9)
_TASKS: set[asyncio.Task] = set()


def _owner_id() -> int | None:
    """المطور الأساسي — نفس الشخص اللي تنرسل له النتائج."""
    from zina.config import OWNER_IDS

    return sorted(OWNER_IDS)[0] if OWNER_IDS else None


def _task_done(task: asyncio.Task) -> None:
    _TASKS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        log.warning("مهمة خلفية فشلت: %r", task.exception())


def track(coro, name: str = "gamehub-bg") -> asyncio.Task:
    task = asyncio.create_task(coro, name=name)
    _TASKS.add(task)
    task.add_done_callback(_task_done)
    return task


async def drain_tasks(timeout: float = 10) -> None:
    """ننتظر مهام الخلفية تخلص (ونلغي اللي تتأخر) — قبل إيقاف السيرفر."""
    pending = [t for t in _TASKS if not t.done()]
    if not pending:
        return
    _done, late = await asyncio.wait(pending, timeout=timeout)
    for task in late:
        task.cancel()
    if late:
        await asyncio.gather(*late, return_exceptions=True)


class SlidingLimit:
    """نافذة منزلقة: عدد الطلبات + مجموع البايتات لكل مفتاح خلال WINDOW ثانية. الذاكرة محدودة (max_keys)."""

    def __init__(self, max_reqs: int, max_bytes: int = 0, window: float = WINDOW, max_keys: int = 4096):
        self.max_reqs, self.max_bytes, self.window, self.max_keys = max_reqs, max_bytes, window, max_keys
        self.hits: dict[str, deque] = {}

    def _prune(self, key: str, now: float) -> deque:
        items = self.hits.get(key)
        if items is None:
            if len(self.hits) >= self.max_keys:          # نشيل الأقدم بدل ما الذاكرة تكبر بلا حد
                self.hits.pop(next(iter(self.hits)))
            items = self.hits[key] = deque()
        while items and now - items[0][0] > self.window:
            items.popleft()
        return items

    def allow(self, key: str, size: int = 0, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        items = self._prune(key, now)
        if len(items) >= self.max_reqs:
            return False
        if self.max_bytes and sum(n for _, n in items) + size > self.max_bytes:
            return False
        items.append((now, size))
        return True

    def reset(self) -> None:
        self.hits.clear()


LIMITS = {
    "blob_ip": SlidingLimit(BLOB_IP_REQS, BLOB_IP_BYTES),
    "blob_all": SlidingLimit(BLOB_ALL_REQS, BLOB_ALL_BYTES),
    "auth_ip": SlidingLimit(AUTH_IP_REQS),
    "ws_ip": SlidingLimit(WS_NEW_IP_PER_MIN),
}
WS_OPEN_BY_IP: dict[str, int] = {}


def reset_limits() -> None:
    for limit in LIMITS.values():
        limit.reset()
    WS_OPEN_BY_IP.clear()
    WS_TRACES.clear()
    SERVER["ws_open"] = 0


def client_ip(request) -> str:
    """السيرفر يسمع على 127.0.0.1 بس، فكل الطلبات توصل من النفق — الـ IP الحقيقي بالهيدر اللي يكتبه النفق نفسه:
    • Cloudflare (رابط ‎*.trycloudflare.com‎): يكتب CF-Connecting-IP بنفسه فوق أي قيمة من الزائر.
    • Funnel: يضيف Tailscale-Funnel-Request ويكتب X-Forwarded-For بقيمة وحدة فوق أي قيمة من الزائر
      (Header.Set بـ ipn/ipnlocal/serve.go بنسخة 1.106.6) — فما نثق بـ X-Forwarded-For إلا مع هالهيدر.
    غير كذا = عنوان الاتصال (محلي). أي تزوير ما يتعدى الحدود الكلية اللي ما تعتمد على الـ IP."""
    host = (request.headers.get("Host") or "").lower().split(":")[0]
    if host.endswith(".trycloudflare.com"):
        return (request.headers.get("CF-Connecting-IP") or request.remote or "?").strip()[:64]
    forwarded = request.headers.get("X-Forwarded-For") or ""
    if request.headers.get("Tailscale-Funnel-Request") and forwarded.strip():
        return forwarded.split(",")[-1].strip()[:64]
    return (request.remote or "?")[:64]


def ws_trace_start(tid) -> dict | None:
    """يبدأ سجل مؤقت لاتصال WebSocket برقم الاختبار — None لو الرقم مو صالح (ما نتتبّع)."""
    if not isinstance(tid, str) or not WS_TID_RE.fullmatch(tid):
        return None
    now = time.monotonic()
    for key in [k for k, v in WS_TRACES.items() if now - v["t"] > WS_TRACE_TTL]:
        WS_TRACES.pop(key, None)
    WS_TRACES.pop(tid, None)
    while len(WS_TRACES) >= WS_TRACE_MAX:
        WS_TRACES.pop(next(iter(WS_TRACES)))
    trace = {"t": now, "opened": False, "in": 0, "out": 0, "closed": False, "code": None, "end": ""}
    WS_TRACES[tid] = trace
    return trace


def ws_trace_take(tid) -> dict | None:
    """يرجّع سجل الاختبار ويمسحه (يُقرأ مرة وحدة)."""
    if not isinstance(tid, str) or not WS_TID_RE.fullmatch(tid):
        return None
    trace = WS_TRACES.pop(tid, None)
    if trace is None or time.monotonic() - trace["t"] > WS_TRACE_TTL:
        return None
    return trace


def server_ws_fields(tid) -> dict:
    """حقول srv_* اللي يكتبها السيرفر بنفسه (الجوال ما يقدر يزوّرها): وش شاف السيرفر من اختبار الجوال."""
    if not isinstance(tid, str) or not WS_TID_RE.fullmatch(tid):
        return {"srv_ws": "no_tid"}
    trace = ws_trace_take(tid)
    if trace is None:
        return {"srv_ws": "none"}
    return {"srv_ws": "seen", "srv_ws_open": trace["opened"], "srv_ws_in": trace["in"], "srv_ws_out": trace["out"],
            "srv_ws_closed": trace["closed"], "srv_ws_code": trace["code"], "srv_ws_end": trace["end"]}


def _scalar(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value[:200]
    return None


# ═══════════════════════════ سيرفر الاختبار ═══════════════════════════
def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def build_app():
    from aiohttp import WSMsgType, web

    async def ping(_request):
        return web.json_response({"ok": True, "probe": "zeena-play", "t": time.time()},
                                 headers={"Cache-Control": "no-store"})

    def limited(reason: str):
        SERVER["limited"] += 1
        return web.json_response({"ok": False, "reason": reason}, status=429,
                                 headers={"Retry-After": str(int(WINDOW)), "Cache-Control": "no-store"})

    async def blob(request):
        try:
            kb = max(1, min(2048, int(request.query.get("kb", "512"))))
        except ValueError:
            kb = 512
        size = kb * 1024
        ip = client_ip(request)
        if not LIMITS["blob_ip"].allow(ip, size):
            return limited("rate_ip")
        if not LIMITS["blob_all"].allow("*", size):
            return limited("rate_all")
        return web.Response(body=BLOB[:size], content_type="application/octet-stream",
                            headers={"Cache-Control": "no-store"})

    async def ws(request):
        ip = client_ip(request)
        trace = ws_trace_start(request.query.get("t"))      # اختبار الجوال بس (رقم عشوائي) — بدون IP
        if SERVER["ws_open"] >= WS_MAX_OPEN or WS_OPEN_BY_IP.get(ip, 0) >= WS_MAX_OPEN_IP:
            if trace is not None:
                trace.update(closed=True, end="ws_full")
            return limited("ws_full")
        if not LIMITS["ws_ip"].allow(ip):
            if trace is not None:
                trace.update(closed=True, end="ws_rate")
            return limited("ws_rate")
        sock = web.WebSocketResponse(heartbeat=20, max_msg_size=WS_MAX_MSG_SIZE)
        SERVER["ws_open"] += 1
        WS_OPEN_BY_IP[ip] = WS_OPEN_BY_IP.get(ip, 0) + 1
        end = "client"
        try:
            await sock.prepare(request)
            SERVER["ws"] += 1
            if trace is not None:
                trace["opened"] = True
            opened = time.monotonic()
            total, sent, window = 0, 0, opened

            async def receive_loop():
                nonlocal total, sent, window, end
                async for msg in sock:
                    if msg.type != WSMsgType.TEXT:
                        continue
                    if trace is not None:
                        trace["in"] += 1
                    now = time.monotonic()
                    if now - window > 1:
                        sent, window = 0, now
                    sent += 1
                    total += 1
                    if sent > WS_RATE_PER_SEC:          # حد للرسائل بالثانية
                        end = "rate"
                        await sock.close(code=4008, message=b"rate")
                        return
                    if total > WS_MAX_MSGS:             # حد لعدد الرسائل بالاتصال كامل
                        end = "too_many"
                        await sock.close(code=4009, message=b"too many messages")
                        return
                    try:
                        await sock.send_str(msg.data)
                    except ConnectionResetError:        # الطرف الثاني سكّر قبل ما يوصله الرد
                        end = "client_gone"
                        return
                    if trace is not None:
                        trace["out"] += 1

            try:
                await asyncio.wait_for(receive_loop(), WS_MAX_LIFETIME)
            except asyncio.TimeoutError:                # عمر الاتصال خلص
                end = "lifetime"
                await sock.close(code=4010, message=b"lifetime")
            return sock
        except Exception:
            end = "error"
            raise
        finally:
            if trace is not None:
                trace.update(closed=True, code=sock.close_code, end=end)
            SERVER["ws_open"] = max(0, SERVER["ws_open"] - 1)
            left = WS_OPEN_BY_IP.get(ip, 1) - 1
            if left > 0:
                WS_OPEN_BY_IP[ip] = left
            else:
                WS_OPEN_BY_IP.pop(ip, None)

    async def page(_request):
        return web.Response(text=(STATIC / "probe.html").read_text(encoding="utf-8"),
                            content_type="text/html", charset="utf-8", headers={"Cache-Control": "no-store"})

    async def check_auth(request):
        if not LIMITS["auth_ip"].allow(client_ip(request)):
            return limited("rate_ip")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "reason": "body"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "reason": "body"}, status=400)
        from zina.config import BOT_TOKEN

        try:
            info = auth.verify_init_data(str(body.get("initData") or ""), BOT_TOKEN)
        except auth.InitDataError as exc:
            reason = exc.reason if exc.reason in ("empty", "expired") else "invalid"
            return web.json_response({"ok": False, "reason": reason}, status=401)
        user = info["user"]
        owner = _owner_id()
        # initData الصحيح يثبت إن الشخص مستخدم تلجرام حقيقي بس — النتيجة نقبلها من المطور الأساسي وحده (#1)
        if owner is None or user.get("id") != owner:
            SERVER["auth_forbidden"] += 1
            return web.json_response({"ok": False, "reason": "forbidden"}, status=403)
        SERVER["auth_ok"] += 1
        results = body.get("results")
        callback = SERVER.get("on_phone")
        if isinstance(results, dict) and callback is not None:
            if sum(1 for t in _TASKS if not t.done()) >= PHONE_MAX_PENDING:
                return limited("busy")
            safe = {k[:40]: _scalar(results[k]) for k in list(results)[:24]
                    if isinstance(k, str) and not k.startswith("srv_") and k != "ws_tid"}
            safe.update(server_ws_fields(results.get("ws_tid")))   # وش شاف السيرفر نفسه (ما يقبل تزوير)
            track(callback(user, safe, request.headers.get("Host", "")[:200]), name="gamehub-phone")
        return web.json_response({"ok": True, "id": user["id"], "name": user.get("first_name", "")})

    app = web.Application(client_max_size=64 * 1024)
    app.router.add_get("/zp/ping", ping)
    app.router.add_get("/zp/blob", blob)
    app.router.add_get("/zp/ws", ws)
    app.router.add_get("/zp/", page)
    app.router.add_post("/zp/auth", check_auth)
    from zina.gamehub.play import web as play_web       # المرحلة 1: الألعاب تحت /zp/play/ على نفس السيرفر والنفق
    play_web.setup(app)
    from zina.kingdom import web as kingdom_web         # 🏰 ZEENA KINGDOM تحت /zk/ (مستقلة: قاعدتها ومنطقها لحالها)
    kingdom_web.setup(app)
    return app


async def start_server(port: int | None = None) -> int:
    if SERVER["runner"] is not None:
        return SERVER["port"]
    from aiohttp import web

    wanted = port or (tunnel.load_state().get("probe_port") or 0) or free_port()
    runner = web.AppRunner(build_app(), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", wanted).start()
    except OSError:
        wanted = free_port()
        await web.TCPSite(runner, "127.0.0.1", wanted).start()
    SERVER.update(runner=runner, port=wanted)
    state = tunnel.load_state()
    state["probe_port"] = wanted
    tunnel.save_state(state)
    return wanted


async def stop_server() -> None:
    runner = SERVER.get("runner")
    SERVER.update(runner=None, port=0)
    if runner is not None:
        await runner.cleanup()
    await drain_tasks()
    reset_limits()


# ═══════════════════════════ الاختبارات من برا ═══════════════════════════
def _client_base(public: str) -> str:
    return URL_REWRITE.get(public) or URL_REWRITE.get("*") or public


def _ws_url(base: str) -> str:
    return base.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/zp/ws"


def _stats(values: list[float]) -> dict:
    if not values:
        return {}
    values = sorted(values)
    p95 = values[min(len(values) - 1, int(round(len(values) * 0.95)) - 1)]
    return {"min": round(values[0]), "median": round(statistics.median(values)), "p95": round(p95),
            "max": round(values[-1]), "n": len(values)}


async def wait_ready(session, base: str, timeout: float) -> dict:
    started = time.monotonic()
    last = ""
    while time.monotonic() - started < timeout:
        try:
            async with session.get(base + "/zp/ping") as resp:
                body = await resp.text()
                if resp.status == 200 and '"zeena-play"' in body:
                    return {"ok": True, "seconds": round(time.monotonic() - started, 1),
                            "server": resp.headers.get("Server", ""), "cf_ray": bool(resp.headers.get("CF-Ray"))}
                last = f"HTTP {resp.status}"
        except Exception as exc:  # noqa: BLE001
            last = f"{exc.__class__.__name__}: {exc}"[:150]
        await asyncio.sleep(3)
    return {"ok": False, "seconds": round(time.monotonic() - started, 1), "error": last}


async def http_test(session, base: str) -> dict:
    times = []
    for _ in range(5):
        t0 = time.monotonic()
        async with session.get(base + "/zp/ping") as resp:
            await resp.read()
            if resp.status != 200:
                return {"ok": False, "error": f"HTTP {resp.status}"}
        times.append((time.monotonic() - t0) * 1000)
    t0 = time.monotonic()
    async with session.get(base + "/zp/blob?kb=512") as resp:
        data = await resp.read()
    seconds = max(time.monotonic() - t0, 0.001)
    return {"ok": len(data) == 512 * 1024, "latency_ms": _stats(times),
            "download_kb_s": round(len(data) / 1024 / seconds), "download_bytes": len(data)}


async def ws_echo(session, base: str, count: int = 20) -> dict:
    rtts = []
    async with session.ws_connect(_ws_url(base), heartbeat=None, autoping=True) as ws:
        for i in range(count):
            payload = f"echo:{i}:{time.time()}"
            t0 = time.monotonic()
            await ws.send_str(payload)
            msg = await asyncio.wait_for(ws.receive(), 15)
            if msg.data != payload:
                return {"ok": False, "error": f"رد غلط: {str(msg.data)[:60]}", "rtt_ms": _stats(rtts)}
            rtts.append((time.monotonic() - t0) * 1000)
    return {"ok": True, "rtt_ms": _stats(rtts)}


async def ws_concurrency(session, base: str, conns: int = CONCURRENT, msgs: int = 10) -> dict:
    async def one(idx: int) -> list[float]:
        out = []
        async with session.ws_connect(_ws_url(base), heartbeat=None) as ws:
            for i in range(msgs):
                payload = f"c{idx}:{i}"
                t0 = time.monotonic()
                await ws.send_str(payload)
                msg = await asyncio.wait_for(ws.receive(), 20)
                if msg.data != payload:
                    raise RuntimeError("رد غلط")
                out.append((time.monotonic() - t0) * 1000)
        return out

    results = await asyncio.gather(*(one(i) for i in range(conns)), return_exceptions=True)
    ok = [r for r in results if isinstance(r, list)]
    errors = [f"{r.__class__.__name__}: {r}"[:80] for r in results if isinstance(r, BaseException)]
    return {"ok": len(ok) == conns, "connected": len(ok), "of": conns,
            "rtt_ms": _stats([v for r in ok for v in r]), "errors": errors[:3]}


async def ws_hold(session, base: str, seconds: int = HOLD_SECONDS) -> dict:
    """اتصال ساكت يبقى مفتوح (السيرفر يرسل ping كل 20 ثانية) — يكشف لو النفق يقطع الاتصالات الهادية."""
    t0 = time.monotonic()
    async with session.ws_connect(_ws_url(base), heartbeat=None, autoping=True) as ws:
        try:
            msg = await asyncio.wait_for(ws.receive(), seconds)
            return {"ok": False, "seconds": round(time.monotonic() - t0), "error": f"انقطع: {msg.type.name}"}
        except asyncio.TimeoutError:
            pass
        await ws.send_str("after-hold")
        msg = await asyncio.wait_for(ws.receive(), 15)
        return {"ok": msg.data == "after-hold", "seconds": round(time.monotonic() - t0)}


async def full_check(base: str, *, ready_timeout: float, hold: int = HOLD_SECONDS,
                     progress: Progress | None = None, pids: dict[str, int] | None = None) -> dict:
    import aiohttp

    base = _client_base(base)
    result: dict = {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=60)) as session:
        result["ready"] = await wait_ready(session, base, ready_timeout)
        if not result["ready"]["ok"]:
            return result
        idle = sysinfo.CpuSampler(pids or {})
        await asyncio.sleep(5)
        result["idle_usage"] = idle.result()
        for name, coro in (("http", http_test(session, base)), ("ws_echo", ws_echo(session, base))):
            if progress:
                await progress({"http": "🌐 اختبار HTTP والتحميل...", "ws_echo": "🔌 اختبار WebSocket..."}[name])
            try:
                result[name] = await coro
            except Exception as exc:  # noqa: BLE001
                result[name] = {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"[:150]}
        if progress:
            await progress(f"👥 {CONCURRENT} اتصال WebSocket بنفس الوقت...")
        load = sysinfo.CpuSampler(pids or {})
        try:
            result["ws_concurrent"] = await ws_concurrency(session, base)
        except Exception as exc:  # noqa: BLE001
            result["ws_concurrent"] = {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"[:150]}
        result["load_usage"] = load.result()
        if hold > 0:
            if progress:
                await progress(f"⏳ اتصال WebSocket ساكت {hold} ثانية (نشوف هل النفق يقطعه)...")
            try:
                result["ws_hold"] = await ws_hold(session, base, hold)
            except Exception as exc:  # noqa: BLE001
                result["ws_hold"] = {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"[:150]}
    return result


def passed(check: dict) -> bool:
    return bool(check.get("ready", {}).get("ok") and check.get("http", {}).get("ok")
                and check.get("ws_echo", {}).get("ok") and check.get("ws_concurrent", {}).get("ok")
                and check.get("ws_hold", {"ok": True}).get("ok"))


# ═══════════════════════════ سيناريو كل نفق ═══════════════════════════
async def test_cloudflare(progress: Progress, *, hold: int = HOLD_SECONDS) -> dict:
    res: dict = {"name": "cloudflare", "started": time.time()}
    cf = tunnel.CloudflareQuick()
    try:
        res["version"] = await cf.ensure(progress)
        port = await start_server()
        await progress("🚇 تشغيل Cloudflare Quick Tunnel (بدون حساب)...")
        t0 = time.monotonic()
        res["url"] = await cf.start(port)
        res["start_seconds"] = round(time.monotonic() - t0, 1)
        res["protocol"] = cf.protocol()
        await progress(f"✅ الرابط: {res['url']}\n🔎 نجرب نوصله من الإنترنت...")
        res["check"] = await full_check(res["url"], ready_timeout=90, hold=hold, progress=progress,
                                        pids={"cloudflared": cf.pid or 0, "bot": os.getpid()})
        await progress("🔁 إعادة تشغيل النفق (نشوف هل يرجع لحاله وهل الرابط يتغير)...")
        old = res["url"]
        res["restart_url"] = await cf.start(port)
        quick = await full_check(res["restart_url"], ready_timeout=90, hold=0)
        res["restart"] = {"ok": bool(quick.get("ready", {}).get("ok") and quick.get("ws_echo", {}).get("ok")),
                          "same_url": res["restart_url"] == old}
        res["ok"] = passed(res["check"])
    except Exception as exc:  # noqa: BLE001
        log.exception("اختبار Cloudflare")
        res["ok"] = False
        res["error"] = f"{exc}"[:900] or exc.__class__.__name__
    return res


async def test_tailscale(progress: Progress, notify_url: Progress, *, hold: int = HOLD_SECONDS) -> dict:
    res: dict = {"name": "tailscale", "started": time.time()}
    ts = tunnel.Tailscale()
    try:
        res["version"] = await ts.ensure(progress)
        await progress("🧩 تشغيل tailscaled بوضع userspace (بدون root)...")
        await ts.start_daemon()
        st = await ts.status()
        if st.get("BackendState") != "Running":
            await progress("🔑 Tailscale يبي تسجيل دخول مرة وحدة — أرسلت لك الرابط.")
        st = await ts.login(notify_url)
        res["login"] = "ok"
        port = await start_server()
        await progress("🌍 تفعيل Funnel...")
        res["url"] = await ts.funnel(port, notify_url)
        st = await ts.status()
        res["key_expiry"] = (st.get("Self") or {}).get("KeyExpiry")
        await progress(f"✅ الرابط: {res['url']}\n🔎 نجرب نوصله من الإنترنت (أول مرة ممكن ياخذ دقايق)...")
        res["check"] = await full_check(res["url"], ready_timeout=READY_TIMEOUT, hold=hold, progress=progress,
                                        pids={"tailscaled": ts.pid or 0, "bot": os.getpid()})
        await progress("🔁 إعادة تشغيل tailscaled (نفس اللي يصير لو البوت رستر)...")
        old = res["url"]
        await ts.stop(reset_funnel=False)
        await ts.start_daemon()
        st = await ts.status()
        new_dns = ((st.get("Self") or {}).get("DNSName") or "").rstrip(".")
        quick = await full_check(old, ready_timeout=120, hold=0)
        res["restart"] = {"ok": bool(quick.get("ready", {}).get("ok") and quick.get("ws_echo", {}).get("ok")),
                          "same_url": f"https://{new_dns}" == old, "needed_login": st.get("BackendState") != "Running"}
        res["ok"] = passed(res["check"])
    except Exception as exc:  # noqa: BLE001
        log.exception("اختبار Tailscale")
        res["ok"] = False
        res["error"] = f"{exc}"[:900] or exc.__class__.__name__
    return res


def save_report(report: dict) -> Path:
    tunnel.DATA_DIR.mkdir(parents=True, exist_ok=True)
    history = []
    try:
        history = json.loads(REPORT_FILE.read_text(encoding="utf-8")).get("history", [])[-9:]
    except (OSError, ValueError, AttributeError):
        pass
    report["history"] = history + [{"t": report.get("t"), "cloudflare": (report.get("cloudflare") or {}).get("url"),
                                    "tailscale": (report.get("tailscale") or {}).get("url")}]
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return REPORT_FILE


# ═══════════════════════════ نص التقرير ═══════════════════════════
def _ok(value) -> str:
    return "✅" if value else "❌"


def _usage_line(usage: dict, name: str) -> str:
    item = (usage or {}).get(name) or {}
    if not item:
        return "—"
    cpu = item.get("cpu_percent")
    return f"رام {item.get('peak_rss_mb') or item.get('rss_mb')}MB، معالج {cpu if cpu is not None else '?'}%"


def system_lines(snap: dict, conn: list[dict] | None = None) -> list[str]:
    ram_limit = snap.get("container_ram_limit_mb")
    cpu_limit = snap.get("cpu_limit_cores")
    lines = [
        "🖥 <b>السيرفر</b>",
        f"• المعالج: {snap.get('arch')} — {snap.get('cpu_count')} أنوية بالجهاز، "
        f"المسموح لك: {cpu_limit if cpu_limit else 'بدون حد'}{' نواة' if cpu_limit else ''}",
        f"• الرام المسموح لك: {f'{ram_limit:.0f}MB' if ram_limit else 'بدون حد محدد'}"
        f" — المستخدم الحين: {snap.get('container_ram_used_mb') or '?'}MB (البوت نفسه {snap.get('bot_rss_mb')}MB)",
        f"• رام الجهاز كامل: {snap.get('host_ram_mb')}MB (المتاح {snap.get('host_ram_available_mb')}MB)",
        f"• المساحة الفاضية: {snap.get('disk_free_mb')}MB",
        f"• الصلاحيات: {'root ⚠️' if snap.get('root') else 'مستخدم عادي (بدون root) ✅'}"
        f" — /dev/net/tun {'موجود' if snap.get('tun_device') else 'مو موجود (عادي، نستخدم userspace)'}",
        f"• تشغيل برامج من مجلد البوت: {_ok(snap.get('exec_ok'))}{(' ' + _esc(str(snap.get('exec_error') or '')[:300])) if not snap.get('exec_ok') else ''}",
    ]
    if conn:
        lines.append("\n🌐 <b>الاتصال من السيرفر</b>")
        for item in conn:
            extra = f"{_esc(item.get('ms'))}ms" if item.get("ok") else _esc(str(item.get("error") or "")[:300])
            lines.append(f"• {_ok(item.get('ok'))} {_esc(item.get('label', ''))} — {extra}")
    return lines


def tunnel_lines(res: dict) -> list[str]:
    title = {"cloudflare": "☁️ <b>Cloudflare Quick Tunnel</b>", "tailscale": "🛡 <b>Tailscale Funnel</b>"}[res["name"]]
    lines = [f"\n{title} — {'نجح ✅' if res.get('ok') else 'ما نجح ❌'}"]
    if res.get("error"):
        lines.append(f"• السبب: <code>{_esc(str(res['error'])[:600])}</code>")
    if res.get("url"):
        lines.append(f"• الرابط: {_esc(res['url'])}")
    if res.get("protocol"):
        lines.append(f"• نوع الاتصال: {_esc(res['protocol'])} — انربط بـ {_esc(res.get('start_seconds'))} ثانية")
    check = res.get("check") or {}
    ready = check.get("ready") or {}
    if ready:
        lines.append(f"• {_ok(ready.get('ok'))} وصلنا الرابط من الإنترنت بعد {ready.get('seconds')} ثانية"
                     + (f" ({_esc(ready.get('error', ''))})" if not ready.get("ok") else ""))
    if http := check.get("http"):
        lat = http.get("latency_ms") or {}
        lines.append(f"• {_ok(http.get('ok'))} HTTPS: زمن الطلب {lat.get('median', '?')}ms — تحميل {http.get('download_kb_s', '?')}KB/ث")
    if echo := check.get("ws_echo"):
        rtt = echo.get("rtt_ms") or {}
        lines.append(f"• {_ok(echo.get('ok'))} WebSocket: الرد {rtt.get('median', '?')}ms (أسوأ {rtt.get('max', '?')}ms)"
                     + (f" — {_esc(echo.get('error', ''))}" if not echo.get("ok") else ""))
    if conc := check.get("ws_concurrent"):
        rtt = conc.get("rtt_ms") or {}
        lines.append(f"• {_ok(conc.get('ok'))} {conc.get('connected', 0)}/{conc.get('of', CONCURRENT)} اتصال بنفس الوقت"
                     f" — الرد {rtt.get('median', '?')}ms (p95 {rtt.get('p95', '?')}ms)")
    if hold := check.get("ws_hold"):
        lines.append(f"• {_ok(hold.get('ok'))} اتصال ساكت بقى مفتوح {hold.get('seconds', '?')} ثانية"
                     + (f" — {_esc(hold.get('error', ''))}" if not hold.get("ok") else ""))
    proc = "cloudflared" if res["name"] == "cloudflare" else "tailscaled"
    if check.get("idle_usage"):
        lines.append(f"• استهلاك {proc} وهو هادي: {_usage_line(check['idle_usage'], proc)}")
        lines.append(f"• استهلاك {proc} مع {CONCURRENT} اتصال: {_usage_line(check.get('load_usage'), proc)}")
    if rs := res.get("restart"):
        same = "نفس الرابط ✅" if rs.get("same_url") else "الرابط تغيّر ⚠️"
        extra = " — بدون تسجيل دخول من جديد ✅" if res["name"] == "tailscale" and not rs.get("needed_login") else ""
        lines.append(f"• {_ok(rs.get('ok'))} بعد إعادة تشغيل النفق: رجع يشتغل — {same}{extra}")
    if res.get("key_expiry"):
        lines.append(f"• ⚠️ مفتاح الجهاز ينتهي: {_esc(str(res['key_expiry'])[:10])} — عطّل «Key expiry» للجهاز من لوحة Tailscale")
    return lines


def _esc(text) -> str:
    import html

    return html.escape(tunnel.redact(str(text)), quote=False)
