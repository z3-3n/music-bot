"""أوامر المرحلة 0 (مطور البوت الأساسي بالخاص بس) — فحص الاستضافة واختبار الأنفاق المجانية فعلياً.

  فحص الاستضافة        الرام/المعالج/الحدود/الصلاحيات + هل السيرفر يوصل لـ Cloudflare و Tailscale (بدون تحميل شي)
  اختبار النفق         الاختبار الكامل: Cloudflare ثم Tailscale + تقرير + ملف JSON + زر اختبار الجوال
  اختبار كلاودفلير     Cloudflare Quick Tunnel بس
  اختبار تيلسكيل       Tailscale Funnel بس
  تشغيل النفق          وضع الاستمرار: نفق واحد يبقى شغال ويرجع لحاله بعد أي ريستارت (البوت أو لوحة الاستضافة) —
                       Tailscale هو الأساسي (رابط ثابت)، و Cloudflare احتياط بس لو Tailscale فشل
  حالة النفق           بعد الريستارت: هل النفق عاش؟ نفس الرابط؟ يشتغل؟
  ايقاف النفق          يوقف كل شي (حالة Tailscale تبقى محفوظة عشان الرابط يبقى نفسه)
ما يلمس أي نظام ثاني بزينا.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import (BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message,
                           WebAppInfo)

from zina.gamehub import probe, sysinfo, tunnel

log = logging.getLogger("zina.gamehub.router")
router = Router(name="gamehub")

BOOT = time.time()
KEEP_MINUTES = 15
TS_READY_SECONDS = 60       # tailscaled بعد ريستارت اللوحة: ثواني بـ NoState/Starting قبل Running
TS_REACH_SECONDS = 120      # Funnel بعد تشغيل من جديد ممكن ياخذ شوي لين يوصل من الإنترنت
TS_NOT_READY = {
    "NeedsLogin": "يحتاج تسجيل دخول من جديد (ممكن مفتاح الجهاز انتهى) — اكتب «اختبار تيلسكيل»",
    "NeedsMachineAuth": "الجهاز ينتظر موافقتك بلوحة Tailscale",
    "Stopped": "Tailscale موقوف (tailscale down)",
}
CF_STANDBY = "⏸ احتياط — واقف لأن Tailscale هو الأساسي (يشتغل بس لو Tailscale فشل)"
HOST_CHECK = ("فحص الاستضافة", "فحص الاستضافه")
FULL_TEST = ("اختبار النفق", "اختبار الانفاق", "اختبار الأنفاق")
CF_TEST = ("اختبار كلاودفلير", "اختبار كلاود فلير", "اختبار cloudflare")
TS_TEST = ("اختبار تيلسكيل", "اختبار تيل سكيل", "اختبار tailscale")
KEEP_ON = ("تشغيل النفق",)
STATUS = ("حالة النفق", "حاله النفق")
STOP = ("ايقاف النفق", "إيقاف النفق", "وقف النفق")
ALL_COMMANDS = HOST_CHECK + FULL_TEST + CF_TEST + TS_TEST + KEEP_ON + STATUS + STOP

RUN: dict = {"task": None, "keep": None, "bot": None, "busy": ""}
# قفل واحد لكل أوامر النفق (اختبار/تشغيل/حالة/ايقاف + التشغيل التلقائي بعد الريستارت + الإيقاف بعد 15 دقيقة).
# ما ننتظر عليه أبداً: لو مقفول نرد «مشغول» فوراً — فما فيه أمرين يلمسون النفق بنفس الوقت (#8).
TUNNEL_LOCK = asyncio.Lock()
BUSY_TEXT = "⏳ فيه أمر نفق شغال الحين ({what}) — انتظره يخلص وبعدين جرّب."


def _plain(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip("./!").split()).casefold()


class _Cmd(BaseFilter):
    def __init__(self, commands):
        self.commands = {_plain(c) for c in commands}

    async def __call__(self, message: Message) -> bool:
        return bool(message.text) and message.from_user is not None and _plain(message.text) in self.commands


def _owner_id() -> int | None:
    return probe._owner_id()


async def _try_lock(what: str) -> bool:
    """ياخذ القفل لو فاضي — بدون انتظار (acquire على قفل فاضي يرجع فوراً بدون ما يسلّم الدور لمهمة ثانية،
    فالفحص والأخذ يصيرون مع بعض). False = فيه أمر نفق ثاني شغال."""
    if TUNNEL_LOCK.locked():
        return False
    await TUNNEL_LOCK.acquire()
    RUN["busy"] = what
    return True


def _unlock() -> None:
    RUN["busy"] = ""
    if TUNNEL_LOCK.locked():
        TUNNEL_LOCK.release()


async def _busy_reply(message: Message) -> None:
    await message.reply(BUSY_TEXT.format(what=probe._esc(RUN.get("busy") or "اختبار")))


async def _allowed(message: Message) -> bool:
    from zina.config import OWNER_IDS

    if message.from_user.id not in OWNER_IDS:
        await message.reply("هذا الأمر لمطور البوت الأساسي بس.")
        return False
    if message.chat.type != "private":
        await message.reply("أوامر اختبار النفق بخاص زينا بس 🔒")
        return False
    return True


class _Status:
    """رسالة وحدة تتحدث بالتقدم (بدون إزعاج)."""

    def __init__(self, message: Message, title: str):
        self.message, self.title, self.lines, self.sent, self.last = message, title, [], None, 0.0

    async def __call__(self, line: str) -> None:
        self.lines.append(line)
        if time.monotonic() - self.last < 1.5 and self.sent is not None:
            return
        await self.flush()

    async def flush(self) -> None:
        self.last = time.monotonic()
        text = f"{self.title}\n" + "\n".join(probe._esc(x) for x in self.lines[-14:])
        try:
            if self.sent is None:
                self.sent = await self.message.answer(text[:4000], disable_web_page_preview=True)
            else:
                await self.sent.edit_text(text[:4000], disable_web_page_preview=True)
        except TelegramAPIError:
            pass


async def _send_long(message: Message, lines: list[str]) -> None:
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > 3800:
            await message.answer(chunk, disable_web_page_preview=True)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await message.answer(chunk, disable_web_page_preview=True)


def _phone_markup(urls: dict[str, str]) -> InlineKeyboardMarkup | None:
    rows = [[InlineKeyboardButton(text=f"📱 اختبار الجوال عبر {name}", web_app=WebAppInfo(url=f"{url}/zp/"))]
            for name, url in urls.items() if url]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def _num(value, high: int) -> str:
    """رقم من المتصفح ← عدد صحيح بين 0 و high، وإلا «?» (ما ندخل أي نص من الجوال كما هو برسالة تلجرام)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "?"
    if not math.isfinite(value) or value < 0 or value > high:
        return "?"
    return str(int(round(value)))


