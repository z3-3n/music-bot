"""رد نايا لما أحد يكلمها (يبدأ باسمها / منشن / رد على رسالتها).

حدود عشان ما تزعج ولا تستهلك الذكاء:
- لكل عضو: رد واحد كل USER_GAP_SECONDS، ولو كتب أكثر من رسالة وهي ترد عليه ما تكرر.
- لكل قروب: حد بالساعة حسب مستوى النشاط (هادئ/متوسط/نشيط).
- لو الذكاء كله مو متاح: جملة اعتذار قصيرة كل ربع ساعة بالكثير، وبعدها تسكت.

تأخير بشري (مو رد آلي فوري):
1. «تقرأ» الرسالة: ثانيتين لأربع + وقت حسب طول الرسالة.
2. تظهر «نايا تكتب...» وتتجدد طول ما هي تكتب.
3. مدة الكتابة حسب طول ردها (سرعة كتابة جوال تقريباً)، والوقت اللي أخذه الذكاء ينحسب منها.
4. لو ما أحد تكلم بعد الرسالة، أحياناً ترسل بدون اقتباس مثل الناس.
SOCIAL_HUMAN_DELAY=0 يلغي التأخير.
"""
from __future__ import annotations

import asyncio
import logging
import os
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
_sleep = asyncio.sleep          # الاختبارات تبدّله

# ─── التأخير البشري ───
READ_BASE = (2.0, 4.0)          # ثواني قبل ما «تبدأ تكتب»
READ_PER_CHAR = 0.025           # قراءة الرسالة الطويلة تاخذ وقت أكثر
READ_MAX = 7.0
TYPE_CHARS_PER_SECOND = (5.0, 8.0)
TYPE_MIN, TYPE_MAX = 2.0, 11.0
TYPING_REFRESH = 4.5            # «يكتب...» في تلجرام تختفي بعد ~5 ثواني
NO_QUOTE_CHANCE = 0.5


def human_delay_enabled() -> bool:
    return (os.getenv("SOCIAL_HUMAN_DELAY") or "1").strip().lower() not in {"0", "false", "no", "off"}


def read_delay(text: str, rng=random) -> float:
    return min(READ_MAX, rng.uniform(*READ_BASE) + len(text or "") * READ_PER_CHAR)


def typing_seconds(reply_text: str, rng=random) -> float:
    return max(TYPE_MIN, min(TYPE_MAX, len(reply_text) / rng.uniform(*TYPE_CHARS_PER_SECOND)))


async def _keep_typing(chat_id: int) -> None:
    """يجدد «يكتب...» كل كم ثانية لين ينلغي."""
    while True:
        await asyncio.sleep(TYPING_REFRESH)
        await service.typing(chat_id)


def _quote_target(chat_id: int, message, rng=random) -> int | None:
    """نقتبس الرسالة لو فيه كلام بعدها من غيره (عشان يبان لمين الرد)، وإلا أحياناً بدون اقتباس."""
    after = False
    for line in context.recent(chat_id, context.MAX_MESSAGES):
        if line.message_id == message.message_id:
            after = True
            continue
        if after and not line.is_naya and line.user_id != message.from_user.id:
            return message.message_id
    return None if rng.random() < NO_QUOTE_CHANCE else message.message_id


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
    typing_task: asyncio.Task | None = None
    human = human_delay_enabled()
    try:
        tone = style.detect_tone(chat_id, user_id, message.text or "")
        if human:
            await _sleep(read_delay(message.text or ""))            # «تقرأ»
        await service.typing(chat_id)                               # «نايا تكتب...»
        typing_task = asyncio.create_task(_keep_typing(chat_id))
        started = time.monotonic()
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
        if human:
            left = typing_seconds(text) - (time.monotonic() - started)
            if left > 0:
                await _sleep(left)                                  # «تكمل كتابة»
        if not settings.is_enabled_cached(chat_id):                 # انطفت وهي تكتب
            return False
        reply_to = _quote_target(chat_id, message) if human else message.message_id
        sent = await service.send(chat_id, text, reply_to=reply_to)
        if sent:
            _HOURLY.setdefault(chat_id, []).append(time.monotonic())
        return bool(sent)
    finally:
        if typing_task is not None:
            typing_task.cancel()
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
