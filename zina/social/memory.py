"""ذاكرة نايا الدائمة (بالقاعدة المستقلة social.sqlite3، وتتحمل إعادة التشغيل):

1. محادثتها مع كل عضو بكل قروب: آخر MAX_TURNS رسالة (منه ومنها) لمدة أسبوع.
   الحجم: ~150 حرف للرسالة × 24 = ~4 كيلوبايت للعضو اللي كلمها. قروب 500 عضو كلهم كلموها ≈ 2 ميقا.
   ما نحمل شي بالرام: نقرا ذاكرة العضو بس لما ترد عليه (استعلام واحد مفهرس).
2. مواقفها: مين نرفزها وليش (أسبوع)، عشان لو أحد سألها «مين زعلك؟» تعرف.
النصوص تنحفظ بعد ما نشيل الروابط والأرقام والمنشنات.
"""
from __future__ import annotations

import logging
import time

from zina.social import context, db

log = logging.getLogger("zina.social.memory")

KEEP_SECONDS = 7 * 24 * 3600
MAX_TURNS = 24                     # 12 تبادل (رسالته + ردها)
MOOD_GAP_SECONDS = 30 * 60         # ما نكرر نفس الموقف لنفس العضو أكثر من مرة بنص ساعة
MAX_TEXT = 300


async def add_exchange(chat_id: int, user_id: int, user_text: str, naya_text: str,
                       now: float | None = None) -> None:
    at = int(time.time() if now is None else now)
    rows = [(chat_id, user_id, "user", context.clean_text(user_text)[:MAX_TEXT], at),
            (chat_id, user_id, "naya", context.clean_text(naya_text)[:MAX_TEXT], at)]
    await db.executemany("INSERT INTO social_dialogue(chat_id, user_id, role, text, at) VALUES(?,?,?,?,?)", rows)
    # نخلي آخر MAX_TURNS بس لهذا العضو
    await db.execute(
        "DELETE FROM social_dialogue WHERE chat_id=? AND user_id=? AND id NOT IN ("
        "SELECT id FROM social_dialogue WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT ?)",
        (chat_id, user_id, chat_id, user_id, MAX_TURNS),
    )


async def history(chat_id: int, user_id: int, now: float | None = None) -> list[tuple[str, str, int]]:
    """[(role, text, at)] من الأقدم للأحدث، آخر أسبوع بس."""
    cutoff = int((time.time() if now is None else now) - KEEP_SECONDS)
    rows = await db.all_rows(
        "SELECT role, text, at FROM social_dialogue WHERE chat_id=? AND user_id=? AND at>=? "
        "ORDER BY id DESC LIMIT ?", (chat_id, user_id, cutoff, MAX_TURNS))
    return [(role, text, int(at)) for role, text, at in reversed(rows)]


async def record_mood(chat_id: int, user_id: int, name: str, reason: str, now: float | None = None) -> bool:
    at = int(time.time() if now is None else now)
    last = await db.one("SELECT at FROM social_mood WHERE chat_id=? AND user_id=? AND reason=? ORDER BY id DESC LIMIT 1",
                        (chat_id, user_id, reason))
    if last and at - int(last[0]) < MOOD_GAP_SECONDS:
        return False
    await db.execute("INSERT INTO social_mood(chat_id, user_id, name, reason, at) VALUES(?,?,?,?,?)",
                     (chat_id, user_id, name, reason, at))
    return True


async def recent_moods(chat_id: int, limit: int = 5, now: float | None = None) -> list[tuple[int, str, str, int]]:
    """[(user_id, name, reason, at)] آخر مواقف القروب (الأحدث أول)، آخر أسبوع."""
    cutoff = int((time.time() if now is None else now) - KEEP_SECONDS)
    rows = await db.all_rows("SELECT user_id, name, reason, at FROM social_mood WHERE chat_id=? AND at>=? "
                             "ORDER BY id DESC LIMIT ?", (chat_id, cutoff, limit))
    return [(int(u), n, r, int(a)) for u, n, r, a in rows]


async def prune(now: float | None = None) -> None:
    cutoff = int((time.time() if now is None else now) - KEEP_SECONDS)
    await db.execute("DELETE FROM social_dialogue WHERE at < ?", (cutoff,))
    await db.execute("DELETE FROM social_mood WHERE at < ?", (cutoff,))


async def people_count(chat_id: int, now: float | None = None) -> int:
    """كم عضو تتذكر سوالفها معه بهذا القروب (آخر أسبوع)."""
    cutoff = int((time.time() if now is None else now) - KEEP_SECONDS)
    row = await db.one("SELECT COUNT(DISTINCT user_id) FROM social_dialogue WHERE chat_id=? AND at>=?",
                       (chat_id, cutoff))
    return int(row[0]) if row else 0


async def forget_chat(chat_id: int) -> None:
    await db.execute("DELETE FROM social_dialogue WHERE chat_id=?", (chat_id,))
    await db.execute("DELETE FROM social_mood WHERE chat_id=?", (chat_id,))


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 3600:
        return "قبل شوية"
    if seconds < 24 * 3600:
        hours = seconds // 3600
        return "قبل ساعة" if hours == 1 else ("قبل ساعتين" if hours == 2 else f"قبل {hours} ساعات")
    days = seconds // (24 * 3600)
    return "أمس" if days == 1 else f"قبل {days} أيام"