def _text(value, limit: int = 40) -> str:
    return probe._esc(str(value if isinstance(value, (str, int, float)) and not isinstance(value, bool) else "")[:limit])


WS_ERRORS = {
    "open_timeout": "ما انفتح خلال 20 ثانية",
    "msg_timeout": "رسالة ما رجعت خلال 10 ثواني",
    "total_timeout": "الاختبار تعدّى 60 ثانية",
    "error": "خطأ اتصال من المتصفح",
    "closed": "الاتصال انقطع",
    "bad_reply": "رد غلط",
    "open_failed": "المتصفح ما قدر يبدأ الاتصال",
}
WS_STAGES = {"connect": "فتح الاتصال", "echo": "تبادل الرسائل", "done": "خلص"}
WS_SERVER_END = {"client": "الجوال سكّره", "client_gone": "الجوال سكّر قبل ما يوصله الرد", "rate": "تعدّى حد الرسائل بالثانية", "too_many": "تعدّى عدد الرسائل",
                 "lifetime": "خلص عمر الاتصال", "error": "خطأ بالسيرفر", "ws_full": "رفضه السيرفر (الحد ممتلئ)",
                 "ws_rate": "رفضه السيرفر (اتصالات كثيرة)"}


def _ws_verdict(results: dict) -> str:
    """خلاصة وحدة واضحة: وين وقف WebSocket بالضبط — من كلام الجوال + اللي شافه السيرفر نفسه."""
    ws, stage, count = results.get("ws"), results.get("ws_stage"), results.get("ws_count")
    count = count if isinstance(count, int) and not isinstance(count, bool) else 0
    srv = results.get("srv_ws")
    srv_in = results.get("srv_ws_in") if isinstance(results.get("srv_ws_in"), int) else 0
    srv_out = results.get("srv_ws_out") if isinstance(results.get("srv_ws_out"), int) else 0
    if ws == "ok":
        return "✅ WebSocket شغال من جوالك: انفتح ورجعت كل الرسائل."
    if srv in ("none", "no_tid") and stage == "connect":
        return "🚫 الاتصال ما وصل السيرفر أبد — شي بالطريق (الشبكة أو المتصفح أو Cloudflare) يمنع فتح WebSocket من الجوال."
    if srv == "seen" and results.get("srv_ws_end") in ("ws_full", "ws_rate"):
        return "🚫 السيرفر رفض الاتصال بسبب الحدود."
    if stage == "connect":
        if srv == "seen" and results.get("srv_ws_open") is True:
            return "⚠️ السيرفر فتح الاتصال، بس الجوال ما وصله تأكيد الفتح — المشكلة بطريق الرجوع للجوال."
        return "⚠️ الطلب وصل السيرفر بس الاتصال ما اكتمل."
    if stage == "echo":
        head = f"🟡 WebSocket انفتح ✅ ووقف عند الرسالة {count + 1} من 20"
        if srv == "seen" and srv_out > count:
            return head + " — السيرفر استلم وردّ، بس الرد ما وصل الجوال (بطء أو انقطاع بطريق الرجوع)."
        if srv == "seen" and srv_in <= count:
            return head + " — الرسالة ما وصلت السيرفر (بطء أو انقطاع بطريق الذهاب)."
        return head + "."
    return "❓ ما فيه تفاصيل كافية."


