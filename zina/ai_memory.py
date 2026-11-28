"""Small, testable helpers for ZEENA's seven-day per-user AI conversations."""
import textwrap
import time
import unicodedata

from zina.db import execute

WEEK_SECONDS = 7 * 24 * 60 * 60
MAX_HISTORY_MESSAGES = 30
CONCISE_MAX_TOKENS = 320
DETAILED_MAX_TOKENS = 900
MAX_CONCISE_LINES = 4
CONCISE_LINE_WIDTH = 56

_DETAIL_REQUEST_PHRASES = (
    "بالتفصيل", "شرح مفصل", "شرح كامل", "شرح وافي", "شرحا مفصلا", "شرحا كاملا",
    "اشرح مفصل", "اشرح كامل", "اشرح اكثر", "وضح اكثر", "فصل لي", "فصل اكثر",
    "بشكل مفصل", "بتوسع", "توسع في الشرح", "توسع بالشرح", "تفصيل اكثر",
    "زد التفاصيل", "مزيد من التفصيل", "وسع الاجابة", "اعطني شرحا كاملا",
    "in detail", "detailed explanation", "explain fully", "comprehensive explanation",
)
_BRIEF_REQUEST_PHRASES = (
    "باختصار", "اختصر", "بدون تفصيل", "بدون تفاصيل", "من غير تفصيل",
    "لا تشرح بالتفصيل", "لا اريد شرحا مفصلا", "لا اريد تفصيلا", "لا تفصل",
    "briefly", "in short", "keep it concise",
)


def _normalize_detail_request(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", (text or "").casefold())
    normalized = normalized.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي"}))
    return "".join(
        char for char in normalized
        if char != "ـ" and not unicodedata.category(char).startswith("M")
    )


def requests_detailed_answer(text: str) -> bool:
    """Return true only for an explicit request to expand the AI's answer."""
    normalized = _normalize_detail_request(text)
    if any(_normalize_detail_request(phrase) in normalized for phrase in _BRIEF_REQUEST_PHRASES):
        return False
    return any(_normalize_detail_request(phrase) in normalized for phrase in _DETAIL_REQUEST_PHRASES)


def limit_concise_answer(answer: str, max_lines: int = MAX_CONCISE_LINES) -> str:
    """Hard-cap concise replies to a configurable number of short lines."""
    max_lines = max(1, int(max_lines))
    paragraphs = [line.strip() for line in (answer or "").splitlines() if line.strip()]
    if not paragraphs:
        return "لم أتمكن من صياغة رد."
    wrapped = []
    for paragraph in paragraphs:
        wrapped.extend(
            textwrap.wrap(
                paragraph,
                width=CONCISE_LINE_WIDTH,
                break_long_words=False,
                break_on_hyphens=False,
                replace_whitespace=True,
                drop_whitespace=True,
            ) or [paragraph]
        )
    if len(wrapped) <= max_lines:
        return "\n".join(wrapped)
    kept = wrapped[:max_lines]
    last = kept[-1].rstrip(" ،,؛;:.")
    kept[-1] = last + "…"
    return "\n".join(kept)

FOLLOWUP_STARTERS = (
    "طيب", "تمام", "وضح", "اشرح", "فصل", "فصّل", "كيف", "ليش", "لماذا",
    "ماذا", "ما هو", "ماهي", "ما هي", "ما سبب", "ما الذي", "ما معنى", "من هو", "من هي",
    "متى", "أين", "اين", "وين", "كم", "أي", "ايش", "وش", "هل", "وماذا", "وبالنسبة", "اكمل", "كمل",
    "اعطني مثال", "مثال", "تقصد", "يعني", "ارجع", "بالنسبة للسؤال",
)


def is_followup_question(text: str) -> bool:
    value = (text or "").strip()
    if not value or value.startswith((".", "/", "!")):
        return False
    lowered = value.casefold()
    return "؟" in value or "?" in value or any(
        lowered.startswith(word) for word in FOLLOWUP_STARTERS
    )


def build_messages(history, first_question, prompt):
    response_style = (
        "طلب المستخدم في رسالته الحالية شرحاً مفصلاً؛ أعطه شرحاً وافياً ومنظماً بالقدر اللازم، "
        "ولا تلتزم بحد الأسطر المختصر."
        if requests_detailed_answer(prompt)
        else "ما لم يطلب المستخدم تفصيلاً صراحةً، أجب بإيجاز شديد في سطرين إلى أربعة أسطر قصيرة، "
        "مع المعلومة الأساسية مباشرة ومن دون مقدمات أو تكرار أو توسع غير مطلوب."
    )
    messages = [{
        "role": "system",
        "content": (
            "أنت زينا، مساعد عربي ودود يتحدث بالعربية الواضحة ويمكنه استخدام لهجة يمنية خفيفة. "
            "أجب عن السؤال الحالي مستفيداً من كامل سياق المحادثة السابقة. "
            "احتفظ بموضوع السؤال الأول واربط به الاستفسارات اللاحقة حتى لو انتقل المستخدم مؤقتاً إلى سؤال آخر. "
            "لا تدّعِ أنك تتذكر معلومات غير موجودة في سجل المحادثة، ولا تخترع حقائق أو مصادر. "
            "إذا كان السؤال ملتبساً فاطلب توضيحاً. " + response_style
        ),
    }]
    if first_question and not any(
        item["role"] == "user" and item["content"] == first_question for item in history
    ):
        messages.append({
            "role": "system",
            "content": "السؤال الأصلي الذي بدأ به المستخدم هذه المحادثة قبل الرسائل الأحدث: " + first_question,
        })
    messages.extend(history)
    messages.append({"role": "user", "content": prompt})
    return messages


async def cleanup_expired_messages():
    """Delete expired seven-day AI threads and one-day companion chat history."""
    now = time.time()
    await execute("DELETE FROM ai_messages WHERE created_at<?", (now - WEEK_SECONDS,))
    await execute("DELETE FROM ai_chat_messages WHERE created_at<?", (now - 24 * 60 * 60,))
