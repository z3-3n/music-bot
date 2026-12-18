"""نبرة نايا: تمييز المزح والمجاملة والغزل المتكرر، وتنظيف ردها قبل الإرسال.

- الغزل: نعد رسائل الغزل الموجهة لها من نفس العضو خلال نصف ساعة. مرة أو مرتين = نبرة خفيفة،
  ثلاث وفوق = حزم (بدون إيموجي ضحك). لو العضو وضّح إنه يمزح، نصفّر ونخفف.
- المجاملة العادية (ذوق، تسلمي، كفو) مو غزل.
- التنظيف: نشيل «نايا:» من البداية، والتنسيق، والطول الزايد، وكلمات الدلع الزايدة،
  وأي ادعاء إنها إنسانة، والتكرار الحرفي لردودها السابقة.
"""
from __future__ import annotations

import random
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

_RUDE = re.compile(
    r"غبية|غبيه|حمارة|حماره|كلبة|كلبه|تافهة|تافهه|سخيفة|سخيفه|بايخة|بايخه|اسكتي|انقلعي|انطمي|اخرسي|"
    r"وجهك|مالك داعي|محد سألك|ما احد سألك|مش طايقك|كرهتك|(?:ا|أ)كرهك|ثقيلة دم|دمك ثقيل|روحي انقلعي"
)
_FLIRT_LOG: dict[tuple[int, int], list[float]] = {}

LAUGH_EMOJI = re.compile(r"[😂🤣😆😁😄😅😹😜🤪]")
_LAUGH_TEXT = re.compile(r"(?<!\w)ه{3,}(?!\w)")              # R73: «هههاي» مو ضحك
# بس صيغ النداء (عشان «عمري ما شفت» و«روحي نامي» و«من قلبي» تبقى سليمة)
_ENDEARMENTS = re.compile(r"\s*(?:\bيا\s*(?:حبيبي|حبيبتي|روحي|عمري|قلبي)\b|\bحبيبي\b|\bحبيبتي\b)")
_HUMAN_CLAIM = re.compile(
    r"(?:ا|أ)نا\s+(?:إنسانة|انسانة|بشر|بنت حقيقية|حقيقية)|(?:لست|مش|مو|ماني)\s+(?:ذكاء|بوت|روبوت)"
)
_PREFIX = re.compile(r"^\s*(?:نايا|Naya)\s*[:：-]\s*", re.I)
_MARKDOWN = re.compile(r"[*_`#]+")
HUMAN_CLAIM_FIX = "أنا شخصية ذكاء اصطناعي، بس دمي خفيف والله 🌚"


def is_rude(text: str) -> bool:
    if _RUDE.search(text or ""):
        return True
    try:
        from zina.profanity import find_insult

        return bool(find_insult(text))
    except Exception:  # noqa: BLE001
        return False


def detect_tone(chat_id: int, user_id: int, text: str, now: float | None = None) -> str:
    """يرجّع: rude / firm / flirt / clarified / joke / warm / normal."""
    now = time.time() if now is None else now
    if is_rude(text):
        return "rude"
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
    "rude": ("هذا العضو غلط عليك: ردي بأدب وهدوء وثقة ومختصر، بدون سب ولا إهانة ولا عصبية وبدون إيموجي ضحك، "
             "وقولي له بلطف إن الكلام ذا ما يصلح وخلّوا السالفة محترمة."),
    "firm": ("هذا العضو قلب السالفة غزل أكثر من مرة: وقفيه بأدب ولطف وبحزم هادي ومختصر، بدون إهانة وبدون إيموجي ضحك، "
             "وغيّري السالفة لشي ثاني (لو احتجتي إيموجي: 🙂 أو 🙄)."),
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


_DIALECT = [(re.compile(rf"(?<![\w]){src}(?![\w])"), dst) for src, dst in (
    ("لماذا", "ليش"), ("ماذا", "ايش"), ("وش", "ايش"), ("الآن", "دحين"), ("الان", "دحين"), ("الحين", "دحين"),
    ("هذا", "ذا"), ("هذه", "ذي"), ("ابغى", "اشتي"), ("أبغى", "اشتي"), ("حسناً", "طيب"), ("حسنا", "طيب"),
)]


def to_dialect(text: str) -> str:
    """يبدّل كلمات فصحى/خليجية واضحة بالصنعاني (ليش، ايش، دحين، ذا، ذي، اشتي)."""
    for pattern, replacement in _DIALECT:
        text = pattern.sub(replacement, text)
    return text


