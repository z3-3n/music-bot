"""R74 (المرحلة 7): «فحص التحميل» + ملف الكوكيز من تلجرام — لمطور البوت الأساسي بس.

«فحص التحميل»: يجرب بحث يوتيوب، تحميل مقطع قصير من يوتيوب (العميل العادي وبعده البدائل)، وساوندكلاود،
ويقول وش شغال ووش لا وليش — عشان نعرف مشكلة التحميل بالسيرفر بالضبط بدون ما ندخل عليه.

ملف cookies.txt: المطور يرسله لزينا بالخاص مع كلمة «كوكيز» (أو يرد عليه بـ«ضع كوكيز»)، وزينا تحفظه مكان
COOKIES_FILE. «حذف الكوكيز» يشيله.
"""
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import subprocess
import time

from zina.music import engine as E

log = logging.getLogger("zina.music.doctor")

TEST_VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"   # «Me at the zoo» — 19 ثانية، أقدم مقطع بيوتيوب
TEST_QUERY = "fairuz"
PROBE_TAG = "_probe"
MAX_COOKIES_BYTES = 1024 * 1024
DIAG_COMMANDS = ("فحص التحميل", "فحص التنزيل", "فحص الموسيقى", "فحص يوتيوب")
COOKIES_CAPTIONS = ("كوكيز", "ضع كوكيز", "الكوكيز", "cookies", "cookies.txt", "ضع الكوكيز")
DELETE_COOKIES_COMMANDS = ("حذف الكوكيز", "حذف كوكيز", "مسح الكوكيز")


# ═══════════════════════════ الكوكيز ═══════════════════════════
def parse_cookies(data: bytes) -> tuple[int, int, str]:
    """يرجع (كل الكوكيز، كوكيز يوتيوب/قوقل، سبب الرفض لو فيه)."""
    if not data:
        return 0, 0, "الملف فاضي."
    if len(data) > MAX_COOKIES_BYTES:
        return 0, 0, "الملف كبير مرة (أكبر من 1 ميجا) — هذا مو ملف كوكيز."
    text = data.decode("utf-8", errors="ignore").lstrip("\ufeff")
    total = youtube = 0
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        total += 1
        if parts[0].lstrip(".").endswith(("youtube.com", "google.com")):
            youtube += 1
    if not total:
        return 0, 0, ("هذا مو بصيغة cookies.txt (Netscape). صدّره بإضافة «Get cookies.txt LOCALLY» "
                      "وأنت داخل يوتيوب.")
    if not youtube:
        return total, 0, "الملف ما فيه كوكيز يوتيوب — صدّره وأنت فاتح youtube.com ومسجل دخول."
    return total, youtube, ""


def save_cookies(data: bytes) -> tuple[bool, str]:
    total, youtube, problem = parse_cookies(data)
    if problem:
        return False, problem
    path = E.CFG["cookies"]
    tmp = f"{path}.tmp"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(tmp, "wb") as fh:
        fh.write(data)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    E.YT_STATE["blocked_until"] = float("-inf")     # نرجع نجرب يوتيوب على طول بالكوكيز الجديدة
    log.info("🍪 انحفظ ملف الكوكيز (%d، منها يوتيوب %d)", total, youtube)
    return True, (f"✅ انحفظ ملف الكوكيز ({youtube} كوكيز يوتيوب).\n"
                  "اكتب <code>فحص التحميل</code> عشان تتأكد إن يوتيوب اشتغل.\n"
                  "⚠️ استخدم حساب قوقل ثانوي مو حسابك الأساسي، ولا ترسل الملف لأحد.")


def delete_cookies() -> bool:
    path = E.CFG["cookies"]
    if os.path.isfile(path):
        os.remove(path)
        return True
    return False


