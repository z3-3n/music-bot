"""نايا تفتح سالفة لحالها لما يهدأ القروب — وتعرف متى تسكت.

ما نستدعي الذكاء إلا لما كل الشروط تنطبق (فحوصات بالذاكرة كل دقيقة، رخيصة جداً):
1. نايا مفعّلة بالقروب، و«تفتح سوالف لحالها» ✅، وحسابها شغال.
2. الوقت من أوقات نشاط القروب (تتعلمها من أرقام النشاط؛ ما تصحّي قروب نايم الفجر).
3. القروب هادي: ما أحد كتب من فترة (حسب مستوى النشاط). لو الأعضاء يسولفون مع بعض ← تسكت.
4. لو آخر رسالة بالقروب لها وقريبة ← تسكت (ما تكلم نفسها).
5. فاصل بين كل سالفة والثانية (45 دقيقة لساعتين ونص حسب المستوى)، وحد يومي: هادئ 3 · متوسط 6 · نشيط 10.
6. لو فتحت سالفة وما أحد كتب بعدها ← تتراجع: الفاصل يتضاعف، وبعد سالفتين ورا بعض بدون ما أحد
   يكتب شي تسكت تماماً لين أحد يتكلم.
7. ما تستهلك ذكاء الردود: لازم يكون باقي ربع الحد اليومي على الأقل.
8. حتى لو كل شي جاهز، ما تبادر بنفس الدقيقة دايماً (عشوائية خفيفة عشان ما تبان آلية).

المواضيع: أفكار من data/topics.json (مش نصوص جاهزة) — الذكاء يكتب الافتتاحية بلهجتها حسب سياق القروب.
ما تكرر موضوع بنفس القروب 30 يوم، ولا نفس النوع مرتين ورا بعض، وتميل للأنواع اللي تفاعل معها القروب.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from zina.ai_pool import AIUnavailable
from zina.social import activity, ai, config, context, db, persona, service, settings, style

log = logging.getLogger("zina.social.initiative")

TOPICS_PATH = Path(__file__).resolve().parent / "data" / "topics.json"


@dataclass(frozen=True)
class Rule:
    idle: int                       # ثواني هدوء قبل ما تفتح سالفة
    cooldown: tuple[int, int]       # الفاصل بين سالفتين (عشوائي بينهم)
    daily: int                      # الحد اليومي


RULES = {
    "quiet": Rule(idle=60 * 60, cooldown=(90 * 60, 150 * 60), daily=3),
    "medium": Rule(idle=40 * 60, cooldown=(60 * 60, 90 * 60), daily=6),
    "active": Rule(idle=25 * 60, cooldown=(45 * 60, 60 * 60), daily=10),
}
CHECK_SECONDS = 60
GO_CHANCE = 0.5                     # كل دقيقة جاهزة: نص فرصة (ما تبادر بنفس اللحظة دايماً)
ANSWER_WINDOW = 30 * 60             # أي عضو كتب خلال نص ساعة بعدها = تفاعلوا
MAX_UNANSWERED = 2
BACKOFF = 2.0                       # سالفة ما أحد رد عليها ← الفاصل الجاي ضعف
AI_FAIL_RETRY = 30 * 60
AI_RESERVE = 0.25                   # ربع حد الذكاء اليومي محجوز للردود
TOPIC_REPEAT_DAYS = 30


@dataclass
class State:
    last_at: float = 0.0            # آخر سالفة فتحتها (وقت حقيقي)
    gap: float = 0.0                # الفاصل الأساسي بعدها (يتضاعف لو ما ردوا)
    retry_at: float = 0.0           # بعد فشل (الذكاء/الإرسال) ما نعيد قبل هذا الوقت
    day: str = ""
    today: int = 0
    unanswered: int = 0             # سوالف قبل الأخيرة ورا بعض وما أحد كتب بينها
    open_id: int = 0                # آخر سالفة لسا ما أحد كتب بعدها (رقمها بالقاعدة)
    used: dict[str, float] = field(default_factory=dict)       # موضوع ← آخر مرة
    recent_cats: list[str] = field(default_factory=list)
    stats: dict[str, list[int]] = field(default_factory=dict)  # نوع ← [مرات، تفاعل]


_STATE: dict[int, State] = {}
_RUNNING: set[int] = set()
_BACKGROUND: set[asyncio.Task] = set()
_sleep = asyncio.sleep              # الاختبارات تبدّله


@lru_cache(maxsize=1)
def topics() -> tuple[dict, ...]:
    try:
        data = json.loads(TOPICS_PATH.read_text(encoding="utf-8"))
        return tuple(t for t in data.get("topics", []) if t.get("id") and t.get("idea"))
    except (OSError, ValueError):
        log.warning("🌸 ملف مواضيع نايا ناقص")
        return ()


def _day(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now + config.tz_offset() * 3600))


def part_of_day(hour: int) -> str:
    if 6 <= hour < 12:
        return "morning"
    if 16 <= hour < 21:
        return "evening"
    if hour >= 21 or hour < 3:
        return "night"
    return "day"


PART_LABELS = {"morning": "الصبح", "day": "الظهر/العصر", "evening": "المغرب/العصرية", "night": "الليل"}


def state(chat_id: int) -> State:
    return _STATE.setdefault(chat_id, State())


async def load(chat_id: int, now: float | None = None) -> State:
    """يرجّع حالة القروب من القاعدة (بعد إعادة التشغيل ما تنسى وش فتحت ولا حدها اليومي)."""
    now = time.time() if now is None else now
    rows = await db.all_rows(
        "SELECT id, topic, category, answered, at FROM social_initiatives WHERE chat_id=? AND at>=? ORDER BY id",
        (chat_id, int(now - TOPIC_REPEAT_DAYS * 86400)),
    )
    st = State(day=_day(now))
    for row_id, topic, category, answered, at in rows:
        st.used[topic] = float(at)
        st.last_at = float(at)
        st.recent_cats = (st.recent_cats + [category])[-2:]
        counts = st.stats.setdefault(category, [0, 0])
        counts[0] += 1
        counts[1] += int(bool(answered))
        if _day(float(at)) == st.day:
            st.today += 1
        if answered:
            st.unanswered, st.open_id = 0, 0
        else:
            st.unanswered += 1 if st.open_id else 0
            st.open_id = int(row_id)
    st.gap = float(RULES["medium"].cooldown[0])
    _STATE[chat_id] = st
    return st


def unanswered_now(st: State, now: float) -> int:
    """كم سالفة ورا بعض ما أحد كتب بعدها (الأخيرة تنحسب لو عدّى عليها نص ساعة)."""
    return st.unanswered + (1 if st.open_id and now - st.last_at > ANSWER_WINDOW else 0)


def next_allowed(st: State, now: float) -> float:
    ignored = min(unanswered_now(st, now), MAX_UNANSWERED)
    after_last = st.last_at + st.gap * (BACKOFF ** ignored) if st.last_at else 0.0
    return max(after_last, st.retry_at)


def decide(chat_id: int, group: settings.GroupSettings, now: float, *, hours: frozenset[int],
           ai_left: int, ai_limit: int, naya_last_at: float = 0.0, rng=random) -> str:
    """"go" لو تفتح سالفة دحين، وإلا سبب السكوت. naya_last_at: وقت آخر رسالة لها لو هي آخر وحدة بالقروب (وإلا 0)."""
    rule = RULES.get(group.activity_level, RULES["medium"])
    st = state(chat_id)
    if st.day != _day(now):
        st.day, st.today = _day(now), 0
    if not group.initiatives or config.initiatives_disabled():
        return "off"
    if not service.READY:
        return "not_ready"
    if chat_id in _RUNNING:
        return "running"
    if activity.local_hour(now) not in hours:
        return "sleep_hours"
    if st.today >= rule.daily:
        return "daily_cap"
    if unanswered_now(st, now) >= MAX_UNANSWERED:
        return "backed_off"                       # سالفتين بدون ما أحد يكتب: تسكت لين أحد يتكلم
    if now < next_allowed(st, now):
        return "cooldown"
    last_human = activity.last_human(chat_id)
    if now - last_human < rule.idle:
        return "chatting"                         # الأعضاء يسولفون (أو كتبوا قريب) — تسكت
    if naya_last_at and now - naya_last_at < 2 * rule.idle:
        return "last_is_naya"
    if ai_left < max(1, int(ai_limit * AI_RESERVE)):
        return "ai_reserve"
    if rng.random() >= GO_CHANCE:
        return "waiting"
    return "go"


def pick_topic(chat_id: int, now: float, rng=random) -> dict | None:
    st = state(chat_id)
    part = part_of_day(activity.local_hour(now))
    cutoff = now - TOPIC_REPEAT_DAYS * 86400
    pool = [t for t in topics() if t.get("when", part) == part and st.used.get(t["id"], 0) < cutoff]
    fresh = [t for t in pool if t["cat"] not in st.recent_cats]
    pool = fresh or pool
    if not pool:                                   # خلصت كلها: نرجع للأقدم
        pool = sorted((t for t in topics() if t.get("when", part) == part),
                      key=lambda t: st.used.get(t["id"], 0))[:5]
    if not pool:
        return None

    def weight(topic: dict) -> float:
        used, answered = st.stats.get(topic["cat"], [0, 0])
        return 0.5 + (answered + 1) / (used + 2)  # الأنواع اللي يتفاعل معها القروب تطلع أكثر

    return rng.choices(pool, weights=[weight(t) for t in pool], k=1)[0]


def build_messages(chat_id: int, topic: dict, now: float, summary: str = "") -> list[dict]:
    lines = context.recent(chat_id, 8, now=now)
    idle = now - activity.last_human(chat_id)
    from zina.social import memory

    return [
        {"role": "system", "content": persona.system_prompt("normal", group_memory=summary)},
        {"role": "user", "content": persona.initiative_prompt(
            topic["idea"],
            transcript=context.transcript(lines),
            present=context.speakers(lines, limit=4),
            quiet_for=memory.ago(idle).replace("قبل ", ""),
            part_of_day=PART_LABELS[part_of_day(activity.local_hour(now))],
        )},
    ]


def note_human(message, now: float | None = None) -> None:
    """عضو كتب بعد سالفتها: القروب صاحي ← نصفّر التراجع. ولو خلال نص ساعة نسجل السالفة ناجحة."""
    chat = getattr(message, "chat", None)
    user = getattr(message, "from_user", None)
    if chat is None or user is None or user.is_bot or not settings.is_enabled_cached(chat.id):
        return
    st = _STATE.get(chat.id)
    if st is None or not st.open_id:
        return
    now = time.time() if now is None else now
    row_id, st.open_id, st.unanswered = st.open_id, 0, 0
    if now - st.last_at > ANSWER_WINDOW:
        return                                     # كتبوا بس متأخر: السالفة نفسها ما نجحت
    if st.recent_cats:
        st.stats.setdefault(st.recent_cats[-1], [0, 0])[1] += 1
    _spawn(db.execute("UPDATE social_initiatives SET answered=1 WHERE id=?", (row_id,)))


async def run(chat_id: int, group: settings.GroupSettings, now: float | None = None) -> bool:
    """تفتح سالفة وحدة. يرجّع True لو انرسلت."""
    now = time.time() if now is None else now
    clock = time.monotonic()
    if chat_id in _RUNNING:
        return False
    _RUNNING.add(chat_id)
    rule = RULES.get(group.activity_level, RULES["medium"])
    st = state(chat_id)
    try:
        topic = pick_topic(chat_id, now)
        if topic is None:
            return False
        try:
            from zina.social import group_memory

            summary = await group_memory.summary_for_prompt(chat_id)
            raw = await ai.chat(build_messages(chat_id, topic, now, summary), max_tokens=160)
        except AIUnavailable as exc:
            log.info("🌸 نايا ما فتحت سالفة (الذكاء مو متاح): %s", exc)
            st.retry_at = now + AI_FAIL_RETRY
            return False
        text = style.clean_reply(raw, previous=context.naya_recent_texts(chat_id))
        if not text:
            st.retry_at = now + AI_FAIL_RETRY
            return False
        before = activity.last_human(chat_id)
        await service.typing(chat_id)
        from zina.social import talk

        if talk.human_delay_enabled():
            await _sleep(talk.typing_seconds(text))
        if activity.last_human(chat_id) != before or not settings.is_enabled_cached(chat_id):
            return False                           # أحد تكلم وهي تكتب ← ما تقاطع
        message_id = await service.send(chat_id, text)
        if not message_id:
            st.retry_at = now + AI_FAIL_RETRY
            return False
        sent_at = now + (time.monotonic() - clock)
        await db.execute(
            "INSERT INTO social_initiatives(chat_id, topic, category, message_id, at) VALUES(?,?,?,?,?)",
            (chat_id, topic["id"], topic["cat"], int(message_id), int(sent_at)),
        )
        row = await db.one("SELECT MAX(id) FROM social_initiatives WHERE chat_id=?", (chat_id,))
        if st.open_id:                             # ما أحد كتب من بعد اللي قبلها
            st.unanswered += 1
        st.open_id = int(row[0]) if row and row[0] else 0
        st.last_at, st.gap = sent_at, random.uniform(*rule.cooldown)
        st.today += 1
        st.used[topic["id"]] = sent_at
        st.recent_cats = (st.recent_cats + [topic["cat"]])[-2:]
        st.stats.setdefault(topic["cat"], [0, 0])[0] += 1
        log.info("🌸 نايا فتحت سالفة في %s: %s", chat_id, topic["id"])
        return True
    except Exception:  # noqa: BLE001
        log.exception("🌸 فتح سالفة فشل")
        st.retry_at = now + AI_FAIL_RETRY
        return False
    finally:
        _RUNNING.discard(chat_id)


def _naya_last_at(chat_id: int) -> float:
    lines = context.recent(chat_id, 1)
    return lines[-1].at if lines and lines[-1].is_naya else 0.0


async def tick(now: float | None = None) -> int:
    """فحص كل القروبات مرة. يرجّع كم سالفة بدأت."""
    now = time.time() if now is None else now
    if config.initiatives_disabled() or not service.READY:
        return 0
    started = 0
    for group in await settings.enabled_groups():
        chat_id = group.chat_id
        if chat_id not in _STATE:
            await load(chat_id, now)
        hours, _learned = await activity.active_hours(chat_id, now)
        verdict = decide(chat_id, group, now, hours=hours, ai_left=ai.budget_left(), ai_limit=ai.daily_limit(),
                         naya_last_at=_naya_last_at(chat_id))
        if verdict == "go":
            _spawn(run(chat_id, group, now))
            started += 1
    return started


async def worker() -> None:
    while True:
        await asyncio.sleep(CHECK_SECONDS)
        try:
            await tick()
        except Exception:  # noqa: BLE001
            log.exception("🌸 مراقب سوالف نايا فشل")


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def status_line(chat_id: int, group: settings.GroupSettings, now: float | None = None) -> str:
    """سطر للوحة و«حالة نايا»: الحالة + سوالف اليوم + أوقات النشاط."""
    now = time.time() if now is None else now
    if chat_id not in _STATE:
        await load(chat_id, now)
    st = state(chat_id)
    if st.day != _day(now):
        st.day, st.today = _day(now), 0
    rule = RULES.get(group.activity_level, RULES["medium"])
    hours, learned = await activity.active_hours(chat_id, now)
    state_text = "✅" if group.initiatives and not config.initiatives_disabled() else "❌"
    source = "تعلمتها من القروب" if learned else "افتراضية لين تتعلم"
    return (f"• تفتح سوالف لحالها: {state_text} (اليوم {st.today} من {rule.daily})\n"
            f"• أوقات نشاط القروب: {activity.hours_label(hours)} ({source})")


def forget(chat_id: int) -> None:
    _STATE.pop(chat_id, None)