def _ws_lines(results: dict) -> list[str]:
    ok = results.get("ws") == "ok"
    err = str(results.get("ws") or "")[5:] if str(results.get("ws") or "").startswith("fail:") else ""
    lines = [f"• WebSocket من جوالك: {'✅' if ok else '❌ ' + WS_ERRORS.get(err, 'فشل')}"]
    open_ms = results.get("ws_open_ms")
    opened = isinstance(open_ms, (int, float)) and not isinstance(open_ms, bool)
    lines.append(f"   ↳ الفتح: {'انفتح بعد ' + _num(open_ms, 600000) + 'ms' if opened else 'ما انفتح'}"
                 f" — وقف عند: {WS_STAGES.get(results.get('ws_stage'), '?')}")
    lines.append(f"   ↳ الرسائل الراجعة: {_num(results.get('ws_count'), 1000)}/20"
                 + (f" — متوسط الرد {_num(results.get('ws_median'), 600000)}ms (أعلى {_num(results.get('ws_max'), 600000)}ms)"
                    if results.get("ws_median") is not None else ""))
    extra = f"   ↳ مدة الاختبار: {_num(results.get('ws_ms'), 600000)}ms"
    if results.get("ws_close") is not None:
        extra += f" — كود الإغلاق: {_num(results.get('ws_close'), 4999)}"
    lines.append(extra)
    srv = results.get("srv_ws")
    if srv == "seen":
        state = "انفتح ✅" if results.get("srv_ws_open") is True else "ما انفتح ❌"
        text = (f"   ↳ السيرفر: وصله الاتصال و{state} — استلم {_num(results.get('srv_ws_in'), 100000)} رسالة"
                f" وردّ على {_num(results.get('srv_ws_out'), 100000)}")
        if results.get("srv_ws_closed") is True:
            text += f" — انتهى: {WS_SERVER_END.get(results.get('srv_ws_end'), '?')}"
            if results.get("srv_ws_code") is not None:
                text += f" (كود {_num(results.get('srv_ws_code'), 4999)})"
        else:
            text += " — لسا مفتوح"
        lines.append(text)
    elif srv == "none":
        lines.append("   ↳ السيرفر: ما وصله أي اتصال WebSocket من هالاختبار")
    else:
        lines.append("   ↳ السيرفر: ما فيه رقم اختبار (صفحة قديمة؟)")
    lines.append(f"   ↳ الخلاصة: {_ws_verdict(results)}")
    return lines


async def _on_phone(user: dict, results: dict, host: str) -> None:
    bot, owner = RUN.get("bot"), _owner_id()
    if bot is None or owner is None or user.get("id") != owner:
        return
    ok = lambda v: "✅" if v else "❌"  # noqa: E731
    lines = [
        f"📱 <b>نتيجة اختبار الجوال</b> ({_text(host, 120)})",
        f"• انفتحت كـ Mini App داخل تلجرام: {ok(results.get('in_telegram') is True)} {_text(results.get('platform'), 24)}",
        f"• التحقق من الهوية بالسيرفر (initData): {ok(results.get('auth') == 'ok')} {_text(user.get('first_name'), 64)}",
        *_ws_lines(results),
        f"• التحميل لجوالك: {_num(results.get('dl_kb_s'), 10_000_000)} KB/ث",
    ]
    try:
        await bot.send_message(owner, "\n".join(lines))
    except TelegramAPIError:
        log.warning("ما قدرنا نرسل نتيجة الجوال")


async def _keep_then_stop(minutes: int) -> None:
    await asyncio.sleep(minutes * 60)
    while not await _try_lock("الإيقاف التلقائي"):      # فيه أمر نفق شغال — نرجع نحاول بعد دقيقة
        await asyncio.sleep(60)
    try:
        if not tunnel.load_state().get("persistent"):
            await stop_all()
        else:
            await _single_tunnel()          # خلصت مهلة الاختبار بوضع الاستمرار ← نرجع لنفق واحد
    finally:
        _unlock()


