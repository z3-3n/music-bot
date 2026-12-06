"""ذاكرة القروب الطويلة: ملخص دوري لسوالف القروب ونكته وجوّه (المرحلة 3).

كيف تشتغل:
- نجمع بالرام بس أسطر السوالف من بعد آخر ملخص (منظفة: بدون روابط/أرقام/منشنات/إيميلات، وآخر 24 ساعة،
  وبالكثير MAX_PENDING سطر). ما ننحفظ نص رسائل الأعضاء بالقاعدة.
- كل فترة (SUMMARY_EVERY) ولو تجمع كفاية (MIN_LINES سطر)، طلب ذكاء واحد يدمج الملخص القديم
  مع الجديد ← ملخص قصير (بالكثير MAX_SUMMARY حرف) ينحفظ بقاعدة نايا المستقلة ويتحمل إعادة التشغيل.
- الملخص فيه: سوالف تتكرر، نكت وكلمات خاصة بالقروب، شي خفيف عن الأعضاء (اهتمامات، ألقاب)، وجو القروب.
  ممنوع فيه: صحة، دين أو مذهب، سياسة، عناوين، أرقام، علاقات، أو أي شي خاص أو حساس.
- نايا تستخدمه في ردودها وفي السوالف اللي تفتحها (عشان تذكر نكت القروب وتكمل على سوالفه).
- صاحب القروب يقدر يوقف الذاكرة (ما تنجمع ولا تنستخدم) أو يمسحها، أو يشوف الملخص بأمر «ذاكرة نايا».
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from zina.ai_pool import AIUnavailable
from zina.social import ai, db, settings

log = logging.getLogger("zina.social.group_memory")

MAX_PENDING = 200
PENDING_MAX_AGE = 24 * 3600
MIN_LINES = 40                      # أقل من كذا ما يستاهل طلب ذكاء
SUMMARY_EVERY = 12 * 3600           # ملخص كل 12 ساعة بالكثير لكل قروب (خفيف على الذكاء)
FULL_LINES = MAX_PENDING            # لو امتلأ قبل الوقت ← نلخص بدري (بعد 3 ساعات على الأقل)
MIN_GAP = 3 * 3600
CHECK_SECONDS = 30 * 60
MAX_SUMMARY = 400                   # الملخص نفسه قصير (يدخل كل رد، فلازم يكون خفيف)
MAX_INPUT_CHARS = 3000             # بالكثير ~ألف توكن للطلب (الأحدث أول لو زاد)
AI_RESERVE = 0.3                    # ما نلخص لو باقي أقل من 30% من حد الذكاء اليومي (الردود أهم)

_PENDING: dict[int, list[tuple[float, str]]] = {}
_SUMMARY: dict[int, tuple[str, int]] = {}       # قروب ← (الملخص، وقت آخر تحديث)
_LOADED: set[int] = set()
_RUNNING: set[int] = set()

_SENSITIVE = re.compile(r"(?:https?://|www\.|t\.me/)\S+|\S+@\S+\.\w+|@\w{4,}|\+?\d[\d\s\-]{6,}\d", re.I)


def observe(chat_id: int, who: str, text: str, now: float | None = None) -> None:
    """سطر من سوالف القروب (منظف أصلاً من context). بالرام بس."""
    if not text or not settings.memory_on_cached(chat_id):
        return
    now = time.time() if now is None else now
    pending = _PENDING.setdefault(chat_id, [])
    pending.append((now, f"{who}: {text}"))
    if len(pending) > MAX_PENDING:
        del pending[: len(pending) - MAX_PENDING]


def pending_lines(chat_id: int, now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    pending = _PENDING.get(chat_id) or []
    fresh = [(at, line) for at, line in pending if now - at < PENDING_MAX_AGE]
    if len(fresh) != len(pending):
        _PENDING[chat_id] = fresh
    return [line for _at, line in fresh]


async def get(chat_id: int) -> tuple[str, int]:
    """(الملخص، وقت آخر تحديث) — من الرام، وأول مرة من القاعدة."""
    if chat_id not in _LOADED:
        row = await db.one("SELECT summary, updated_at FROM social_group_memory WHERE chat_id=?", (chat_id,))
        _SUMMARY[chat_id] = (row[0], int(row[1])) if row else ("", 0)
        _LOADED.add(chat_id)
    return _SUMMARY.get(chat_id, ("", 0))


async def summary_for_prompt(chat_id: int) -> str:
    if not settings.memory_on_cached(chat_id):
        return ""
    try:
        return (await get(chat_id))[0]
    except Exception:  # noqa: BLE001
        log.exception("🌸 قراءة ذاكرة القروب فشلت")
        return ""


def scrub(text: str) -> str:
    """تنظيف الملخص: بدون روابط/أرقام/منشنات/إيميلات، وبدون تنسيق، وبطول محدود."""
    text = _SENSITIVE.sub("", text or "")
    text = re.sub(r"[*_`#]+", "", text)
    lines = []
    for raw in text.splitlines():
        line = " ".join(raw.split()).strip()
        if line:
            lines.append(line if line.startswith(("-", "•")) or line.endswith(":") else f"- {line}")
    text = "\n".join(lines)
    if len(text) > MAX_SUMMARY:
        text = text[:MAX_SUMMARY].rsplit("\n", 1)[0]
    return text.strip()


SYSTEM = """أنتِ تكتبي «ذاكرة» قروب تلجرام يمني عشان شخصية اسمها نايا تتذكر القروب.
اكتبي ملخص قصير جداً بالعربي البسيط: بالكثير 6 نقاط تبدأ بـ «-» و350 حرف. ركزي على:
سوالف تتكرر، نكت القروب، شي خفيف عن الأعضاء (اهتمام أو لقب، بالاسم زي ما هو مكتوب)، وجو القروب.

