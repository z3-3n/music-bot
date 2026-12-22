"""واجهة ZEENA PLAY على سيرفر النفق نفسه (probe.build_app) — مسارات جديدة تحت /zp/play/ بس:

  GET /zp/play/          صفحة الـMini App (عربي RTL)
  GET /zp/play/s/<ملف>    app.js / app.css (قائمة ثابتة — ما فيه قراءة ملفات بأسماء من برا)
  GET /zp/play/ws        WebSocket: أول رسالة لازم تكون hello مع initData، والسيرفر يتحقق منها (HMAC)

الهوية من initData بس: أي id يرسله المتصفح بالرسائل ما ينقرأ أصلاً. اتصال واحد لكل لاعب (الجديد يستبدل القديم).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

from zina.gamehub import auth
from zina.gamehub.play import links
from zina.gamehub.play.games import catalog
from zina.gamehub.play.rooms import AWAY_SECONDS, HUB, TURN_SECONDS, CODE_RE, PlayError, clean_name

log = logging.getLogger("zina.gamehub.play.web")

STATIC = Path(__file__).resolve().parent / "static"
FILES = {"app.js": "application/javascript", "app.css": "text/css"}

WS_MAX_OPEN = 200                  # اتصالات مفتوحة بنفس الوقت (كل اللاعبين)
WS_NEW_IP_PER_MIN = 30             # اتصالات جديدة لكل IP بالدقيقة
WS_MAX_MSG = 2048                  # حجم الرسالة (الحركة أقل من 100 بايت؛ initData حوالي 700)
WS_RATE_PER_SEC = 20               # رسائل بالثانية لكل اتصال (الإنسان أقل بكثير؛ سكوير ممكن حركات ورا بعض)
HELLO_TIMEOUT = 10                 # لازم يعرّف بنفسه خلال 10 ثواني
ACTIONS_PER_MIN = 12               # إنشاء/انضمام لكل لاعب بالدقيقة (يمنع تخمين أكواد الغرف)
HOST_RE = re.compile(r"[A-Za-z0-9.-]{1,253}(:\d{1,5})?")

SOCKETS: dict[int, object] = {}    # لاعب ← اتصاله (بعد التحقق)
OPEN: set = set()                  # كل الاتصالات المفتوحة (حتى اللي ما عرّفت بنفسها) — تتسكّر مع إيقاف السيرفر
STATS = {"open": 0}


def _limits():
    from zina.gamehub.probe import SlidingLimit

    return {"ws_ip": SlidingLimit(WS_NEW_IP_PER_MIN), "actions": SlidingLimit(ACTIONS_PER_MIN)}


LIMITS = _limits()


async def send(sock, payload: dict) -> None:
    try:
        await sock.send_str(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    except (ConnectionResetError, RuntimeError):     # الطرف الثاني سكّر (ClientConnectionResetError يورث منها)
        pass


async def push_room(room: dict) -> None:
    for player in room["players"]:
        sock = SOCKETS.get(player["id"])
        if sock is not None and not sock.closed:
            await send(sock, {"t": "room", "room": HUB.view(room, player["id"])})


async def _startup(_app) -> None:
    LIMITS.update(_limits())
    if push_room not in HUB.listeners:
        HUB.listeners.append(push_room)
    from zina.gamehub.play import router as play_router

    HUB.on_started = play_router.notify_started
    await HUB.start()


async def _shutdown(_app) -> None:
    """قبل ما aiohttp ينتظر المعالجات تخلص: نسكّر الاتصالات المفتوحة (وإلا الإيقاف يعلق لين 60 ثانية)."""
    socks = list(OPEN)
    if socks:
        await asyncio.gather(*(s.close(code=1001, message=b"server stop") for s in socks), return_exceptions=True)


async def _cleanup(_app) -> None:
    SOCKETS.clear()
    OPEN.clear()
    await HUB.stop()


def _csp(request) -> str:
    host = request.headers.get("Host", "")
    ws = f" wss://{host}" if HOST_RE.fullmatch(host) else ""
    return ("default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            f"connect-src 'self'{ws}; base-uri 'none'; form-action 'none'; object-src 'none'")


def setup(app) -> None:
    from aiohttp import WSMsgType, web

    async def index(request):
        return web.FileResponse(STATIC / "index.html", headers={
            "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache",
            "Content-Security-Policy": _csp(request), "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer"})

    async def static(request):
        name = request.match_info["name"]
        if name not in FILES:
            raise web.HTTPNotFound()
        return web.FileResponse(STATIC / name, headers={
            "Content-Type": f"{FILES[name]}; charset=utf-8", "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff"})

    def refuse(reason: str, status: int = 429):
        return web.json_response({"ok": False, "reason": reason}, status=status, headers={"Cache-Control": "no-store"})

    async def hello(sock) -> dict | None:
        try:
            msg = await sock.receive(timeout=HELLO_TIMEOUT)
        except asyncio.TimeoutError:
            await sock.close(code=4000, message=b"hello timeout")
            return None
        if msg.type != WSMsgType.TEXT:
            return None
        try:
            data = json.loads(msg.data)
        except ValueError:
            data = None
        if not isinstance(data, dict) or data.get("t") != "hello":
            await sock.close(code=4000, message=b"hello")
            return None
        from zina.config import BOT_TOKEN

        try:
            info = auth.verify_init_data(str(data.get("initData") or ""), BOT_TOKEN)
        except auth.InitDataError as exc:
            await send(sock, {"t": "error", "reason": "auth_expired" if exc.reason == "expired" else "auth"})
            await sock.close(code=4001, message=b"auth")
            return None
        user = info["user"]
        if user.get("is_bot"):
            await sock.close(code=4001, message=b"auth")
            return None
        return {"id": user["id"], "first_name": user.get("first_name", ""), "last_name": user.get("last_name", ""),
                "start": info.get("start_param", "")}

    async def handle(sock, user: dict, data: dict) -> None:
        kind = data.get("t")
        if kind in ("create", "join") and not LIMITS["actions"].allow(str(user["id"])):
            raise PlayError("rate")
        if kind == "create":
            await HUB.create(user, str(data.get("game") or ""))
        elif kind == "join":
            await HUB.join(user, data.get("code"))       # التحديث يوصل للطرفين من push_room
        elif kind == "start":                             # المرحلة 2.1: صاحب الغرفة يبدأ لعبة جماعية
            await HUB.begin(user, data.get("code"))
        elif kind == "move":
            await HUB.move(user, data.get("code"), data.get("move"), data.get("n"))
        elif kind == "leave":
            await HUB.leave(user)                         # التحديث (ملغية/نتيجة الانسحاب) يوصل من push_room
        elif kind == "ping":
            await send(sock, {"t": "pong"})
        else:
            raise PlayError("bad_request")

    async def ws(request):
        from zina.gamehub.probe import client_ip

        if not HUB.running:
            return refuse("down", 503)
        if STATS["open"] >= WS_MAX_OPEN:
            return refuse("full")
        if not LIMITS["ws_ip"].allow(client_ip(request)):
            return refuse("rate")
        sock = web.WebSocketResponse(heartbeat=25, max_msg_size=WS_MAX_MSG)
        STATS["open"] += 1
        OPEN.add(sock)
        user = None
        try:
            await sock.prepare(request)
            user = await hello(sock)
            if user is None:
                return sock
            uid = user["id"]
            old = SOCKETS.pop(uid, None)
            if old is not None and not old.closed:          # فتح اللعبة من جهاز/نافذة ثانية — بالخلفية:
                from zina.gamehub.probe import track          # close() ينتظر رد النافذة القديمة (لين 10 ثواني)

                track(old.close(code=4002, message=b"replaced"))
            await HUB.connected(uid)                        # الخصم يشوفه رجع (هو ياخذ الحالة بالـwelcome)
            room = HUB.current(uid)
            start = str(user.get("start") or "")
            await send(sock, {
                "t": "welcome", "me": {"id": uid, "name": clean_name(user)}, "games": catalog(),
                "room": HUB.view(room, uid) if room else None, "stats": await HUB.store.stats(uid),
                "bot": await links.bot_username(), "turn_seconds": TURN_SECONDS, "away_seconds": AWAY_SECONDS,
                "start": start[2:] if start.startswith("r_") and CODE_RE.fullmatch(start[2:]) else ""})
            SOCKETS[uid] = sock                             # من هنا وطالع توصله تحديثات الغرفة
            count, window = 0, time.monotonic()
            async for msg in sock:
                if msg.type != WSMsgType.TEXT:
                    continue
                now = time.monotonic()
                if now - window > 1:
                    count, window = 0, now
                count += 1
                if count > WS_RATE_PER_SEC:
                    await sock.close(code=4008, message=b"rate")
                    break
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    await send(sock, {"t": "error", "reason": "bad_request"})
                    continue
                try:
                    await handle(sock, user, data)
                except PlayError as exc:
                    await send(sock, {"t": "error", "reason": exc.reason})
            return sock
        finally:
            OPEN.discard(sock)
            STATS["open"] = max(0, STATS["open"] - 1)
            if user is not None:
                if SOCKETS.get(user["id"]) is sock:
                    SOCKETS.pop(user["id"], None)
                await HUB.disconnected(user["id"])

    app.router.add_get("/zp/play/", index)
    app.router.add_get("/zp/play/s/{name}", static)
    app.router.add_get("/zp/play/ws", ws)
    app.on_startup.append(_startup)
    app.on_shutdown.append(_shutdown)
    app.on_cleanup.append(_cleanup)
