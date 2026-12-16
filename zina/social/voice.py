"""نايا والصوت (المرحلة 6): ترسل بصمة بصوتها لما أحد يطلب، وتفهم البصمات اللي توصلها.

متى تتكلم بصوتها؟
- «نايا قولي بصوتك ...» / «نايا فويس» / «نايا سجلي لي» / «نايا ابعثي صوت» ← ترد ببصمة بدل الكتابة.
- أي أحد يكلمها ببصمة ← ترد عليه ببصمة (طلب المالك). لو الصوت ما زبط وقتها، ترد كتابة بداله.
- غير كذا (رسالة مكتوبة عادية) ترد كتابة.

البصمات اللي توصلها:
- بصمة «رد» على رسالة من رسايلها (أو بصمة وصفها يبدأ باسمها) ← تحولها نص (Groq Whisper)
  وترد عليها ببصمة.
- ما تسمع أي بصمة ثانية بالقروب (ما تحولها نص أصلاً).
- لو البصمات مقفولة بالقروب (قفل البصمات) تتجاهلها.

كل شي هنا بالخلفية: رسالة البصمة نفسها تكمل لزينا (الأقفال وغيرها) عادي.
SOCIAL_VOICE=0 يوقف الصوت كله.
"""
from __future__ import annotations

import asyncio
import io
import logging
from collections import deque
import os
import re
import time

from zina.social import config, service, settings, tts

log = logging.getLogger("zina.social.voice")

MAX_NOTE_SECONDS = 60          # أطول بصمة تسمعها
# تحويل صوت ← نص (Groq Whisper): الحد المجاني لكل مفتاح ولكل نموذج 20 بالدقيقة و2000 باليوم.
# مراقبة المكالمات صارت لنايا بس (المساعد ما يسمع)، فالحصة كلها لها.
STT_PER_MINUTE_PER_SLOT = 18
STT_PER_DAY_PER_SLOT = 1900
# النطق حسب المعنى: التشكيل على الكلمات الملتبسة («قلب اسود» كانت تنقرا «أُسُود» جمع أسد)
# R52: كلمة وحدة بس — التشكيل الكثير خلّى صوتها ثقيل وفصيح
PRONOUNCE_HINT = (" لا تشكّلي الكلام، إلا لو فيه كلمة وحدة فعلاً ممكن تنقرا بمعنى ثاني شكّليها هي بس "
                  "(مثل: قلب أَسْوَد للون، مش أُسُود جمع أسد).")
VOICE_HINT = ("\n\n(ردك بيتحول لبصمة صوتية: خليه قصير وطبيعي ككلام منطوق، جملة أو جملتين، "
              "بدون إيموجي ولا رموز." + PRONOUNCE_HINT + ")")

HELP_VOICE_HINT = ("\n\n(ردك بيتحول لبصمة صوتية، وهو سؤال يحتاج جواب: جاوبيه كامل بكلام منطوق طبيعي "
                   "(بالكثير 4 جمل)، بدون إيموجي ولا رموز ولا قوائم." + PRONOUNCE_HINT + ")")
HELP_CALL_HINT = ("\n(سأل سؤال يحتاج جواب: جاوبيه صح باختصار — جملتين بالكثير — عشان الرد يوصل بسرعة.)")
TYPED_CALL_HINT = ("\n(أنتي داخل مكالمة صوتية، والكلام اللي فوق كتبه بدردشة المكالمة. ردي عليه كأنك تسولفين معه "
                   "بالمكالمة: جملة وحدة قصيرة (15 كلمة بالكثير).)")

CALL_HINT = ("\n(أنتي داخل مكالمة صوتية: الكلام اللي فوق انقال بصوته بالمكالمة وتحول نص — ممكن فيه غلط بسيط "
             "بالكتابة، افهمي المقصود. لو قال أكثر من شي ورا بعض (سلام وسؤال) ردي عليهم كلهم برد واحد. "
             "ردي كأنك تسولفين معه بالمكالمة: جملة وحدة قصيرة (15 كلمة بالكثير) عشان الرد يوصل بسرعة.)")

_STT_USAGE = {"day": "", "count": 0}
_STT_TIMES: deque = deque()
_BACKGROUND: set[asyncio.Task] = set()


