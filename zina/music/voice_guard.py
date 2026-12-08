"""مراقبة السب داخل المكالمات الصوتية.

يشتغل بس بالقروبات اللي كتب فيها المشرف «تفعيل سب المكالمات» (call_swear_monitor):
⚠️ من مراجعة المرحلة 6: السماع صار على حساب نايا بس (zina/social/voice_call.py) — حساب المساعد
ما عاد يدخل المكالمات ولا يسمع (start() ما يشغّل السماع). هذا الملف باقي فيه: الإعداد (ENABLED_CHATS)
والعقوبة (punish) وأمر التفعيل/التعطيل (on_toggle) — ونايا تستخدمهم.
الطريقة القديمة (للتوثيق):
1. حساب المساعد يدخل أي مكالمة صوتية مفتوحة بالقروب (بدون صوت) ويسمع.
2. صوت كل متكلم ينقسم لمقاطع (لما يسكت أو كل 12 ثانية).
3. المقطع يتحوّل لنص عن طريق Groq (Whisper) بمفاتيح Groq (zina/ai_pool.py).
4. النص يتفحص بقائمة السب (zina/profanity.py — نفس قائمة قفل السب بالشات).
5. اللي سب: ينكتم بالمكالمة، ويتعاقب بعقوبة الحماية حق زينا (كتم ساعة أو طرد)،
   والمشرفين وأصحاب الرتب مستثنين.

كل شي هنا محمي بـ try: أي مشكلة توقف المراقبة بس، وما تأثر على زينا أو الأغاني.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import time
import wave
from array import array
from collections import deque
from dataclasses import dataclass, field

from zina import ai_pool
from zina.music import engine as E
from zina.profanity import find_insult

log = logging.getLogger("zina.music.guard")

FEATURE = "call_swear_monitor"
SAMPLE_RATE = 24000            # AudioQuality.LOW = 24kHz mono
BYTES_PER_SECOND = SAMPLE_RATE * 2
LEVEL_THRESHOLD = int(os.getenv("CALL_VOICE_THRESHOLD") or 450)   # مستوى الصوت اللي يعتبر كلام
SILENCE_GAP = 0.9              # ثواني سكوت تقفل المقطع
MAX_SEGMENT = 12.0             # أطول مقطع
MIN_SPEECH = 0.6               # أقل كلام فعلي يستاهل يتحول لنص
MAX_PENDING = 12               # مقاطع بالانتظار (الزايد ينرمى عشان ما نتأخر)
# حد Groq المجاني لكل حساب ولكل نموذج Whisper: 20 بالدقيقة و2000 باليوم.
# مع أكثر من مفتاح (من حسابات مختلفة) الحد يتضاعف؛ ولو مفتاح خلص، ai_pool ينتقل للي بعده.
_STT_SLOTS = max(1, len(ai_pool.POOL.providers)) * max(1, len(ai_pool.POOL.stt_models))
MAX_PER_MINUTE = 18 * _STT_SLOTS
MAX_PER_DAY = 1900 * _STT_SLOTS
PUNISH_COOLDOWN = 60.0
MONITOR_EVERY = 15.0

ACTIVE = False
ENABLED_CHATS: set[int] = set()
LISTENING: set[int] = set()
ANNOUNCED: set[int] = set()
SSRC_USERS: dict[int, dict[int, int]] = {}
SSRC_REFRESHED: dict[int, float] = {}
LAST_PUNISH: dict[tuple[int, int], float] = {}
_QUEUE: asyncio.Queue | None = None
_TASKS: list[asyncio.Task] = []
_CALL_TIMES: deque = deque()
_DAY = {"day": "", "count": 0}


@dataclass
class Segment:
    started: float
    last_voice: float
    data: bytearray = field(default_factory=bytearray)
    voiced_bytes: int = 0


BUFFERS: dict[tuple[int, int], Segment] = {}


# ═══════════════════════════ الصوت ═══════════════════════════
def frame_level(frame: bytes) -> int:
    """متوسط ارتفاع الصوت لـ PCM 16-bit (نأخذ عينة من كل 4 عشان السرعة)."""
    usable = len(frame) - (len(frame) % 2)
    if usable <= 0:
        return 0
    samples = array("h")
    samples.frombytes(frame[:usable])
    picked = samples[::4]
    if not picked:
        return 0
    return sum(abs(x) for x in picked) // len(picked)


def to_wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return out.getvalue()


def feed_frame(chat_id: int, ssrc: int, frame: bytes, now: float) -> None:
    key = (chat_id, ssrc & 0xFFFFFFFF)
    loud = frame_level(frame) >= LEVEL_THRESHOLD
    seg = BUFFERS.get(key)
    if seg is None:
        if not loud:
            return
        seg = BUFFERS[key] = Segment(started=now, last_voice=now)
    seg.data += frame
    if loud:
        seg.last_voice = now
        seg.voiced_bytes += len(frame)
    if now - seg.started >= MAX_SEGMENT or (not loud and now - seg.last_voice >= SILENCE_GAP):
        flush(key)


def flush(key: tuple[int, int]) -> None:
    seg = BUFFERS.pop(key, None)
    if not seg or seg.voiced_bytes < MIN_SPEECH * BYTES_PER_SECOND:
        return
    if _QUEUE is None:
        return
    try:
        _QUEUE.put_nowait((key[0], key[1], bytes(seg.data)))
    except asyncio.QueueFull:
        log.debug("guard queue full — dropped a segment in %s", key[0])


def flush_stale(now: float) -> None:
    """المتكلم سكت وتلجرام وقف يرسل له صوت: نقفل مقطعه."""
    for key, seg in list(BUFFERS.items()):
        if now - seg.last_voice >= SILENCE_GAP:
            flush(key)


async def on_frames(_, update) -> None:
    chat_id = update.chat_id
    if chat_id not in LISTENING:
        return
    now = time.monotonic()
    for frame in update.frames:
        try:
            feed_frame(chat_id, frame.ssrc, frame.frame, now)
        except Exception:  # noqa: BLE001
            log.debug("bad frame", exc_info=True)


# ═══════════════════════════ تحويل الصوت لنص ═══════════════════════════
async def _rate_limit() -> bool:
    """يرجّع False إذا خلصنا حد اليوم."""
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if _DAY["day"] != today:
        _DAY.update(day=today, count=0)
    if _DAY["count"] >= MAX_PER_DAY:
        return False
    while True:
        now = time.monotonic()
        while _CALL_TIMES and now - _CALL_TIMES[0] > 60:
            _CALL_TIMES.popleft()
        if len(_CALL_TIMES) < MAX_PER_MINUTE:
            break
        await asyncio.sleep(60 - (now - _CALL_TIMES[0]) + 0.1)
    _CALL_TIMES.append(time.monotonic())
    _DAY["count"] += 1
    return True


async def transcribe(pcm: bytes) -> str:
    if not await _rate_limit():
        if _DAY["count"] == MAX_PER_DAY:
            _DAY["count"] += 1
            log.warning("🎙 خلص حد Groq اليومي لتحويل الصوت — مراقبة سب المكالمات بترجع بكرة")
        return ""
    return await ai_pool.POOL.transcribe(
        to_wav(pcm), language="ar", response_format="json", temperature=0,
    )


async def worker() -> None:
    while True:
        chat_id, ssrc, pcm = await _QUEUE.get()
        try:
            if chat_id not in LISTENING:
                continue
            text = await transcribe(pcm)
            if not text:
                continue
            word = find_insult(text)
            if not word:
                continue
            user_id = await user_for_ssrc(chat_id, ssrc)
            if user_id:
                log.info("🎙 سب بالمكالمة %s من %s", chat_id, user_id)
                await punish(chat_id, user_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            if isinstance(exc, ai_pool.AIUnavailable):
                log.warning("🎙 كل مفاتيح تحويل الصوت وصلت الحد — نوقف دقيقة")
                await asyncio.sleep(60)
            else:
                log.warning("🎙 فشل تحويل الصوت: %s", text[:200])
        finally:
            _QUEUE.task_done()


# ═══════════════════════════ المتكلم والعقوبة ═══════════════════════════
async def user_for_ssrc(chat_id: int, ssrc: int) -> int | None:
    users = SSRC_USERS.setdefault(chat_id, {})
    if ssrc in users:
        return users[ssrc]
    now = time.monotonic()
    if now - SSRC_REFRESHED.get(chat_id, float("-inf")) < 2:
        return None
    SSRC_REFRESHED[chat_id] = now
    try:
        participants = await E.CALLS.get_participants(chat_id)
    except Exception as exc:  # noqa: BLE001
        log.debug("get_participants: %s", exc)
        return None
    users.clear()
    for participant in participants:
        if participant.source:
            users[participant.source & 0xFFFFFFFF] = participant.user_id
    return users.get(ssrc)


async def _input_call(chat_id: int, client=None):
    """يرجّع InputGroupCall إذا فيه مكالمة صوتية مفتوحة بالقروب، وإلا None."""
    from pyrogram.raw import functions, types

    client = client or E.ASSISTANT
    peer = await client.resolve_peer(chat_id)
    if isinstance(peer, types.InputPeerChannel):
        full = await client.invoke(functions.channels.GetFullChannel(
            channel=types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)))
    else:
        full = await client.invoke(functions.messages.GetFullChat(chat_id=peer.chat_id))
    return getattr(full.full_chat, "call", None)


def _naya_client():
    """حساب نايا لو شغال (هي اللي بالمكالمة وتكتم)، وإلا None."""
    try:
        from zina.social import service

        return service.CLIENT if service.READY and service.CLIENT is not None else None
    except Exception:  # noqa: BLE001
        return None


async def mute_in_call(chat_id: int, user_id: int) -> bool:
    """يكتمه بالمكالمة — بحساب نايا (اللي داخل المكالمة)، ولو ما زبط بحساب المساعد."""
    from pyrogram.raw import functions

    for client, who in ((_naya_client(), "نايا"), (E.ASSISTANT, "المساعد")):
        if client is None:
            continue
        try:
            call = await _input_call(chat_id, client)
            if not call:
                return False
            peer = await client.resolve_peer(user_id)
            await client.invoke(functions.phone.EditGroupCallParticipant(
                call=call, participant=peer, muted=True))
            return True
        except Exception as exc:  # noqa: BLE001
            log.info("🎙 ما قدرت أكتم %s بالمكالمة (%s يحتاج إدارة المكالمات): %s", user_id, who, exc)
    return False


async def punish(chat_id: int, user_id: int, where: str = "voice", deleted: bool = False) -> None:
    from zina.db import one
    from zina.protection import apply_protection_punishment
    from zina.roles import can_manage_group, has_bot_role

    if user_id <= 0 or user_id == E.ASSISTANT_ID or user_id == _naya_id():
        return
    key = (chat_id, user_id)
    now = time.monotonic()
    if now - LAST_PUNISH.get(key, float("-inf")) < PUNISH_COOLDOWN:  # -inf: يشتغل حتى لو السيرفر تو اشتغل
        return
    bot = E.BOT
    if await has_bot_role(chat_id, user_id) or await can_manage_group(bot, chat_id, user_id):
        log.info("🎙 %s سب (%s) بس ما يتعاقب: مشرف أو عنده رتبة بالبوت", user_id, where)
        return
    LAST_PUNISH[key] = now
    muted = await mute_in_call(chat_id, user_id)
    try:
        row = await one("SELECT punishment FROM protection_prefs WHERE chat_id=?", (chat_id,))
    except Exception:  # noqa: BLE001
        row = None
    kind = row[0] if row else "restrict"
    await apply_protection_punishment(bot, chat_id, user_id)
    name = str(user_id)
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        name = member.user.full_name or name
    except Exception:  # noqa: BLE001
        pass
    action = "وانطرد من القروب" if kind == "kick" else "وانكتم ساعة بالشات"
    in_call = "انكتم بالمكالمة " if muted else ""
    if where == "chat":
        removed = "انحذفت رسالته، " if deleted else ""
        await E.send(chat_id, f"🔇 {E.mention(user_id, name)} سبّ في دردشة المكالمة — {removed}{in_call}{action}.")
        return
    await E.send(chat_id, f"🔇 {E.mention(user_id, name)} سبّ في المكالمة — {in_call}{action}.")


# ═══════════════════════════ الدخول والخروج من المكالمات ═══════════════════════════
def _naya_id() -> int:
    try:
        from zina.social import service

        return service.ME_ID or -1
    except Exception:  # noqa: BLE001
        return -1


def keep_in_call(chat_id: int) -> bool:
    """الأغاني خلصت؟ لو المراقبة شغالة بهالقروب، المساعد يبقى بالمكالمة."""
    return ACTIVE and chat_id in LISTENING and chat_id in ENABLED_CHATS


def forget(chat_id: int) -> None:
    """المساعد طلع من المكالمة (أو انقطع): ننسى التسجيل عشان المراقب يرجّعه."""
    LISTENING.discard(chat_id)
    SSRC_USERS.pop(chat_id, None)
    for key in [k for k in BUFFERS if k[0] == chat_id]:
        BUFFERS.pop(key, None)


async def start_listening(chat_id: int) -> bool:
    from pytgcalls.exceptions import NoActiveGroupCall
    from pytgcalls.types import AudioQuality, GroupCallConfig, RecordStream

    try:
        await E.ensure_assistant(chat_id)
        await E.CALLS.record(
            chat_id,
            RecordStream(audio=True, audio_parameters=AudioQuality.LOW),
            GroupCallConfig(auto_start=False),
        )
    except NoActiveGroupCall:
        return False
    except E.MusicError as exc:
        log.info("🎙 مراقبة %s: %s", chat_id, exc)
        return False
    except Exception as exc:  # noqa: BLE001
        log.warning("🎙 ما قدرت أبدأ المراقبة في %s: %s", chat_id, exc)
        return False
    LISTENING.add(chat_id)
    if chat_id not in ANNOUNCED:
        ANNOUNCED.add(chat_id)
        await E.send(chat_id, "🎙 مراقبة السب شغالة بهالمكالمة. خلّوا كلامكم زين 🤍")
    log.info("🎙 بدأت مراقبة السب في مكالمة %s", chat_id)
    return True


async def stop_listening(chat_id: int) -> None:
    was = chat_id in LISTENING
    forget(chat_id)
    ANNOUNCED.discard(chat_id)
    if not was or not E.CALLS:
        return
    st = E.STATES.get(chat_id)
    try:
        if st and st.current:
            await E.CALLS.record(chat_id, None)  # الأغاني شغالة: نوقف السمع بس
        else:
            await E.CALLS.leave_call(chat_id)
    except Exception as exc:  # noqa: BLE001
        log.debug("stop listening %s: %s", chat_id, exc)


async def has_active_call(chat_id: int) -> bool:
    try:
        return bool(await _input_call(chat_id))
    except Exception as exc:  # noqa: BLE001
        log.debug("check call %s: %s", chat_id, exc)
        return False


async def check_chat(chat_id: int) -> None:
    if not ACTIVE or chat_id not in ENABLED_CHATS:
        return
    try:
        in_call = chat_id in await E.CALLS.group_calls
    except Exception:  # noqa: BLE001
        in_call = False
    if chat_id in LISTENING and in_call:
        return
    if not in_call:
        forget(chat_id)
    if in_call or await has_active_call(chat_id):
        await start_listening(chat_id)
    else:
        ANNOUNCED.discard(chat_id)


async def refresh_enabled() -> None:
    from zina.db import all_rows

    try:
        rows = await all_rows("SELECT chat_id FROM feature_settings WHERE feature=? AND enabled=1", (FEATURE,))
    except Exception as exc:  # noqa: BLE001
        log.debug("refresh enabled: %s", exc)
        return
    ENABLED_CHATS.clear()
    ENABLED_CHATS.update(int(row[0]) for row in rows)


async def monitor_loop() -> None:
    while True:
        try:
            await refresh_enabled()
            for chat_id in list(LISTENING):
                if chat_id not in ENABLED_CHATS:
                    await stop_listening(chat_id)
            for chat_id in list(ENABLED_CHATS):
                await check_chat(chat_id)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("voice guard monitor")
        await asyncio.sleep(MONITOR_EVERY)


async def flusher_loop() -> None:
    while True:
        await asyncio.sleep(0.5)
        flush_stale(time.monotonic())


# ═══════════════════════════ ربطه مع زينا ═══════════════════════════
def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _TASKS.append(task)
    task.add_done_callback(lambda t: t in _TASKS and _TASKS.remove(t))


def _naya_calls():
    try:
        from zina.social import voice_call

        return voice_call
    except Exception:  # noqa: BLE001
        return None


def on_video_chat_started(chat_id: int) -> None:
    if ACTIVE:
        _spawn(_delayed_check(chat_id))
    calls = _naya_calls()
    if calls is not None and chat_id in ENABLED_CHATS:
        calls.on_call_started(chat_id)            # نايا تدخل تراقب (لو فيه أحد يتكلم)


async def _delayed_check(chat_id: int) -> None:
    await refresh_enabled()
    await asyncio.sleep(2)
    await check_chat(chat_id)


def on_video_chat_ended(chat_id: int) -> None:
    forget(chat_id)
    ANNOUNCED.discard(chat_id)
    calls = _naya_calls()
    if calls is not None:
        calls.on_call_ended(chat_id)


def on_toggle(chat_id: int, enabled: bool) -> str:
    """يرجّع ملاحظة تنضاف لرد أمر التفعيل/التعطيل."""
    try:
        from zina.music import call_chat_guard

        call_chat_guard.invalidate(chat_id)
    except Exception:  # noqa: BLE001
        pass
    calls = _naya_calls()
    if not enabled:
        ENABLED_CHATS.discard(chat_id)
        if ACTIVE:
            _spawn(stop_listening(chat_id))
        warning = calls.on_guard_toggle(chat_id, False) if calls is not None else ""
        return "نايا بتوقف مراقبة المكالمة، وتطلع منها لو كانت داخلة عشان المراقبة بس." + (
            f"\n{warning}" if warning else "")
    ENABLED_CHATS.add(chat_id)
    note = (
        "🎙 نايا (حسابها هي، مو حساب المساعد) بتدخل أي مكالمة صوتية تنفتح بهذا القروب وفيها أحد يتكلم، "
        "وتعلن إنها تسمع، وتحوّل الكلام لنص عن طريق Groq. اللي يسب ينكتم بالمكالمة وياخذ عقوبة الحماية "
        "(كتم ساعة أو طرد حسب إعدادكم). المشرفين وأصحاب الرتب مستثنين.\n"
        "• نايا لازم تكون مشرفة بصلاحية «إدارة المكالمات» عشان تكتم بالمكالمة (زينا يحاول يعطيها إياها)."
    )
    if calls is None:
        note += "\n⚠️ ما راح تشتغل الحين: مكالمات نايا مو متاحة."
    else:
        warning = calls.on_guard_toggle(chat_id, True)
        if warning:
            note += "\n" + warning
    return note


async def start() -> bool:
    """ينادى من start_music بعد ما يشتغل حساب المساعد.

    مراجعة المرحلة 6: المساعد ما عاد يسمع المكالمات — المراقبة صارت على حساب نايا بس.
    نقرا القروبات المفعّلة وبس (نايا تستخدمها). الطريقة القديمة تحت ترجع لو CALL_GUARD_ON_ASSISTANT=1.
    """
    global ACTIVE, _QUEUE
    await refresh_enabled()
    if (os.getenv("CALL_GUARD_ON_ASSISTANT") or "").strip() != "1":
        log.info("🎙 مراقبة سب المكالمات على حساب نايا — المساعد ما يسمع المكالمات")
        return False
    if not E.stt_ready():
        log.warning("🎙 مراقبة سب المكالمات متوقفة: ناقص GROQ_API_KEY")
        return False
    try:
        from pytgcalls import filters as call_filters
        from pytgcalls.types import Device, Direction

        E.CALLS.on_update(call_filters.stream_frame(Direction.INCOMING, Device.MICROPHONE))(on_frames)
    except Exception as exc:  # noqa: BLE001
        log.warning("🎙 مراقبة سب المكالمات متوقفة: %s", exc)
        return False
    _QUEUE = asyncio.Queue(maxsize=MAX_PENDING)
    E.KEEP_IN_CALL = keep_in_call
    E.CALL_RESET_HOOKS.append(forget)
    ACTIVE = True
    for coro in (monitor_loop(), flusher_loop(), worker(), worker()):
        _spawn(coro)
    log.info("🎙 مراقبة سب المكالمات جاهزة (للقروبات اللي فعّلتها)")
    return True


async def stop_all() -> None:
    global ACTIVE
    ACTIVE = False
    for task in list(_TASKS):
        task.cancel()
    for chat_id in list(LISTENING):
        forget(chat_id)