def _schedule_keep() -> None:
    task = RUN.get("keep")
    if task is not None and not task.done():
        task.cancel()
    RUN["keep"] = asyncio.create_task(_keep_then_stop(KEEP_MINUTES), name="gamehub-keep")


async def _single_tunnel() -> None:
    """وضع الاستمرار = نفق واحد: لو Tailscale شغال وجاهز، Cloudflare (اللي شغّله اختبار) يوقف."""
    ts = tunnel.Tailscale()
    if not (ts.adopt() and ts.url):
        return
    if (await ts.status()).get("BackendState") == "Running":
        cf = tunnel.CloudflareQuick()
        if cf.adopt():
            await cf.stop()


async def stop_all() -> None:
    await tunnel.CloudflareQuick().stop()
    await tunnel.Tailscale().stop()
    await probe.stop_server()
    state = tunnel.load_state()
    state["persistent"] = False
    tunnel.save_state(state)


def _usage_summary(results: list[dict]) -> list[str]:
    lines = []
    for res in results:
        check = res.get("check") or {}
        proc = "cloudflared" if res["name"] == "cloudflare" else "tailscaled"
        idle = (check.get("idle_usage") or {}).get(proc) or {}
        load = (check.get("load_usage") or {}).get(proc) or {}
        if idle or load:
            lines.append(f"   • {proc}: رام {load.get('peak_rss_mb') or idle.get('rss_mb')}MB — معالج هادي "
                         f"{idle.get('cpu_percent', '?')}% / تحت الضغط {load.get('cpu_percent', '?')}% من نواة")
        bot_load = (check.get("load_usage") or {}).get("bot") or {}
        if bot_load:
            lines.append(f"   • البوت (يقيس ويرد على الاتصالات بنفس الوقت): رام {bot_load.get('rss_mb')}MB، "
                         f"معالج {bot_load.get('cpu_percent', '?')}% من نواة")
    return lines


def _summary(snap: dict, results: list[dict]) -> list[str]:
    by = {r["name"]: r for r in results}
    ok = lambda v: "✅" if v else "❌"  # noqa: E731
    cf, ts = by.get("cloudflare"), by.get("tailscale")
    lines = ["\n📋 <b>الخلاصة (الست نقاط)</b>"]
    if ts is not None:
        lines.append(f"1) Tailscale Funnel على استضافتك: {ok(ts.get('ok'))}")
    if cf is not None:
        lines.append(f"2) Cloudflare Tunnel كبديل: {ok(cf.get('ok'))}")
    ws_parts = [f"{name} {ok((r.get('check') or {}).get('ws_echo', {}).get('ok') and (r.get('check') or {}).get('ws_concurrent', {}).get('ok'))}"
                for name, r in (("Tailscale", ts), ("Cloudflare", cf)) if r is not None]
    lines.append("3) WebSocket عبر النفق: " + "، ".join(ws_parts))
    restart = [f"{name} {ok((r.get('restart') or {}).get('ok'))}"
               + (" (نفس الرابط)" if (r.get("restart") or {}).get("same_url") else " (رابط جديد)" if r.get("restart") else "")
               for name, r in (("Tailscale", ts), ("Cloudflare", cf)) if r is not None]
    lines.append("4) يرجع بعد إعادة تشغيل النفق: " + "، ".join(restart)
                 + "\n   للتأكد من ريستارت البوت كامل: <code>تشغيل النفق</code> ← <code>اعادة تشغيل البوت</code> ← <code>حالة النفق</code>")
    lines.append("5) الاستهلاك:")
    lines.extend(_usage_summary(results) or ["   —"])
    lines.append(f"6) بدون صلاحيات خاصة: {ok(not snap.get('root'))} "
                 f"({'بدون root' if not snap.get('root') else 'البوت شغال root'}، userspace بدون /dev/net/tun)"
                 "\n   بدون دفع: Cloudflare بدون حساب أصلاً، Tailscale خطة Personal المجانية، ما فيه بطاقة ولا API مدفوع ✅")
    return lines


