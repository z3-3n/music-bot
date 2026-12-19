"""R76: صفحة ويب صغيرة لزينا على منفذ الاستضافة — أول خطوة للألعاب الأونلاين بالمتصفح.

المنفذ: WEB_PORT من .env، وإذا ما فيه نستخدم SERVER_PORT (لوحات Pterodactyl مثل ElysianNodes تحطه لحالها
= المنفذ اللي بتبويب Network). WEB_PORT=0 يوقفها. لو المنفذ مو متاح، زينا تكمل عادي وتكتب بالسجل.

«/» صفحة «زينا شغالة ✅»، «/health» للفحص، و R80: الألعاب الأونلاين (zina/web_games).
"""
from __future__ import annotations

import html
import logging
import os
import time

log = logging.getLogger("zina.web")

STARTED = time.time()
STATE: dict = {"runner": None, "port": 0, "error": ""}

PAGE = """<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>زينا</title>
<style>
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
font-family:system-ui,Tahoma,sans-serif;background:linear-gradient(135deg,#2b1055,#7597de);color:#fff}}
.card{{background:rgba(255,255,255,.12);padding:32px 40px;border-radius:20px;text-align:center;
box-shadow:0 10px 40px rgba(0,0,0,.25)}}
h1{{margin:0 0 8px;font-size:2.2em}} p{{margin:6px 0;opacity:.9}}
</style></head>
<body><div class="card"><h1>زينا شغالة ✅</h1>
<p>المنفذ {port} يوصل من برا — جاهزين للألعاب الأونلاين 🎮</p>
<p style="font-size:.85em;opacity:.7">شغالة من {uptime}</p></div></body></html>"""


def configured_port() -> int:
    raw = (os.getenv("WEB_PORT") or os.getenv("SERVER_PORT") or "").strip()
    return int(raw) if raw.isdigit() else 0


def _uptime() -> str:
    minutes = int((time.time() - STARTED) // 60)
    if minutes < 60:
        return f"{minutes} دقيقة"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} ساعة و{minutes} دقيقة" if hours < 48 else f"{hours // 24} يوم"


def build_app():
    from aiohttp import web

    async def index(_request):
        return web.Response(text=PAGE.format(port=STATE["port"], uptime=html.escape(_uptime())),
                            content_type="text/html", charset="utf-8")

    async def health(_request):
        return web.json_response({"ok": True, "bot": "zeena", "uptime_seconds": int(time.time() - STARTED)})

    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    try:
        from zina.web_games import web as web_games

        web_games.setup(app)                         # R80: الألعاب الأونلاين (/p/<توكن> و /ws/<توكن>)
    except Exception:  # noqa: BLE001
        log.exception("🌐 الألعاب الأونلاين ما انضافت للصفحة")
    return app


async def start(port: int | None = None) -> bool:
    """يشغّل الصفحة. ما يرمي أخطاء — لو فشل زينا تكمل."""
    port = configured_port() if port is None else port
    if not port:
        log.info("🌐 صفحة زينا متوقفة (ما فيه WEB_PORT ولا SERVER_PORT)")
        return False
    try:
        from aiohttp import web

        runner = web.AppRunner(build_app(), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()
    except Exception as exc:  # noqa: BLE001
        STATE["error"] = f"{exc.__class__.__name__}: {exc}"[:200]
        log.warning("🌐 صفحة زينا ما اشتغلت على المنفذ %s: %s", port, STATE["error"])
        return False
    STATE.update(runner=runner, port=port, error="")
    log.info("🌐 صفحة زينا شغالة على المنفذ %s", port)
    return True


async def stop() -> None:
    runner = STATE.get("runner")
    STATE.update(runner=None, port=0)
    if runner is not None:
        try:
            await runner.cleanup()
        except Exception:  # noqa: BLE001
            log.exception("🌐 إيقاف صفحة زينا")