def cookies_line() -> str:
    path = E.CFG["cookies"]
    if not E.has_cookies():
        return "🍪 الكوكيز: ما فيه (اختياري — يفيد لو يوتيوب حاظر السيرفر)"
    try:
        with open(path, "rb") as fh:
            _, youtube, problem = parse_cookies(fh.read())
        days = int((time.time() - os.path.getmtime(path)) // 86400)
    except OSError:
        return "🍪 الكوكيز: الملف موجود بس ما قدرت أقراه"
    if problem:
        return f"🍪 الكوكيز: الملف فيه مشكلة — {problem}"
    return f"🍪 الكوكيز: موجودة ({youtube} كوكيز يوتيوب، عمرها {days} يوم)"


# ═══════════════════════════ «فحص التحميل» ═══════════════════════════
def _ytdlp_version() -> str:
    try:
        from yt_dlp.version import __version__

        return __version__
    except Exception:  # noqa: BLE001
        return "غير مثبت"


def _has_ejs() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("yt_dlp_ejs") is not None
    except Exception:  # noqa: BLE001
        return False


def _deno_line() -> str:
    path = E.DENO_PATH or E._find_deno()
    if not path:
        return "❌ deno: مو موجود — يوتيوب يحتاجه عشان يحل تحدي التشغيل"
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=15).stdout
        version = (out.split() or ["?"])[1] if out.startswith("deno") else "?"
    except Exception as exc:  # noqa: BLE001
        return f"❌ deno: موجود بس ما اشتغل ({E.short_error(exc, 60)})"
    return f"✅ deno {version}"


def _remove_probe_files() -> None:
    try:
        for name in os.listdir(E.DOWNLOADS_DIR):
            if PROBE_TAG in name:
                try:
                    os.remove(E.DOWNLOADS_DIR / name)
                except OSError:
                    pass
    except OSError:
        pass


def _try_download(url: str, fmt: str, clients=None, **net) -> tuple[bool, str]:
    extra = {**E._clients_args(clients), **net}
    started = time.monotonic()
    try:
        info, path = E._download_once(url, fmt, tag=PROBE_TAG, **extra)
        size = os.path.getsize(path) // 1024
        note = E.format_note(info) if E._is_soundcloud(url) else ""   # R87: صيغة ساوندكلاود اللي انختارت
        return True, f"{size} KB بـ{time.monotonic() - started:.1f} ثانية" + (f" • {note}" if note else "")
    except Exception as exc:  # noqa: BLE001
        return False, E.short_error(exc, 140)
    finally:
        _remove_probe_files()


def _time_link(mode) -> str:
    """وقت جلب رابط الصوت المباشر بس (اللي يستخدمه التشغيل بالمكالمة)."""
    started = time.monotonic()
    try:
        E._extract_once(TEST_VIDEO, **E._clients_args(mode))
        return f"{time.monotonic() - started:.1f} ث"
    except Exception as exc:  # noqa: BLE001
        return "فشل (" + E.short_error(exc, 60) + ")"


def _probe_direct(mode) -> str:
    """R86: نفس اللي يسويه التشغيل بالمكالمة: رابط الصوت المباشر ← ffprobe بنفس الهيدرز ← فيه صوت؟
    (pytgcalls يفحص الرابط كذا قبل ما يشغّل؛ لو ما لقى صوت كان يدخل المكالمة ساكت)."""
    if not shutil.which("ffprobe"):
        return "⚠️ رابط التشغيل: ffprobe مو موجود"
    try:
        info = E._extract_once(TEST_VIDEO, **E._clients_args(mode), **E.YT_FAST)
    except Exception as exc:  # noqa: BLE001
        return "❌ رابط التشغيل: ما قدرت أجيبه (" + E.short_error(exc, 80) + ")"
    return _ffprobe_line(info, "رابط التشغيل بالمكالمة")


def _validity(url: str) -> str:
    expires = E.link_expiry(url)
    if expires is None:
        return ""
    left = int(expires - time.time())
    return f" • الرابط صالح {left // 60} دقيقة" if left > 0 else " • الرابط منتهي"


def _ffprobe_line(info: dict, label: str) -> str:
    """R87: نفس فحص المكالمة (ffprobe بنفس الهيدرز) لأي رابط — يوتيوب أو ساوندكلاود."""
    if not shutil.which("ffprobe"):
        return f"⚠️ {label}: ffprobe مو موجود"
    cmd = ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "json"]
    for key, value in (info.get("http_headers") or {}).items():
        cmd += ["-headers", f"{key}: {value}"]
    cmd += ["-i", info["url"]]
    started = time.monotonic()
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
    except subprocess.TimeoutExpired:
        return f"❌ {label}: المصدر ما رد خلال 25 ثانية — البوت يشغّل من الملف تلقائياً"
    try:
        kinds = {item.get("codec_type") for item in json.loads(done.stdout or "{}").get("streams", [])}
    except ValueError:
        kinds = set()
    if "audio" in kinds:
        return f"✅ {label}: فيه صوت ({time.monotonic() - started:.1f} ث){_validity(info['url'])}"
    why = E.short_error(done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "بدون صوت", 80)
    return f"❌ {label}: ما فيه صوت ({why}) — البوت يحوّل للملف تلقائياً"


