"""«نبض القروب»: عدّاد خفيف لنشاط القروبات المفعّل فيها نايا.

يحسب بالذاكرة (أرقام بس — ما نحفظ نص أي رسالة) وينكتب بالقاعدة كل دقيقة.
ومن هذي الأرقام نعرف أوقات نشاط كل قروب (active_hours) — معلومة لتقرير صاحب القروب بس،
وما تمنع نايا من الكلام بأي وقت (شغلها تشغّل القروب لما يسكت، طول اليوم).
"""
from __future__ import annotations

import asyncio
import logging
import time

from zina.social import config, db, settings

log = logging.getLogger("zina.social.activity")

FLUSH_SECONDS = 60
RETENTION_HOURS = 60 * 24           # نحتفظ بآخر 60 يوم بس

# (chat_id, hour) -> [messages, replies, joins]
_COUNTS: dict[tuple[int, int], list[int]] = {}
_SPEAKERS: dict[tuple[int, int], set[int]] = {}
_LAST_PRUNE = {"hour": 0}
_RECENT: dict[int, dict[int, float]] = {}   # قروب ← {عضو: آخر رسالة} (آخر ساعة بس) — مين يسولف دحين
RECENT_KEEP = 3600
LAST_HUMAN: dict[int, float] = {}       # آخر رسالة من عضو (مو بوت ولا نايا) بكل قروب — وقت حقيقي
STARTED = {"at": time.time()}           # بعد إعادة التشغيل ما نعرف آخر رسالة: نعتبرها وقت التشغيل

# ─── أوقات النشاط ───
LEARN_DAYS = 14
MIN_DAYS = 3                            # أقل من كذا بيانات ← الأوقات الافتراضية
MIN_MESSAGES = 40
PEAK_SHARE = 0.2                        # الساعة «نشطة» لو فيها 20% من رسائل أنشط ساعة أو أكثر
DEFAULT_HOURS = frozenset({*range(10, 24), 0})
HOURS_CACHE_SECONDS = 6 * 3600
_HOURS_CACHE: dict[int, tuple[float, frozenset[int], bool]] = {}


