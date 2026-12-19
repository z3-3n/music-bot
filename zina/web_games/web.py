"""R80: صفحات الألعاب الأونلاين على صفحة زينا (نفس المنفذ): /p/<توكن> الصفحة، /ws/<توكن> الاتصال المباشر."""
from __future__ import annotations

import json
import logging
import time
from functools import lru_cache
from pathlib import Path

from zina.web_games import rooms

log = logging.getLogger("zina.web_games")
STATIC = Path(__file__).with_name("static")
MAX_MESSAGES_PER_SECOND = 40                     # الرسم يرسل كثير، بس مو أكثر من كذا

GONE_PAGE = """<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>زينا</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
font-family:system-ui,Tahoma,sans-serif;background:linear-gradient(135deg,#2b1055,#7597de);color:#fff;text-align:center}
.c{background:rgba(255,255,255,.12);padding:28px 34px;border-radius:18px}</style></head>
<body><div class="c"><h2>الرابط هذا انتهى ⌛</h2><p>ارجع للقروب وادخل لعبة جديدة من «العاب اونلاين».</p></div></body></html>"""


@lru_cache(maxsize=8)
def page(kind: str) -> str:
    return (STATIC / f"{kind}.html").read_text(encoding="utf-8")


def setup(app) -> None:
    from aiohttp import web

    async def play_page(request):
        found = rooms.by_token(request.match_info["token"])
        if not found:
            return web.Response(text=GONE_PAGE, content_type="text/html", charset="utf-8", status=404)
        room, _member = found
        return web.Response(text=page(room.kind), content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def socket(request):
        found = rooms.by_token(request.match_info["token"])
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=64 * 1024)
        await ws.prepare(request)
        if not found:
            await ws.send_json({"t": "gone"})
            await ws.close()
            return ws
        room, member = found
        await room.connect(member, ws)
        window, count = time.monotonic(), 0
        try:
            async for message in ws:
                if message.type != web.WSMsgType.TEXT:
                    continue
                now = time.monotonic()
                if now - window > 1:
                    window, count = now, 0
                count += 1
                if count > MAX_MESSAGES_PER_SECOND:
                    continue
                try:
                    data = json.loads(message.data)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    try:
                        await room.on_message(member, data)
                    except Exception:  # noqa: BLE001
                        log.exception("🌐 رسالة لعبة %s", room.rid)
        finally:
            await room.disconnect(member, ws)
        return ws

    app.router.add_get("/p/{token}", play_page)
    app.router.add_get("/ws/{token}", socket)