def _pick_song(items: list[dict]) -> dict:
    """R87: أغنية بطول عادي (1–10 دقايق) — أول نتيجة أحياناً تسجيل ساعة كاملة ويطلّع التحميل أبطأ من الحقيقة."""
    for item in items:
        if 60 <= int(item.get("duration") or 0) <= 600:
            return item
    return items[0]


def _state_lines() -> list[str]:
    lines = [f"🧠 ذاكرة المصادر: {E.sources_count()} أغنية محفوظة (30 يوم، حد {E.SOURCE_MAX})"]
    if E.ipv6_on():
        lines.append(f"🌐 طلبات يوتيوب تمشي عبر {E.YT_NET['via']} (العنوان الثاني للسيرفر محظور)")
    elif E.YT_NET["v6_result"]:
        lines.append(f"🌐 آخر تجربة للعنوان البديل ليوتيوب: {E.YT_NET['v6_result']}")
    left = E.hard_block_left()
    if left:
        lines.append(f"🚫 حظر يوتيوب واضح: باقي {left // 3600}س {left % 3600 // 60}د — الأغاني من ساوندكلاود بالوقت هذا")
    elif E.block_unverified():
        lines.append("🔁 الحظر خلص وقته — البوت يتأكد من يوتيوب بالخلفية، والأغاني من ساوندكلاود لين يرجع")
    off = E.DIRECT_STATE["off_until"] - time.monotonic()
    if off > 0:
        lines.append(f"🔇 التشغيل من الرابط المباشر متوقف {int(off // 60) + 1} دقيقة (انرفض) — من الملف بالوقت هذا")
    if E.DIRECT_LOG:
        lines.append("🧾 آخر رفض للرابط المباشر:")
        for item in list(E.DIRECT_LOG)[::-1][:3]:
            ago = max(0, int((time.time() - item["at"]) // 60))
            extra = " • ".join(filter(None, (item.get("source") or "",
                                             f"عمر الرابط {item['age']} ث" if item.get("age") is not None else "")))
            lines.append(f"• قبل {ago} د: {item['why']}" + (f" ({extra})" if extra else ""))
    return lines


def diagnose_sync() -> list[str]:
    E.DOWNLOADS_DIR.mkdir(exist_ok=True)
    ejs = "✅ موجودة" if _has_ejs() else "⚠️ ناقصة (ينزّل البديل من GitHub)"
    lines = [
        f"📦 yt-dlp {_ytdlp_version()} • yt-dlp-ejs: {ejs}",
        _deno_line(),
        ("✅ ffmpeg" if shutil.which("ffmpeg") and shutil.which("ffprobe")
         else "❌ ffmpeg/ffprobe مو موجود — التشغيل بالمكالمة ما يشتغل"),
        cookies_line(),
        "🔑 بحث YouTube API: " + ("مفعّل" if E.youtube_api_key() else "مو مفعّل (yt-dlp بس)"),
        "",
    ]
    # 1) البحث
    try:
        started = time.monotonic()
        found = E.ytdl_search(TEST_QUERY, 1)
        lines.append(f"{'✅' if found else '⚠️'} بحث يوتيوب: " + ("شغال" if found else "ما رجّع نتائج")
                     + f" ({time.monotonic() - started:.1f} ث)")
    except Exception as exc:  # noqa: BLE001
        found = []
        lines.append(f"❌ بحث يوتيوب: {E.short_error(exc, 140)}")
    # 2) التحميل من يوتيوب: العادي ثم البدائل لين واحد يشتغل
    yt_ok, yt_errors = False, []
    # R84: السريعة (بدون deno) أول — نفس ترتيب التشغيل
    attempts = [("⚡ السريع", E.FAST_MODE), ("العادي", None)] + [(",".join(c), c) for c in E.alt_clients()]
    for label, clients in attempts:
        ok, detail = _try_download(TEST_VIDEO, "worstaudio/worst", clients)
        lines.append(f"{'✅' if ok else '❌'} تحميل يوتيوب ({label}): {detail}")
        if ok:
            yt_ok = True
            if clients == E.FAST_MODE:          # للمقارنة: كم ياخذ العادي (رابط الصوت بس بدون تحميل)
                lines.append("⏱ رابط الصوت للمقارنة: " + " • ".join(
                    f"{name} {_time_link(mode)}" for name, mode in (("السريع", E.FAST_MODE), ("العادي", None))))
            lines.append(_probe_direct(clients))  # R86: التحميل شغال، بس هل رابط المكالمة فيه صوت؟
            break
        yt_errors.append(detail)
    # R88: يوتيوب حاظر عنوان السيرفر ← نفس الطلب من عنوانه الثاني: IPv6 بالقوة، ولو حتى هو محظور IPv4 بالقوة
    # (yt-dlp عادةً يمشي على IPv6 أول لو موجود، فممكن المحظور هو IPv6). اشتغل ← نشغّله للبوت كله على طول
    v6 = ""
    if not yt_ok and not E.ipv6_on():
        E.YT_NET["v6_at"] = time.monotonic()
        notes = []
        for via in ("IPv6", "IPv4"):
            ok, detail = _try_download(TEST_VIDEO, "worstaudio/worst", E.FAST_MODE, source_address=E.NET_ADDR[via])
            if ok:
                yt_ok = True
                E.set_ipv6(via)
                E._youtube_ok(None)
                E.YT_NET["v6_result"] = f"شغال عبر {via}"
                lines.append(f"✅ تحميل يوتيوب عبر {via}: {detail}")
                lines.append(f"🌐 شغّلت {via} ليوتيوب — الأغاني ترجع ليوتيوب من الحين")
                lines.append(_probe_direct(E.FAST_MODE))
                break
            reason = E.v6_reason(detail) if via == "IPv6" else E.v6_reason(detail).replace("IPv6", "IPv4")
            notes.append(f"{via}: {reason}")
            lines.append(f"❌ تحميل يوتيوب عبر {via}: {reason}")
            if via == "IPv6":
                v6 = reason
                if reason == E.NO_V6:
                    break           # ما فيه IPv6 ← الطريقة العادية أصلاً كانت IPv4، ما نعيدها
        if not yt_ok:
            E.YT_NET["v6_result"] = " • ".join(notes)
    # 3) ساوندكلاود
    sc_ok = False
    try:
        items = E.soundcloud_search(TEST_QUERY, 6)
    except Exception as exc:  # noqa: BLE001
        items = []
        lines.append(f"❌ بحث ساوندكلاود: {E.short_error(exc, 140)}")
    if items:
        song = _pick_song(items)
        ok, detail = _try_download(song["url"], E.SC_FORMAT)
        sc_ok = ok
        length = int(song.get("duration") or 0)
        span = f" (أغنية {length // 60}:{length % 60:02d})" if length else ""
        lines.append(f"{'✅' if ok else '❌'} تحميل ساوندكلاود{span}: {detail}")
        try:                                    # R87: رابط ساوندكلاود المباشر (اللي تشغّله المكالمة لما يوتيوب حاظر)
            started = time.monotonic()
            info = E._extract_once(song["url"], E.SC_FORMAT)
            lines.append(f"⏱ رابط ساوندكلاود: {time.monotonic() - started:.1f} ث • {E.format_note(info)}")
            lines.append(_ffprobe_line(info, "رابط ساوندكلاود بالمكالمة"))
        except Exception as exc:  # noqa: BLE001
            lines.append("❌ رابط ساوندكلاود: " + E.short_error(exc, 100))
    elif not any("ساوندكلاود" in line for line in lines):
        lines.append("⚠️ بحث ساوندكلاود: ما رجّع نتائج")

    lines += [""] + _state_lines()
    if E.PLAY_TIMES:
        lines += ["", "⏱ آخر التشغيلات بالمكالمة (من طلب الأغنية لين بدأت):"]
        for item in list(E.PLAY_TIMES)[::-1]:
            total = item["prepare"] + item["call"]
            lines.append(f"• {total:.1f} ث = تجهيز {item['prepare']:.1f} + دخول المكالمة {item['call']:.1f}"
                         f" ({'رابط مباشر' if item['direct'] else 'ملف'}{' • ' + item['source'] if item['source'] else ''})")
    if E.YT_STATE.get("last_error"):
        ago = int((time.time() - E.YT_STATE["last_error_at"]) // 60)
        lines += ["", f"🧾 آخر خطأ تحميل (قبل {ago} دقيقة): {E.YT_STATE['last_error']}"]
    if yt_ok:
        E.YT_STATE["blocked_until"] = float("-inf")
    lines += ["", verdict(yt_ok, sc_ok, yt_errors, bool(found), v6=v6)]
    return lines


def verdict(yt_ok: bool, sc_ok: bool, yt_errors: list[str], search_ok: bool, v6: str = "") -> str:
    blocked = any(marker.lower() in err.lower() for err in yt_errors
                  for marker in ("sign in", "not a bot", "403", "429", "too many"))
    if yt_ok:
        return "🟢 الخلاصة: التحميل من يوتيوب شغال."
    if not sc_ok and not search_ok:
        return ("🔴 الخلاصة: ولا مصدر اشتغل حتى البحث — غالباً إنترنت السيرفر أو الـDNS فيه مشكلة، "
                "أو yt-dlp قديم. سو ريستارت للسيرفر (يحدّث المكتبات) وجرب مرة ثانية.")
    if blocked:
        # R87: بدون طلب كوكيز (قرار المالك). الحظر من يوتيوب على IP السيرفر — الكود ما يقدر يشيله
        if v6 == E.NO_V6:                   # R88: هذا الشي الوحيد بإيد المالك يرجّع يوتيوب
            return ("🟠 الخلاصة: يوتيوب حاظر IPv4 السيرفر، والسيرفر ما عنده IPv6. اطلب من الاستضافة تفعّل IPv6 "
                    "للسيرفر (غالباً مجاني) وبعدها سو «فحص التحميل» — لو يوتيوب اشتغل عبره البوت يرجع له على طول. "
                    + ("بالوقت هذا الأغاني من ساوندكلاود." if sc_ok else "وساوندكلاود ما اشتغل بعد — ارسل لي النتيجة كلها."))
        if v6 == "يوتيوب حاظر IPv6 بعد":    # R88: جربنا عنواني السيرفر الاثنين
            return ("🟠 الخلاصة: يوتيوب حاظر عنواني السيرفر الاثنين (IPv4 وIPv6) — الحظر من يوتيوب نفسه والكود ما يشيله. "
                    + ("البوت يشغّل من ساوندكلاود، ويجرب يوتيوب بنفسه (بالكثير مرة بالساعة لما تنطلب أغاني) ويرجع له أول ما ينفك."
                       if sc_ok else "وساوندكلاود ما اشتغل بعد — ارسل لي النتيجة كلها."))
        if sc_ok:
            return ("🟠 الخلاصة: يوتيوب حاظر IP السيرفر (الحظر من يوتيوب نفسه، الكود ما يشيله). "
                    "البوت يشغّل من ساوندكلاود تلقائياً، ويرجع ليوتيوب بنفسه أول ما ينفك الحظر.")
        return ("🔴 الخلاصة: يوتيوب حاظر IP السيرفر وساوندكلاود ما اشتغل بعد. ارسل لي النتيجة هذي كلها.")
    tail = " الأغاني تجي من ساوندكلاود حالياً." if sc_ok else ""
    return "🟠 الخلاصة: تحميل يوتيوب فشل (شوف السبب فوق)." + tail + " ارسل لي النتيجة هذي كلها."


async def diagnose() -> list[str]:
    import asyncio

    try:
        return await asyncio.wait_for(asyncio.to_thread(diagnose_sync), 240)
    except asyncio.TimeoutError:
        return ["⏱ الفحص طوّل أكثر من 4 دقايق — غالباً إنترنت السيرفر بطيء أو مقطوع عن يوتيوب."]


async def read_document(bot, document) -> bytes:
    if (document.file_size or 0) > MAX_COOKIES_BYTES:
        return b"x" * (MAX_COOKIES_BYTES + 1)
    buffer = await bot.download(document, destination=io.BytesIO())
    return buffer.getvalue() if buffer else b""
