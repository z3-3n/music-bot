"""Small, testable helpers for ZEENA's seven-day per-user AI conversations."""
import re
import time

from zina.db import execute

WEEK_SECONDS = 7 * 24 * 60 * 60
MAX_HISTORY_MESSAGES = 30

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
    messages = [{
        "role": "system",
        "content": (
            "أنت زينا، مساعد عربي ودود يتحدث بالعربية الواضحة ويمكنه استخدام لهجة يمنية خفيفة. "
            "أجب عن السؤال الحالي مستفيداً من كامل سياق المحادثة السابقة. "
            "احتفظ بموضوع السؤال الأول واربط به الاستفسارات اللاحقة حتى لو انتقل المستخدم مؤقتاً إلى سؤال آخر. "
            "لا تدّعِ أنك تتذكر معلومات غير موجودة في سجل المحادثة، ولا تخترع حقائق أو مصادر. "
            "إذا كان السؤال ملتبساً فاطلب توضيحاً، وإذا احتاج الموضوع تفصيلاً فاشرحه بوضوح."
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
    """Delete conversation messages older than the seven-day retention window."""
    await execute(
        "DELETE FROM ai_messages WHERE created_at<?",
        (time.time() - WEEK_SECONDS,),
    )
