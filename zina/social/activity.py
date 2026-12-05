"""«نبض القروب»: عدّاد خفيف لنشاط القروبات المفعّل فيها نايا.

يحسب بالذاكرة (أرقام بس — ما نحفظ نص أي رسالة) وينكتب بالقاعدة كل دقيقة.
هذي البيانات هي اللي تتعلم منها نايا أوقات نشاط كل قروب (المرحلة الجاية).
"""
from __future__ import annotations

import asyncio
import logging
import time

from zina.social import db, settings

log = logging.getLogger("zina.social.activity")

FLUSH_SECONDS = 60
RETENTION_HOURS = 60 * 24           # نحتفظ بآخر 60 يوم بس

# (chat_id, hour) -> [messages, replies, joins]
_COUNTS: dict[tuple[int, int], list[int]] = {}
_SPEAKERS: dict[tuple[int, int], set[int]] = {}
_LAST_PRUNE = {"hour": 0}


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