def enabled() -> bool:
    return (os.getenv("SOCIAL_VOICE") or "1").strip().lower() not in {"0", "false", "no", "off"}


# ═══════════════════════════ الطلبات ═══════════════════════════
_WANTS_VOICE = re.compile(
    r"(بصوتك|بالصوت|فويس|فويز|ڤويس|بصم[ةه]|رسال[ةه]\s*صوتي[ةه]|سج[ّ]?لي(?=\s*(?:لي|صوت|بصم|كلام|$|[؟?!.،]))|"
    r"(?:ابعث[يى]|ابعت[يى]|ارسل[يى]|أرسل[يى]|عطين[يى]|اعطين[يى]|اسمعين[يى])\s*(?:لي\s*)?(?:صوت|صوتك)|\bvoice\b)",
    re.IGNORECASE)


def wants_voice(text: str | None) -> bool:
    """طلب صريح إنها ترد بصوتها."""
    return bool(text) and bool(_WANTS_VOICE.search(text))


# ═══════════════════════════ تحويل صوت ← نص ═══════════════════════════
def stt_slots() -> int:
    from zina import ai_pool

    return max(1, len(ai_pool.POOL.providers)) * max(1, len(ai_pool.POOL.stt_models))


GEMINI_STT_PER_MINUTE = 10                     # احتياطي Gemini يزيد اللي نقدر نسمعه بالدقيقة


def _groq_stt() -> bool:
    from zina import ai_pool

    return bool(ai_pool.POOL.providers)


def _gemini_stt() -> bool:
    from zina.social import ai

    try:
        return ai.gemini_ready()
    except Exception:  # noqa: BLE001
        return False


def stt_minute_cap() -> int:
    cap = STT_PER_MINUTE_PER_SLOT * stt_slots() if _groq_stt() else 0
    return cap + (GEMINI_STT_PER_MINUTE if _gemini_stt() else 0) or STT_PER_MINUTE_PER_SLOT


def stt_daily_limit() -> int:
    default = STT_PER_DAY_PER_SLOT * stt_slots()
    try:
        return max(0, int(os.getenv("SOCIAL_STT_DAILY_LIMIT") or default))
    except ValueError:
        return default


def stt_minute_ok(now: float | None = None) -> bool:
    """حد الدقيقة (لكل نايا). لو وصلناه نترك المقطع بدل ما ننتظر (عشان ما تتأخر)."""
    now = time.monotonic() if now is None else now
    while _STT_TIMES and now - _STT_TIMES[0] > 60:
        _STT_TIMES.popleft()
    if len(_STT_TIMES) >= stt_minute_cap():
        return False
    _STT_TIMES.append(now)
    return True


def stt_used_today() -> int:
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if _STT_USAGE["day"] != today:
        _STT_USAGE.update(day=today, count=0)
    return _STT_USAGE["count"]


def stt_ready() -> bool:
    """يقدر يسمع: Groq Whisper، أو Gemini احتياطي."""
    return _groq_stt() or _gemini_stt()


# Whisper large-v3 أدق بكثير من turbo باللهجات (نفس الحد المجاني). يتغير بـSOCIAL_STT_MODEL.
DEFAULT_STT_MODEL = "whisper-large-v3"
# تلميح لـWhisper: إن الكلام يمني مع «نايا» — يكتب اسمها صح ويفهم كلمات اللهجة بدل ما يحولها فصحى/كلام ثاني.
STT_PROMPT = "سوالف بالمكالمة باللهجة اليمنية الصنعانية مع نايا. السلام عليكم يا نايا، كيف حالش؟ ايش تشتي؟ ايوه، لا، والله، ماشي."
# جمل يطلعها Whisper من الضجة/السكوت (من ترجمات اليوتيوب) — مو كلام حقيقي.
_JUNK = re.compile(r"(?:اشتركوا|الاشتراك) (?:في|ب)\s?القناة|لا تنسوا الاشتراك|نانسي قنقر|"
                   r"شكرا (?:لكم )?(?:على ال|لل)مشاهدة|subtit|amara\.org|^\W*\[[^\]]*\]\W*$|^[\W♪]*$",
                   re.IGNORECASE)


def stt_models() -> list[str]:
    return [m.strip() for m in (os.getenv("SOCIAL_STT_MODEL") or DEFAULT_STT_MODEL).split(",") if m.strip()]