def strip_names(text: str, names: list[str] | None) -> str:
    """يشيل اسم الشخص من بداية الرد ونهايته (يا فلان، ...)، ويبدّل الاسم المزخرف بالعادي."""
    for raw in sorted({n.strip() for n in (names or []) if n and len(n.strip()) >= 2}, key=len, reverse=True):
        name = re.escape(raw)
        # نداء بالبداية بس («يا علي ...» أو «علي، ...») — «علي قال ...» تبقى لأنها جزء من الكلام
        text = re.sub(rf"^\s*(?:يا\s*{name}\s*[،,!:.\-–]*|{name}\s*[،,!:.\-–]+)\s*", "", text)
        text = re.sub(rf"\s*[،,]?\s*يا\s*{name}(?=\s*[؟?!.🌚😒🙄😑😂🤣]*\s*$)", "", text)
    return text


def clean_reply(text: str, *, tone: str = "normal", previous: list[str] | None = None,
                max_chars: int = 320, names: list[str] | None = None, plain: str = "", max_lines: int = 3) -> str:
    """ينظف رد الذكاء. يرجّع "" لو الرد ما يصلح يترسل.

    names: اسم الشخص (العادي والمزخرف) عشان ما تبدأ فيه. plain: اسمه العادي يحل محل المزخرف لو انكتب.
    """
    text = (text or "").strip().strip("\"'«»“”")
    text = _PREFIX.sub("", text)
    text = strip_names(text, names)
    from zina.social.names import plain_name

    for raw in names or []:
        # الاسم المزخرف ← العادي (ولو ما له شكل عادي أصلاً، رموز/إيموجي، نشيله)
        if raw and raw != plain and len(raw) >= 2 and raw in text and (plain or not plain_name(raw)):
            text = text.replace(raw, plain)
    text = to_dialect(text)
    text = _MARKDOWN.sub("", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    text = "\n".join(lines[:max_lines])
    if _HUMAN_CLAIM.search(text):
        return HUMAN_CLAIM_FIX
    text = _ENDEARMENTS.sub("", text).strip(" ،,")
    if tone in {"firm", "rude"}:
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


_QUESTION = re.compile(r"[؟?]|^(?:ايش|إيش|ليش|كيف|فين|وين|متى|مين|من|هل|كم|وش)\b")
# طلب مساعدة/معلومة (سؤال حقيقي مش سوالف): «مين هو المتنبي»، «اشرحي لي…»، «ترجمي…»، «ايش معنى…»
_HELP = re.compile(
    r"(?:^|\s)(?:مين\s+(?:هو|هي|هم|كان|كانت)|من\s+(?:هو|هي)|ايش\s+(?:معنى|هو|هي|يعني|الفرق)|إيش\s+(?:معنى|هو|هي)|"
    r"وش\s+(?:معنى|هو|هي)|ما\s+(?:هو|هي|معنى)|متى\s+(?:كان|صار|ولد|مات|تأسس)|كيف\s+(?:اسوي|أسوي|اعمل|أعمل|اكتب|أكتب|اطبخ)|"
    r"اشرح[يى]?|فهمين[يى]|عرفين[يى]|علمين[يى]|ساعدين[يى]|ترجم[يى]|احسب[يى]|اكتب[يى]\s+لي|"
    r"نصيح[ةه]|تعرف[يى]\s+(?:عن|مين|ايش|شي)|معلومات\s+عن|قول[يى]\s+(?:لي\s+)?عن|احك[يى]\s+(?:لي\s+)?عن|"
    r"سؤال|ابغى\s+اعرف|اشتي\s+اعرف|أشتي\s+أعرف)")
HELP_MAX_CHARS = 900
HELP_MAX_LINES = 8
HELP_MAX_TOKENS = 700


def wants_help(text: str | None) -> bool:
    """سؤال يحتاج جواب كامل (معلومة/شرح/طلب)؟ ← نسمح برد أطول من السوالف العادية."""
    body = " ".join((text or "").split())
    if len(body) < 6:
        return False
    return bool(_HELP.search(body)) or (len(body) >= 25 and bool(_QUESTION.search(body)))


def length_hint(text: str, rng=None) -> str:
    """رسالة قصيرة وما فيها سؤال ← نطلب رد قصير جداً (مثل الناس)."""
    rng = rng or random
    body = (text or "").strip()
    if len(body) <= 35 and not _QUESTION.search(body) and rng.random() < 0.7:
        return "ردك هذي المرة قصير جداً: كلمتين لخمس كلمات بس."
    return ""