async def _run_tests(message: Message, which: tuple[str, ...]) -> None:
    owner_chat = message.chat.id
    status = _Status(message, "🧪 <b>اختبار الأنفاق — شغال</b>")
    await status("📊 قراءة معلومات السيرفر والاتصال...")
    snap = sysinfo.snapshot(tunnel.DATA_DIR)
    conn = await sysinfo.connectivity()
    await _send_long(message, ["🧪 <b>ZEENA PLAY — المرحلة 0: نتائج فعلية من سيرفرك</b>\n", *probe.system_lines(snap, conn)])

    async def notify_url(url: str) -> None:
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔑 افتح الرابط", url=url)]])
        await message.bot.send_message(
            owner_chat, "🔑 <b>Tailscale يبي موافقتك (مرة وحدة بس)</b>\nافتح الرابط وسجّل بحساب Google أو GitHub "
            "(مجاني، بدون بطاقة) — ولو طلع زر تفعيل Funnel أو HTTPS وافق عليه. الاختبار ينتظرك 10 دقايق.\n"
            f"{probe._esc(url)}", reply_markup=markup, disable_web_page_preview=True)

    results = []
    if "cloudflare" in which:
        await status("\n☁️ Cloudflare Quick Tunnel")
        results.append(await probe.test_cloudflare(status))
    if "tailscale" in which:
        await status("\n🛡 Tailscale Funnel")
        results.append(await probe.test_tailscale(status, notify_url))
    status.title = "🧪 <b>اختبار الأنفاق — خلص</b>"
    await status.flush()

    report = {"t": time.time(), "system": snap, "connectivity": conn, **{r["name"]: r for r in results}}
    path = probe.save_report(report)
    lines = []
    for res in results:
        lines.extend(probe.tunnel_lines(res))
    lines.extend(_summary(snap, results))
    await _send_long(message, lines)
    try:
        await message.answer_document(BufferedInputFile(path.read_bytes(), filename="zeena_play_probe.json"),
                                      caption="📎 التقرير كامل (أرسله لي لو تبي أحلله)")
    except TelegramAPIError:
        pass
    urls = {("Tailscale" if r["name"] == "tailscale" else "Cloudflare"): (r.get("restart_url") or r.get("url"))
            for r in results if r.get("ok")}
    markup = _phone_markup(urls)
    persistent = bool(tunnel.load_state().get("persistent"))
    if markup is not None:
        _schedule_keep()
        keep = (f"♾ وضع الاستمرار مفعّل: بعد {KEEP_MINUTES} دقيقة يرجع نفق واحد بس (Tailscale الأساسي لو شغال)."
                if persistent else
                f"النفق يبقى شغال {KEEP_MINUTES} دقيقة وبعدها يوقف لحاله (أو <code>ايقاف النفق</code>).\n"
                "⚠️ وضع الاستمرار مو مفعّل — لو تبي النفق يرجع لحاله بعد أي ريستارت (حتى من لوحة الاستضافة) "
                "اكتب <code>تشغيل النفق</code>.")
        await message.answer(
            f"📱 <b>آخر خطوة: اختبار من جوالك</b>\nاضغط الزر — تنفتح صفحة الاختبار كـ Mini App داخل تلجرام، "
            f"وتتحقق من هويتك بالسيرفر وتقيس WebSocket من جوالك أنت، والنتيجة توصلني هنا.\n{keep}",
            reply_markup=markup)
    elif persistent:
        # وضع الاستمرار مفعّل: فشل الاختبار ما يطفي النفق — نرجّع النفق الأساسي زي ما كان
        out = await bring_up()
        await message.answer("\n".join(["♾ <b>وضع الاستمرار مفعّل — الاختبار فشل بس النفق رجع:</b>", *_up_lines(out)]),
                             disable_web_page_preview=True)
    else:
        await stop_all()


async def _start_task(message: Message, which: tuple[str, ...], label: str = "اختبار") -> bool:
    task = RUN.get("task")
    if task is not None and not task.done():
        return False
    if not await _try_lock(label):
        return False
    RUN["bot"] = message.bot
    probe.SERVER["on_phone"] = _on_phone

    async def wrapper():
        try:
            await _run_tests(message, which)
        except Exception as exc:  # noqa: BLE001
            log.exception("اختبار الأنفاق")
            try:
                await message.answer(f"❌ الاختبار وقف بخطأ: <code>{probe._esc(str(exc)[:500])}</code>")
            except TelegramAPIError:
                pass
        finally:
            _unlock()                       # القفل يتفك لما الاختبار يخلص (أو يفشل أو ينلغى)

    try:
        RUN["task"] = asyncio.create_task(wrapper(), name="gamehub-probe")
    except BaseException:
        _unlock()
        raise
    return True


@router.message(_Cmd(HOST_CHECK))
async def host_check(message: Message):
    if not await _allowed(message):
        return
    wait = await message.reply("🔎 جاري فحص الاستضافة...")
    snap = sysinfo.snapshot(tunnel.DATA_DIR)
    conn = await sysinfo.connectivity()
    text = "\n".join(["🖥 <b>فحص الاستضافة (ZEENA PLAY)</b>\n", *probe.system_lines(snap, conn)[1:]])
    try:
        await wait.edit_text(text[:4000], disable_web_page_preview=True)
    except TelegramAPIError:
        await message.answer(text[:4000], disable_web_page_preview=True)


