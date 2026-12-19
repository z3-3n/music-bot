"""رد نايا لما أحد يكلمها (يبدأ باسمها / منشن / رد على رسالتها).

حدود عشان ما تزعج ولا تستهلك الذكاء:
- لكل عضو: رد واحد كل USER_GAP_SECONDS، ولو كتب أكثر من رسالة وهي ترد عليه ما تكرر.
- لكل قروب: حد بالساعة حسب مستوى النشاط (هادئ/متوسط/نشيط).
- لو الذكاء كله مو متاح: جملة اعتذار قصيرة كل ربع ساعة بالكثير، وبعدها تسكت.

تأخير بشري (مو رد آلي فوري):
1. «تقرأ» الرسالة: ثانيتين لأربع + وقت حسب طول الرسالة.
2. تظهر «نايا تكتب...» وتتجدد طول ما هي تكتب.
3. مدة الكتابة حسب طول ردها (سرعة كتابة جوال تقريباً)، والوقت اللي أخذه الذكاء ينحسب منها.
4. دايم تقتبس رسالة الشخص اللي ترد عليه (عشان يبان لمين الكلام).
5. لو أكثر من واحد كلمها بنفس الوقت: ترد بالترتيب، وتسرع (اثنين ← نص الوقت، ثلاثة ← الثلث).
SOCIAL_HUMAN_DELAY=0 يلغي التأخير.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import os
import random
import time

from zina.ai_pool import AIUnavailable
from zina.social import ai, context, group_memory, memory, persona, service, settings, style

log = logging.getLogger("zina.social.talk")

USER_GAP_SECONDS = 8.0
HOURLY_REPLIES = {"quiet": 12, "medium": 25, "active": 40}
CALL_HOURLY_REPLIES = 150          # ردودها بالمكالمة بالساعة (لكل قروب)
CALL_USER_GAP_SECONDS = 1.5
CALL_AI_TIMEOUT = 5.0               # بالمكالمة: مزود الذكاء ما رد خلال 5 ثواني ← اللي بعده (R51)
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
_CALL_HOURLY: dict[int, list[float]] = {}   # ردود المكالمة (حد مستقل)
CALL_TIMING: dict[str, float] = {}          # كم أخذ الذكاء بآخر رد بالمكالمة (للسجل)
_QUEUE: dict[int, list[int]] = {}          # الردود اللي تنتظر بكل قروب (بالترتيب)
_TICKETS = itertools.count(1)
_sleep = asyncio.sleep          # الاختبارات تبدّله

# ─── التأخير البشري ───
READ_BASE = (0.6, 1.0)          # ثواني قبل ما «تبدأ تكتب»
READ_PER_CHAR = 0.005           # قراءة الرسالة الطويلة تاخذ وقت أكثر شوي
READ_MAX = 1.5
REPLY_SECONDS = (4.0, 5.0)      # من وصول الرسالة لين ينرسل ردها: 4-5 ثواني («تكتب...» طول الوقت هذا)
TYPE_CHARS_PER_SECOND = (6.0, 9.0)   # كلامها هي من نفسها (تنشيط القروب/الفعاليات) — مو الردود
TYPE_MIN, TYPE_MAX = 1.2, 9.0
TYPING_REFRESH = 4.5            # «يكتب...» في تلجرام تختفي بعد ~5 ثواني


def human_delay_enabled() -> bool:
    return (os.getenv("SOCIAL_HUMAN_DELAY") or "1").strip().lower() not in {"0", "false", "no", "off"}


def read_delay(text: str, rng=random) -> float:
    return min(READ_MAX, rng.uniform(*READ_BASE) + len(text or "") * READ_PER_CHAR)


def typing_seconds(reply_text: str, rng=random) -> float:
    return max(TYPE_MIN, min(TYPE_MAX, len(reply_text) / rng.uniform(*TYPE_CHARS_PER_SECOND)))


def reply_seconds(rng=random) -> float:
    """كم ثانية من وصول رسالته لين ينرسل ردها (القراءة + الكتابة + وقت الذكاء كله داخلها)."""
    return rng.uniform(*REPLY_SECONDS)


async def _keep_typing(chat_id: int, action: str = "typing") -> None:
    """يجدد «يكتب...» (أو «يسجل صوت...») كل كم ثانية لين ينلغي."""
    while True:
        await asyncio.sleep(TYPING_REFRESH)
        await service.typing(chat_id, action) if action != "typing" else await service.typing(chat_id)


def _queue_size(chat_id: int) -> int:
    return len(_QUEUE.get(chat_id, ()))


def rush_factor(chat_id: int) -> float:
    """أكثر من واحد ينتظر ردها بنفس القروب؟ تسرع: اثنين ← نص الوقت، ثلاثة ← الثلث (أقل شي 0.3)."""
    waiting = _queue_size(chat_id)
    return 1.0 if waiting <= 1 else max(0.3, 1.0 / waiting)


async def _wait_turn(chat_id: int, ticket: int, max_wait: float = 20.0) -> None:
    """ترد بالترتيب اللي وصلت فيه الرسائل (مثل الإنسان): تنتظر لين اللي قبلها ينرسل."""
    waited = 0.0
    while waited < max_wait:
        queue = _QUEUE.get(chat_id) or [ticket]
        if min(queue) >= ticket:
            return
        await asyncio.sleep(0.1)
        waited += 0.1


def _group_allowance_ok(chat_id: int, level: str, now: float) -> bool:
    stamps = [t for t in _HOURLY.get(chat_id, []) if now - t < 3600]
    _HOURLY[chat_id] = stamps
    return len(stamps) < HOURLY_REPLIES.get(level, HOURLY_REPLIES["medium"])


def should_reply(chat_id: int, user_id: int, level: str, now: float | None = None, voice: str = "") -> bool:
    now = time.monotonic() if now is None else now
    key = (chat_id, user_id)
    if key in _BUSY:
        return False
    if voice != "call":
        from zina.social.events import core as events

        if events.quiet(chat_id):
            return False                            # R78: فيه فعالية شغالة ← نايا ما تحكي لين تخلص
    if voice == "call":
        # سوالف المكالمة: نادوها بنفسهم، فلها حد مستقل أكبر (ما ياخذ من حد ردود الكتابة بالقروب)
        if now - _LAST_USER.get(key, float("-inf")) < CALL_USER_GAP_SECONDS:
            return False
        stamps = [t for t in _CALL_HOURLY.get(chat_id, []) if now - t < 3600]
        _CALL_HOURLY[chat_id] = stamps
        return len(stamps) < CALL_HOURLY_REPLIES
    if now - _LAST_USER.get(key, float("-inf")) < USER_GAP_SECONDS:
        return False
    return _group_allowance_ok(chat_id, level, now)


def _reply_id(message) -> int | None:
    """رقم الرسالة اللي تقتبسها (كلام المكالمة ما له رسالة: رقمه سالب ← بدون اقتباس)."""
    message_id = getattr(message, "message_id", 0) or 0
    return message_id if message_id > 0 else None


def reset(chat_id: int) -> None:
    """«نايا ريستارت»: ننسى أي رد معلّق أو حد مؤقت بهالقروب (بدون ما نلمس الذاكرة)."""
    forget(chat_id)
    _CALL_HOURLY.pop(chat_id, None)
    _QUEUE.pop(chat_id, None)
    for key in [k for k in _BUSY if k[0] == chat_id]:
        _BUSY.discard(key)


TRANSCRIPT_LINES = 12
HISTORY_TURNS = 12                # من ذاكرة العضو (6 تبادلات) — يكفي ويوفّر التوكنات


async def _gender_hint(user, name: str) -> str:
    """صيغة المخاطبة بدون ما نعطي الذكاء الاسم المزخرف (عشان ما ينسخه)."""
    from zina.gender import get_gender

    try:
        gender = await get_gender(user.id)
    except Exception:  # noqa: BLE001
        gender = None
    if gender == "m":
        return "اللي يكلمك ولد (حدد بنفسه): خاطبيه بالمذكر."
    if gender == "f":
        return "اللي تكلمك بنت (حددت بنفسها): خاطبيها بالمؤنث."
    if name and name != context.NO_NAME:
        return (f"اسمه «{name}»: لو الاسم واضح إنه ولد أو بنت خاطبيه على كذا، "
                "وإلا استخدمي صيغة محايدة بدون ما تسألي.")
    return "استخدمي صيغة محايدة بدون ما تسألي عن جنسه."


async def _moods(chat_id: int) -> list[str]:
    try:
        rows = await memory.recent_moods(chat_id)
    except Exception:  # noqa: BLE001
        return []
    now = time.time()
    return [f"{name or context.NO_NAME} نرفزك {memory.ago(now - at)}: {reason}" for _uid, name, reason, at in rows]


async def build_messages(message, tone: str) -> list[dict]:
    chat_id, user = message.chat.id, message.from_user
    speaker = context.clean_name(user)
    text = context.clean_text(message.text or "")
    remember = settings.memory_on_cached(chat_id)
    try:
        past = await memory.history(chat_id, user.id) if remember else []
    except Exception:  # noqa: BLE001
        log.exception("🌸 قراءة ذاكرة العضو فشلت")
        past = []
    past = past[-HISTORY_TURNS:]
    remembered = {t for _role, t, _at in past}
    lines = [line for line in context.recent(chat_id, TRANSCRIPT_LINES + 6)
             if line.message_id != message.message_id and line.text not in remembered][-TRANSCRIPT_LINES:]
    while past and past[0][0] != "user":          # المحادثة لازم تبدأ برسالة العضو (بعض المزودين يشترطون)
        past = past[1:]
    system = persona.system_prompt(tone, moods=await _moods(chat_id) if remember else None,
                                   group_memory=await group_memory.summary_for_prompt(chat_id))
    if past:
        system += (f"\n\nالرسايل اللي قبل آخر رسالة هي سوالفك السابقة مع {speaker} "
                   f"(أقدمها {memory.ago(time.time() - past[0][2])}) — تذكريها وكمّلي عليها.")
    messages = [{"role": "system", "content": system}]
    for role, past_text, _at in past:
        messages.append({"role": "assistant" if role == "naya" else "user", "content": past_text})
    messages.append({"role": "user", "content": persona.user_prompt(
        context.transcript(lines), speaker, text,
        gender_note=await _gender_hint(user, speaker),
        tone_hint=style.TONE_HINTS.get(tone, ""),
        present=context.speakers(lines, exclude_user=user.id),
        length_hint=style.length_hint(text) if tone in {"normal", "joke", "warm"} and not style.wants_help(text) else "",
    )})
    return messages


MOOD_REASONS = {
    "rude": "غلط عليها وكلمها بكلام جارح",
    "firm": "كثّر الغزل وما احترم حدوده",
}


async def reply(message, voice: str = "") -> bool:
    """يولّد رد نايا ويرسله. يرجّع True لو انرسل شي.

    voice: "" = كتابة (العادي) | "note" = بصمة بصوتها (لما أحد يطلب) | "call" = تقوله داخل المكالمة.
    لو الصوت ما زبط، الرد ينرسل كتابة بداله.
    """
    chat_id, user_id = message.chat.id, message.from_user.id
    ticket = next(_TICKETS)                    # الدور يتحدد لحظة وصول الرسالة، قبل أي انتظار
    if voice != "call":                        # المكالمة ما تنتظر دور ردود الكتابة (لها طابورها)
        _QUEUE.setdefault(chat_id, []).append(ticket)
    key = (chat_id, user_id)
    typing_task: asyncio.Task | None = None
    human = human_delay_enabled() and voice != "call"          # بالمكالمة ترد على طول
    busy = False
    arrived = time.monotonic()
    try:
        group = await settings.get(chat_id)
        now = time.monotonic()
        if not should_reply(chat_id, user_id, group.activity_level, now, voice):
            return False
        _BUSY.add(key)
        busy = True
        _LAST_USER[key] = now
        tone = style.detect_tone(chat_id, user_id, message.text or "")
        speaker = context.clean_name(message.from_user)
        if tone in MOOD_REASONS and settings.memory_on_cached(chat_id):
            try:
                await memory.record_mood(chat_id, user_id, speaker if speaker != context.NO_NAME else "",
                                         MOOD_REASONS[tone])
            except Exception:  # noqa: BLE001
                log.exception("🌸 حفظ الموقف فشل")
        if human:
            await _sleep(read_delay(message.text or "") * rush_factor(chat_id))     # «تقرأ»
        action = "record" if voice == "note" else "typing"
        if voice != "call":
            if voice:
                await service.typing(chat_id, action)               # «نايا تسجل صوت...»
            else:
                await service.typing(chat_id)                       # «نايا تكتب...»
            typing_task = asyncio.create_task(_keep_typing(chat_id, action) if voice else _keep_typing(chat_id))
        started = time.monotonic()
        helping = style.wants_help(message.text or "")              # سؤال/طلب مساعدة ← جواب كامل (مش سوالف قصيرة)
        try:
            messages = await build_messages(message, tone)
            if voice:
                from zina.social import voice as voice_mod

                if voice == "call":
                    typed = bool(getattr(message, "typed", False))      # انكتب بدردشة المكالمة (مش بصوته)
                    messages[-1]["content"] += voice_mod.VOICE_HINT + (
                        voice_mod.TYPED_CALL_HINT if typed else voice_mod.CALL_HINT)
                    if helping:
                        messages[-1]["content"] += voice_mod.HELP_CALL_HINT
                else:                                               # بصمة: قصيرة، أو جواب كامل لو سؤال
                    messages[-1]["content"] += voice_mod.HELP_VOICE_HINT if helping else voice_mod.VOICE_HINT
            if voice == "call":                                     # صوته نفسه مع النص ومهلة أقصر
                raw = await ai.chat(messages, timeout=CALL_AI_TIMEOUT, audio=getattr(message, "audio", b"") or None,
                                  hedge_after=ai.CALL_HEDGE_AFTER, max_tokens=320 if helping else 220)
            elif helping:
                raw = await ai.chat(messages, max_tokens=style.HELP_MAX_TOKENS)
            else:
                raw = await ai.chat(messages)
        except AIUnavailable as exc:
            log.info("🌸 ذكاء نايا مو متاح: %s", exc)
            return await _fallback(chat_id, _reply_id(message))
        except Exception:  # noqa: BLE001
            log.exception("🌸 خطأ بذكاء نايا")
            return await _fallback(chat_id, _reply_id(message))
        raw_name = getattr(message.from_user, "first_name", "") or ""
        plain = speaker if speaker != context.NO_NAME else ""
        limits = {}
        if helping and voice != "call":
            limits = ({"max_chars": 600, "max_lines": 6} if voice else
                      {"max_chars": style.HELP_MAX_CHARS, "max_lines": style.HELP_MAX_LINES})
        text = style.clean_reply(raw, tone=tone, previous=context.naya_recent_texts(chat_id),
                                 names=[raw_name, plain], plain=plain, **limits)
        if not text:
            return False
        if human:
            left = reply_seconds() * rush_factor(chat_id) - (time.monotonic() - arrived)
            if left > 0:
                await _sleep(left)                                  # «تكمل كتابة»
        if not settings.is_enabled_cached(chat_id):                 # انطفت وهي تكتب
            return False
        if voice != "call":
            await _wait_turn(chat_id, ticket)                       # بالترتيب
        else:
            CALL_TIMING["ai"] = time.monotonic() - started
        typed = voice == "call" and bool(getattr(message, "typed", False))
        sent = (await _send_voice(chat_id, text, _reply_id(message) or 0, voice, typed=True) if typed else
                await _send_voice(chat_id, text, _reply_id(message) or 0, voice) if voice else None)
        if not sent and voice == "call" and not typed and await _call_voice_only(chat_id):
            return False                                            # «ردي صوت»: كلامه بالصوت ← ردها بالصوت بس، مو كتابة
        if not sent:
            sent = await service.send(chat_id, text, reply_to=_reply_id(message))   # دايم تقتبس رسالته
        if sent:
            (_CALL_HOURLY if voice == "call" else _HOURLY).setdefault(chat_id, []).append(time.monotonic())
            if voice != "call":
                from zina.social import conversation

                conversation.start(chat_id, user_id)               # R70: السالفة معه شغالة
            if not settings.memory_on_cached(chat_id):
                return True
            try:
                await memory.add_exchange(chat_id, user_id, message.text or "", text)
            except Exception:  # noqa: BLE001
                log.exception("🌸 حفظ ذاكرة المحادثة فشل")
        return bool(sent)
    finally:
        if typing_task is not None:
            typing_task.cancel()
        if busy:
            _BUSY.discard(key)
        queue = _QUEUE.get(chat_id)
        if queue and ticket in queue:
            queue.remove(ticket)
            if not queue:
                _QUEUE.pop(chat_id, None)


async def _call_voice_only(chat_id: int) -> bool:
    try:
        from zina.social import voice_call

        return await voice_call.voice_only(chat_id)
    except Exception:  # noqa: BLE001
        return False


async def _send_voice(chat_id: int, text: str, reply_to: int, voice: str, typed: bool = False):
    """بصمة أو كلام بالمكالمة. None/False لو ما زبط (ونرسله كتابة)."""
    try:
        if voice == "call":
            from zina.social import voice_call

            if typed:                                              # من دردشة المكالمة
                return await voice_call.deliver(chat_id, text, typed=True)
            return await voice_call.deliver(chat_id, text)       # صوت أو كتابة (حسب «نايا ردي ...»)
        from zina.social import voice as voice_mod

        return await voice_mod.send_voice_reply(chat_id, text, reply_to=reply_to or None)
    except Exception:  # noqa: BLE001
        log.exception("🎙 رد نايا الصوتي فشل")
        return None


async def _fallback(chat_id: int, reply_to: int | None) -> bool:
    now = time.monotonic()
    if now - _LAST_FALLBACK.get(chat_id, float("-inf")) < FALLBACK_GAP_SECONDS:
        return False
    _LAST_FALLBACK[chat_id] = now
    return bool(await service.send(chat_id, random.choice(FALLBACK_LINES), reply_to=reply_to))


def spawn_reply(message, voice: str = "") -> None:
    """يشتغل بالخلفية عشان زينا يكمل استقبال الرسائل بدون انتظار الذكاء."""
    async def runner():
        try:
            await reply(message, voice) if voice else await reply(message)
        except Exception:  # noqa: BLE001
            log.exception("🌸 رد نايا فشل")

    task = asyncio.create_task(runner())
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


def forget(chat_id: int) -> None:
    from zina.social import conversation

    conversation.forget(chat_id)
    for store in (_LAST_USER,):
        for key in [k for k in store if k[0] == chat_id]:
            store.pop(key, None)
    _HOURLY.pop(chat_id, None)
    _LAST_FALLBACK.pop(chat_id, None)
