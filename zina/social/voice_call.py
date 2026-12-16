"""نايا بالمكالمة الصوتية (المرحلة 6) — على حسابها هي (PyTgCalls مستقل)، أبداً مو حساب مساعد الموسيقى.

متى تدخل؟
- لما أحد يطلب: «نايا تعالي المكالمة» (ادخلي/خشي/انضمي... + المكالمة/الكول).
- أو لحالها لو «تفعيل سب المكالمات» مفعّل بالقروب وفيه مكالمة فيها أحد يتكلم (مراقبة السب صارت لها بس).
- قبل ما تسمع أي شي تعلن بالقروب إنها دخلت وتسمع (سماع معلن بس).

وش تسوي فيها؟
- تحول الكلام لنص، وترد بصوتها على اللي يناديها باسمها بأي مكان بالكلام («ارحبي يا نايا»، «نايا كيفك»).
- بعد ما ترد على أحد، تكمل السالفة معه FOLLOWUP_SECONDS ثانية بدون ما يحتاج يقول اسمها.
  ولو ما فيه بالمكالمة غير شخص واحد يتكلم، تسولف معه على طول.
- السالفة اللي هي فيها تنحفظ بسياقها وذاكرتها (عشان تكمل «وين كنتي أمس؟» بعد «كيف حالش»).
  باقي الكلام (مو لها) ما يتخزن ولا يروح لأي ذكاء — بس يتفحص للسب لو المراقبة مفعّلة.
- لو شغلوا أغاني: تطلع (مثل قبل) — إلا لو مراقبة السب شغالة: تبقى وتسكت (ترد كتابة) وتتجاهل صوت المساعد.

متى تطلع؟
- لحالها بس لو ما فيه أحد بالمكالمة لمدة EMPTY_GRACE ثانية، أو كلهم كاتمين ومحد تكلم من MUTED_GRACE ثانية.
- أو لو شغلوا أغاني (شوف فوق).
- أو بأمر «نايا اطلعي من المكالمة» (أي أحد — إلا لو مراقبة السب شغالة: المالك الأساسي وفوق).
  ولو رجعوا قالوا «نايا اصعدي المكالمة / الكول» أو «نايا اصعدي راقبي» ← تصعد على طول وترجع تراقب وتسولف.
  («نايا غادري» لحالها = تطلع من القروب كله، وهذا أمر ثاني للأساسي وفوق — شوف control.py).

لو علّقت: «نايا ريستارت» يرجّعها بدون ما تطلع. وفيه مراقب يرجّعها لحاله لو شي علّق.
SOCIAL_VOICE_CALLS=0 يوقف المكالمات (والمراقبة) بس.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import os
import re
import tempfile
import time
from array import array
from dataclasses import dataclass, field
from types import SimpleNamespace

from zina.social import config, service, settings, voice

log = logging.getLogger("zina.social.voice_call")

SAMPLE_RATE = 24000                # AudioQuality.LOW = 24kHz mono
BYTES_PER_SECOND = SAMPLE_RATE * 2
LEVEL_THRESHOLD = 450
SILENCE_GAP = 0.8                  # سكتة أقصر من كذا = نفس الجملة (لا نقطع الكلام بالنص)
TAIL_KEEP = 0.3                    # نخلي شوي بعد آخر صوت (السكوت الطويل بالآخر يخلي Whisper يتخيل كلام)
FLUSH_EVERY = 0.15                 # كل كم ثانية نشيك هل المتكلم خلص (تلجرام يوقف يرسل لما يسكت)
CALL_AUDIO_MAX = 12.0              # كم ثانية من صوته توصل للذكاء مع النص (يفهم اللهجة من الصوت نفسه)
MAX_SEGMENT = 15.0
PRE_ROLL = 0.35                    # نحتفظ بشوي قبل أول صوت عالي (بداية الكلمة مثل «نـ» بـ«نايا» تكون واطية)
TARGET_PEAK = 20000                # نرفع الصوت الواطي لين هذا (Whisper يفهم أحسن)
MAX_GAIN = 6.0
MIN_SPEECH = 0.5
MAX_PENDING = 8
FOLLOWUP_SECONDS = 45.0            # تكمل السالفة مع نفس الشخص بدون اسمها (من بعد آخر رد لها)
FOLLOWUP_VOICE_SECONDS = 60.0      # بالصوت: نفس الشي بس أطول شوي — وبعدها لازم ينادونها باسمها
WATCH_EVERY = 2.0
PEOPLE_EVERY = 15.0                # كل كم ثانية تشوف مين بالمكالمة
EMPTY_GRACE = 60.0                 # فاضية/كلهم كاتمين كذا ثانية ← تطلع
# R50: فيه ناس بس مايكاتهم مسكّرة (كثير يكتمون بين كل كلام): ما تطلع إلا لو محد تكلم ولا ردت على أحد
# من كذا ثانية. قبل كانت تطلع وهو توه يكلمها لأن الفحص صادف وهو كاتم.
MUTED_GRACE = 180.0
REJOIN_GAP = 60.0
GUARD_EVERY = 15.0                 # كل كم ثانية تشيك على مكالمات القروبات اللي فيها المراقبة
GUARD_RETRY_AFTER_FAIL = 5 * 60       # المراقبة ما قدرت تدخل: تعيد المحاولة بعد 5 دقايق
SUPPRESS_SECONDS = 3 * 3600        # الأساسي طلّعها: ما ترجع للمراقبة لين تخلص المكالمة (أو 3 ساعات)
OP_TIMEOUT = 15.0                  # أي أمر للمكالمة ما ياخذ أكثر من كذا
REPLY_TIMEOUT = 120.0              # رد واحد كامل (ذكاء + صوت + كلام)
MERGE_WAIT = 0.15                  # ننتظر لحظة قبل الرد لو كمّل كلامه
STALE_SECONDS = 15.0               # كلام عدّى عليه أكثر من كذا وهي ما ردت: تتركه (ما ترد على شي قديم)
STT_RATE = 16000                   # Whisper وGemini يشتغلون على 16kHz: نرسل كذا بدل 24kHz (رفع أصغر بالثلث = أسرع)
STUCK_SECONDS = 150.0              # الشغل علّق أكثر من كذا ← تعيد تشغيل نفسها
RESTART_GAP = 20.0
JOIN_GRACE = 15.0                  # بعد الدخول بكذا ثانية لازم تكون بقائمة المكالمة
MISSING_CHECKS = 2                 # كم فحص ورا بعض مو موجودة ← ترجع تدخل لحالها
MAX_REJOINS = 3                    # بالكثير كذا رجعة كل REJOIN_WINDOW (لو أكثر: تطلع وتقول)
REJOIN_WINDOW = 600.0

CALLS = None                       # PyTgCalls على حساب نايا (ينسوى أول مرة تحتاجه)
SESSIONS: dict[int, "Session"] = {}
_LEFT_AT: dict[int, float] = {}
_SUPPRESSED: dict[int, float] = {}
_STT_FULL_LOGGED: dict[int, float] = {}   # آخر مرة كتبنا بالسجل إن حد السماع خلص (مرة بالدقيقة)
_LEFT_BY_COMMAND: set[int] = set()  # آخر طلوع كان بأمر (لو رجعوا نادوها تصعد بدون انتظار)
_RESTARTED_AT: dict[int, float] = {}
_USERS: dict[int, object] = {}
_START_LOCK = asyncio.Lock()
_IDS = itertools.count(-1, -1)     # أرقام وهمية (سالبة) لكلام المكالمة
_TASKS: list[asyncio.Task] = []


@dataclass
class Segment:
    started: float
    last_voice: float
    data: bytearray = field(default_factory=bytearray)
    voiced_bytes: int = 0
    voice_end: int = 0                  # وين انتهى آخر صوت عالي بالمقطع (نقص السكوت اللي بعده)


@dataclass
class Session:
    chat_id: int
    joined_at: float
    origin: str = "invite"                      # invite = أحد ناداها | guard = مراقبة السب
    silent: bool = False                        # «راقبي بصمت»: تسمع (للسب والأوامر) بدون ما ترد
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=MAX_PENDING))
    buffers: dict[int, Segment] = field(default_factory=dict)
    preroll: dict[int, bytearray] = field(default_factory=dict)  # آخر جزء هادي قبل ما يبدأ الكلام
    ssrc_users: dict[int, int] = field(default_factory=dict)
    ignored: set[int] = field(default_factory=set)       # صوت المساعد/نايا نفسها
    ssrc_refreshed: float = float("-inf")
    people_checked: float = float("-inf")
    empty_since: float | None = None
    talkers: int = 0                                     # كم واحد بالمكالمة مايكه مفتوح (غير الحسابات)
    convo: dict[int, float] = field(default_factory=dict)  # مين تسولف معه الحين ← آخر مرة
    speaking: bool = False
    ended: asyncio.Event | None = None
    busy_since: float | None = None
    music_noted: bool = False
    missing: int = 0                                     # كم فحص ورا بعض هي مو بقائمة المكالمة
    rejoining: bool = False
    pending: dict = field(default_factory=dict)          # user_id ← Turn (كلام ينتظر الرد، بالترتيب)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    last_tts: float = 0.0
    voice_at: float | None = None                        # متى بدأ صوت ردها الأخير يطلع بالمكالمة
    heard: bool = False                                  # وصلها صوت من المكالمة؟ (للسجل)
    active_at: float = float("-inf")                     # آخر مرة أحد تكلم بصوته بالمكالمة (مش هي)
    rejoins: list = field(default_factory=list)
    worker: asyncio.Task | None = None
    watcher: asyncio.Task | None = None


def enabled() -> bool:
    return voice.enabled() and (os.getenv("SOCIAL_VOICE_CALLS") or "1").strip().lower() not in {
        "0", "false", "no", "off"}


def music_playing(chat_id: int) -> bool:
    """فيه أغنية شغالة بالقروب؟ (نقرا حالة الموسيقى بس، ما نغير فيها شي)."""
    try:
        from zina.music import engine

        state = engine.STATES.get(chat_id)
        return bool(state and state.current)
    except Exception:  # noqa: BLE001
        return False


def guard_on(chat_id: int) -> bool:
    """«تفعيل سب المكالمات» مفعّل بهالقروب؟"""
    try:
        from zina.music import voice_guard

        return chat_id in voice_guard.ENABLED_CHATS
    except Exception:  # noqa: BLE001
        return False


def _account_ids() -> set[int]:
    """حسابات ما نسمعها: نايا نفسها ومساعد الموسيقى."""
    ids = {service.ME_ID} if service.ME_ID else set()
    try:
        ids |= service._music_assistant_ids()
    except Exception:  # noqa: BLE001
        pass
    return ids


TIMINGS: list[tuple[float, float, float, float]] = []   # آخر ردود المكالمة: (الكل، تحويل، ذكاء، صوت)
TIMINGS_KEEP = 3


def note_timing(total: float, stt: float, ai_seconds: float, tts_seconds: float) -> None:
    TIMINGS.append((total, stt, ai_seconds, tts_seconds))
    del TIMINGS[:-TIMINGS_KEEP]


def timings_text() -> str:
    """«حالة نايا»: كم أخذت آخر ردودها بالمكالمة من بعد ما خلص كلامه لين بدأ صوتها — ووين راح الوقت."""
    if not TIMINGS:
        return ""
    rows = [f"{total:.1f}ث (سماع {stt:.1f} · ذكاء {ai_seconds:.1f} · صوت {tts_seconds:.1f})"
            for total, stt, ai_seconds, tts_seconds in reversed(TIMINGS)]
    return "سرعة ردودها بالمكالمة: " + " ، ".join(rows)


def status_text() -> str:
    if not enabled():
        return "المكالمات: موقفة"
    text = f"بالمكالمة الحين: {len(SESSIONS)}" if SESSIONS else "المكالمات: جاهزة لما ينادونها"
    timings = timings_text()
    return f"{text} | {timings}" if timings else text


# ═══════════════════════════ الأوامر ═══════════════════════════
_CALL_WORD = re.compile(r"(مكالم[ةه]|كول|اتصال|صوتي[ةه]|الروم|الفويس\s*شات)")
_JOIN = re.compile(r"(تعال[يى]|ادخل[يى]|خش[يى]|انضم[يى]|اطلع[يى]\s*(?:على|ع|لل|ل)|اركب[يى]|(?<![اإأ])نزل[يى]|"
                   r"[اإأ]صعد[يى]|راقب[يى])")
# بدون كلمة «المكالمة»: بس هالجمل القصيرة بالضبط («نايا اصعدي» / «نايا اصعدي راقبي»)
_JOIN_SHORT = {"اصعدي", "إصعدي", "أصعدي", "اصعدي راقبي", "اصعدي وراقبي", "راقبي", "تعالي راقبي", "اصعدي يلا",
               "يلا اصعدي", "اصعدي راقبي المكالمة", "راقبي المكالمة"}
# «غادري» لحالها = تطلع من القروب كله (أمر ثاني بـ control) — هنا بس الطلوع من المكالمة
_LEAVE = re.compile(r"(اطلع[يى]\s*من|اخرج[يى]|انقلع[يى]|سكر[يى]|اقفل[يى]|روح[يى]\s*من|طلع[يى]\s*من|اترك[يى]|"
                    r"[اإأ]نزل[يى]|غادر[يى]\s*(?:من\s*)?(?:ال)?(?:مكالم|كول))")
_LEAVE_SHORT = {"اطلعي", "اخرجي", "روحي", "باي", "مع السلامة", "يلا باي", "اطلعي يلا", "انزلي", "إنزلي", "أنزلي",
                "انزلي يلا", "يلا انزلي"}
# «نايا راقبي بصمت» (أو رد على رسالتها بـ«راقبي بصمت»): تدخل المكالمة وتسمع بدون ما ترد على أحد
_SILENT = re.compile(r"^(?:(?:راقب[يى]|[اإأ]صعد[يى]|ادخل[يى]|تعال[يى])\s*(?:و\s*)?)+(?:(?:ال)?(?:مكالم[ةه]|كول)\s*)?"
                     r"(?:ب\s*)?(?:صمت|سكوت|هدوء|ساكت[ةه]|بدون\s*(?:ما\s*)?(?:تردي|ترد|رد|كلام))$")
_RESTART = re.compile(r"(ريستارت|رستارت|ريست|restart|[اإ]عاد[ةه]\s*تشغيل|[اأ]عيدي\s*تشغيل|ري\s*ستارت)",
                      re.IGNORECASE)


def _without_name(text: str) -> str:
    """نشيل اسمها (بأي مكان: «نايا ...» / «... يا نايا») عشان نفهم الأمر."""
    names = "|".join(re.escape(n) for n in voice.name_variants())
    text = re.sub(rf"(?:^|(?<=\s))(?:يا\s*)?(?:{names})(?=$|[\s,:،؛.!؟])", " ", text or "")
    return " ".join(text.split()).strip(" ،,:.!؟")


def is_restart(text: str) -> bool:
    rest = _without_name(text)
    return bool(rest) and len(rest.split()) <= 4 and bool(_RESTART.search(rest))


def command_of(chat_id: int, text: str) -> str:
    """«join» / «leave» / «restart» / "" — بعد ما نشيل اسمها من الكلام."""
    rest = _without_name(text)
    if not rest:
        return ""
    if is_restart(text):
        return "restart"
    if _SILENT.match(rest.strip(" .!")):
        return "silent"
    has_call = bool(_CALL_WORD.search(rest))
    if (_LEAVE.search(rest) and (has_call or chat_id in SESSIONS)) or \
            (chat_id in SESSIONS and rest.strip(" .!") in _LEAVE_SHORT):
        return "leave"
    if (has_call and _JOIN.search(rest)) or rest.strip(" .!") in _JOIN_SHORT:
        return "join"
    return ""


async def may_leave(chat_id: int, user_id: int) -> bool:
    """مين يطلّعها من المكالمة؟ أي أحد (مثل قبل) — إلا لو مراقبة السب شغالة: المالك الأساسي وفوق بس
    (عشان اللي يسب ما يطلّعها ويرتاح)."""
    if not guard_on(chat_id):
        return True
    try:
        from zina.roles import ROLE_POWER, power

        return bool(user_id) and await power(service.BOT, chat_id, user_id) >= ROLE_POWER["مالك اساسي"]
    except Exception:  # noqa: BLE001
        return False


async def may_restart(chat_id: int, user_id: int) -> bool:
    """«نايا ريستارت»: للمالك الأساسي وفوق."""
    try:
        from zina.roles import ROLE_POWER, power

        return bool(user_id) and await power(service.BOT, chat_id, user_id) >= ROLE_POWER["مالك اساسي"]
    except Exception:  # noqa: BLE001
        return False


LEAVE_DENIED = "مراقبة السب شغالة، ما أطلع من المكالمة إلا بأمر المالك الأساسي وفوق 😌"


async def handle_command(message) -> bool:
    """ينادى من «الكلام الموجّه لنايا». True لو كان أمر مكالمة (وانرد عليه)."""
    chat_id = message.chat.id
    command = command_of(chat_id, message.text or "")
    if command in ("", "restart"):
        return False
    if command == "leave":
        if chat_id not in SESSIONS:
            await service.send(chat_id, "أصلاً مو بالمكالمة 🙄", reply_to=message.message_id)
            return True
        if not await may_leave(chat_id, getattr(message.from_user, "id", 0)):
            await service.send(chat_id, LEAVE_DENIED, reply_to=message.message_id)
            return True
        await leave(chat_id, note="طيب طلعت 👋 ناديني إذا بغيتوني.", by_command=True)
        return True
    session = SESSIONS.get(chat_id)
    if command == "silent" or (session is not None and session.silent):   # وهي ساكتة «اصعدي» ← ترجع ترد
        note = await go_silent(chat_id, command == "silent")
        if note:
            await service.send(chat_id, note, reply_to=message.message_id)
        return True
    reason = await join(chat_id)
    if reason:
        await service.send(chat_id, reason, reply_to=message.message_id)
    return True


SILENT_ON = "🤫 تمام، أراقب المكالمة بصمت وما أرد على أحد."
SILENT_OFF = "🎙️ تمام، رجعت أرد عليكم بالمكالمة."


async def go_silent(chat_id: int, on: bool) -> str:
    """«نايا راقبي بصمت»: تدخل (لو مو داخل) وتسمع بس — المراقبة والأوامر تشتغل، الردود لا.
    «نايا اصعدي» وهي ساكتة ← ترجع ترد."""
    session = SESSIONS.get(chat_id)
    if session is not None:
        session.silent = on
        session.pending.clear()
        return SILENT_ON if on else SILENT_OFF
    if not on:
        return await join(chat_id)
    return await join(chat_id, silent=True)


async def restart_chat(chat_id: int) -> str:
    """«نايا ريستارت»: ترجع تشتغل بدون ما تطلع (تنسى الشغل المعلّق وتعيد السماع)."""
    from zina.social import ai, talk, tts

    now = time.monotonic()
    if now - _RESTARTED_AT.get(chat_id, float("-inf")) < RESTART_GAP:
        return "توني راجعة، عطوني ثواني 🥱"
    _RESTARTED_AT[chat_id] = now
    talk.reset(chat_id)
    try:
        if ai.POOL is not None:
            ai.POOL.cooldown.clear()        # نعطي مزودين الذكاء فرصة ثانية
    except Exception:  # noqa: BLE001
        pass
    tts._COOLED.clear()
    session = SESSIONS.get(chat_id)
    if session is not None:
        await soft_restart(session, rearm=True)
        log.info("🎙 نايا ريستارت بمكالمة %s", chat_id)
        if SESSIONS.get(chat_id) is session and await wait_present(chat_id) is not False:
            return "رجعت 🔄 أسمعكم، كمّلوا."
        origin, silent = session.origin, session.silent     # ما رجعت فعلاً: ننظف وندخل من جديد
        await reset_session(chat_id)
        reason = await join(chat_id, origin="invite" if origin == "invite" else "guard", silent=silent)
        if chat_id in SESSIONS:
            return "رجعت 🔄 ودخلت المكالمة من جديد."
        return reason or "ما قدرت أرجع للمكالمة 😑 ناديني «نايا اصعدي» بعد شوي."
    log.info("🌸 نايا ريستارت بقروب %s", chat_id)
    return "رجعت 🔄"


# ═══════════════════════════ الدخول والطلوع ═══════════════════════════
async def _op(coro, timeout: float = OP_TIMEOUT):
    """أي أمر للمكالمة بمهلة (عشان ما تعلق للأبد)."""
    return await asyncio.wait_for(coro, timeout)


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
        from pytgcalls.types import ChatUpdate

        calls.on_update(call_filters.chat_update(ChatUpdate.Status.LEFT_CALL))(on_left_call)
        await _op(calls.start(), 30)
        CALLS = calls
        log.info("🎙 مكالمات نايا جاهزة (على حسابها هي)")
        return CALLS


async def _input_call(chat_id: int):
    """المكالمة المفتوحة بالقروب (InputGroupCall) بحساب نايا، أو None."""
    from pyrogram.raw import functions, types

    client = service.CLIENT
    peer = await client.resolve_peer(chat_id)
    if isinstance(peer, types.InputPeerChannel):
        full = await client.invoke(functions.channels.GetFullChannel(
            channel=types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)))
    else:
        full = await client.invoke(functions.messages.GetFullChat(chat_id=peer.chat_id))
    return getattr(full.full_chat, "call", None)


async def _has_call(chat_id: int) -> bool:
    return bool(await _input_call(chat_id))


async def people(chat_id: int):
    """مين بالمكالمة: [(user_id, muted, source)]، أو None لو ما فيه مكالمة."""
    from pyrogram.raw import functions

    call = await _input_call(chat_id)
    if not call:
        return None
    result = await service.CLIENT.invoke(functions.phone.GetGroupParticipants(
        call=call, ids=[], sources=[], offset="", limit=100))
    out = []
    for p in getattr(result, "participants", None) or []:
        if getattr(p, "left", False):
            continue
        user_id = getattr(getattr(p, "peer", None), "user_id", 0) or 0
        out.append((user_id, bool(getattr(p, "muted", False)), (getattr(p, "source", 0) or 0) & 0xFFFFFFFF))
    return out


def _talkers(rows) -> list[tuple[int, bool, int]]:
    accounts = _account_ids()
    return [row for row in rows if row[0] not in accounts]


def announce_text(origin: str, chat_id: int = 0, silent: bool = False) -> str:
    name = config.name()
    if silent:
        guard = "ومراقبة السب شغالة" if guard_on(chat_id) else "(مراقبة السب موقفة — «تفعيل سب المكالمات»)"
        return f"🤫 دخلت المكالمة أراقب بصمت {guard}.\nما أرد على أحد لين تقولون «{name} اصعدي»."
    talk_line = f"كلموني باسمي «{name}» بأي مكان بالكلام وأرد عليكم بصوتي، وأكمل السالفة مع اللي يكلمني."
    if origin == "guard":
        head = "🎙️ دخلت المكالمة: مراقبة السب شغالة وأسمعكم الحين."
    else:
        head = "🎙️ دخلت المكالمة وأسمعكم الحين" + (" (ومراقبة السب شغالة)." if guard_on(chat_id) else ".")
    return f"{head}\n{talk_line}\nما أطلع إلا إذا فضت المكالمة، أو كلكم كاتمين ومحد تكلم 3 دقايق."


async def join(chat_id: int, origin: str = "invite", silent: bool = False) -> str:
    """تدخل وتبدأ تسمع (بعد الإعلان). ترجّع "" لو تمام، وإلا جملة توضح ليش لا."""
    if not enabled():
        return "المكالمات موقفة عندي حالياً 🤏" if origin == "invite" else ""
    if not service.READY or not settings.is_enabled_cached(chat_id):
        return ""
    if chat_id in SESSIONS:
        if origin != "invite" or await is_present(chat_id) is not False:
            return "أنا معكم بالمكالمة أصلاً 🙄" if origin == "invite" else ""
        log.warning("🎙 نايا كانت مسجلة بمكالمة %s بس مو موجودة فيها — نبدأ من جديد", chat_id)
        await reset_session(chat_id)              # جلسة معلّقة: ننظفها وندخل من جديد
    if origin == "invite" and music_playing(chat_id) and not guard_on(chat_id):
        return "فيه أغاني شغالة 🎶 أدخل بعد ما تخلص."   # مع المراقبة: تدخل وتسكت لين تخلص الأغاني
    if not voice.stt_ready():
        return "ما أقدر أسمع بالمكالمة الحين (ناقص مفتاح تحويل الصوت) 😑" if origin == "invite" else ""
    asked_back = origin == "invite" and chat_id in _LEFT_BY_COMMAND     # طلّعوها بأمر ورجعوا نادوها: تصعد على طول
    if not asked_back and time.monotonic() - _LEFT_AT.get(chat_id, float("-inf")) < REJOIN_GAP:
        return "توني طالعة، اصبروا دقيقة 🥱" if origin == "invite" else ""
    try:
        if not await _op(_has_call(chat_id)):
            return "ما فيه مكالمة مفتوحة، افتحوها وناديني 🌚" if origin == "invite" else ""
        calls = await _ensure_calls()
    except Exception as exc:  # noqa: BLE001
        log.warning("🎙 نايا ما قدرت تجهز المكالمة في %s: %s", chat_id, exc)
        return "ما قدرت أدخل المكالمة الحين 😑" if origin == "invite" else ""
    if origin == "invite":
        _SUPPRESSED.pop(chat_id, None)      # رجعوا نادوها: المراقبة ترجع معها (لو مفعّلة)
    _LEFT_BY_COMMAND.discard(chat_id)
    # الإعلان أول — وبعده تبدأ تسمع
    if not await service.send(chat_id, announce_text(origin, chat_id, silent)):
        return ""
    session = SESSIONS[chat_id] = Session(chat_id=chat_id, joined_at=time.monotonic(), origin=origin, silent=silent)
    try:
        await _record(calls, chat_id)
    except Exception as exc:  # noqa: BLE001
        SESSIONS.pop(chat_id, None)
        _LEFT_AT[chat_id] = time.monotonic()
        log.warning("🎙 نايا ما قدرت تدخل مكالمة %s: %s", chat_id, exc)
        if origin == "guard":                   # المراقبة تعيد المحاولة: ننتظر أطول وما نكرر الرسالة
            _SUPPRESSED[chat_id] = time.monotonic() + GUARD_RETRY_AFTER_FAIL
        await service.send(chat_id, "ما قدرت أدخل المكالمة 😑 (لو المكالمة للمشرفين بس، ارفعوني مشرف بصلاحية "
                                    "«إدارة المكالمات»)")
        return ""
    _start_tasks(session)
    log.info("🎙 نايا دخلت مكالمة %s (%s)", chat_id, origin)
    return ""


async def _record(calls, chat_id: int) -> None:
    from pytgcalls.types import AudioQuality, GroupCallConfig, RecordStream

    await _op(calls.record(chat_id, RecordStream(audio=True, audio_parameters=AudioQuality.LOW),
                           GroupCallConfig(auto_start=False)))


def _start_tasks(session: Session, *, worker: bool = True, watcher: bool = True) -> None:
    if worker:
        session.worker = asyncio.create_task(_worker(session), name=f"naya-call-worker-{session.chat_id}")
    if watcher:
        session.watcher = asyncio.create_task(_watch(session), name=f"naya-call-watch-{session.chat_id}")


async def soft_restart(session: Session, *, rearm: bool = False) -> None:
    """تعيد تشغيل سماعها وردودها بدون ما تطلع من المكالمة."""
    current = asyncio.current_task()
    if session.worker is not None and session.worker is not current:
        session.worker.cancel()
    session.buffers.clear()
    session.preroll.clear()
    session.queue = asyncio.Queue(maxsize=MAX_PENDING)
    session.speaking = False
    if session.ended is not None:
        session.ended.set()
    session.ended = None
    session.busy_since = None
    session.ssrc_refreshed = float("-inf")
    session.people_checked = float("-inf")
    if rearm and CALLS is not None:
        try:
            await _op(CALLS.record(session.chat_id, None), 8)
        except Exception as exc:  # noqa: BLE001
            log.debug("naya record off %s: %s", session.chat_id, exc)
        try:
            await _record(CALLS, session.chat_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("🎙 نايا ما قدرت ترجع تسمع بمكالمة %s: %s", session.chat_id, exc)
    if session.chat_id not in SESSIONS:
        return
    watcher_dead = session.watcher is None or session.watcher.done()
    _start_tasks(session, worker=True, watcher=watcher_dead and session.watcher is not current)


async def leave(chat_id: int, note: str = "", *, by_command: bool = False) -> None:
    session = SESSIONS.pop(chat_id, None)
    if session is None:
        return
    _LEFT_AT[chat_id] = time.monotonic()
    (_LEFT_BY_COMMAND.add if by_command else _LEFT_BY_COMMAND.discard)(chat_id)
    if by_command and guard_on(chat_id):
        _SUPPRESSED[chat_id] = time.monotonic() + SUPPRESS_SECONDS      # ما ترجع للمراقبة بهالمكالمة
    current = asyncio.current_task()
    for task in (session.worker, session.watcher):
        if task is not None and task is not current:
            task.cancel()
    if session.ended is not None:
        session.ended.set()
    if CALLS is not None:
        try:
            await _op(CALLS.leave_call(chat_id), 10)
        except Exception as exc:  # noqa: BLE001
            log.debug("naya leave call %s: %s", chat_id, exc)
    if note:
        await service.send(chat_id, note)
    log.info("🎙 نايا طلعت من مكالمة %s", chat_id)


async def stop_all() -> None:
    global CALLS
    for task in _TASKS:
        task.cancel()
    _TASKS.clear()
    for chat_id in list(SESSIONS):
        await leave(chat_id)
    CALLS = None


async def _check_people(session: Session, now: float) -> bool:
    """يحدّث مين بالمكالمة. يرجّع False لو لازم تطلع (فاضية/كاتمين من زمان أو المكالمة خلصت)."""
    session.people_checked = now
    try:
        rows = await _op(people(session.chat_id))
    except Exception as exc:  # noqa: BLE001
        log.debug("naya people %s: %s", session.chat_id, exc)
        return True                     # ما نطلع على خطأ شبكة
    if rows is None:
        return False                    # المكالمة انقفلت
    accounts = _account_ids()
    session.ssrc_users = {source: user_id for user_id, _muted, source in rows if source}
    session.ssrc_refreshed = now
    session.ignored |= {source for user_id, _muted, source in rows if source and user_id in accounts}
    if service.ME_ID and now - session.joined_at >= JOIN_GRACE:
        here = any(user_id == service.ME_ID for user_id, _muted, _source in rows)
        session.missing = 0 if here else session.missing + 1
    humans = _talkers(rows)
    open_mics = [row for row in humans if not row[1]]
    session.talkers = len(open_mics)
    if open_mics:
        session.empty_since = None
        return True
    if session.empty_since is None:
        session.empty_since = now
    if humans and (session.speaking or now - last_activity(session) < MUTED_GRACE):
        return True                     # موجودين وكاتمين بين الكلام، أو هي تحكي الحين ← تبقى
    return now - session.empty_since < EMPTY_GRACE


def last_activity(session: Session) -> float:
    """آخر حركة بالمكالمة: دخولها، أحد تكلم، أو ردت/سولفت مع أحد."""
    # (-inf مش 0: ساعة الجهاز تبدأ من صفر بعد تشغيله، فالصفر كان ينحسب «تكلم توه»)
    never = float("-inf")
    voice_at = session.voice_at if session.voice_at is not None else never
    return max(session.joined_at, session.active_at, voice_at, max(session.convo.values(), default=never))


async def is_present(chat_id: int) -> bool | None:
    """هي فعلاً بقائمة المكالمة؟ True/False — أو None لو ما قدرنا نعرف (خطأ شبكة)."""
    if not service.ME_ID:
        return None
    try:
        rows = await _op(people(chat_id))
    except Exception as exc:  # noqa: BLE001
        log.debug("naya presence %s: %s", chat_id, exc)
        return None
    if rows is None:
        return False
    return any(user_id == service.ME_ID for user_id, _muted, _source in rows)


async def wait_present(chat_id: int, tries: int = 4, gap: float = 1.0) -> bool | None:
    """بعد الدخول، القائمة تتأخر شوي: نجرب كم مرة."""
    result = None
    for attempt in range(tries):
        result = await is_present(chat_id)
        if result is not False:
            return result
        if attempt + 1 < tries:
            await asyncio.sleep(gap)
    return result


async def reset_session(chat_id: int) -> None:
    """ننسى جلسة معلّقة بدون إعلان وبدون مهلة الرجعة (عشان تقدر تدخل على طول)."""
    await leave(chat_id)
    _LEFT_AT.pop(chat_id, None)
    _LEFT_BY_COMMAND.discard(chat_id)


async def rejoin(session: Session) -> bool:
    """طاحت من المكالمة (أو تلجرام طلّعها): ترجع تدخل بنفس الجلسة بدون إعلان جديد."""
    chat_id = session.chat_id
    now = time.monotonic()
    session.rejoins = [t for t in session.rejoins if now - t < REJOIN_WINDOW]
    if len(session.rejoins) >= MAX_REJOINS:
        await leave(chat_id, note="المكالمة تطيّحني كل شوي 😑 طلعت — ناديني «نايا اصعدي» لو بغيتوني.")
        return False
    session.rejoins.append(now)
    session.rejoining = True
    try:
        if CALLS is not None:
            try:
                await _op(CALLS.leave_call(chat_id), 8)        # ننظف الاتصال القديم
            except Exception as exc:  # noqa: BLE001
                log.debug("naya stale leave %s: %s", chat_id, exc)
        if SESSIONS.get(chat_id) is not session:
            return False
        try:
            if not await _op(_has_call(chat_id)):
                await leave(chat_id)
                return False
            await _record(await _ensure_calls(), chat_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("🎙 نايا ما قدرت ترجع لمكالمة %s: %s", chat_id, exc)
            await leave(chat_id, note="طحت من المكالمة وما قدرت أرجع 😑 ناديني «نايا اصعدي» بعد شوي.")
            return False
        session.joined_at = time.monotonic()
        session.missing = 0
        session.people_checked = float("-inf")
        await soft_restart(session)
        log.info("🎙 نايا رجعت لمكالمة %s", chat_id)
        return True
    finally:
        session.rejoining = False


async def on_left_call(_, update) -> None:
    """تلجرام قال إنها طلعت من المكالمة (انطردت/المكالمة انقفلت/انقطعت)."""
    session = SESSIONS.get(update.chat_id)
    if session is None or session.rejoining:
        return
    from pytgcalls.types import ChatUpdate

    status = update.status
    if status & ChatUpdate.Status.KICKED or status & ChatUpdate.Status.LEFT_GROUP:
        await leave(update.chat_id, note="انطردت من المكالمة 😑")
    elif status & ChatUpdate.Status.CLOSED_VOICE_CHAT:
        await leave(update.chat_id)
    else:
        log.warning("🎙 نايا انقطعت من مكالمة %s (%s) — ترجع", update.chat_id, status)
        await rejoin(session)


async def _watch(session: Session) -> None:
    """مين بالمكالمة؟ الشغل علّق؟ ← تطلع لو فضت، وتعيد تشغيل نفسها لو علّقت."""
    chat_id = session.chat_id
    while SESSIONS.get(chat_id) is session:
        await asyncio.sleep(WATCH_EVERY)
        try:
            now = time.monotonic()
            if not service.READY or not settings.is_enabled_cached(chat_id) or not enabled():
                await leave(chat_id)
                return
            flush_stale(session, now)
            if music_playing(chat_id):
                if not guard_on(chat_id):
                    await leave(chat_id, note="شغلتوا الأغاني 🎶 فطلعت من المكالمة. ناديني بعدها.")
                    return
                if not session.music_noted:                  # المراقبة شغالة: تبقى بس تسكت
                    session.music_noted = True
                    await service.send(chat_id, "الأغاني شغالة 🎶 بسكت، ومراقبة السب مكمّلة.")
            else:
                session.music_noted = False
            if now - session.people_checked >= PEOPLE_EVERY and not await _check_people(session, now):
                note = ("ما أحد بالمكالمة يتكلم فطلعت 👋 ناديني إذا بغيتوني." if session.empty_since is not None
                        else "")
                await leave(chat_id, note=note)
                return
            if session.missing >= MISSING_CHECKS and not session.rejoining:
                log.warning("🎙 نايا مو موجودة بمكالمة %s (طاحت) — ترجع تدخل", chat_id)
                await rejoin(session)
                continue
            if session.worker is None or session.worker.done():
                log.warning("🎙 شغل نايا بمكالمة %s وقف — نرجّعه", chat_id)
                _start_tasks(session, watcher=False)
            elif session.busy_since is not None and now - session.busy_since > STUCK_SECONDS:
                log.warning("🎙 نايا علّقت بمكالمة %s — تعيد تشغيل نفسها", chat_id)
                await soft_restart(session, rearm=True)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("🎙 مراقب مكالمة نايا")


# ═══════════════════════════ مراقبة السب (صارت لنايا بس) ═══════════════════════════
async def check_guard(chat_id: int) -> None:
    """المراقبة مفعّلة وفيه مكالمة فيها أحد مايكه مفتوح ← تدخل (مع الإعلان)."""
    if (not enabled() or not service.READY or chat_id in SESSIONS or not guard_on(chat_id)
            or not settings.is_enabled_cached(chat_id) or not voice.stt_ready()):
        return
    now = time.monotonic()
    try:
        rows = await _op(people(chat_id))
    except Exception as exc:  # noqa: BLE001
        log.debug("naya guard people %s: %s", chat_id, exc)
        return
    if rows is None:
        _SUPPRESSED.pop(chat_id, None)       # المكالمة خلصت: المرة الجاية ترجع تراقب
        return
    if _SUPPRESSED.get(chat_id, 0.0) > now or now - _LEFT_AT.get(chat_id, float("-inf")) < REJOIN_GAP:
        return
    if any(not muted for _uid, muted, _src in _talkers(rows)):
        await join(chat_id, origin="guard")


async def guard_loop() -> None:
    while True:
        try:
            from zina.music import voice_guard

            await voice_guard.refresh_enabled()
            for chat_id in list(voice_guard.ENABLED_CHATS):
                await check_guard(chat_id)
            for chat_id, session in list(SESSIONS.items()):
                if session.origin == "guard" and chat_id not in voice_guard.ENABLED_CHATS:
                    await leave(chat_id, note="وقفت مراقبة السب وطلعت من المكالمة 👋")
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("🎙 مراقبة مكالمات نايا")
        await asyncio.sleep(GUARD_EVERY)


def start() -> None:
    """ينادى بعد ما يشتغل حساب نايا."""
    if _TASKS or not enabled():
        return
    try:  # رسائل دردشة المكالمة (المكتوبة) — نايا تشوفها لما تكون داخل المكالمة
        from zina.music import call_chat_guard

        if service.CLIENT is not None:
            call_chat_guard.register(service.CLIENT)
    except Exception:  # noqa: BLE001
        log.exception("💬 حماية دردشة المكالمة على حساب نايا ما اشتغلت")
    _TASKS.append(asyncio.create_task(guard_loop(), name="naya-call-guard"))


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _TASKS.append(task)
    task.add_done_callback(lambda t: t in _TASKS and _TASKS.remove(t))


def on_call_started(chat_id: int) -> None:
    async def later():
        await asyncio.sleep(3)
        await check_guard(chat_id)
    try:
        _spawn(later())
    except RuntimeError:
        pass


def on_call_ended(chat_id: int) -> None:
    _SUPPRESSED.pop(chat_id, None)
    if chat_id in SESSIONS:
        try:
            _spawn(leave(chat_id))
        except RuntimeError:
            pass


_KEEP_RIGHTS = ("can_delete_messages", "can_restrict_members", "can_change_info", "can_invite_users",
                "can_pin_messages", "can_manage_topics")


async def _grant_call_rights(chat_id: int) -> None:
    """المراقبة تحتاج نايا تكتم بالمكالمة: زينا يعطيها «إدارة المكالمات» بهالقروب بس
    (وأي صلاحية عندها من قبل تبقى مثل ما هي)."""
    try:
        member = await service.BOT.get_chat_member(chat_id, service.ME_ID)
        status = str(getattr(member, "status", ""))
        if status.endswith("creator") or getattr(member, "can_manage_video_chats", False):
            return
        rights = {key: bool(getattr(member, key, False)) for key in _KEEP_RIGHTS} \
            if status.endswith("administrator") else {}
        await service.BOT.promote_chat_member(chat_id, service.ME_ID, can_manage_chat=True,
                                              can_manage_video_chats=True, **rights)
    except Exception as exc:  # noqa: BLE001
        log.info("🎙 ما قدرت أعطي نايا إدارة المكالمات في %s: %s", chat_id, exc)
        await service.send(chat_id, "ما قدرت آخذ صلاحية «إدارة المكالمات» 😑 — ارفعوني فيها عشان أقدر أكتم اللي يسب "
                                    "بالمكالمة (زينا يحتاج «إضافة مشرفين»).")


def on_guard_toggle(chat_id: int, on: bool) -> str:
    """من «تفعيل/تعطيل سب المكالمات». يرجّع ملاحظة (تحذير) أو ""."""
    try:
        if not on:
            session = SESSIONS.get(chat_id)
            if session is not None and session.origin == "guard":
                _spawn(leave(chat_id, note="وقفت مراقبة السب وطلعت من المكالمة 👋"))
            return ""
        if not service.READY:
            return f"⚠️ المراقبة على حساب نايا، وهي مو شغالة الحين: {service.REASON}"
        if not settings.is_enabled_cached(chat_id):
            return "⚠️ فعّلوا نايا بهذا القروب أول («تفعيل نايا») عشان تدخل المكالمة وتراقب."
        if not enabled():
            return "⚠️ مكالمات نايا موقفة من الإعدادات (SOCIAL_VOICE / SOCIAL_VOICE_CALLS)."
        if not voice.stt_ready():
            return "⚠️ ناقص GROQ_API_KEY في ملف .env (تحويل الصوت لنص)."
        _SUPPRESSED.pop(chat_id, None)
        _spawn(_grant_call_rights(chat_id))
        _spawn(check_guard(chat_id))
    except RuntimeError:
        pass
    return ""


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
    if ssrc in session.ignored:
        return
    loud = frame_level(frame) >= LEVEL_THRESHOLD
    if loud:
        session.active_at = now
    seg = session.buffers.get(ssrc)
    if seg is None:
        before = session.preroll.setdefault(ssrc, bytearray())
        if not loud:
            before += frame
            keep = int(PRE_ROLL * BYTES_PER_SECOND) & ~1
            if len(before) > keep:
                del before[:len(before) - keep]
            return
        seg = session.buffers[ssrc] = Segment(started=now, last_voice=now, data=bytearray(before))
        before.clear()
    seg.data += frame
    if loud:
        seg.last_voice = now
        seg.voiced_bytes += len(frame)
        seg.voice_end = len(seg.data)
    if now - seg.started >= MAX_SEGMENT or (not loud and now - seg.last_voice >= SILENCE_GAP):
        flush(session, ssrc)


def flush(session: Session, ssrc: int) -> None:
    seg = session.buffers.pop(ssrc, None)
    if not seg or seg.voiced_bytes < MIN_SPEECH * BYTES_PER_SECOND:
        return
    end = min(len(seg.data), seg.voice_end + (int(TAIL_KEEP * BYTES_PER_SECOND) & ~1))
    try:
        session.queue.put_nowait((ssrc, bytes(seg.data[:end])))
    except asyncio.QueueFull:
        log.debug("naya call queue full in %s", session.chat_id)


def flush_stale(session: Session, now: float) -> None:
    for ssrc, seg in list(session.buffers.items()):
        if now - seg.last_voice >= SILENCE_GAP:
            flush(session, ssrc)


def to_16k(pcm: bytes) -> bytes:
    """24kHz ← 16kHz (كل 3 عينات ← 2). الكلام يبقى واضح، والملف أصغر بالثلث فيوصل أسرع."""
    usable = len(pcm) - (len(pcm) % 6)
    samples = array("h")
    samples.frombytes(pcm[:usable])
    out = array("h", bytes(len(samples) // 3 * 4))
    out[0::2] = samples[0::3]
    out[1::2] = array("h", ((b + c) >> 1 for b, c in zip(samples[1::3], samples[2::3])))
    return out.tobytes()


def prepare(pcm: bytes) -> bytes:
    """صوت المقطع للسماع والذكاء: نرفع الواطي ونحوله 16kHz."""
    return to_16k(boost(pcm))


def boost(pcm: bytes) -> bytes:
    """يرفع الصوت الواطي (مايك بعيد/ضعيف) عشان Whisper يسمعه زين. الصوت العالي يبقى مثل ما هو."""
    usable = len(pcm) - (len(pcm) % 2)
    samples = array("h")
    samples.frombytes(pcm[:usable])
    peak = max((abs(x) for x in samples), default=0)
    if not peak or peak >= TARGET_PEAK:
        return pcm
    gain = min(MAX_GAIN, TARGET_PEAK / peak)
    if gain < 1.2:
        return pcm
    return array("h", (max(-32768, min(32767, int(x * gain))) for x in samples)).tobytes()


async def on_frames(_, update) -> None:
    session = SESSIONS.get(update.chat_id)
    if session is None:
        return
    now = time.monotonic()
    if not session.heard:
        session.heard = True
        size = len(update.frames[0].frame) if update.frames else 0
        log.info("🎙 نايا بدأ يوصلها صوت من مكالمة %s (%d بايت بالإطار)", update.chat_id, size)
    for frame in update.frames:
        try:
            feed_frame(session, frame.ssrc, frame.frame, now)
        except Exception:  # noqa: BLE001
            log.debug("naya bad frame", exc_info=True)
    flush_stale(session, now)                   # واحد سكت (تلجرام وقف يرسل صوته) وغيره يتكلم: نرسل كلامه على طول


async def on_stream_end(_, update) -> None:
    session = SESSIONS.get(update.chat_id)
    if session is not None and session.ended is not None:
        session.ended.set()


def addressed_text(text: str) -> str:
    """لو اسمها بأي مكان بالكلام يرجّع الكلام، وإلا "". Whisper يكتبها نايا/نايه/ناية (وأحياناً «يانايا»)."""
    words = re.sub(r"[^\w\s]", " ", text or "").split()
    variants = set(voice.name_variants())
    for word in words:
        bare = word[2:] if word.startswith("يا") and word[2:] in variants else word
        if bare in variants:
            return " ".join((text or "").split())
    return ""


def in_conversation(session: Session, user_id: int, now: float) -> bool:
    """تسولف مع هالشخص الحين؟ بس لو هو اللي كلمها وردت عليه من قريب (تكملة سالفته معها).
    كلام الناس مع بعض — حتى لو واحد بس يتكلم — مو لها: لازم ينادونها باسمها."""
    if not user_id:
        return False
    window = FOLLOWUP_VOICE_SECONDS if REPLY_MODES.get(session.chat_id, REPLY_VOICE) == REPLY_VOICE \
        else FOLLOWUP_SECONDS
    return now - session.convo.get(user_id, float("-inf")) <= window


async def user_for_ssrc(session: Session, ssrc: int):
    """مين تكلم (من رقم صوته بالمكالمة) ← حساب تلجرام."""
    user_id = session.ssrc_users.get(ssrc)
    now = time.monotonic()
    if user_id is None and now - session.ssrc_refreshed >= 3:
        await _check_people(session, now)
        user_id = session.ssrc_users.get(ssrc)
    if not user_id:
        return SimpleNamespace(id=0, first_name="", last_name=None, username=None, is_bot=False)
    if user_id not in _USERS:
        try:
            _USERS[user_id] = await _op(service.CLIENT.get_users(user_id), 10)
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
        self.message_id = next(_IDS)            # سالب: ما ينقتبس، بس يميّز السطر بالسياق
        self.reply_to_message = None
        self.entities = None
        self.voice = None
        self.audio = b""                        # صوته نفسه (WAV) — الذكاء يسمعه ويفهم اللهجة أحسن من النص
        self.typed = False                      # True: انكتب بدردشة المكالمة (مش بصوته)


async def _punish(chat_id: int, user_id: int) -> None:
    try:
        from zina.music import voice_guard

        await voice_guard.punish(chat_id, user_id)
    except Exception:  # noqa: BLE001
        log.exception("🎙 عقوبة السب بالمكالمة فشلت")


@dataclass
class Turn:
    """كلام شخص لنايا ينتظر الرد — لو قال أكثر من شي وهي تجهز ردها، ينجمع برد واحد."""
    user: object
    texts: list
    first_at: float
    last_at: float
    stt: float = 0.0
    audio: list = field(default_factory=list)   # مقاطع صوته (PCM) لنفس الرد
    typed: bool = False                         # كله من دردشة المكالمة (المكتوبة)


async def _handle_segment(session: Session, ssrc: int, pcm: bytes) -> None:
    """مقطع صوت ← نص ← (سب؟ أمر؟ لها؟). الكلام اللي لها يروح لطابور الرد (ما ننتظر الرد هنا)."""
    from zina.social.tts import pcm_to_wav

    chat_id = session.chat_id
    user = await user_for_ssrc(session, ssrc)
    user_id = getattr(user, "id", 0) or 0
    if user_id and user_id in _account_ids():
        session.ignored.add(ssrc)               # صوت المساعد (أغاني) أو نايا نفسها: ما نسمعه
        return
    started = time.monotonic()
    pcm = await asyncio.to_thread(prepare, pcm)
    text = " ".join((await voice.transcribe(pcm_to_wav(pcm, STT_RATE))).split())
    stt_seconds = time.monotonic() - started
    if not text:
        log.info("🎙 مقطع بمكالمة %s ما تحول لنص (فاضي أو خلص الحد)", chat_id)
        return
    if guard_on(chat_id):
        from zina.profanity import find_insult

        word = find_insult(text)
        if word:
            if not user_id:                     # ما عرفناه: نحدّث قائمة المكالمة على طول ونحاول مرة ثانية
                session.ssrc_refreshed = float("-inf")
                user = await user_for_ssrc(session, ssrc)
                user_id = getattr(user, "id", 0) or 0
            if not user_id:
                log.warning("🎙 سب «%s» بمكالمة %s بس ما عرفت مين قاله (ما لقيته بقائمة المكالمة)", word, chat_id)
                return
            log.info("🎙 سب «%s» بمكالمة %s من %s", word, chat_id, user_id)
            _spawn(_punish(chat_id, user_id))
            return
    if session.speaking:
        return                                  # كلام وهي تتكلم: انفحص للسب بس، ما ترد عليه
    from zina.developer_blocks import is_ignored

    if is_ignored(user_id):
        return                                  # ممنوع من البوت (المطور منعه): نايا ما ترد عليه ولا تنفذ له
    now = time.monotonic()
    if session.silent and not addressed_text(text):
        return                                  # تراقب بصمت: تسمع أوامرها بس
    said = addressed_text(text) or (text if in_conversation(session, user_id, now) or user_id in session.pending
                                    else "")
    if not said:
        log.debug("naya call: speech not for her in %s", chat_id)
        return                                  # كلام مو لها: ما يتخزن ولا يروح لأي ذكاء
    command = command_of(chat_id, said) if addressed_text(said) else ""
    if command == "leave":
        if await may_leave(chat_id, user_id):
            await leave(chat_id, note="طيب طلعت 👋 ناديني إذا بغيتوني.", by_command=True)
        return
    if command == "restart":
        if await may_restart(chat_id, user_id):     # «نايا ريستارت» بالصوت: نفس صلاحية الأمر المكتوب
            _spawn(_restart_and_say(chat_id))
        else:
            log.info("🎙 «ريستارت» بالصوت في %s من %s — مو مالك أساسي، تجاهلناه", chat_id, user_id or "؟")
        return
    if command in ("join", "silent"):
        if (command == "silent") != session.silent:
            await service.send(chat_id, await go_silent(chat_id, command == "silent"))
        return
    if session.silent:
        return
    log.info("🎙 كلام لنايا بمكالمة %s من %s (تحويل %.1fث)", chat_id, user_id or "؟", stt_seconds)
    session.convo[user_id] = now
    turn = session.pending.get(user_id)
    if turn is None:
        session.pending[user_id] = Turn(user=user, texts=[said], first_at=now, last_at=now, stt=stt_seconds,
                                        audio=[pcm])
    else:
        turn.texts.append(said)                 # قال شي ثاني وهي تجهز الرد: ينجمع
        turn.audio.append(pcm)
        turn.last_at = now
        turn.typed = False
    session.wake.set()


def _raw_user(user_id: int, users) -> SimpleNamespace:
    raw = (users or {}).get(user_id) if isinstance(users, dict) else None
    return SimpleNamespace(id=user_id, first_name=getattr(raw, "first_name", "") or "",
                           last_name=getattr(raw, "last_name", None), username=getattr(raw, "username", None),
                           is_bot=bool(getattr(raw, "bot", False)))


async def handle_call_chat(chat_id: int, user_id: int, text: str, users=None) -> bool:
    """رسالة مكتوبة بدردشة المكالمة (نايا داخلها) ← نفس طابور الرد، وترد حسب «نايا ردي صوت/كتابة/كول».
    True لو انحطت بالطابور."""
    session = SESSIONS.get(chat_id)
    text = " ".join((text or "").split())
    if session is None or not text or not user_id or user_id in _account_ids():
        return False
    if not settings.is_enabled_cached(chat_id):
        return False
    from zina.developer_blocks import is_ignored

    if is_ignored(user_id):
        return False                            # ممنوع من البوت: ما ترد عليه
    command = command_of(chat_id, text) if addressed_text(text) else ""
    if command == "leave":
        if await may_leave(chat_id, user_id):
            await leave(chat_id, note="طيب طلعت 👋 ناديني إذا بغيتوني.", by_command=True)
        return False
    if command == "restart":
        if await may_restart(chat_id, user_id):
            _spawn(_restart_and_say(chat_id))
        return False
    if command in ("join", "silent"):
        if (command == "silent") != session.silent:
            await service.send(chat_id, await go_silent(chat_id, command == "silent"))
        return False
    if session.silent:
        return False
    now = time.monotonic()
    said = addressed_text(text) or (text if in_conversation(session, user_id, now) or user_id in session.pending
                                    else "")
    if not said:
        return False                            # كلام بدردشة المكالمة مو لها: ما ترد
    user = _USERS.get(user_id) or _raw_user(user_id, users)
    log.info("💬 رسالة لنايا بدردشة مكالمة %s من %s", chat_id, user_id)
    session.convo[user_id] = now
    turn = session.pending.get(user_id)
    if turn is None:
        session.pending[user_id] = Turn(user=user, texts=[said], first_at=now, last_at=now, typed=True)
    else:
        turn.texts.append(said)
        turn.last_at = now
    session.wake.set()
    return True


async def _reply_turn(session: Session, user_id: int, turn: Turn) -> None:
    from zina.social import context, talk

    chat_id = session.chat_id
    said = " ، ".join(turn.texts)
    message = CallMessage(chat_id, turn.user, said)
    message.audio = turn_audio(turn)
    message.typed = turn.typed
    if user_id:                                 # سياق السالفة (رام بس — زي كتابة القروب)
        context.add(chat_id, user_id, context.clean_name(turn.user), said, message_id=message.message_id)
    talk.CALL_TIMING.clear()
    session.last_tts = 0.0
    session.voice_at = None
    session.busy_since = time.monotonic()
    try:
        await asyncio.wait_for(talk.reply(message, voice="call"), REPLY_TIMEOUT)
    finally:
        session.busy_since = None
    if user_id:
        session.convo[user_id] = time.monotonic()   # السالفة تكمل من بعد ما خلصت كلامها
    ai_seconds = talk.CALL_TIMING.get("ai", 0.0)
    if session.voice_at is not None:            # من بعد ما خلص كلامه (تقريباً) لين بدأ صوتها يطلع
        total = session.voice_at - turn.last_at + turn.stt + SILENCE_GAP
        note_timing(total, turn.stt, ai_seconds, session.last_tts)
        log.info("🎙 رد نايا بمكالمة %s: صوتها بدأ بعد %.1fث من كلامه (سكتة %.1f · تحويل %.1f · ذكاء %.1f · "
                 "صوت %.1f)", chat_id, total, SILENCE_GAP, turn.stt, ai_seconds, session.last_tts)
    else:
        log.info("🎙 رد نايا بمكالمة %s (كتابة/ما طلع صوت): ذكاء %.1fث", chat_id, ai_seconds)


def turn_audio(turn: Turn) -> bytes:
    """صوت كلامه لهالرد (آخر CALL_AUDIO_MAX ثانية) كـWAV — "" لو ما فيه."""
    from zina.social.tts import pcm_to_wav

    pcm = b"".join(turn.audio)
    if not pcm:
        return b""
    keep = int(CALL_AUDIO_MAX * STT_RATE * 2) & ~1
    return pcm_to_wav(pcm[-keep:], STT_RATE)


async def _replier(session: Session) -> None:
    """ترد بالترتيب: كل شخص رد واحد على كل اللي قاله من آخر رد."""
    while SESSIONS.get(session.chat_id) is session:
        await session.wake.wait()
        session.wake.clear()
        await asyncio.sleep(MERGE_WAIT)         # لو كمّل كلامه بنفس اللحظة نجمعه
        while session.pending and SESSIONS.get(session.chat_id) is session:
            user_id = next(iter(session.pending))
            turn = session.pending.pop(user_id)
            if time.monotonic() - turn.last_at > STALE_SECONDS:
                continue                        # قديم مرة: ما نرد على شي فات وقته
            try:
                await _reply_turn(session, user_id, turn)
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                log.warning("🎙 رد نايا بمكالمة %s طوّل وانلغى", session.chat_id)
            except Exception:  # noqa: BLE001
                log.exception("🎙 نايا ما قدرت ترد بالمكالمة")


async def _restart_and_say(chat_id: int) -> None:
    text = await restart_chat(chat_id)
    await service.send(chat_id, text)


async def _worker(session: Session) -> None:
    """تسمع (تحول الكلام لنص) — والردود بمهمة ثانية عشان ما توقف السماع وهي تجهز الرد."""
    replier = asyncio.create_task(_replier(session), name=f"naya-call-reply-{session.chat_id}")
    if session.pending:
        session.wake.set()
    try:
        while SESSIONS.get(session.chat_id) is session:
            try:
                ssrc, pcm = await asyncio.wait_for(session.queue.get(), FLUSH_EVERY)
            except asyncio.TimeoutError:
                flush_stale(session, time.monotonic())   # سكت وتلجرام وقف يرسل: كلامه يروح على طول
                continue
            if replier.done():                  # الردود وقفت لأي سبب: نرجعها
                replier = asyncio.create_task(_replier(session), name=f"naya-call-reply-{session.chat_id}")
            if ssrc in session.ignored:
                continue
            if not voice.stt_minute_ok():
                now = time.monotonic()
                if now - _STT_FULL_LOGGED.get(session.chat_id, float("-inf")) > 60:
                    _STT_FULL_LOGGED[session.chat_id] = now
                    log.warning("🎙 حد تحويل الصوت بالدقيقة خلص بمكالمة %s — مقاطع ما انسمعت (ولا انفحصت للسب). "
                                "زيدوا مفاتيح GROQ أو GEMINI عشان تسمع أكثر", session.chat_id)
                continue
            if session.speaking and not guard_on(session.chat_id):
                continue                        # وهي تتكلم ما نسمع — إلا لو المراقبة شغالة (السب ينمسك دايم)
            try:
                await asyncio.wait_for(_handle_segment(session, ssrc, pcm), OP_TIMEOUT * 2)
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                log.warning("🎙 تحويل صوت بمكالمة %s طوّل وانلغى", session.chat_id)
            except Exception:  # noqa: BLE001
                log.exception("🎙 نايا ما قدرت تسمع مقطع بالمكالمة")
    finally:
        replier.cancel()


# ═══════════════════════════ طريقة الرد بالمكالمة ═══════════════════════════
# «نايا ردي صوت» (الأصل) / «نايا ردي كتابة» (بدردشة القروب) / «نايا ردي كول» (بدردشة المكالمة).
# تسمع بنفس الطريقة بكل الحالات — اللي يتغير بس وين يوصل ردها. ينحفظ لكل قروب بجدول social_chat_flags.
REPLY_FLAG = "call_reply"
REPLY_VOICE, REPLY_CHAT, REPLY_CALL_CHAT = "voice", "chat", "callchat"
_REPLY_CODES = {REPLY_VOICE: 0, REPLY_CHAT: 1, REPLY_CALL_CHAT: 2}
_REPLY_NAMES = {code: mode for mode, code in _REPLY_CODES.items()}
REPLY_LABELS = {REPLY_VOICE: "بصوتها داخل المكالمة", REPLY_CHAT: "كتابة بدردشة القروب",
                REPLY_CALL_CHAT: "كتابة بدردشة المكالمة"}
REPLY_MODES: dict[int, str] = {}
_REPLY_LOADED = {"done": False}
CALL_CHAT_MAX = 128                # رسايل دردشة المكالمة قصيرة؛ الأطول يروح لدردشة القروب كامل
CHAT_PREFIX = "🎙 "                # بدردشة القروب: يبين إنه رد على كلام المكالمة


async def _load_reply_modes() -> None:
    if _REPLY_LOADED["done"]:
        return
    from zina.social import db

    rows = await db.all_rows("SELECT chat_id, value FROM social_chat_flags WHERE flag=?", (REPLY_FLAG,))
    for chat_id, value in rows:
        REPLY_MODES.setdefault(int(chat_id), _REPLY_NAMES.get(int(value), REPLY_VOICE))
    _REPLY_LOADED["done"] = True


async def reply_mode(chat_id: int) -> str:
    try:
        await _load_reply_modes()
    except Exception:  # noqa: BLE001
        log.debug("naya reply modes", exc_info=True)
    return REPLY_MODES.get(chat_id, REPLY_VOICE)


async def set_reply_mode(chat_id: int, mode: str) -> None:
    from zina.social import db

    await db.execute("INSERT INTO social_chat_flags(chat_id, flag, value) VALUES(?,?,?) "
                     "ON CONFLICT(chat_id, flag) DO UPDATE SET value=excluded.value",
                     (chat_id, REPLY_FLAG, _REPLY_CODES[mode]))
    REPLY_MODES[chat_id] = mode


async def send_call_chat(chat_id: int, text: str) -> bool:
    """تكتب الرد بدردشة المكالمة (الرسايل اللي تطلع فوق المكالمة). False لو ما زبط (مقفولة/طويل/خطأ)."""
    if len(text) > CALL_CHAT_MAX or not service.READY or service.CLIENT is None:
        return False
    try:
        import random

        from pyrogram.raw import functions, types

        call = await _op(_input_call(chat_id), 10)
        if not call:
            return False
        await _op(service.CLIENT.invoke(functions.phone.SendGroupCallMessage(
            call=call, random_id=random.getrandbits(63), message=types.TextWithEntities(text=text, entities=[]))), 10)
    except Exception as exc:  # noqa: BLE001
        log.info("🎙 نايا ما قدرت تكتب بدردشة المكالمة في %s (نرسله بدردشة القروب): %s", chat_id, exc)
        return False
    from zina.social import context

    context.add_naya(chat_id, text)
    return True


async def deliver(chat_id: int, text: str, typed: bool = False):
    """رد كلام المكالمة حسب الطريقة المختارة. رقم/True لو وصل، None لو لا (وتنكتب بدردشة القروب بداله).
    typed: الكلام انكتب بدردشة المكالمة ← لو الصوت ما زبط (أغاني شغالة مثلاً) نرد بدردشة المكالمة نفسها."""
    mode = await reply_mode(chat_id)
    if mode == REPLY_CALL_CHAT and await send_call_chat(chat_id, text):
        return 1
    if mode in (REPLY_CHAT, REPLY_CALL_CHAT):
        return await service.send(chat_id, CHAT_PREFIX + text)
    if await speak(chat_id, text):
        return 1
    if typed:
        return 1 if await send_call_chat(chat_id, text) else None
    # كلام بالصوت + «ردي صوت»: ترد بصوتها بس — ما تكتب بدردشة القروب.
    if SPEAK_FAIL.get(chat_id) not in _NO_RETRY and await speak(chat_id, text, patient=True):
        return 1                                                    # الصوت تأخر أول مرة: محاولة ثانية بمهلة أطول
    await _voice_notice(chat_id)
    return None


_NO_RETRY = {"مو داخل المكالمة", "الأغاني شغالة بالمكالمة"}
NOTICE_EVERY = 5 * 60.0
_NOTICED: dict[int, float] = {}


async def _voice_notice(chat_id: int) -> None:
    """الصوت ما زبط بالمرة: تنبيه قصير بدردشة المكالمة (مرة كل 5 دقايق) بدل ما ترد كتابة بالقروب."""
    reason = SPEAK_FAIL.get(chat_id) or "مزودين الصوت مو متاحين الحين"
    log.warning("🎙 نايا ما قدرت ترد بصوتها بمكالمة %s: %s", chat_id, reason)
    now = time.monotonic()
    if reason == "مو داخل المكالمة" or now - _NOTICED.get(chat_id, float("-inf")) < NOTICE_EVERY:
        return
    _NOTICED[chat_id] = now
    await send_call_chat(chat_id, f"🎙 ما اقدر اتكلم الحين: {reason}"[:CALL_CHAT_MAX])


# ═══════════════════════════ الكلام ═══════════════════════════
SPEAK_FAIL: dict[int, str] = {}       # سبب آخر مرة ما قدرت تتكلم (لتنبيه «صوتي مو متاح»)


async def voice_only(chat_id: int) -> bool:
    """«نايا ردي صوت» (الأصل): كلام المكالمة الصوتي يترد بصوتها بس — بدون كتابة بدردشة القروب."""
    return await reply_mode(chat_id) == REPLY_VOICE


async def speak(chat_id: int, text: str, patient: bool = False) -> bool:
    """تقول الرد بصوتها داخل المكالمة. False لو ما زبط أو الأغاني شغالة (والرد ينكتب بداله)."""
    session = SESSIONS.get(chat_id)
    if session is None or CALLS is None:
        SPEAK_FAIL[chat_id] = "مو داخل المكالمة"
        return False
    if music_playing(chat_id):
        SPEAK_FAIL[chat_id] = "الأغاني شغالة بالمكالمة"
        return False
    started = time.monotonic()
    speech = await (voice.speech_for(text, patient=True) if patient else voice.speech_for(text, fast=True))
    session.last_tts = time.monotonic() - started
    if speech is None:
        SPEAK_FAIL[chat_id] = voice.LAST_TTS_ERROR.get("reason") or "مزودين الصوت مو متاحين الحين"
        return False
    if SESSIONS.get(chat_id) is not session or music_playing(chat_id):
        SPEAK_FAIL[chat_id] = "الأغاني شغالة بالمكالمة"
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
        await _op(CALLS.play(chat_id, MediaStream(path, audio_parameters=AudioQuality.MEDIUM,
                                                  video_flags=MediaStream.Flags.IGNORE),
                             GroupCallConfig(auto_start=False)))
        session.voice_at = time.monotonic()
        try:
            await asyncio.wait_for(session.ended.wait(), timeout=seconds + 6)
        except asyncio.TimeoutError:
            pass
        from zina.social import context

        context.add_naya(chat_id, text)
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("🎙 نايا ما قدرت تتكلم بمكالمة %s: %s", chat_id, exc)
        SPEAK_FAIL[chat_id] = "ما قدرت أشغل صوتي بالمكالمة"
        return False
    finally:
        session.speaking = False
        session.ended = None
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
