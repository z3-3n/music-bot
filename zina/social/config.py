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


def session_string() -> str:
    return (os.getenv("SOCIAL_SESSION_STRING") or "").strip()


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
MIN_GAP_PER_CHAT_SECONDS = 3.0      # بين رسالتين بنفس القروب
MAX_FLOOD_WAIT_SLEEP = 30           # أوامر الانتظار الأطول من كذا: نوقف الإرسال مؤقتاً بدل ما ننتظر
