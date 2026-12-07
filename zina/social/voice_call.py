"""نايا بالمكالمة الصوتية (المرحلة 6).

- تدخل بس لما أحد يطلب: «نايا تعالي المكالمة» (أو ادخلي/خشي/انضمي... + المكالمة/الكول).
- قبل ما تسمع أي شي تعلن بالقروب إنها دخلت وتسمع (سماع معلن بس).
- تسمع وتحول الكلام لنص، وترد بصوتها بس على اللي يبدأ كلامه باسمها («نايا ...»).
  باقي الكلام ما يتخزن ولا ينرسل لأي ذكاء — بس يتحول نص عشان تعرف إذا نادوها.
- ما تدخل والأغاني شغالة، ولو اشتغلت أغاني وهي داخل تطلع على طول (الصوت للموسيقى).
- تطلع لحالها لو محد ناداها SOCIAL_CALL_IDLE_MINUTES دقايق (افتراضي 5)، أو «نايا اطلعي من المكالمة».
- حسابها هي (PyTgCalls مستقل على حساب نايا) — أبداً مو حساب مساعد الموسيقى.
SOCIAL_VOICE_CALLS=0 يوقف المكالمات بس (البصمات تبقى).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import time
from array import array
from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace

from zina.social import config, service, settings, voice

log = logging.getLogger("zina.social.voice_call")

SAMPLE_RATE = 24000                # AudioQuality.LOW = 24kHz mono
BYTES_PER_SECOND = SAMPLE_RATE * 2
LEVEL_THRESHOLD = 450
SILENCE_GAP = 0.9
MAX_SEGMENT = 10.0
MIN_SPEECH = 0.5
MAX_PENDING = 6
MAX_STT_PER_MINUTE = 12            # لكل مكالمة
WATCH_EVERY = 2.0                  # كل كم ثانية نشيك على الأغاني والسكوت
CHECK_CALL_EVERY = 10.0
REJOIN_GAP = 60.0                  # بعد ما تطلع، ما ترجع قبل دقيقة
DEFAULT_IDLE_MINUTES = 5

CALLS = None                       # PyTgCalls على حساب نايا (ينسوى أول مرة تحتاجه)
SESSIONS: dict[int, "Session"] = {}
_LEFT_AT: dict[int, float] = {}
_USERS: dict[int, object] = {}
_START_LOCK = asyncio.Lock()


@dataclass
class Segment:
    started: float
    last_voice: float
    data: bytearray = field(default_factory=bytearray)
    voiced_bytes: int = 0


@dataclass
class Session:
    chat_id: int
    joined_at: float
    last_addressed: float
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=MAX_PENDING))
    buffers: dict[int, Segment] = field(default_factory=dict)
    ssrc_users: dict[int, int] = field(default_factory=dict)
    ssrc_refreshed: float = float("-inf")
    stt_times: deque = field(default_factory=deque)
    speaking: bool = False
    ended: asyncio.Event | None = None
    tasks: list[asyncio.Task] = field(default_factory=list)


def enabled() -> bool:
    return voice.enabled() and (os.getenv("SOCIAL_VOICE_CALLS") or "1").strip().lower() not in {
        "0", "false", "no", "off"}


def idle_seconds() -> float:
    try:
        return max(1.0, float(os.getenv("SOCIAL_CALL_IDLE_MINUTES") or DEFAULT_IDLE_MINUTES)) * 60
    except ValueError:
        return DEFAULT_IDLE_MINUTES * 60.0


def music_playing(chat_id: int) -> bool:
    """فيه أغنية شغالة بالقروب؟ (نقرا حالة الموسيقى بس، ما نغير فيها شي)."""
    try:
        from zina.music import engine

        state = engine.STATES.get(chat_id)
        return bool(state and state.current)
    except Exception:  # noqa: BLE001
        return False


def status_text() -> str:
    if not enabled():
        return "المكالمات: موقفة"
    return f"بالمكالمة الحين: {len(SESSIONS)}" if SESSIONS else "المكالمات: جاهزة لما ينادونها"


# ═══════════════════════════ الأوامر ═══════════════════════════
_CALL_WORD = re.compile(r"(مكالم[ةه]|كول|اتصال|صوتي[ةه]|الروم|الفويس\s*شات)")
_JOIN = re.compile(r"(تعال[يى]|ادخل[يى]|خش[يى]|انضم[يى]|اطلع[يى]\s*(?:على|ع|لل|ل)|اركب[يى]|نزل[يى])")
_LEAVE = re.compile(r"(اطلع[يى]\s*من|اخرج[يى]|غادر[يى]|انقلع[يى]|سكر[يى]|اقفل[يى]|روح[يى]\s*من|طلع[يى]\s*من|"
                    r"اتركي)")
_LEAVE_SHORT = {"اطلعي", "اخرجي", "روحي", "باي", "مع السلامة", "يلا باي", "اطلعي يلا"}


def _without_name(text: str) -> str:
    from zina.social import addressing

    text = (text or "").strip()
    match = addressing._name_pattern().match(text)
    return text[match.end():].strip(" ،,:.!؟") if match else text


def command_of(chat_id: int, text: str) -> str:
    """«join» / «leave» / "" — بعد ما نشيل اسمها من أول الكلام."""
    rest = _without_name(text)
    if not rest:
        return ""
    has_call = bool(_CALL_WORD.search(rest))
    if (_LEAVE.search(rest) and (has_call or chat_id in SESSIONS)) or \
            (chat_id in SESSIONS and rest.strip(" .!") in _LEAVE_SHORT):
        return "leave"
    if has_call and _JOIN.search(rest):
        return "join"
    return ""


async def handle_command(message) -> bool:
    """ينادى من «الكلام الموجّه لنايا». True لو كان أمر مكالمة (وانرد عليه)."""
    chat_id = message.chat.id
    command = command_of(chat_id, message.text or "")
    if not command:
        return False
    if command == "leave":
        if chat_id not in SESSIONS:
            await service.send(chat_id, "أصلاً مو بالمكالمة 🙄", reply_to=message.message_id)
            return True
        await leave(chat_id, note="طيب طلعت 👋 ناديني إذا بغيتوني.")
        return True
    reason = await join(chat_id)
    if reason:
        await service.send(chat_id, reason, reply_to=message.message_id)
    return True


# ═══════════════════════════ الدخول والطلوع ═══════════════════════════
async def _ensure_calls():
    """PyTgCalls مستقل على حساب نايا (مو المساعد). ينسوى مرة وحدة."""
    global CALLS
    if CALLS is not None:
        return CALLS
    async with _START_LOCK:
        if CALLS is not None:
            return CALLS
        from pytgcalls import PyTgCalls
        from pytgcalls import filters as call_filters
        from pytgcalls.types import Device, Direction, StreamEnded

        calls = PyTgCalls(service.CLIENT)
        calls.on_update(call_filters.stream_frame(Direction.INCOMING, Device.MICROPHONE))(on_frames)
        calls.on_update(call_filters.stream_end(StreamEnded.Type.AUDIO))(on_stream_end)
        await calls.start()
        CALLS = calls
        log.info("🎙 مكالمات نايا جاهزة (على حسابها هي)")
        return CALLS


async def _has_call(chat_id: int) -> bool:
    """فيه مكالمة صوتية مفتوحة بالقروب؟ (بحساب نايا)."""
    from pyrogram.raw import functions, types

    client = service.CLIENT
    peer = await client.resolve_peer(chat_id)
    if isinstance(peer, types.InputPeerChannel):
        full = await client.invoke(functions.channels.GetFullChannel(
            channel=types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)))
    else:
        full = await client.invoke(functions.messages.GetFullChat(chat_id=peer.chat_id))
    return bool(getattr(full.full_chat, "call", None))


def announce_text() -> str:
    minutes = round(idle_seconds() / 60)
    return (f"🎙️ دخلت المكالمة وأسمعكم الحين — اللي يبيني يبدأ كلامه باسمي «{config.name()}» وأرد عليه بصوتي.\n"
            f"أطلع لحالي لو محد ناداني {minutes} دقايق، أو لما تشتغل الأغاني.")


async def join(chat_id: int) -> str:
    """تدخل وتبدأ تسمع (بعد الإعلان). ترجّع "" لو تمام، وإلا جملة توضح ليش لا."""
    if not enabled():
        return "المكالمات موقفة عندي حالياً 🤏"
    if not service.READY or not settings.is_enabled_cached(chat_id):
        return ""
    if chat_id in SESSIONS:
        return "أنا معكم بالمكالمة أصلاً 🙄"
    if music_playing(chat_id):
        return "فيه أغاني شغالة 🎶 أدخل بعد ما تخلص."
    if not voice.stt_ready():
        return "ما أقدر أسمع بالمكالمة الحين (ناقص مفتاح تحويل الصوت) 😑"
    if time.monotonic() - _LEFT_AT.get(chat_id, float("-inf")) < REJOIN_GAP:
        return "توني طالعة، اصبروا دقيقة 🥱"
    try:
        if not await _has_call(chat_id):
            return "ما فيه مكالمة مفتوحة، افتحوها وناديني 🌚"
        calls = await _ensure_calls()
    except Exception as exc:  # noqa: BLE001
        log.warning("🎙 نايا ما قدرت تجهز المكالمة في %s: %s", chat_id, exc)
        return "ما قدرت أدخل المكالمة الحين 😑"
    # الإعلان أول — وبعده تبدأ تسمع
    if not await service.send(chat_id, announce_text()):
        return ""
    now = time.monotonic()
    session = SESSIONS[chat_id] = Session(chat_id=chat_id, joined_at=now, last_addressed=now)
    try:
        from pytgcalls.types import AudioQuality, GroupCallConfig, RecordStream

        await calls.record(chat_id, RecordStream(audio=True, audio_parameters=AudioQuality.LOW),
                           GroupCallConfig(auto_start=False))
    except Exception as exc:  # noqa: BLE001
        SESSIONS.pop(chat_id, None)
        log.warning("🎙 نايا ما قدرت تدخل مكالمة %s: %s", chat_id, exc)
        await service.send(chat_id, "ما قدرت أدخل المكالمة 😑 (لو المكالمة للمشرفين بس، ارفعوني مشرف بصلاحية "
                                    "«إدارة المكالمات»)")
        return ""
    session.tasks = [asyncio.create_task(_watch(session), name=f"naya-call-watch-{chat_id}"),
                     asyncio.create_task(_worker(session), name=f"naya-call-worker-{chat_id}")]
    log.info("🎙 نايا دخلت مكالمة %s", chat_id)
    return ""


async def leave(chat_id: int, note: str = "") -> None:
    session = SESSIONS.pop(chat_id, None)
    if session is None:
        return
    _LEFT_AT[chat_id] = time.monotonic()
    current = asyncio.current_task()
    for task in session.tasks:
        if task is not current:
            task.cancel()
    if session.ended is not None:
        session.ended.set()
    if CALLS is not None:
        try:
            await CALLS.leave_call(chat_id)
        except Exception as exc:  # noqa: BLE001
            log.debug("naya leave call %s: %s", chat_id, exc)
    if note:
        await service.send(chat_id, note)
    log.info("🎙 نايا طلعت من مكالمة %s", chat_id)


async def stop_all() -> None:
    global CALLS
    for chat_id in list(SESSIONS):
        await leave(chat_id)
    CALLS = None


async def _still_in_call(chat_id: int) -> bool:
    try:
        return chat_id in await CALLS.group_calls
    except Exception:  # noqa: BLE001
        return True


async def _watch(session: Session) -> None:
    """الأغاني اشتغلت؟ محد ناداها من زمان؟ انقطعت المكالمة؟ ← تطلع."""
    chat_id = session.chat_id
    last_check = time.monotonic()
    while chat_id in SESSIONS:
        await asyncio.sleep(WATCH_EVERY)
        now = time.monotonic()
        if music_playing(chat_id):
            await leave(chat_id, note="طلعت من المكالمة عشان الأغاني 🎶")
            return
        if not service.READY or not settings.is_enabled_cached(chat_id):
            await leave(chat_id)
            return
        if not session.speaking and now - session.last_addressed >= idle_seconds():
            await leave(chat_id, note="محد ناداني فطلعت من المكالمة 👋 ناديني إذا بغيتوني.")
            return
        flush_stale(session, now)
        if now - last_check >= CHECK_CALL_EVERY:
            last_check = now
            if not await _still_in_call(chat_id):
                await leave(chat_id)
                return


# ═══════════════════════════ السماع ═══════════════════════════
def frame_level(frame: bytes) -> int:
    usable = len(frame) - (len(frame) % 2)
    if usable <= 0:
        return 0
    samples = array("h")
    samples.frombytes(frame[:usable])
    picked = samples[::4]
    return sum(abs(x) for x in picked) // len(picked) if picked else 0


def feed_frame(session: Session, ssrc: int, frame: bytes, now: float) -> None:
    ssrc &= 0xFFFFFFFF
    loud = frame_level(frame) >= LEVEL_THRESHOLD
    seg = session.buffers.get(ssrc)
    if seg is None:
        if not loud:
            return
        seg = session.buffers[ssrc] = Segment(started=now, last_voice=now)
    seg.data += frame
    if loud:
        seg.last_voice = now
        seg.voiced_bytes += len(frame)
    if now - seg.started >= MAX_SEGMENT or (not loud and now - seg.last_voice >= SILENCE_GAP):
        flush(session, ssrc)


def flush(session: Session, ssrc: int) -> None:
    seg = session.buffers.pop(ssrc, None)
    if not seg or seg.voiced_bytes < MIN_SPEECH * BYTES_PER_SECOND:
        return
    try:
        session.queue.put_nowait((ssrc, bytes(seg.data)))
    except asyncio.QueueFull:
        log.debug("naya call queue full in %s", session.chat_id)


def flush_stale(session: Session, now: float) -> None:
    for ssrc, seg in list(session.buffers.items()):
        if now - seg.last_voice >= SILENCE_GAP:
            flush(session, ssrc)


async def on_frames(_, update) -> None:
    session = SESSIONS.get(update.chat_id)
    if session is None:
        return
    now = time.monotonic()
    for frame in update.frames:
        try:
            feed_frame(session, frame.ssrc, frame.frame, now)
        except Exception:  # noqa: BLE001
            log.debug("naya bad frame", exc_info=True)


async def on_stream_end(_, update) -> None:
    session = SESSIONS.get(update.chat_id)
    if session is not None and session.ended is not None:
        session.ended.set()


def addressed_text(text: str) -> str:
    """لو الكلام يبدأ باسمها (بأول كلمتين: «نايا ...» / «يا نايا» / «هلا نايا») يرجّع الكلام، وإلا "". Whisper يكتبها نايا/نايه/ناية."""
    words = re.sub(r"[^\w\s]", " ", text or "").split()
    variants = set(voice.name_variants())
    for word in words[:2]:
        bare = word[2:] if word.startswith("يا") and word[2:] in variants else word
        if bare in variants:
            return " ".join((text or "").split())
    return ""


def _stt_allowed(session: Session, now: float) -> bool:
    while session.stt_times and now - session.stt_times[0] > 60:
        session.stt_times.popleft()
    if len(session.stt_times) >= MAX_STT_PER_MINUTE:
        return False
    session.stt_times.append(now)
    return True


async def user_for_ssrc(session: Session, ssrc: int):
    """مين تكلم (من رقم صوته بالمكالمة) ← حساب تلجرام."""
    user_id = session.ssrc_users.get(ssrc)
    now = time.monotonic()
    if user_id is None and now - session.ssrc_refreshed >= 2:
        session.ssrc_refreshed = now
        try:
            participants = await CALLS.get_participants(session.chat_id)
            session.ssrc_users = {p.source & 0xFFFFFFFF: p.user_id for p in participants if p.source}
        except Exception as exc:  # noqa: BLE001
            log.debug("naya participants: %s", exc)
        user_id = session.ssrc_users.get(ssrc)
    if not user_id:
        return SimpleNamespace(id=0, first_name="", last_name=None, username=None, is_bot=False)
    if user_id not in _USERS:
        try:
            _USERS[user_id] = await service.CLIENT.get_users(user_id)
        except Exception:  # noqa: BLE001
            return SimpleNamespace(id=user_id, first_name="", last_name=None, username=None, is_bot=False)
    return _USERS[user_id]


class CallMessage:
    """كلام انقال بالمكالمة بشكل «رسالة» عشان مسار الرد العادي يشتغل عليه."""

    def __init__(self, chat_id: int, user, text: str):
        self.chat = SimpleNamespace(id=chat_id, type="supergroup")
        self.from_user = user
        self.text = text
        self.caption = None
        self.message_id = 0
        self.reply_to_message = None
        self.entities = None
        self.voice = None


async def _worker(session: Session) -> None:
    from zina.social import talk
    from zina.social.tts import pcm_to_wav

    while session.chat_id in SESSIONS:
        ssrc, pcm = await session.queue.get()
        if session.speaking or not _stt_allowed(session, time.monotonic()):
            continue
        try:
            text = await voice.transcribe(pcm_to_wav(pcm, SAMPLE_RATE))
            said = addressed_text(text)
            if not said:
                continue                       # كلام مو لها: ما يتخزن ولا يروح لأي ذكاء
            session.last_addressed = time.monotonic()
            user = await user_for_ssrc(session, ssrc)
            if getattr(user, "id", 0) == service.ME_ID:
                continue
            await talk.reply(CallMessage(session.chat_id, user, said), voice="call")
            session.last_addressed = time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("🎙 نايا ما قدرت ترد بالمكالمة")


# ═══════════════════════════ الكلام ═══════════════════════════
async def speak(chat_id: int, text: str) -> bool:
    """تقول الرد بصوتها داخل المكالمة. False لو ما زبط (والرد ينكتب بداله)."""
    session = SESSIONS.get(chat_id)
    if session is None or CALLS is None or music_playing(chat_id):
        return False
    speech = await voice.speech_for(text)
    if speech is None or chat_id not in SESSIONS:
        return False
    wav, seconds = speech
    path = ""
    try:
        from pytgcalls.types import AudioQuality, GroupCallConfig, MediaStream

        handle, path = tempfile.mkstemp(prefix="naya_", suffix=".wav")
        with os.fdopen(handle, "wb") as out:
            out.write(wav)
        session.ended = asyncio.Event()
        session.speaking = True
        await CALLS.play(chat_id, MediaStream(path, audio_parameters=AudioQuality.MEDIUM,
                                              video_flags=MediaStream.Flags.IGNORE),
                         GroupCallConfig(auto_start=False))
        try:
            await asyncio.wait_for(session.ended.wait(), timeout=seconds + 6)
        except asyncio.TimeoutError:
            pass
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("🎙 نايا ما قدرت تتكلم بمكالمة %s: %s", chat_id, exc)
        return False
    finally:
        session.speaking = False
        session.ended = None
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