def _hour(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // 3600)


def observe(message, *, naya_id: int = 0, now: float | None = None) -> None:
    """يسجل رسالة واحدة (بدون حفظ نصها). سريع جداً ولا يلمس القاعدة."""
    chat = getattr(message, "chat", None)
    if chat is None or chat.type not in {"group", "supergroup"} or not settings.is_enabled_cached(chat.id):
        return
    user = getattr(message, "from_user", None)
    key = (chat.id, _hour(now))
    counts = _COUNTS.setdefault(key, [0, 0, 0])
    joins = getattr(message, "new_chat_members", None)
    if joins:
        counts[2] += sum(1 for member in joins if not getattr(member, "is_bot", False))
        return
    if user is None or user.is_bot or user.id == naya_id:
        return
    counts[0] += 1
    LAST_HUMAN[chat.id] = time.time() if now is None else now
    recent = _RECENT.setdefault(chat.id, {})
    recent[user.id] = LAST_HUMAN[chat.id]
    if len(recent) > 50:
        cutoff = LAST_HUMAN[chat.id] - RECENT_KEEP
        for uid in [u for u, at in recent.items() if at < cutoff]:
            recent.pop(uid, None)
    _SPEAKERS.setdefault(key, set()).add(user.id)
    reply = getattr(message, "reply_to_message", None)
    target = getattr(reply, "from_user", None) if reply else None
    if target is not None and not target.is_bot and target.id not in (user.id, naya_id):
        counts[1] += 1


async def flush(now: float | None = None) -> int:
    """يكتب العدادات بالقاعدة. يرجّع عدد السطور."""
    if not _COUNTS:
        return 0
    current = _hour(now)
    rows = []
    for key in list(_COUNTS):
        messages, replies, joins = _COUNTS[key]
        speakers = len(_SPEAKERS.get(key, ()))
        rows.append((key[0], key[1], messages, speakers, replies, joins))
        if key[1] < current:
            _COUNTS.pop(key, None)
            _SPEAKERS.pop(key, None)
        else:
            _COUNTS[key] = [0, 0, 0]       # الساعة الحالية: نصفّر العداد بس ونخلي قائمة المتكلمين
    await db.executemany(
        "INSERT INTO social_activity(chat_id, hour, messages, speakers, replies, joins) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(chat_id, hour) DO UPDATE SET messages=messages+excluded.messages, "
        "speakers=MAX(speakers, excluded.speakers), replies=replies+excluded.replies, joins=joins+excluded.joins",
        rows,
    )
    if current - _LAST_PRUNE["hour"] >= 24:
        _LAST_PRUNE["hour"] = current
        await db.execute("DELETE FROM social_activity WHERE hour < ?", (current - RETENTION_HOURS,))
    return len(rows)


async def worker() -> None:
    while True:
        await asyncio.sleep(FLUSH_SECONDS)
        try:
            await flush()
        except Exception:  # noqa: BLE001
            log.exception("🌸 حفظ نشاط القروبات فشل")


def forget(chat_id: int) -> None:
    for key in [k for k in _COUNTS if k[0] == chat_id]:
        _COUNTS.pop(key, None)
        _SPEAKERS.pop(key, None)
    LAST_HUMAN.pop(chat_id, None)
    _RECENT.pop(chat_id, None)
    _HOURS_CACHE.pop(chat_id, None)


def recent_speakers(chat_id: int, window: float, now: float | None = None) -> set[int]:
    """الأعضاء اللي كتبوا آخر window ثانية."""
    now = time.time() if now is None else now
    return {uid for uid, at in _RECENT.get(chat_id, {}).items() if now - at <= window}


def last_human(chat_id: int) -> float:
    return LAST_HUMAN.get(chat_id, STARTED["at"])


def local_hour(now: float | None = None) -> int:
    """الساعة بتوقيت القروبات (اليمن افتراضياً، SOCIAL_TZ_OFFSET يغيّره)."""
    return int(((time.time() if now is None else now) // 3600 + config.tz_offset()) % 24)


def learn_hours(rows) -> tuple[frozenset[int], bool]:
    """rows: (رقم الساعة، عدد الرسائل). يرجّع (الساعات النشطة بالتوقيت المحلي، هل هي متعلّمة؟)."""
    totals = [0] * 24
    days = set()
    for hour, messages in rows:
        if messages <= 0:
            continue
        totals[int((hour + config.tz_offset()) % 24)] += messages
        days.add(hour // 24)
    if len(days) < MIN_DAYS or sum(totals) < MIN_MESSAGES:
        return DEFAULT_HOURS, False
    threshold = max(3, max(totals) * PEAK_SHARE)
    hours = frozenset(h for h, count in enumerate(totals) if count >= threshold)
    return (hours or DEFAULT_HOURS), bool(hours)


async def active_hours(chat_id: int, now: float | None = None) -> tuple[frozenset[int], bool]:
    now = time.time() if now is None else now
    cached = _HOURS_CACHE.get(chat_id)
    if cached and now - cached[0] < HOURS_CACHE_SECONDS:
        return cached[1], cached[2]
    rows = await db.all_rows("SELECT hour, messages FROM social_activity WHERE chat_id=? AND hour>=?",
                             (chat_id, _hour(now) - LEARN_DAYS * 24))
    hours, learned = learn_hours(rows)
    _HOURS_CACHE[chat_id] = (now, hours, learned)
    return hours, learned


def _clock(hour: int) -> str:
    hour %= 24
    shown = 12 if hour % 12 == 0 else hour % 12
    return f"{shown}{'ص' if hour < 12 else 'م'}"


def hours_label(hours) -> str:
    """{20,21,22,23,0} ← «8م–1ص» (الساعة الأخيرة لين نهايتها). اليوم يبدأ من 5 الفجر عشان السهرة تبقى قطعة وحدة."""
    order = [(h + 5) % 24 for h in range(24)]
    ranges, start, prev = [], None, None
    for h in order:
        if h in hours:
            if start is None:
                start = h
            prev = h
        elif start is not None:
            ranges.append((start, prev))
            start = None
    if start is not None:
        ranges.append((start, prev))
    if len(ranges) == 1 and len(hours) == 24:
        return "طول اليوم"
    return "، ".join(f"{_clock(a)}–{_clock(b + 1)}" for a, b in ranges) or "—"