async def _launch(message: Message, which: tuple[str, ...], label: str) -> None:
    if not await _allowed(message):
        return
    if not await _start_task(message, which, label):
        await _busy_reply(message)
        return
    await message.reply(f"🧪 بدأ {label}. ياخذ تقريباً 3–6 دقايق (فيه اتصال لازم يبقى مفتوح {probe.HOLD_SECONDS} ثانية). "
                        "بحدثك أول بأول.")


@router.message(_Cmd(FULL_TEST))
async def full_test(message: Message):
    await _launch(message, ("cloudflare", "tailscale"), "اختبار النفقين (Cloudflare ثم Tailscale)")


@router.message(_Cmd(CF_TEST))
async def cf_test(message: Message):
    await _launch(message, ("cloudflare",), "اختبار Cloudflare")


@router.message(_Cmd(TS_TEST))
async def ts_test(message: Message):
    await _launch(message, ("tailscale",), "اختبار Tailscale")


# ═══════════════════════════ وضع الاستمرار (اختبار ريستارت البوت) ═══════════════════════════
async def _reachable(url: str, timeout: float) -> bool:
    """فحص خفيف: /zp/ping يوصل عبر الرابط العام (بدون تحميل ولا اتصالات كثيرة)."""
    import aiohttp

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=30)) as session:
        return bool((await probe.wait_ready(session, probe._client_base(url), timeout)).get("ok"))


async def _no_consent(_url: str) -> None:
    raise tunnel.TunnelError("Funnel يبي موافقة — اكتب «اختبار تيلسكيل» أول")


async def _bring_up_tailscale(ts: tunnel.Tailscale, port: int, out: dict) -> None:
    """يرجّع Tailscale بنفس الجهاز = نفس الرابط. ملفات ts-state (هوية الجهاز) ما تنلمس أبداً: لا مسح ولا logout."""
    adopted = ts.adopt()
    try:
        if not await ts.trusted():          # #3: أي برنامج ما انتحقق من بصمته ما يشتغل (ولا نكمل عليه لو حي)
            if adopted:
                await ts.stop_daemon()
                adopted = False
            await ts.ensure()
        await ts.start_daemon()
        st = await ts.wait_running(TS_READY_SECONDS)
        backend = st.get("BackendState") or "?"
        if backend != "Running":
            raise tunnel.TunnelError(TS_NOT_READY.get(backend, f"Tailscale ما جهز خلال {TS_READY_SECONDS} ثانية (الحالة: {backend})"))
        entry = tunnel.load_state().get("tailscale") or {}
        url = entry.get("url") or ""
        if not adopted or not url or entry.get("port") != port:
            # عملية جديدة (ريستارت اللوحة، أو بعد «ايقاف النفق» اللي يصفّر Funnel): نرجّع Funnel على نفس الجهاز
            url = await ts.funnel(port, _no_consent)
        if not await _reachable(url, TS_REACH_SECONDS):
            raise tunnel.TunnelError(f"رابط Tailscale ما وصل من الإنترنت خلال {TS_REACH_SECONDS} ثانية")
        out["tailscale"] = {"url": url, "adopted": adopted, "pid": ts.pid}
    except Exception as exc:  # noqa: BLE001
        out["tailscale_error"] = str(exc)[:300]
        try:                                # Cloudflare بيكمل بداله — نفق واحد بس (Funnel وهوية الجهاز يبقون محفوظين)
            await ts.stop(reset_funnel=False)
        except Exception:  # noqa: BLE001
            log.exception("ZEENA PLAY: إيقاف tailscaled بعد الفشل")