def _bare(text: str) -> str:
    return re.sub(r"[^\w]", "", text or "")


def clean_transcript(text: str) -> str:
    """يشيل اللي Whisper يتخيله: جمل اليوتيوب، أو يرجّع نفس التلميح لما ما يسمع شي واضح."""
    text = " ".join((text or "").split())
    bare = _bare(text)
    if not bare or _JUNK.search(text):
        return ""
    hint = _bare(STT_PROMPT)
    if len(bare) >= len(hint) // 2 and bare in hint:
        return ""                                   # كرر نص التلميح نفسه (ما سمع كلام واضح)
    return text


async def transcribe(wav: bytes, filename: str = "speech.wav") -> str:
    """صوت ← نص بنفس مفاتيح Groq حقت زينا (Whisper). يرجّع "" لو خلص الحد أو فشل."""
    from zina import ai_pool

    if _groq_stt() and stt_used_today() < stt_daily_limit():
        _STT_USAGE["count"] += 1
        try:
            return clean_transcript(await ai_pool.POOL.transcribe(
                wav, filename=filename, language="ar", response_format="json", temperature=0,
                prompt=STT_PROMPT, prefer=stt_models()))
        except ai_pool.AIUnavailable as exc:
            log.info("🎙 تحويل صوت نايا بـGroq ما زبط (%s) — نجرب Gemini", exc)
        except Exception:  # noqa: BLE001
            log.exception("🎙 تحويل صوت نايا بـGroq فشل — نجرب Gemini")
    if not _gemini_stt():
        return ""
    from zina.social import ai

    try:
        return clean_transcript(await ai.transcribe(wav))
    except ai_pool.AIUnavailable as exc:
        log.info("🎙 تحويل صوت نايا ما زبط: %s", exc)
    except Exception:  # noqa: BLE001
        log.exception("🎙 تحويل صوت نايا فشل")
    return ""


# ═══════════════════════════ ترسل بصمة ═══════════════════════════
LAST_TTS_ERROR = {"reason": ""}   # سبب آخر فشل للصوت (يطلع بتنبيه المكالمة)


async def speech_for(text: str, *, fast: bool = False, patient: bool = False,
                     calm: bool = False) -> tuple[bytes, float] | None:
    """نص ← (WAV، مدته). None لو الصوت مو متاح. fast=True للمكالمة (مهلة قصيرة).
    patient=True: محاولة ثانية بالمكالمة بمهلة أطول (وتجرب حتى المزود اللي تأخر قبل شوي)."""
    if not enabled():
        LAST_TTS_ERROR["reason"] = "الصوت موقف من الإعدادات"
        return None
    try:
        if patient:
            wav = await tts.synthesize(text, timeout=tts.PATIENT_TIMEOUT, patient=True)
        else:
            wav = await (tts.synthesize(text, fast=True) if fast else tts.synthesize(text, calm=calm))
    except tts.TTSUnavailable as exc:
        log.info("🎙 صوت نايا مو متاح: %s", exc)
        LAST_TTS_ERROR["reason"] = str(exc)
        return None
    except Exception:  # noqa: BLE001
        log.exception("🎙 صوت نايا فشل")
        LAST_TTS_ERROR["reason"] = "خطأ بتجهيز الصوت"
        return None
    return wav, tts.wav_seconds(wav)


async def send_voice_reply(chat_id: int, text: str, reply_to: int | None = None, *,
                           calm: bool = False) -> int | None:
    """ترسل الرد بصمة من حساب نايا. None لو ما زبط (والمنادي يرسله كتابة بداله).
    calm=True («نايا صوت»): تحكي بهدوء وبالهداوة وأبطأ شوي."""
    if not tts.ffmpeg_ready():
        log.warning("🎙 ffmpeg مو موجود — ما تقدر نايا ترسل بصمات")
        return None
    speech = await speech_for(text, calm=calm)
    if speech is None:
        return None
    wav, seconds = speech
    tempo = tts.say_tempo() if calm else 1.0
    seconds /= tempo
    try:
        ogg = await (tts.to_ogg(wav, tempo) if calm else tts.to_ogg(wav))
    except Exception as exc:  # noqa: BLE001
        log.info("🎙 تحويل البصمة فشل: %s", exc)
        return None
    return await service.send_voice(chat_id, ogg, duration=max(1, round(seconds)), reply_to=reply_to,
                                    transcript=text)


