"""واجهة مملكة زينا على سيرفر النفق نفسه (probe.build_app) — مسارات /zk/ بس:

  GET  /zk/                 صفحة الـMini App
  GET  /zk/s/<ملف>           app.js / village.js / army.js / battle.js / app.css (قائمة ثابتة)
  GET  /zk/s/img/<صورة>      صور المباني (webp — بس الموجودة بمجلد img وقت التشغيل)
  POST /zk/api/<عملية>       JSON. الهوية من هيدر X-Init-Data (initData تلجرام) — تتحقق بكل طلب (HMAC)

كل عملية طلب قصير (ما فيه اتصال مفتوح لكل لاعب) ← خفيف على رام الاستضافة ويرجع لحاله بعد انقطاع النت.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from zina.gamehub import auth
from zina.kingdom import config as C
from zina.kingdom.service import KINGDOM, KingdomError

log = logging.getLogger("zina.kingdom.web")

STATIC = Path(__file__).resolve().parent / "static"
FILES = {"app.js": "application/javascript", "village.js": "application/javascript", "army.js": "application/javascript",
         "battle.js": "application/javascript", "siege.js": "application/javascript", "vip.js": "application/javascript",
         "app.css": "text/css"}
IMAGES = frozenset(p.name for p in (STATIC / "img").glob("*.webp")) if (STATIC / "img").is_dir() else frozenset()

# العملية ← (تعدّل؟، الدالة)
ACTIONS = {
    "me": (False, lambda user, body: KINGDOM.login(user)),
    "catalog": (False, lambda user, body: KINGDOM.catalog()),
    "check_name": (False, lambda user, body: KINGDOM.check_name(body.get("name"))),
    "events": (False, lambda user, body: KINGDOM.events(user["id"])),
    "create": (True, lambda user, body: KINGDOM.create(user, body)),
    "build": (True, lambda user, body: KINGDOM.build(user, body)),
    "move": (True, lambda user, body: KINGDOM.move(user, body)),
    "upgrade": (True, lambda user, body: KINGDOM.upgrade(user, body)),
    "cancel": (True, lambda user, body: KINGDOM.cancel(user, body)),
    "speedup": (True, lambda user, body: KINGDOM.speedup(user, body)),
    "collect": (True, lambda user, body: KINGDOM.collect(user, body)),
    "clear": (True, lambda user, body: KINGDOM.clear(user, body)),
    # المرحلة 2: الجيش
    "train": (True, lambda user, body: KINGDOM.train(user, body)),
    "untrain": (True, lambda user, body: KINGDOM.untrain(user, body)),
    "speedup_train": (True, lambda user, body: KINGDOM.speedup_train(user, body)),
    "dismiss": (True, lambda user, body: KINGDOM.dismiss(user, body)),
    "research": (True, lambda user, body: KINGDOM.research(user, body)),
    "cancel_research": (True, lambda user, body: KINGDOM.cancel_research(user, body)),
    "speedup_research": (True, lambda user, body: KINGDOM.speedup_research(user, body)),
    "save_preset": (True, lambda user, body: KINGDOM.save_preset(user, body)),
    "train_preset": (True, lambda user, body: KINGDOM.train_preset(user, body)),
    # المرحلة 3: الهجوم والدفاع
    "find_opponent": (True, lambda user, body: KINGDOM.find_opponent(user, body)),
    "scout": (False, lambda user, body: KINGDOM.scout(user["id"])),
    "leave_battle": (True, lambda user, body: KINGDOM.leave_battle(user, body)),
    "attack": (True, lambda user, body: KINGDOM.attack(user, body)),
    "battles": (False, lambda user, body: KINGDOM.battles(user["id"])),
    "replay": (False, lambda user, body: KINGDOM.replay(user["id"], body)),
    "battles_seen": (True, lambda user, body: KINGDOM.battles_seen(user, body)),
    # ورشة الحصار
    "build_siege": (True, lambda user, body: KINGDOM.build_siege(user, body)),
    "cancel_siege": (True, lambda user, body: KINGDOM.cancel_siege(user, body)),
    "speedup_siege": (True, lambda user, body: KINGDOM.speedup_siege(user, body)),
    # VIP (فاتورة نجوم تلجرام — التفعيل بس بعد الدفع الفعلي من تحديثات البوت)
    "vip_invoice": (True, lambda user, body: KINGDOM.vip_invoice(user, body)),
}
BODY_LIMITS = {"attack": C.MAX_BODY_ATTACK}      # ترتيب الإنزال (٣٠٠ جندي بالكثير) أكبر من باقي الطلبات


def _limits():
    from zina.gamehub.probe import SlidingLimit

    return {"ip": SlidingLimit(C.API_PER_MIN_IP), "user": SlidingLimit(C.API_PER_MIN_USER),
            "write": SlidingLimit(C.API_WRITES_PER_MIN_USER)}


LIMITS = _limits()


def _csp() -> str:
    return ("default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; object-src 'none'")


async def _cleanup(_app) -> None:
    await KINGDOM.close()


def setup(app) -> None:
    from aiohttp import web

    no_store = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

    def reply(payload: dict, status: int = 200):
        return web.json_response(payload, status=status, headers=no_store,
                                 dumps=lambda d: json.dumps(d, ensure_ascii=False, separators=(",", ":")))

    async def index(_request):
        return web.FileResponse(STATIC / "index.html", headers={
            "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache",
            "Content-Security-Policy": _csp(), "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})

    async def static(request):
        name = request.match_info["name"]
        if name not in FILES:
            raise web.HTTPNotFound()
        return web.FileResponse(STATIC / name, headers={
            "Content-Type": f"{FILES[name]}; charset=utf-8", "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff"})

    async def image(request):
        name = request.match_info["name"]
        if name not in IMAGES:
            raise web.HTTPNotFound()
        return web.FileResponse(STATIC / "img" / name, headers={
            "Content-Type": "image/webp", "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff"})

    async def api(request):
        from zina.config import BOT_TOKEN
        from zina.gamehub.probe import client_ip

        action = request.match_info["action"]
        if action not in ACTIONS:
            return reply({"ok": False, "reason": "not_found"}, 404)
        if not LIMITS["ip"].allow(client_ip(request)):
            return reply({"ok": False, "reason": "rate"}, 429)
        limit = BODY_LIMITS.get(action, C.MAX_BODY)
        if (request.content_length or 0) > limit:
            return reply({"ok": False, "reason": "too_big"}, 413)
        try:
            info = auth.verify_init_data(request.headers.get("X-Init-Data", ""), BOT_TOKEN)
        except auth.InitDataError as exc:
            return reply({"ok": False, "reason": "auth_expired" if exc.reason == "expired" else "auth"}, 401)
        user = info["user"]
        if user.get("is_bot"):
            return reply({"ok": False, "reason": "auth"}, 401)
        writes, handler = ACTIONS[action]
        key = str(user["id"])
        if not LIMITS["user"].allow(key) or (writes and not LIMITS["write"].allow(key)):
            return reply({"ok": False, "reason": "rate"}, 429)
        raw = await request.content.read(limit + 1)
        if len(raw) > limit:
            return reply({"ok": False, "reason": "too_big"}, 413)
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return reply({"ok": False, "reason": "bad_request"}, 400)
        try:
            await KINGDOM.open()
            if action != "me":                          # المحظور ما يسوي شي (me نفسها ترجع السبب)
                await KINGDOM.ensure_allowed(user["id"])
            result = await handler(user, body)
        except KingdomError as exc:
            return reply({"ok": False, "reason": exc.reason, **exc.extra}, 403 if exc.reason == "banned" else 400)
        except Exception:  # noqa: BLE001
            log.exception("kingdom api %s failed", action)
            return reply({"ok": False, "reason": "server"}, 500)
        return reply({"ok": True, **result})

    app.router.add_get("/zk/", index)
    app.router.add_get("/zk/s/img/{name}", image)
    app.router.add_get("/zk/s/{name}", static)
    app.router.add_post("/zk/api/{action}", api)
    app.on_cleanup.append(_cleanup)
