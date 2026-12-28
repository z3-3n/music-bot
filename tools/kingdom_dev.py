"""تشغيل «مملكة زينا» محلياً للتجربة والمعاينة (برا تلجرام) — أداة تطوير بس، البوت ما يستخدمها.

  python tools/kingdom_dev.py [المنفذ] [مجلد القاعدة]

• توكن وهمي + initData موقّعة فيه لمستخدم تجريبي ← نفس مسار التحقق الحقيقي بالسيرفر.
• القاعدة بمجلد مؤقت (مو قاعدة السيرفر الحقيقية).
• /zk/dev ← نفس الصفحة مع سكربت صغير يحط initData التجريبية (ملف منفصل عشان CSP).
• ‎?uid=…‎ بالرابط ← لاعب ثاني.
• POST /zk/dev/advance?s=ثواني ← تقديم ساعة السيرفر (التطوير فقط).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DEV_TOKEN = "123456:DEV-ONLY-TOKEN-not-a-real-bot"
os.environ["BOT_TOKEN"] = DEV_TOKEN


def init_data(uid: int = 777, name: str = "مطوّر") -> str:
    fields = {"auth_date": str(int(time.time())), "query_id": "dev",
              "user": json.dumps({"id": uid, "first_name": name}, ensure_ascii=False, separators=(",", ":"))}
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", DEV_TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


async def main(port: int, folder: Path) -> None:
    from aiohttp import web

    import zina.config
    zina.config.BOT_TOKEN = DEV_TOKEN
    from zina.kingdom import service, web as kweb
    from zina.kingdom.store import Store

    service.KINGDOM.store = Store(folder / "kingdom_v2.sqlite3")
    service.KINGDOM.legacy_dir = folder
    app = web.Application()
    kweb.setup(app)
    page = (kweb.STATIC / "index.html").read_text(encoding="utf-8")

    async def dev_page(_request):
        html = page.replace('<script src="s/village.js">', '<script src="dev-shim.js"></script>\n<script src="s/village.js">')
        return web.Response(text=html, content_type="text/html")

    async def shim(request):
        uid = int(request.headers.get("Referer", "").split("uid=")[-1].split("&")[0] or 777) \
            if "uid=" in request.headers.get("Referer", "") else 777
        data = json.dumps(init_data(uid))
        js = ("window.Telegram = window.Telegram || {}; window.Telegram.WebApp = window.Telegram.WebApp || "
              "{ready(){}, expand(){}}; window.Telegram.WebApp.initData = " + data + ";")
        return web.Response(text=js, content_type="application/javascript")

    skew = {"s": 0.0}
    service.KINGDOM.clock = lambda: time.time() + skew["s"]

    async def advance(request):                       # أداة تطوير فقط: تقديم الساعة (ساعات الإنتاج/المؤقتات)
        skew["s"] += float(request.query.get("s", "3600"))
        return web.json_response({"ok": True, "skew": skew["s"]})

    async def home(_request):
        raise web.HTTPFound("/zk/dev")

    app.router.add_get("/zk/dev", dev_page)
    app.router.add_get("/zk/dev-shim.js", shim)
    app.router.add_get("/", home)
    app.router.add_post("/zk/dev/advance", advance)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    print(f"مملكة زينا (تطوير): http://0.0.0.0:{port}/zk/dev  • القاعدة: {folder}", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
    folder = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.mkdtemp(prefix="zk-dev-"))
    folder.mkdir(parents=True, exist_ok=True)
    asyncio.run(main(port, folder))