# ═══════════════════════════ البصمات اللي توصلها ═══════════════════════════
class TextProxy:
    """نفس الرسالة بس «نصها» = اللي انقال بالبصمة (عشان مسار الرد العادي يشتغل عليها)."""

    def __init__(self, message, text: str):
        self._message = message
        self.text = text
        self.caption = None
        self.voice = None

    def __getattr__(self, item):
        return getattr(self._message, item)


def _to_naya(message) -> bool:
    reply = getattr(message, "reply_to_message", None)
    target = getattr(reply, "from_user", None) if reply else None
    if target is not None and service.ME_ID and target.id == service.ME_ID:
        return True
    from zina.social import addressing

    return addressing.starts_with_name(getattr(message, "caption", None) or "")


def is_voice_for_naya(message) -> bool:
    """فحص سريع (بدون شبكة): بصمة موجهة لنايا بقروب هي مفعّلة فيه؟"""
    chat = getattr(message, "chat", None)
    user = getattr(message, "from_user", None)
    voice = getattr(message, "voice", None)
    if (voice is None or chat is None or user is None or user.is_bot or not enabled()
            or chat.type not in {"group", "supergroup"} or not service.READY or user.id == service.ME_ID
            or not settings.is_enabled_cached(chat.id)):
        return False
    if (getattr(voice, "duration", 0) or 0) > MAX_NOTE_SECONDS:
        return False
    return _to_naya(message)


async def _voice_locked(chat_id: int) -> bool:
    try:
        from zina.db import one

        row = await one("SELECT enabled FROM content_locks WHERE chat_id=? AND content_type='voice'", (chat_id,))
        return bool(row and row[0])
    except Exception:  # noqa: BLE001
        return False


async def _download(message) -> bytes:
    buffer = await message.bot.download(message.voice.file_id, destination=io.BytesIO())
    return buffer.getvalue() if hasattr(buffer, "getvalue") else bytes(buffer or b"")


async def handle_voice_note(message) -> bool:
    """تسمع البصمة وترد ببصمة (وكتابة لو الصوت ما زبط). يرجّع True لو بدأت الرد."""
    from zina.social import context, talk

    if not stt_ready() or await _voice_locked(message.chat.id):
        return False
    try:
        audio = await _download(message)
    except Exception as exc:  # noqa: BLE001
        log.info("🎙 تنزيل البصمة فشل: %s", exc)
        return False
    if not audio:
        return False
    filename = "voice.ogg"
    if tts.ffmpeg_ready():
        try:
            audio, filename = await tts.to_wav16k(audio), "voice.wav"
        except Exception:  # noqa: BLE001
            log.debug("voice to wav", exc_info=True)
    text = " ".join((await transcribe(audio, filename=filename)).split())
    if not text:
        return False
    proxy = TextProxy(message, text)
    if settings.memory_on_cached(message.chat.id):
        context.add_message(proxy, naya_id=service.ME_ID)       # عشان تعرف وش انقال بالسالفة
    return await talk.reply(proxy, voice="note")              # كلمها ببصمة ← ترد ببصمة (وكتابة لو الصوت فشل)


def spawn_voice_note(message) -> None:
    async def runner():
        try:
            await handle_voice_note(message)
        except Exception:  # noqa: BLE001
            log.exception("🎙 رد نايا على البصمة فشل")

    task = asyncio.create_task(runner())
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


def status_line() -> str:
    if not enabled():
        return "موقف (SOCIAL_VOICE=0)"
    parts = [f"صوتها: {tts.status_line()}"]
    if stt_ready():
        parts.append(f"سماع البصمات: اليوم {stt_used_today()}/{stt_daily_limit()}")
    if not tts.ffmpeg_ready():
        parts.append("⚠️ ffmpeg مو موجود")
    from zina.social import voice_call

    parts.append(voice_call.status_text())
    return " | ".join(parts)


def name_variants() -> list[str]:
    """اسمها مثل ما يكتبه Whisper (نايا/نايه/ناية)."""
    base = config.name()
    out = [base]
    if base.endswith("ا"):
        out += [base[:-1] + "ه", base[:-1] + "ة"]
    return out
