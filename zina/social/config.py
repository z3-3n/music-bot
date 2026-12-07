"""إعدادات «نايا» (زينا الاجتماعية) — كلها من متغيرات البيئة، وتنقرأ وقت الحاجة.

الحساب مستقل تماماً عن حساب مساعد الموسيقى: له جلسته الخاصة SOCIAL_SESSION_STRING.
API_ID و API_HASH يمثلون «التطبيق» وينفعون لأكثر من حساب، فنستخدمها إذا ما فيه
SOCIAL_API_ID / SOCIAL_API_HASH خاصة.
"""
from __future__ import annotations

import os

ACTIVITY_LEVELS = {
    "quiet": "هادئ",
    "medium": "متوسط",
    "active": "نشيط",
}
DEFAULT_LEVEL = "medium"


def _int(value: str | None) -> int:
    try:
        return int((value or "").strip())
    except ValueError:
        return 0


def name() -> str:
    return (os.getenv("SOCIAL_NAME") or "نايا").strip() or "نايا"


_SESSION_PREFIX = "SOCIAL_SESSION_STRING="
SESSION_LENGTHS = (362, 351, 356)       # جلسة Pyrogram: الحديثة 362 حرف (والقديمة 351/356)


def clean_session(raw: str | None) -> str:
    """يصلّح أخطاء النسخ الشائعة: مسافات أو أسطر داخلها، علامات تنصيص، أو الاسم منسوخ مرتين."""
    value = "".join((raw or "").split())
    value = value.strip("\"'`“”‘’")
    while value.upper().startswith(_SESSION_PREFIX):
        value = value[len(_SESSION_PREFIX):].strip("\"'`“”‘’")
    return value


SESSION_FILE_NAME = "naya_session.txt"


def session_file() -> str:
    """ملف الجلسة البديل (يترفع للسيرفر بدل النسخ واللصق). الافتراضي جنب main.py."""
    custom = (os.getenv("SOCIAL_SESSION_FILE") or "").strip()
    if custom:
        return custom
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        SESSION_FILE_NAME)


def _session_from_file() -> str:
    try:
        with open(session_file(), encoding="utf-8") as handle:
            return clean_session(handle.read(4096))
    except OSError:
        return ""


def session_string() -> str:
    """من .env أولاً؛ لو فاضية أو منسوخة غلط وملف naya_session.txt سليم، ناخذ من الملف."""
    from_env = clean_session(os.getenv("SOCIAL_SESSION_STRING"))
    if from_env and not session_problem(from_env):
        return from_env
    from_file = _session_from_file()
    if from_file and not session_problem(from_file):
        return from_file
    return from_env or from_file



def session_problem(value: str) -> str:
    """يرجّع شرح بالعربي لو شكل الجلسة غلط (فاضي = سليمة)."""
    if not value:
        return ""
    if value.startswith("1") and len(value) == 353:
        return ("هذي جلسة من مكتبة ثانية (Telethon) — نايا تحتاج جلسة من الأداة "
                "tools/make_social_session.py.")
    if len(value) not in SESSION_LENGTHS:
        hint = "ناقصة — انقطعت وقت النسخ" if len(value) < 362 else "زايدة — انلصق معها شي زيادة"
        return (f"الجلسة {hint}: فيها {len(value)} حرف والمفروض 362. "
                "انسخها كاملة مرة ثانية على سطر واحد.")
    import base64
    import binascii

    try:
        padded = value.replace("-", "+").replace("_", "/") + "=" * (-len(value) % 4)
        base64.b64decode(padded, validate=True)          # صارم: أي حرف غريب = خطأ
    except (binascii.Error, ValueError):
        return "الجلسة فيها حروف غلط — انسخها مرة ثانية من الأداة."
    return ""


def api_id() -> int:
    return _int(os.getenv("SOCIAL_API_ID")) or _int(os.getenv("API_ID"))


def api_hash() -> str:
    return (os.getenv("SOCIAL_API_HASH") or os.getenv("API_HASH") or "").strip()


def kill_switch() -> bool:
    """SOCIAL_DISABLED=1 يوقف نايا كلها فوراً (زينا والموسيقى يكملون عادي)."""
    return (os.getenv("SOCIAL_DISABLED") or "").strip().lower() in {"1", "true", "yes", "on"}


def db_path() -> str:
    """ملف مستقل بجانب قاعدة زينا (zina.sqlite3) إلا إذا تحدد SOCIAL_DB_PATH."""
    custom = (os.getenv("SOCIAL_DB_PATH") or "").strip()
    if custom:
        return custom
    from zina import db as zina_db

    return os.path.join(os.path.dirname(str(zina_db.DB_PATH)), "social.sqlite3")


# حدود الإرسال (حماية الحساب من تقييد تلجرام)
MAX_MESSAGES_PER_MINUTE = 20        # لكل القروبات مع بعض
MIN_GAP_PER_CHAT_SECONDS = 1.5      # بين رسالتين بنفس القروب
MAX_FLOOD_WAIT_SLEEP = 30           # أوامر الانتظار الأطول من كذا: نوقف الإرسال مؤقتاً بدل ما ننتظر


def tz_offset() -> int:
    """فرق التوقيت عن UTC (اليمن +3). يتغير بـ SOCIAL_TZ_OFFSET لو القروبات بمكان ثاني."""
    raw = (os.getenv("SOCIAL_TZ_OFFSET") or "").strip()
    try:
        return int(raw) if raw else 3
    except ValueError:
        return 3


def initiatives_disabled() -> bool:
    """SOCIAL_INITIATIVES=0 يوقف السوالف اللي تفتحها نايا لحالها بكل القروبات (الردود تبقى)."""
    return (os.getenv("SOCIAL_INITIATIVES") or "1").strip().lower() in {"0", "false", "no", "off"}