قواعد:
- ادمجي الملخص القديم مع الجديد: خلي المهم اللي لسا له علاقة، وشيلي القديم اللي ما عاد له داعي.
- ممنوع تماماً: أي شي عن الصحة، الدين أو المذهب، السياسة، العناوين والأماكن الدقيقة، الأرقام، العلاقات
  والحب، المشاكل العائلية، الفلوس، أو أي معلومة خاصة أو محرجة. ولا تنسخي رسائل كاملة.
- لا تخترعي شي مش موجود بالكلام.
- اكتبي الملخص بس، بدون مقدمة."""


def _fit(lines: list[str], limit: int = MAX_INPUT_CHARS) -> list[str]:
    kept, total = [], 0
    for line in reversed(lines):
        total += len(line) + 1
        if total > limit:
            break
        kept.append(line)
    return kept[::-1]


def build_messages(old: str, lines: list[str]) -> list[dict]:
    lines = _fit(lines)
    parts = []
    if old:
        parts.append(f"الملخص القديم:\n{old}")
    parts.append("سوالف القروب الجديدة:\n" + "\n".join(lines))
    parts.append("اكتبي الملخص المحدّث.")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]


def due(chat_id: int, now: float, updated_at: int) -> bool:
    count = len(pending_lines(chat_id, now))
    if count < MIN_LINES:
        return False
    since = now - updated_at
    return since >= SUMMARY_EVERY or (count >= FULL_LINES and since >= MIN_GAP)


async def summarize(chat_id: int, now: float | None = None) -> bool:
    """يحدّث ملخص القروب (طلب ذكاء واحد). يرجّع True لو تحدّث."""
    now = time.time() if now is None else now
    if chat_id in _RUNNING or not settings.memory_on_cached(chat_id):
        return False
    lines = pending_lines(chat_id, now)
    if len(lines) < MIN_LINES:
        return False
    _RUNNING.add(chat_id)
    try:
        old, _updated = await get(chat_id)
        try:
            raw = await ai.chat(build_messages(old, lines), max_tokens=220, temperature=0.3, timeout=20)
        except AIUnavailable as exc:
            log.info("🌸 ملخص القروب تأجل (الذكاء مو متاح): %s", exc)
            return False
        summary = scrub(raw)
        if not summary or not settings.memory_on_cached(chat_id):
            return False
        stamp = int(now)
        await db.execute(
            "INSERT INTO social_group_memory(chat_id, summary, lines, updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET summary=excluded.summary, "
            "lines=social_group_memory.lines+excluded.lines, updated_at=excluded.updated_at",
            (chat_id, summary, len(lines), stamp),
        )
        _SUMMARY[chat_id] = (summary, stamp)
        _LOADED.add(chat_id)
        # الأسطر اللي انلخصت تنشال (واللي وصل وقت الطلب يبقى للمرة الجاية)
        pending = _PENDING.get(chat_id) or []
        _PENDING[chat_id] = [(at, line) for at, line in pending if at > now]
        log.info("🌸 تحدّث ملخص قروب %s (%s سطر)", chat_id, len(lines))
        return True
    finally:
        _RUNNING.discard(chat_id)


async def tick(now: float | None = None) -> int:
    now = time.time() if now is None else now
    if ai.budget_left() < max(1, int(ai.daily_limit() * AI_RESERVE)):
        return 0
    done = 0
    for chat_id in list(_PENDING):
        if not settings.is_enabled_cached(chat_id) or not settings.memory_on_cached(chat_id):
            _PENDING.pop(chat_id, None)
            continue
        try:
            _summary, updated_at = await get(chat_id)
            if due(chat_id, now, updated_at) and await summarize(chat_id, now):
                done += 1
        except Exception:  # noqa: BLE001
            log.exception("🌸 ملخص القروب فشل")
    return done


async def worker() -> None:
    while True:
        await asyncio.sleep(CHECK_SECONDS)
        try:
            await tick()
        except Exception:  # noqa: BLE001
            log.exception("🌸 مراقب ملخصات القروبات فشل")


async def forget(chat_id: int) -> None:
    """يمسح ملخص القروب واللي متجمع له."""
    _PENDING.pop(chat_id, None)
    _SUMMARY.pop(chat_id, None)
    _LOADED.discard(chat_id)
    await db.execute("DELETE FROM social_group_memory WHERE chat_id=?", (chat_id,))


def drop_pending(chat_id: int) -> None:
    _PENDING.pop(chat_id, None)


def status_text(chat_id: int, now: float | None = None) -> str:
    """«آخر ملخص: قبل 3 ساعات» (من الرام — get() لازم يكون انقرأ قبل)."""
    from zina.social import memory

    summary, updated_at = _SUMMARY.get(chat_id, ("", 0))
    if not summary:
        return "لسا ما فيه ملخص للقروب"
    return f"آخر ملخص للقروب: {memory.ago((time.time() if now is None else now) - updated_at)}"
