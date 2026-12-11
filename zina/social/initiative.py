"""نايا تشغّل القروبات النايمة: لو سكت القروب دقيقتين، تفتح سالفة.

فكرتها الأساسية إحياء القروبات الميتة، فما تتوقف ولا تنتظر:
- سكت القروب (لا أعضاء ولا هي) ← بعد دقيقتين تفتح سالفة (طلب المالك: تحكي كل دقيقتين).
- فتحت سالفة وما أحد رد ← تكرر بعد دقيقتين بسالفة ثانية وأسلوب مختلف. ما فيه تراجع ولا توقف.
- القروب يسولف بس فيه 1–3 أشخاص بس ← كل دقيقتين تنادي بالمنشن واحد أو اثنين تعرفهم (كتبوا بالقروب
  آخر 30 يوم) وساكتين، تدخلهم بالسالفة. نفس الشخص ما تناديه مرة ثانية قبل ساعتين.
- المنشن دايماً بالاسم كرابط لحسابه (مش يوزر ولا آيدي).
- وهو ساكت: 9 رسايل قصيرة كأنها بنت تسأل («وين الناس؟»، «من فاتح دحين؟»...) بدون ذكاء،
  والعاشرة سالفة أو تنادي واحد تعرفه باسمه وتسأله — وبعدها تعيد الدورة.
- طول اليوم، بدون أوقات محددة.
- لو الأعضاء يسولفون ← ما تقاطعهم (القروب أصلاً صاحي). ولو أحد كتب وهي «تكتب...» تلغي.
- تتشغل مع تفعيل نايا من زينا (ما لها زر مستقل). SOCIAL_INITIATIVES=0 بـ .env إيقاف طوارئ بس.
- «تعطيل تنشيط القروب» يوقفها بقروب واحد (السوالف اللي تفتحها لحالها + الفعاليات التلقائية)، ونايا تكمل
  ترد وتسولف مع الأعضاء عادي. «تفعيل تنشيط القروب» يرجعها. (الفعاليات اللي يبدأها المشرفين بأمر تظل شغالة.)
- الشي الوحيد اللي يوقفها مؤقتاً: حد الذكاء اليومي (ربعه محجوز لردودها على الناس)، أو حسابها مو شغال.

المواضيع: أفكار من data/topics.json (مش نصوص جاهزة) — الذكاء يكتب الافتتاحية بلهجتها حسب سياق القروب.
تتنوع: ما تعيد موضوع إلا بعد ما تمر على الباقي، ولا نفس النوع مرتين ورا بعض.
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

# كم ثانية سكوت قبل ما تحكي — دقيقتين لكل المستويات (طلب المالك)
SILENCE = {
    "active": (2 * 60, 2 * 60),
    "medium": (2 * 60, 2 * 60),
    "quiet": (2 * 60, 2 * 60),
}
# القروب يسولف بس قليلين ← تنادي الساكتين اللي تعرفهم
CALL_EVERY = 2 * 60                 # كل دقيقتين بالكثير
FEW_WINDOW = 10 * 60                # «يسولفون دحين» = كتبوا آخر 10 دقايق
FEW_MAX = 3                         # 3 أشخاص أو أقل
CALL_PICK = 2                       # كم شخص تنادي بالمرة
CALL_REPEAT = 2 * 3600              # نفس الشخص ما تناديه قبل ساعتين
KNOWN_DAYS = 30                     # «تعرفهم» = كتبوا بالقروب آخر 30 يوم
PINGS_BEFORE_TOPIC = 9              # 9 رسايل قصيرة… والعاشرة سالفة/سؤال لشخص
ASK_CHANCE = 0.5                    # العاشرة: نص المرات تسأل شخص باسمه (لو فيه أحد تعرفه)، والباقي سالفة
PINGS = (
    "وين الناس؟", "من اللي فاتح دحين؟", "وينكم؟ 🥲", "في حد موجود؟", "وينك؟ 👀",
    "حد صاحي؟", "قدكم رقدتوا؟ 😴", "يا ناس فينكم؟", "مين هنا؟ 🙋‍♀️", "ليش ساكتين؟",
    "طفشت 😩 حد يسولف؟", "القروب نايم؟", "هلا… فيه أحد؟", "أنا لحالي هنا؟ 😶", "يا جماعة 🥺",
    "حد يرد عليّ 🙄", "وين راحوا الكل؟", "ما في أحد؟ 🥺", "اشتقت لسوالفكم 🥹", "هييه وينكم 👋",
)
CHECK_SECONDS = 30
AI_FAIL_RETRY = 3 * 60              # الذكاء أو الإرسال فشل ← تحاول بعد 3 دقايق
AI_RESERVE = 0.25                   # ربع حد الذكاء اليومي محجوز لردودها على الناس
TOPIC_REPEAT_DAYS = 3               # الموضوع ما يتكرر قبل 3 أيام (إلا لو خلصت كلها ← الأقدم)
KEEP_DAYS = 14                      # سجل السوالف بالقاعدة


@dataclass
class State:
    last_at: float = 0.0            # آخر سالفة فتحتها (وقت حقيقي)
    retry_at: float = 0.0           # بعد فشل ما نعيد قبل هذا الوقت
    target: float = 0.0             # كم ثانية سكوت هالمرة (تنسحب عشوائي، وتتجدد بعد كل سالفة أو كلام)
    day: str = ""
    today: int = 0
    unanswered: int = 0             # سوالف قبل الأخيرة ورا بعض وما أحد كتب بينها
    open_id: int = 0                # آخر سالفة لسا ما أحد كتب بعدها (رقمها بالقاعدة)
    last_call: float = 0.0          # آخر مرة نادت فيها الساكتين
    pings: int = 0                  # كم رسالة قصيرة («وين الناس؟») من بعد آخر سالفة/سؤال
    recent_pings: list[str] = field(default_factory=list)
    used: dict[str, float] = field(default_factory=dict)       # موضوع ← آخر مرة
    recent_cats: list[str] = field(default_factory=list)
    stats: dict[str, list[int]] = field(default_factory=dict)  # نوع ← [مرات، تفاعل]


_STATE: dict[int, State] = {}
_RUNNING: set[int] = set()
_CALLED: dict[tuple[int, int], float] = {}   # (قروب، عضو) ← آخر مرة نادته
_EVENT_END: dict[int, float] = {}       # آخر فعالية خلصت بكل قروب (بعدها مدة سكوت جديدة دقيقتين)
_BACKGROUND: set[asyncio.Task] = set()
_sleep = asyncio.sleep              # الاختبارات تبدّله

# «تعطيل تنشيط القروب» لكل قروب (جدول social_chat_flags — إضافة بس، ما يغير شي موجود)
ACTIVATION_OFF_FLAG = "activation_off"
ACTIVATION_OFF: set[int] = set()
_ACTIVATION_LOADED = {"done": False}


async def load_activation() -> None:
    rows = await db.all_rows("SELECT chat_id FROM social_chat_flags WHERE flag=? AND value=1", (ACTIVATION_OFF_FLAG,))
    ACTIVATION_OFF.clear()
    ACTIVATION_OFF.update(int(row[0]) for row in rows)
    _ACTIVATION_LOADED["done"] = True


def activation_on(chat_id: int) -> bool:
    return chat_id not in ACTIVATION_OFF


async def set_activation(chat_id: int, on: bool) -> None:
    await db.execute("INSERT INTO social_chat_flags(chat_id, flag, value) VALUES(?,?,?) "
                     "ON CONFLICT(chat_id, flag) DO UPDATE SET value=excluded.value",
                     (chat_id, ACTIVATION_OFF_FLAG, int(not on)))
    (ACTIVATION_OFF.discard if on else ACTIVATION_OFF.add)(chat_id)
    st = state(chat_id)
    st.target, st.unanswered, st.open_id = 0.0, 0, 0        # رجعت: تبدأ عد السكوت من جديد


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
    """يرجّع حالة القروب من القاعدة (بعد إعادة التشغيل ما تنسى وش فتحت)."""
    now = time.time() if now is None else now
    rows = await db.all_rows(
        "SELECT id, topic, category, answered, at FROM social_initiatives WHERE chat_id=? AND at>=? ORDER BY id",
        (chat_id, int(now - KEEP_DAYS * 86400)),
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
    _STATE[chat_id] = st
    return st


def silence_range(level: str) -> tuple[int, int]:
    return SILENCE.get(level, SILENCE["medium"])


def decide(chat_id: int, group: settings.GroupSettings, now: float, *, ai_left: int, ai_limit: int,
           rng=random) -> str:
    """"go" لو تحكي دحين، وإلا السبب."""
    st = state(chat_id)
    if st.day != _day(now):
        st.day, st.today = _day(now), 0
    if config.initiatives_disabled():
        return "off"
    if not activation_on(chat_id):
        return "paused"                             # «تعطيل تنشيط القروب» — تسولف لو كلموها بس
    if not service.READY:
        return "not_ready"
    if chat_id in _RUNNING:
        return "running"
    from zina.social.events import core as events

    if events.running(chat_id):
        return "event"                             # فيه فعالية شغالة ← ما تقاطعها بسالفة
    if now < st.retry_at:
        return "retry_later"
    if not st.target:
        st.target = rng.uniform(*silence_range(group.activity_level))
    last_human = activity.last_human(chat_id)
    reserve_ok = ai_left >= max(1, int(ai_limit * AI_RESERVE))
    if now - max(last_human, st.last_at, _EVENT_END.get(chat_id, 0.0)) < st.target:
        chatting = last_human >= max(st.last_at, _EVENT_END.get(chat_id, 0.0))
        if (chatting and reserve_ok and few_talkers(chat_id, now)
                and now - max(st.last_at, st.last_call) >= CALL_EVERY):
            return "call"                           # يسولفون 1–3 بس ← تنادي الساكتين
        return "chatting" if chatting else "waiting"
    if not reserve_ok:
        return "ai_reserve"
    return "go"


def few_talkers(chat_id: int, now: float) -> bool:
    return 1 <= len(activity.recent_speakers(chat_id, FEW_WINDOW, now)) <= FEW_MAX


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


def _quiet_for(seconds: float) -> str:
    minutes = max(1, int(seconds // 60))
    if minutes < 60:
        return "دقيقة" if minutes == 1 else (f"{minutes} دقايق" if minutes <= 10 else f"{minutes} دقيقة")
    from zina.social import memory

    return memory.ago(seconds).replace("قبل ", "")


def build_messages(chat_id: int, topic: dict, now: float, summary: str = "") -> list[dict]:
    lines = context.recent(chat_id, 8, now=now)
    st = state(chat_id)
    return [
        {"role": "system", "content": persona.system_prompt("normal", group_memory=summary)},
        {"role": "user", "content": persona.initiative_prompt(
            topic["idea"],
            transcript=context.transcript(lines),
            present=context.speakers(lines, limit=4),
            quiet_for=_quiet_for(now - activity.last_human(chat_id)),
            part_of_day=PART_LABELS[part_of_day(activity.local_hour(now))],
            ignored=st.unanswered + (1 if st.open_id else 0),
        )},
    ]


def note_event_end(chat_id: int, now: float | None = None) -> None:
    """خلصت فعالية: تنتظر مدة سكوت جديدة (دقيقتين) قبل ما تفتح سالفة."""
    _EVENT_END[chat_id] = time.time() if now is None else now
    st = _STATE.get(chat_id)
    if st is not None:
        st.target = 0.0


def note_human(message, now: float | None = None) -> None:
    """عضو كتب: القروب صحي ← مدة سكوت جديدة، ولو بعد سالفتها نسجلها ناجحة."""
    chat = getattr(message, "chat", None)
    user = getattr(message, "from_user", None)
    if chat is None or user is None or user.is_bot or not settings.is_enabled_cached(chat.id):
        return
    st = _STATE.get(chat.id)
    if st is None:
        return
    st.target = 0.0
    if not st.open_id:
        return
    row_id, st.open_id, st.unanswered = st.open_id, 0, 0
    from zina.social import stars

    if not stars.is_command(getattr(message, "text", None) or ""):
        stars.spark(chat.id, user.id, now)             # أول واحد رد على سالفتها ← نجمتين (مو أمر)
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
        from zina.social.events import core as events

        if activity.last_human(chat_id) != before or not settings.is_enabled_cached(chat_id) \
                or events.running(chat_id):
            return False                           # أحد تكلم (أو بدأت فعالية) وهي تكتب ← ما تقاطع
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
        st.last_at, st.target, st.pings = sent_at, 0.0, 0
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


async def tick(now: float | None = None) -> int:
    """فحص كل القروبات مرة. يرجّع كم سالفة بدأت."""
    now = time.time() if now is None else now
    if config.initiatives_disabled() or not service.READY:
        return 0
    if not _ACTIVATION_LOADED["done"]:
        try:
            await load_activation()
        except Exception:  # noqa: BLE001
            log.exception("🌸 قراءة «تنشيط القروب» فشلت")
            return 0                                # ما نعرف مين موقفها: ما نبدأ شي هالمرة
    started = 0
    for group in await settings.enabled_groups():
        chat_id = group.chat_id
        if chat_id not in _STATE:
            await load(chat_id, now)
        verdict = decide(chat_id, group, now, ai_left=ai.budget_left(), ai_limit=ai.daily_limit())
        if verdict == "call":
            state(chat_id).last_call = now          # المحاولة الجاية بعد دقيقتين حتى لو ما لقت أحد
            _spawn(run_call(chat_id, now))
            started += 1
        elif verdict == "go":
            from zina.social import events

            st = state(chat_id)
            if await events.auto_due(chat_id, st.unanswered + (1 if st.open_id else 0), now):
                _spawn(run_event(chat_id, now))     # القروب ميت: فعالية بدل سالفة
            elif st.pings < PINGS_BEFORE_TOPIC:
                _spawn(run_ping(chat_id, now))      # «وين الناس؟» وأخواتها
            else:
                _spawn(run_tenth(chat_id, group, now))
            started += 1
    return started


async def silent_people(chat_id: int, now: float, rng=random) -> list[tuple[int, str, str]]:
    """[(عضو، اسم، يوزر)] ناس تعرفهم نايا بالقروب وساكتين دحين — ما نادتهم آخر ساعتين."""
    active = activity.recent_speakers(chat_id, FEW_WINDOW, now)
    from zina.social import names, stars

    since = stars.local_day(now) - KNOWN_DAYS
    # name مع MAX(day) بـ SQLite = الاسم من آخر يوم كتب فيه
    rows = await db.all_rows(
        "SELECT user_id, name, MAX(day) AS last_day, SUM(msgs) AS total FROM social_member_days "
        "WHERE chat_id=? AND day>=? GROUP BY user_id ORDER BY last_day DESC, total DESC LIMIT 60",
        (chat_id, since),
    )
    pool = []
    for user_id, saved, _last_day, _total in rows:
        user_id = int(user_id)
        if user_id in active or user_id == service.ME_ID:
            continue
        if now - _CALLED.get((chat_id, user_id), float("-inf")) < CALL_REPEAT:
            continue
        name = names.known(user_id) or stars._NAMES.get((chat_id, user_id), "") or (saved or "")
        if name:
            pool.append((user_id, name))
    if not pool:
        return []
    picked = rng.sample(pool[:15], min(CALL_PICK, len(pool[:15])))
    usernames = await _usernames(chat_id, [uid for uid, _ in picked])
    return [(uid, name, usernames.get(uid, "")) for uid, name in picked]


async def _usernames(chat_id: int, user_ids: list[int]) -> dict[int, str]:
    """اليوزرات من دليل زينا (user_group_directory) — قراءة بس."""
    out = {uid: context.username_of(uid) for uid in user_ids if context.username_of(uid)}
    missing = [uid for uid in user_ids if uid not in out]
    if not missing:
        return out
    try:
        from zina.db import all_rows as zina_rows

        marks = ",".join("?" * len(missing))
        for uid, username in await zina_rows(
                f"SELECT user_id, username FROM user_group_directory WHERE chat_id=? AND user_id IN ({marks})",
                (chat_id, *missing)):
            if username:
                out[int(uid)] = str(username).lstrip("@")
    except Exception:  # noqa: BLE001
        log.debug("naya usernames", exc_info=True)
    return out


def tag_people(text: str, people: list[tuple[int, str, str]]) -> str:
    """الاسم ← رابط لحسابه (مش يوزر ولا آيدي). اللي ما انذكر بالكلام ينضاف بالآخر."""
    from zina.social import mentions

    missing = []
    for user_id, name, _username in people:
        tag = mentions.link(user_id, name)
        text, count = mentions.replace_outside_links(text, name, tag)
        if not count:
            missing.append(tag)
    if missing:
        text = f"{text.rstrip()} {' '.join(missing)}"
    return text


async def run_call(chat_id: int, now: float | None = None, *, ask: bool = False) -> bool:
    """القروب يسولف بس قليلين: نايا تنادي بالمنشن ناس تعرفهم وساكتين وتدخلهم بالسالفة.

    ask=True (العاشرة والقروب ساكت): تنادي شخص واحد باسمه وتسأله سؤال.
    """
    now = time.time() if now is None else now
    if chat_id in _RUNNING:
        return False
    _RUNNING.add(chat_id)
    clock = time.monotonic()
    try:
        people = await silent_people(chat_id, now)
        if ask:
            people = people[:1]
        if not people:
            return False
        lines = context.recent(chat_id, 8, now=now)
        talkers = context.speakers(lines, limit=FEW_MAX)
        if ask:
            prompt = persona.ask_member_prompt(
                people[0][1], transcript=context.transcript(lines),
                part_of_day=PART_LABELS[part_of_day(activity.local_hour(now))])
        else:
            prompt = persona.call_quiet_prompt(
                transcript=context.transcript(lines), talkers=talkers, quiet=[p[1] for p in people])
        try:
            from zina.social import group_memory

            summary = await group_memory.summary_for_prompt(chat_id)
            raw = await ai.chat([
                {"role": "system", "content": persona.system_prompt("normal", group_memory=summary)},
                {"role": "user", "content": prompt},
            ], max_tokens=160)
        except AIUnavailable as exc:
            log.info("🌸 نايا ما نادت الساكتين (الذكاء مو متاح): %s", exc)
            return False
        text = style.clean_reply(raw, previous=context.naya_recent_texts(chat_id))
        if not text:
            return False
        from zina.social.events import core as events

        if events.running(chat_id) or not settings.is_enabled_cached(chat_id) or not activation_on(chat_id):
            return False
        await service.typing(chat_id)
        from zina.social import talk

        if talk.human_delay_enabled():
            await _sleep(talk.typing_seconds(text))
        if not await service.send(chat_id, tag_people(text, people), context_text=text):
            return False
        sent_at = time.time()
        st = state(chat_id)
        st.last_call = sent_at
        if ask:
            st.last_at, st.target, st.pings = now + (time.monotonic() - clock), 0.0, 0
        for user_id, _name, _username in people:
            _CALLED[(chat_id, user_id)] = sent_at
        if len(_CALLED) > 5000:
            _CALLED.pop(next(iter(_CALLED)))
        log.info("🌸 نايا نادت %s ساكتين في %s", len(people), chat_id)
        return True
    except Exception:  # noqa: BLE001
        log.exception("🌸 نداء الساكتين فشل")
        return False
    finally:
        _RUNNING.discard(chat_id)


def pick_ping(chat_id: int, rng=random) -> str:
    st = state(chat_id)
    choices = [p for p in PINGS if p not in st.recent_pings] or list(PINGS)
    return rng.choice(choices)


async def run_ping(chat_id: int, now: float | None = None) -> bool:
    """رسالة قصيرة كأنها بنت تسأل («وين الناس؟»...) — بدون ذكاء."""
    now = time.time() if now is None else now
    if chat_id in _RUNNING:
        return False
    _RUNNING.add(chat_id)
    st = state(chat_id)
    try:
        text = pick_ping(chat_id)
        before = activity.last_human(chat_id)
        await service.typing(chat_id)
        from zina.social import talk

        if talk.human_delay_enabled():
            await _sleep(min(2.5, talk.typing_seconds(text)))
        from zina.social.events import core as events

        if activity.last_human(chat_id) != before or not settings.is_enabled_cached(chat_id) \
                or events.running(chat_id) or not activation_on(chat_id):
            return False                           # أحد تكلم وهي تكتب ← خلاص القروب صحي
        if not await service.send(chat_id, text):
            st.retry_at = now + AI_FAIL_RETRY
            return False
        st.last_at, st.target = now, 0.0           # وقت الفحص ← الجاية بالضبط بعد دقيقتين
        st.pings += 1
        st.recent_pings = (st.recent_pings + [text])[-8:]
        log.info("🌸 نايا: %s (%s/%s) في %s", text, st.pings, PINGS_BEFORE_TOPIC, chat_id)
        return True
    except Exception:  # noqa: BLE001
        log.exception("🌸 رسالة نايا القصيرة فشلت")
        st.retry_at = now + AI_FAIL_RETRY
        return False
    finally:
        _RUNNING.discard(chat_id)


async def run_tenth(chat_id: int, group: settings.GroupSettings, now: float | None = None, rng=random) -> bool:
    """العاشرة: تسأل واحد تعرفه باسمه (رابط لحسابه)، أو تفتح سالفة."""
    now = time.time() if now is None else now
    if rng.random() < ASK_CHANCE and await run_call(chat_id, now, ask=True):
        return True
    return await run(chat_id, group, now)


async def run_event(chat_id: int, now: float | None = None) -> bool:
    """نايا تبدأ فعالية لحالها (زينا ينزل البطاقة وهي تعلّق)."""
    now = time.time() if now is None else now
    if chat_id in _RUNNING:
        return False
    _RUNNING.add(chat_id)
    st = state(chat_id)
    try:
        from zina.social import events

        if await events.auto_start(chat_id, now):
            st.unanswered, st.open_id, st.target = 0, 0, 0.0
            log.info("🌸 نايا بدأت فعالية في %s", chat_id)
            return True
        st.retry_at = now + AI_FAIL_RETRY
        return False
    except Exception:  # noqa: BLE001
        log.exception("🌸 بدء فعالية فشل")
        st.retry_at = now + AI_FAIL_RETRY
        return False
    finally:
        _RUNNING.discard(chat_id)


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
    """سطر للوحة و«حالة نايا»."""
    now = time.time() if now is None else now
    if chat_id not in _STATE:
        await load(chat_id, now)
    st = state(chat_id)
    if st.day != _day(now):
        st.day, st.today = _day(now), 0
    low, high = silence_range(group.activity_level)
    if config.initiatives_disabled():
        return "• تشغيل القروب: ❌ موقف من السيرفر (SOCIAL_INITIATIVES=0)"
    if not _ACTIVATION_LOADED["done"]:
        try:
            await load_activation()
        except Exception:  # noqa: BLE001
            log.debug("activation flags", exc_info=True)
    if not activation_on(chat_id):
        return "• تنشيط القروب: ⛔ معطّل (تسولف لو كلموها بس)"
    wait = "دقيقتين" if low == high == 120 else (
        f"{low // 60} دقايق" if low == high else f"{low // 60}–{high // 60} دقايق")
    return (f"• تشغيل القروب: لو سكت كل {wait} رسالة قصيرة («وين الناس؟»)، والعاشرة سالفة أو تسأل أحد باسمه، "
            f"ولو يسولفون 3 أو أقل تنادي الساكتين (اليوم فتحت {st.today})")


def forget(chat_id: int) -> None:
    _STATE.pop(chat_id, None)
    _EVENT_END.pop(chat_id, None)
    for key in [k for k in _CALLED if k[0] == chat_id]:
        _CALLED.pop(key, None)
