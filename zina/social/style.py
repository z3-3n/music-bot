"""نبرة نايا: تمييز المزح والمجاملة والغزل المتكرر، وتنظيف ردها قبل الإرسال.

- الغزل: نعد رسائل الغزل الموجهة لها من نفس العضو خلال نصف ساعة. مرة أو مرتين = نبرة خفيفة،
  ثلاث وفوق = حزم (بدون إيموجي ضحك). لو العضو وضّح إنه يمزح، نصفّر ونخفف.
- المجاملة العادية (ذوق، تسلمي، كفو) مو غزل.
- التنظيف: نشيل «نايا:» من البداية، والتنسيق، والطول الزايد، وكلمات الدلع الزايدة،
  وأي ادعاء إنها إنسانة، والتكرار الحرفي لردودها السابقة.
"""
from __future__ import annotations

import re
import time

FLIRT_WINDOW = 30 * 60
FIRM_AFTER = 3

_FLIRT_WORDS = re.compile(
    r"(?:ا|أ)حبك|حبيبتي|تحبيني|تتزوجيني|نتزوج|زوجتي|عروستي|(?:ا|أ)?بوس(?:ك|ه|ة)|بوسة|"
    r"(?:ا|أ)حضنك|حضن|عشقي|(?:ا|أ)عشقك|غرامي|يا قلبي|ياقلبي|يا عمري|ياعمري|يا روحي|ياروحي|"
    r"مزه|مزة|موزه|موزة|يا عسل|ياعسل|يا قمر|ياقمر|قمري|حياتي|(?:ا|أ)موت فيك|وحشتيني|اشتقت لك|"
    r"خاص\b|تعالي خاص|رقمك|صورتك|ارسلي صور"
)
_FLIRT_EMOJI = re.compile(r"[😘😍💋🥰😚😻💞💕💘💓❤🔥]")
_JOKE_CLARIFY = re.compile(r"(?:ا|أ)مزح|بمزح|(?:ا|أ)سولف|بس مزح|مزح|(?:ا|أ)هبل|(?:ا|أ)ضحك معك|نكت")
_COMPLIMENT = re.compile(r"ذوق|تسلمي|تسلمين|كفو|عسى|الله يسعدك|شكرا|مشكورة|يعطيك العافية|احسنتي|أحسنتي|حلوة منك|"
                         r"دمك خفيف|ضحكتيني|مبدعة|ما قصرتي")
_JOKE = re.compile(r"ه{3,}|خخخ|😂|🤣|😆|😹")

_FLIRT_LOG: dict[tuple[int, int], list[float]] = {}

LAUGH_EMOJI = re.compile(r"[😂🤣😆😁😄😅😹😜🤪]")
_LAUGH_TEXT = re.compile(r"\bه{3,}\b|ههه+")
# بس صيغ النداء (عشان «عمري ما شفت» و«روحي نامي» و«من قلبي» تبقى سليمة)
_ENDEARMENTS = re.compile(r"\s*(?:\bيا\s*(?:حبيبي|حبيبتي|روحي|عمري|قلبي)\b|\bحبيبي\b|\bحبيبتي\b)")
_HUMAN_CLAIM = re.compile(
    r"(?:ا|أ)نا\s+(?:إنسانة|انسانة|بشر|بنت حقيقية|حقيقية)|(?:لست|مش|مو|ماني)\s+(?:ذكاء|بوت|روبوت)"
)
_PREFIX = re.compile(r"^\s*(?:نايا|Naya)\s*[:：-]\s*", re.I)
_MARKDOWN = re.compile(r"[*_`#]+")
HUMAN_CLAIM_FIX = "أنا شخصية ذكاء اصطناعي، بس دمي خفيف والله 🌚"


def detect_tone(chat_id: int, user_id: int, text: str, now: float | None = None) -> str:
    """يرجّع: firm / flirt / clarified / joke / warm / normal."""
    now = time.time() if now is None else now
    key = (chat_id, user_id)
    history = [t for t in _FLIRT_LOG.get(key, []) if now - t < FLIRT_WINDOW]
    if history and _JOKE_CLARIFY.search(text):
        _FLIRT_LOG.pop(key, None)
        return "clarified"
    if _FLIRT_WORDS.search(text) or len(_FLIRT_EMOJI.findall(text)) >= 2:
        history.append(now)
        _FLIRT_LOG[key] = history
        return "firm" if len(history) >= FIRM_AFTER else "flirt"
    _FLIRT_LOG[key] = history
    if not history:
        _FLIRT_LOG.pop(key, None)
    if _COMPLIMENT.search(text):
        return "warm"
    if _JOKE.search(text):
        return "joke"
    return "normal"


TONE_HINTS = {
    "firm": ("هذا العضو قلب السالفة غزل أكثر من مرة: صديه بحزم ذكي ومختصر، بدون إهانة وبدون أي إيموجي ضحك "
             "(لو احتجتي إيموجي: 😒 أو 🙄 أو 😑 أو 🌚)."),
    "flirt": "فيه غزل خفيف: ردي بذكاء ولطف وغيّري السالفة، بدون ما تتجاوبي مع الغزل.",
    "clarified": "العضو وضّح إنه كان يمزح: خففي وارجعي للمزح الطبيعي.",
    "joke": "الجو مزح: جاريه بخفة دم.",
    "warm": "هذي مجاملة عادية لطيفة: ردي بذوق وتواضع، مو غزل.",
    "normal": "",
}


def forget(chat_id: int) -> None:
    for key in [k for k in _FLIRT_LOG if k[0] == chat_id]:
        _FLIRT_LOG.pop(key, None)


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s]", "", " ".join(text.split())).strip()


def clean_reply(text: str, *, tone: str = "normal", previous: list[str] | None = None,
                max_chars: int = 320) -> str:
    """ينظف رد الذكاء. يرجّع "" لو الرد ما يصلح يترسل."""
    text = (text or "").strip().strip("\"'«»“”")
    text = _PREFIX.sub("", text)
    text = _MARKDOWN.sub("", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    text = "\n".join(lines[:3])
    if _HUMAN_CLAIM.search(text):
        return HUMAN_CLAIM_FIX
    text = _ENDEARMENTS.sub("", text).strip(" ،,")
    if tone == "firm":
        text = LAUGH_EMOJI.sub("", _LAUGH_TEXT.sub("", text))
    if len(text) > max_chars:
        cut = max(text.rfind(mark, 0, max_chars) for mark in (".", "؟", "!", "\n", "،"))
        text = text[: cut + 1 if cut > max_chars // 2 else max_chars].rstrip("، ")
    text = " ".join(part for part in text.split(" ") if part).strip()
    if not text or len(_normalize(text)) < 2:
        return ""
    if previous and _normalize(text) in {_normalize(p) for p in previous}:
        return ""
    return text
