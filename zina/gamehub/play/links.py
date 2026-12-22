"""روابط ZEENA PLAY: الرابط العام (نفس نفق المرحلة 0 — Tailscale الأساسي، Cloudflare احتياط بس)،
ورابط دعوة الغرفة (t.me/البوت?start=zp_الكود) — بدون أي متغير بيئة جديد."""
from __future__ import annotations

from urllib.parse import quote

BOT: dict = {"username": "", "bot": None}       # يتعبّى أول ما يشتغل البوت (router.startup)
START_PREFIX = "zp_"


def public_url() -> str:
    """رابط HTTPS الشغال الحين، أو "" لو سيرفر الألعاب/النفق واقف (فما نطلع زر يفتح صفحة ميتة)."""
    from zina.gamehub import probe, tunnel

    if probe.SERVER.get("runner") is None:
        return ""
    for cls in (tunnel.Tailscale, tunnel.CloudflareQuick):     # نفس ترتيب bring_up: Tailscale أول
        obj = cls()
        if obj.adopt() and obj.url:
            return obj.url.rstrip("/")
    return ""


def play_url(code: str = "") -> str:
    base = public_url()
    if not base:
        return ""
    return f"{base}/zp/play/" + (f"?r={quote(code)}" if code else "")


async def bot_username() -> str:
    """يوزر البوت لرابط الدعوة (aiogram يخزنه بعد أول get_me) — لو النت فشل نرجع "" ونحاول المرة الجاية."""
    if BOT.get("username"):
        return BOT["username"]
    bot = BOT.get("bot")
    if bot is None:
        return ""
    try:
        BOT["username"] = (await bot.me()).username or ""
    except Exception:  # noqa: BLE001
        return ""
    return BOT["username"]


def invite_link(code: str) -> str:
    username = BOT.get("username") or ""
    return f"https://t.me/{username}?start={START_PREFIX}{code}" if username else ""
