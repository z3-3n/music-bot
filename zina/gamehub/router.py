"""أوامر المرحلة 0 (مطور البوت الأساسي بالخاص بس) — فحص الاستضافة واختبار الأنفاق المجانية فعلياً.

  فحص الاستضافة        الرام/المعالج/الحدود/الصلاحيات + هل السيرفر يوصل لـ Cloudflare و Tailscale (بدون تحميل شي)
  اختبار النفق         الاختبار الكامل: Cloudflare ثم Tailscale + تقرير + ملف JSON + زر اختبار الجوال
  اختبار كلاودفلير     Cloudflare Quick Tunnel بس
  اختبار تيلسكيل       Tailscale Funnel بس
  تشغيل النفق          وضع الاستمرار: النفق يبقى شغال ويرجع لحاله بعد ريستارت البوت (لاختبار الاستمرارية)
  حالة النفق           بعد الريستارت: هل النفق عاش؟ نفس الرابط؟ يشتغل؟
  ايقاف النفق          يوقف كل شي (حالة Tailscale تبقى محفوظة عشان الرابط يبقى نفسه)
ما يلمس أي نظام ثاني بزينا.
"""
from __future__ import annotations

import asyncio
import logging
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
HOST_CHECK = ("فحص الاستضافة", "فحص الاستضافه")
FULL_TEST = ("اختبار النفق", "اختبار الانفاق", "اختبار الأنفاق")
CF_TEST = ("اختبار كلاودفلير", "اختبار كلاود فلير", "اختبار cloudflare")
TS_TEST = ("اختبار تيلسكيل", "اختبار تيل سكيل", "اختبار tailscale")
KEEP_ON = ("تشغيل النفق",)
STATUS = ("حالة النفق", "حاله النفق")
STOP = ("ايقاف النفق", "إيقاف النفق", "وقف النفق")
ALL_COMMANDS = HOST_CHECK + FULL_TEST + CF_TEST + TS_TEST + KEEP_ON + STATUS + STOP

RUN: dict = {"task": None, "keep": None, "bot": None}


def _plain(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip("./!").split()).casefold()


class _Cmd(BaseFilter):
    def __init__(self, commands):
        self.commands = {_plain(c) for c in commands}

    async def __call__(self, message: Message) -> bool:
        return bool(message.text) and message.from_user is not None and _plain(message.text) in self.commands


def _owner_id() -> int | None:
    from zina.config import OWNER_IDS

    return sorted(OWNER_IDS)[0] if OWNER_IDS else None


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


async def _on_phone(user: dict, results: dict, host: str) -> None:
    bot, owner = RUN.get("bot"), _owner_id()
    if bot is None or owner is None:
        return
    ok = lambda v: "✅" if v else "❌"  # noqa: E731
    lines = [
        f"📱 <b>نتيجة اختبار الجوال</b> ({probe._esc(host)})",
        f"• انفتحت كـ Mini App داخل تلجرام: {ok(results.get('in_telegram'))} {probe._esc(str(results.get('platform', '')))}",
        f"• التحقق من الهوية بالسيرفر (initData): {ok(results.get('auth') == 'ok')} {probe._esc(user.get('first_name', ''))}",
        f"• WebSocket من جوالك: {ok(results.get('ws') == 'ok')} الرد {results.get('ws_median', '?')}ms (أسوأ {results.get('ws_max', '?')}ms)",
        f"• التحميل لجوالك: {results.get('dl_kb_s', '?')} KB/ث",
    ]
    try:
        await bot.send_message(owner, "\n".join(lines))
    except TelegramAPIError:
        log.warning("ما قدرنا نرسل نتيجة الجوال")


async def _keep_then_stop(minutes: int) -> None:
    await asyncio.sleep(minutes * 60)
    if not tunnel.load_state().get("persistent"):
        await stop_all()


def _schedule_keep() -> None:
    task = RUN.get("keep")
    if task is not None and not task.done():
        task.cancel()
    RUN["keep"] = asyncio.create_task(_keep_then_stop(KEEP_MINUTES), name="gamehub-keep")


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
    if markup is not None:
        _schedule_keep()
        await message.answer(
            f"📱 <b>آخر خطوة: اختبار من جوالك</b>\nاضغط الزر — تنفتح صفحة الاختبار كـ Mini App داخل تلجرام، "
            f"وتتحقق من هويتك بالسيرفر وتقيس WebSocket من جوالك أنت، والنتيجة توصلني هنا.\n"
            f"النفق يبقى شغال {KEEP_MINUTES} دقيقة وبعدها يوقف لحاله (أو <code>ايقاف النفق</code>).",
            reply_markup=markup)
    else:
        await stop_all()


