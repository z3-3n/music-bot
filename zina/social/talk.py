"""رد نايا لما أحد يكلمها (يبدأ باسمها / منشن / رد على رسالتها).

حدود عشان ما تزعج ولا تستهلك الذكاء:
- لكل عضو: رد واحد كل USER_GAP_SECONDS، ولو كتب أكثر من رسالة وهي ترد عليه ما تكرر.
- لكل قروب: حد بالساعة حسب مستوى النشاط (هادئ/متوسط/نشيط).
- لو الذكاء كله مو متاح: جملة اعتذار قصيرة كل ربع ساعة بالكثير، وبعدها تسكت.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time

from zina.ai_pool import AIUnavailable
from zina.social import ai, context, persona, service, settings, style

log = logging.getLogger("zina.social.talk")

USER_GAP_SECONDS = 8.0
HOURLY_REPLIES = {"quiet": 12, "medium": 25, "active": 40}
FALLBACK_GAP_SECONDS = 15 * 60
FALLBACK_LINES = (
    "راسي داير شوية 🥴 كلموني بعد شوي.",
    "ثواني بس، أفكاري معلّقة اليوم 🤧",
    "مخي فاصل حالياً، ارجعوا لي بعد شوية 🦦",
)

_LAST_USER: dict[tuple[int, int], float] = {}
_BUSY: set[tuple[int, int]] = set()
_HOURLY: dict[int, list[float]] = {}
_LAST_FALLBACK: dict[int, float] = {}
_BACKGROUND: set[asyncio.Task] = set()


def _group_allowance_ok(chat_id: int, level: str, now: float) -> bool:
    stamps = [t for t in _HOURLY.get(chat_id, []) if now - t < 3600]
    _HOURLY[chat_id] = stamps
    return len(stamps) < HOURLY_REPLIES.get(level, HOURLY_REPLIES["medium"])


def should_reply(chat_id: int, user_id: int, level: str, now: float | None = None) -> bool:
    now = time.monotonic() if now is None else now
    key = (chat_id, user_id)
    if key in _BUSY:
        return False
    if now - _LAST_USER.get(key, float("-inf")) < USER_GAP_SECONDS:
        return False
    return _group_allowance_ok(chat_id, level, now)


async def build_messages(message, tone: str) -> list[dict]:
    from zina.gender import gender_note

    chat_id = message.chat.id
    lines = [line for line in context.recent(chat_id, 16) if line.message_id != message.message_id]
    speaker = context.clean_name(message.from_user)
    text = context.clean_text(message.text or "")
    try:
        note = await gender_note(message.from_user)
    except Exception:  # noqa: BLE001
        note = ""
    return [
        {"role": "system", "content": persona.system_prompt(tone)},
        {"role": "user", "content": persona.user_prompt(context.transcript(lines), speaker, text,
                                                       gender_note=note, tone_hint=style.TONE_HINTS.get(tone, ""))},
    ]


async def reply(message) -> bool:
    """يولّد رد نايا ويرسله. يرجّع True لو انرسل شي."""
    chat_id, user_id = message.chat.id, message.from_user.id
    group = await settings.get(chat_id)
    now = time.monotonic()
    if not should_reply(chat_id, user_id, group.activity_level, now):
        return False
    key = (chat_id, user_id)
    _BUSY.add(key)
    _LAST_USER[key] = now
    try:
        tone = style.detect_tone(chat_id, user_id, message.text or "")
        await service.typing(chat_id)
        try:
            raw = await ai.chat(await build_messages(message, tone))
        except AIUnavailable as exc:
            log.info("🌸 ذكاء نايا مو متاح: %s", exc)
            return await _fallback(chat_id, message.message_id)
        except Exception:  # noqa: BLE001
            log.exception("🌸 خطأ بذكاء نايا")
            return await _fallback(chat_id, message.message_id)
        text = style.clean_reply(raw, tone=tone, previous=context.naya_recent_texts(chat_id))
        if not text:
            return False
        sent = await service.send(chat_id, text, reply_to=message.message_id)
        if sent:
            _HOURLY.setdefault(chat_id, []).append(time.monotonic())
        return bool(sent)
    finally:
        _BUSY.discard(key)


async def _fallback(chat_id: int, reply_to: int) -> bool:
    now = time.monotonic()
    if now - _LAST_FALLBACK.get(chat_id, float("-inf")) < FALLBACK_GAP_SECONDS:
        return False
    _LAST_FALLBACK[chat_id] = now
    return bool(await service.send(chat_id, random.choice(FALLBACK_LINES), reply_to=reply_to))


def spawn_reply(message) -> None:
    """يشتغل بالخلفية عشان زينا يكمل استقبال الرسائل بدون انتظار الذكاء."""
    async def runner():
        try:
            await reply(message)
        except Exception:  # noqa: BLE001
            log.exception("🌸 رد نايا فشل")

    task = asyncio.create_task(runner())
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


def forget(chat_id: int) -> None:
    for store in (_LAST_USER,):
        for key in [k for k in store if k[0] == chat_id]:
            store.pop(key, None)
    _HOURLY.pop(chat_id, None)
    _LAST_FALLBACK.pop(chat_id, None)