async def bring_up(prefer_ts: bool = True) -> dict:
    """يشغّل سيرفر الاختبار + نفق واحد (يتبنى العملية لو عاشت بعد الريستارت). يرجع وصف اللي صار.
    Tailscale هو الأساسي والوحيد لو نجح؛ Cloudflare احتياط بس لو Tailscale فشل (أو مو متجهز)."""
    port = await probe.start_server()
    out: dict = {"port": port}
    ts = tunnel.Tailscale()
    if prefer_ts and ts.state_dir.exists() and ts.tailscaled.exists():
        await _bring_up_tailscale(ts, port, out)
    if out.get("tailscale"):
        cf = tunnel.CloudflareQuick()
        if cf.adopt():                      # كان شغال (من قبل أو بعد اختبار) — نوقفه: ما نشغّل النفقين مع بعض
            await cf.stop()
        out["cloudflare_standby"] = True
        return out
    cf = tunnel.CloudflareQuick()
    adopted = cf.adopt()
    if adopted and not await tunnel.binary_trusted_async(cf.bin, tunnel.CLOUDFLARED_VERSION):
        await cf.stop()                         # #3: نسخة قديمة/غير موثقة — نوقفها وننزل الموثقة
        adopted = False
    entry = tunnel.load_state().get("cloudflare") or {}
    if adopted and entry.get("port") == port:
        out["cloudflare"] = {"url": cf.url, "adopted": True, "pid": cf.pid}
    else:                                   # Tailscale فشل أو مو متجهز ← Cloudflare الاحتياطي
        try:
            await cf.ensure()
            url = await cf.start(port)
            out["cloudflare"] = {"url": url, "adopted": False, "pid": cf.pid}
        except Exception as exc:  # noqa: BLE001
            out["cloudflare_error"] = str(exc)[:300]
    return out


def _up_lines(out: dict) -> list[str]:
    lines = []
    for name in ("tailscale", "cloudflare"):
        if info := out.get(name):
            lines.append(f"• {name}: {probe._esc(info['url'])}")
        elif name == "cloudflare" and out.get("cloudflare_standby"):
            lines.append(f"• cloudflare: {CF_STANDBY}")
        elif err := out.get(f"{name}_error"):
            lines.append(f"• {name}: ❌ {probe._esc(err)}")
    return lines


@router.message(_Cmd(KEEP_ON))
async def keep_on(message: Message):
    if not await _allowed(message):
        return
    if not await _try_lock("تشغيل النفق"):
        await _busy_reply(message)
        return
    try:
        await _keep_on(message)
    finally:
        _unlock()


async def _keep_on(message: Message) -> None:
    RUN["bot"] = message.bot
    probe.SERVER["on_phone"] = _on_phone
    wait = await message.reply("🚇 تشغيل النفق بوضع الاستمرار...")
    out = await bring_up()
    state = tunnel.load_state()
    state.update(persistent=True, persist_since=time.time())
    tunnel.save_state(state)
    lines = ["♾ <b>النفق شغال بوضع الاستمرار</b>", *_up_lines(out)]
    lines.append("\nالحين جرّب: <code>اعادة تشغيل البوت</code> (أو ريستارت من لوحة الاستضافة) وبعدها <code>حالة النفق</code> "
                 "— بقولك هل النفق عاش بعد الريستارت، وهل الرابط نفسه، وهل يشتغل.")
    await wait.edit_text("\n".join(lines), disable_web_page_preview=True)


@router.message(_Cmd(STATUS))
async def status_cmd(message: Message):
    if not await _allowed(message):
        return
    if not await _try_lock("حالة النفق"):
        await _busy_reply(message)
        return
    try:
        await _status(message)
    finally:
        _unlock()


async def _status(message: Message) -> None:
    RUN["bot"] = message.bot
    probe.SERVER["on_phone"] = _on_phone
    wait = await message.reply("🔎 فحص حالة النفق...")
    state = tunnel.load_state()
    bot_up = time.time() - BOOT
    lines = [f"🔎 <b>حالة النفق</b> — البوت شغال من {int(bot_up // 60)} دقيقة و{int(bot_up % 60)} ثانية",
             f"• وضع الاستمرار: {'مفعّل ♾' if state.get('persistent') else 'مو مفعّل'}"]
    if not state.get("persistent"):
        lines.append("  ⚠️ بدونه ما يرجع النفق بعد ريستارت لوحة الاستضافة — اكتب <code>تشغيل النفق</code>")
    report = RUN.get("startup_report") or {}
    if report:
        lines.append(f"• وقت ما اشتغل البوت: {probe._esc(report.get('summary', ''))}")
    urls = {}
    for cls, proc in ((tunnel.Tailscale, "tailscaled"), (tunnel.CloudflareQuick, "cloudflared")):
        obj = cls()
        entry = state.get(obj.key) or {}
        if not entry.get("url"):
            continue
        alive = obj.adopt()
        if not alive and obj.key == "cloudflare" and "tailscale" in urls:
            lines.append(f"\n<b>cloudflare</b>: {CF_STANDBY}")
            continue
        age = sysinfo.process_age_seconds(obj.pid) if alive else None
        survived = alive and age is not None and age > bot_up + 2
        check = await probe.full_check(entry["url"], ready_timeout=60, hold=0) if alive else {}
        works = bool(check.get("ready", {}).get("ok") and check.get("ws_echo", {}).get("ok"))
        rss = sysinfo.rss_bytes(obj.pid) if alive else None
        lines.append(f"\n<b>{obj.key}</b>: {probe._esc(entry['url'])}")
        lines.append(f"• العملية: {'شغالة ✅' if alive else 'واقفة ❌'}"
                     + (f" من {int(age // 60)} دقيقة" if age else "")
                     + (" — عاشت بعد ريستارت البوت ✅" if survived else ""))
        if alive:
            lines.append(f"• HTTPS + WebSocket من الإنترنت: {'✅' if works else '❌'}"
                         + (f" — الرد {check.get('ws_echo', {}).get('rtt_ms', {}).get('median', '?')}ms" if works else "")
                         + f" — رام {round(rss / 1048576, 1) if rss else '?'}MB")
            if works:
                urls[obj.key] = entry["url"]
    if probe.SERVER["runner"] is None:
        lines.append("\n⚠️ سيرفر الاختبار واقف (وضع الاستمرار مو مفعّل؟) — اكتب <code>تشغيل النفق</code>.")
    await wait.edit_text("\n".join(lines)[:4000], disable_web_page_preview=True,
                         reply_markup=_phone_markup({k.capitalize(): v for k, v in urls.items()}))