def _start_task(message: Message, which: tuple[str, ...]) -> bool:
    task = RUN.get("task")
    if task is not None and not task.done():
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

    RUN["task"] = asyncio.create_task(wrapper(), name="gamehub-probe")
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
    if not _start_task(message, which):
        await message.reply("⏳ فيه اختبار شغال الحين — انتظره يخلص.")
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
async def bring_up(prefer_ts: bool = True) -> dict:
    """يشغّل سيرفر الاختبار + النفق (يتبنى العملية لو عاشت بعد الريستارت). يرجع وصف اللي صار."""
    port = await probe.start_server()
    out: dict = {"port": port}
    ts = tunnel.Tailscale()
    if prefer_ts and ts.state_dir.exists() and ts.tailscaled.exists():
        adopted = ts.adopt()
        try:
            await ts.start_daemon()
            st = await ts.status()
            if st.get("BackendState") == "Running":
                url = (tunnel.load_state().get("tailscale") or {}).get("url") or ""
                if not url or (tunnel.load_state().get("tailscale") or {}).get("port") != port:
                    async def _no(url_: str) -> None:
                        raise tunnel.TunnelError("Funnel يبي موافقة — شغّل «اختبار تيلسكيل» أول")
                    url = await ts.funnel(port, _no)
                out["tailscale"] = {"url": url, "adopted": adopted, "pid": ts.pid}
        except Exception as exc:  # noqa: BLE001
            out["tailscale_error"] = str(exc)[:300]
    cf = tunnel.CloudflareQuick()
    adopted = cf.adopt()
    entry = tunnel.load_state().get("cloudflare") or {}
    if adopted and entry.get("port") == port:
        out["cloudflare"] = {"url": cf.url, "adopted": True, "pid": cf.pid}
    else:                                   # نشغّل Cloudflare بعد (عشان نقارن الاثنين بعد الريستارت)
        try:
            await cf.ensure()
            url = await cf.start(port)
            out["cloudflare"] = {"url": url, "adopted": False, "pid": cf.pid}
        except Exception as exc:  # noqa: BLE001
            out["cloudflare_error"] = str(exc)[:300]
    return out


@router.message(_Cmd(KEEP_ON))
async def keep_on(message: Message):
    if not await _allowed(message):
        return
    RUN["bot"] = message.bot
    probe.SERVER["on_phone"] = _on_phone
    wait = await message.reply("🚇 تشغيل النفق بوضع الاستمرار...")
    out = await bring_up()
    state = tunnel.load_state()
    state.update(persistent=True, persist_since=time.time())
    tunnel.save_state(state)
    lines = ["♾ <b>النفق شغال بوضع الاستمرار</b>"]
    for name in ("tailscale", "cloudflare"):
        if info := out.get(name):
            lines.append(f"• {name}: {probe._esc(info['url'])}")
        elif err := out.get(f"{name}_error"):
            lines.append(f"• {name}: ❌ {probe._esc(err)}")
    lines.append("\nالحين جرّب: <code>اعادة تشغيل البوت</code> (أو ريستارت من لوحة الاستضافة) وبعدها <code>حالة النفق</code> "
                 "— بقولك هل النفق عاش بعد الريستارت، وهل الرابط نفسه، وهل يشتغل.")
    await wait.edit_text("\n".join(lines), disable_web_page_preview=True)


@router.message(_Cmd(STATUS))
async def status_cmd(message: Message):
    if not await _allowed(message):
        return
    RUN["bot"] = message.bot
    probe.SERVER["on_phone"] = _on_phone
    wait = await message.reply("🔎 فحص حالة النفق...")
    state = tunnel.load_state()
    bot_up = time.time() - BOOT
    lines = [f"🔎 <b>حالة النفق</b> — البوت شغال من {int(bot_up // 60)} دقيقة و{int(bot_up % 60)} ثانية",
             f"• وضع الاستمرار: {'مفعّل ♾' if state.get('persistent') else 'مو مفعّل'}"]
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
    task = RUN.get("keep")
    if task is not None and not task.done():
        task.cancel()
    await stop_all()
    await message.reply("⏹ وقفت النفق وسيرفر الاختبار. (حالة Tailscale محفوظة — الرابط يبقى نفسه المرة الجاية)")


# ═══════════════════════════ بعد ريستارت البوت ═══════════════════════════
async def _after_start(bot: Bot) -> None:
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
        elif out.get(f"{name}_error"):
            parts.append(f"{name}: فشل")
    RUN["startup_report"] = {"summary": "، ".join(parts) or "—", "t": time.time()}
    owner = _owner_id()
    if owner:
        try:
            await bot.send_message(owner, "♾ <b>ZEENA PLAY</b> — بعد الريستارت: " + probe._esc(RUN["startup_report"]["summary"])
                                   + "\nاكتب <code>حالة النفق</code> للتفاصيل.")
        except TelegramAPIError:
            pass


@router.startup()
async def _on_startup(bot: Bot, **_kwargs) -> None:
    if RUN.get("started"):
        return
    RUN["started"] = True

    async def runner():
        try:
            await _after_start(bot)
        except Exception:  # noqa: BLE001
            log.exception("ZEENA PLAY بعد التشغيل")

    RUN["startup_task"] = asyncio.create_task(runner(), name="gamehub-startup")