@router.message(_Cmd(STOP))
async def stop_cmd(message: Message):
    if not await _allowed(message):
        return
    if not await _try_lock("ايقاف النفق"):
        await _busy_reply(message)
        return
    try:
        task = RUN.get("keep")
        if task is not None and not task.done():
            task.cancel()
        await stop_all()
    finally:
        _unlock()
    await message.reply("⏹ وقفت النفق وسيرفر الاختبار. (حالة Tailscale محفوظة — الرابط يبقى نفسه المرة الجاية)")


# ═══════════════════════════ بعد ريستارت البوت ═══════════════════════════
async def _after_start(bot: Bot) -> None:
    tunnel.Tailscale().drop_temp_key()          # #2: ملف مفتاح بقى من تسجيل دخول انقطع بريستارت/انهيار
    state = tunnel.load_state()
    if not state:
        return
    RUN["bot"] = bot
    probe.SERVER["on_phone"] = _on_phone
    if not state.get("persistent"):
        # بقايا اختبار قديم عاشت بعد الريستارت — نوقفها (ما نترك شي شغال بدون ما المطور يدري)
        if any(tunnel.pid_alive((state.get(k) or {}).get("pid"), n) for k, n in
               (("cloudflare", "cloudflared"), ("tailscale", "tailscaled"))):
            await stop_all()
        return
    old = {k: (state.get(k) or {}).get("url") for k in ("tailscale", "cloudflare")}
    out = await bring_up()
    parts = []
    for name in ("tailscale", "cloudflare"):
        info = out.get(name)
        if info:
            same = "نفس الرابط" if info["url"] == old.get(name) else "رابط جديد"
            parts.append(f"{name}: {'العملية عاشت' if info.get('adopted') else 'انعاد تشغيلها'} ({same})")
        elif name == "cloudflare" and out.get("cloudflare_standby"):
            parts.append("cloudflare: احتياط (واقف — Tailscale هو الأساسي)")
        elif err := out.get(f"{name}_error"):
            parts.append(f"{name}: فشل — {err[:150]}")
    RUN["startup_report"] = {"summary": "، ".join(parts) or "—", "t": time.time()}
    owner = _owner_id()
    if owner:
        try:
            await bot.send_message(owner, "♾ <b>ZEENA PLAY</b> — بعد الريستارت: " + probe._esc(RUN["startup_report"]["summary"])
                                   + "\nاكتب <code>حالة النفق</code> للتفاصيل.")
        except TelegramAPIError:
            pass


@router.shutdown()
async def _on_shutdown(**_kwargs) -> None:
    """aiogram يرسل shutdown كل ما وقف الـ polling (حتى لو بيعيد المحاولة) — فهنا ما نوقف شي،
    بس نخلي رسائل نتيجة الجوال اللي بالطريق تكمل (#9). النفق والسيرفر يبقون لوضع الاستمرار."""
    try:
        await probe.drain_tasks(5)
    except Exception:  # noqa: BLE001
        log.exception("ZEENA PLAY: تصريف المهام")


@router.startup()
async def _on_startup(bot: Bot, **_kwargs) -> None:
    if RUN.get("started"):
        return
    RUN["started"] = True

    async def runner():
        if not await _try_lock("تشغيل النفق بعد الريستارت"):
            return
        try:
            await _after_start(bot)
        except Exception:  # noqa: BLE001
            log.exception("ZEENA PLAY بعد التشغيل")
        finally:
            _unlock()

    RUN["startup_task"] = asyncio.create_task(runner(), name="gamehub-startup")
