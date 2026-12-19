"""«نجوم القروب 🏆» (المرحلة 5): نجوم على التفاعل الحقيقي — مو على كثرة الرسائل.

من وين تجي النجوم (وكل وحدة لها حد يومي عشان ما أحد يلعب بالنظام):
- ⭐ ترد على عضو ثاني (سالفة بينكم): نجمة — بالكثير 10 باليوم، و3 بس على نفس الشخص.
- ✨ أول واحد يرد على سالفة فتحتها نايا (صحّى القروب): نجمتين — بالكثير 3 مرات باليوم.
- 🤝 ترد على عضو جديد (دخل آخر 24 ساعة) = ترحيب: نجمتين — مرة لكل جديد، بالكثير 5 باليوم.
- 🎉 نقاط الفعاليات (مع أو ضد، خمن المشهور، ملك الضحك، فريق ضد فريق...).
الرسالة العادية بدون تفاعل = صفر. والأوامر (رفع، كتم، ايدي...) ما تنحسب.

الترتيب أسبوعي (من السبت) وشهري بتوقيت القروب. نهاية كل فترة: أول 3 ياخذوا وسام + نقاط بنك زينا
(عن طريق bank.apply_points بمفتاح ما يتكرر — لو انعاد التشغيل ما تنصرف مرتين).
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, timedelta

from zina.social import config, db, settings

log = logging.getLogger("zina.social.stars")

REPLY_STARS, REPLY_DAILY_CAP, PAIR_DAILY_CAP = 1, 10, 3
SPARK_STARS, SPARK_DAILY_CAP = 2, 3
WELCOME_STARS, WELCOME_DAILY_CAP = 2, 5
NEWCOMER_WINDOW = 24 * 3600
MIN_STARS = 5                                   # أقل من كذا ما ياخذ وسام
WEEK_PRIZES = (100, 60, 30)                     # نقاط بنك زينا
MONTH_PRIZES = (300, 200, 100)
WEEK_BADGES = ("🥇 نجم الأسبوع", "🥈 وصيف الأسبوع", "🥉 ثالث الأسبوع")
MONTH_BADGES = ("👑 نجم الشهر", "💎 وصيف الشهر", "🌟 ثالث الشهر")
ANNOUNCE_HOUR = 10                              # إعلان الفائزين والتقارير: السبت (وأول الشهر) من الساعة 10 الصبح
KEEP_DAYS = 100
FLUSH_SECONDS = 60
AWARD_CHECK_SECONDS = 10 * 60

_DAYS: dict[tuple[int, int, int], list[int]] = {}         # (قروب، عضو، يوم) ← [رسائل، ردود، نجوم] لسا ما انكتبت
_NAMES: dict[tuple[int, int], str] = {}
_CAPS: dict[tuple, int] = {}
_NEWCOMERS: dict[int, dict[int, float]] = {}
_WELCOMED: set[tuple[int, int, int]] = set()
_COMMANDS: dict[str, tuple[str, ...]] = {}


# ---------------------------------------------------------------- الوقت (بتوقيت القروب)
def local_day(ts: float | None = None) -> int:
    return int(((time.time() if ts is None else ts) + config.tz_offset() * 3600) // 86400)


def local_hour(ts: float | None = None) -> int:
    return int(((time.time() if ts is None else ts) + config.tz_offset() * 3600) // 3600) % 24


def day_epoch(day: int) -> int:
    return day * 86400 - config.tz_offset() * 3600


def day_date(day: int) -> date:
    return date(1970, 1, 1) + timedelta(days=day)


def date_day(value: date) -> int:
    return (value - date(1970, 1, 1)).days


def week_start(day: int) -> int:
    """أول الأسبوع = السبت (1970-01-01 كان خميس)."""
    return day - ((day + 5) % 7)


def month_bounds(day: int) -> tuple[int, int]:
    d = day_date(day)
    first = d.replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return date_day(first), date_day(following)


def period_range(kind: str, day: int) -> tuple[int, int]:
    if kind == "month":
        return month_bounds(day)
    start = week_start(day)
    return start, start + 7


# ---------------------------------------------------------------- التسجيل (بالرام وبعدين بالقاعدة)
def is_command(text: str) -> bool:
    text = " ".join((text or "").split())
    if not text:
        return False
    if text.startswith(("/", ".", "!")):
        return True
    from zina.member_lookup import is_lookup_command

    if is_lookup_command(text):
        return True
    if "list" not in _COMMANDS:
        try:
            from zina.command_locks import KNOWN_COMMANDS

            _COMMANDS["list"] = tuple(sorted(set(KNOWN_COMMANDS), key=len, reverse=True))
        except Exception:  # noqa: BLE001
            _COMMANDS["list"] = ()
    return any(text == c or text.startswith(c + " ") for c in _COMMANDS["list"])


def _capped(key: tuple, cap: int) -> bool:
    if _CAPS.get(key, 0) >= cap:
        return True
    _CAPS[key] = _CAPS.get(key, 0) + 1
    return False


def _row(chat_id: int, user_id: int, day: int) -> list[int]:
    return _DAYS.setdefault((chat_id, user_id, day), [0, 0, 0])


def _give(chat_id: int, user_id: int, day: int, stars: int, kind: str, cap: int) -> bool:
    if _capped((chat_id, user_id, day, kind), cap):
        return False
    _row(chat_id, user_id, day)[2] += stars
    return True


def observe(message, *, naya_id: int = 0, now: float | None = None) -> None:
    """رسالة وحدة (بدون نصها). سريع ولا يلمس القاعدة."""
    chat = getattr(message, "chat", None)
    if chat is None or chat.type not in {"group", "supergroup"} or not settings.is_enabled_cached(chat.id):
        return
    now = time.time() if now is None else now
    joins = getattr(message, "new_chat_members", None)
    if joins:
        fresh = _NEWCOMERS.setdefault(chat.id, {})
        for member in joins:
            if not getattr(member, "is_bot", False) and member.id != naya_id:
                fresh[member.id] = now
        return
    user = getattr(message, "from_user", None)
    if user is None or user.is_bot or user.id == naya_id:
        return
    day = local_day(now)
    _row(chat.id, user.id, day)[0] += 1
    from zina.social import names

    name = names.full(user)                        # R79: الاسم كامل مثل ما هو (حتى الرموز)
    if name:
        _NAMES[(chat.id, user.id)] = name
    reply = getattr(message, "reply_to_message", None)
    target = getattr(reply, "from_user", None) if reply else None
    if target is None or target.is_bot or target.id in (user.id, naya_id):
        return
    _row(chat.id, user.id, day)[1] += 1
    if is_command(getattr(message, "text", None) or getattr(message, "caption", None) or ""):
        return
    joined = _NEWCOMERS.get(chat.id, {}).get(target.id)
    if joined and now - joined <= NEWCOMER_WINDOW and (chat.id, user.id, target.id) not in _WELCOMED:
        if _give(chat.id, user.id, day, WELCOME_STARS, "welcome", WELCOME_DAILY_CAP):
            _WELCOMED.add((chat.id, user.id, target.id))
            return
    if not _capped((chat.id, user.id, day, "pair", target.id), PAIR_DAILY_CAP):
        _give(chat.id, user.id, day, REPLY_STARS, "reply", REPLY_DAILY_CAP)


def spark(chat_id: int, user_id: int, now: float | None = None) -> None:
    """أول واحد رد على سالفة نايا."""
    if settings.is_enabled_cached(chat_id):
        _give(chat_id, user_id, local_day(now), SPARK_STARS, "spark", SPARK_DAILY_CAP)


async def flush() -> int:
    if not _DAYS and not _NAMES:
        return 0
    pending, names_now = dict(_DAYS), dict(_NAMES)
    _DAYS.clear()
    _NAMES.clear()
    rows = [(c, u, d, v[0], v[1], v[2], names_now.get((c, u), "")) for (c, u, d), v in pending.items()]
    named = {(c, u) for c, u, *_ in rows}
    today = local_day()
    rows += [(c, u, today, 0, 0, 0, n) for (c, u), n in names_now.items() if (c, u) not in named]
    try:
        await db.executemany(
            "INSERT INTO social_member_days(chat_id, user_id, day, msgs, replies, stars, name) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(chat_id, user_id, day) DO UPDATE SET msgs=msgs+excluded.msgs, replies=replies+excluded.replies, "
            "stars=stars+excluded.stars, name=CASE WHEN excluded.name!='' THEN excluded.name ELSE name END",
            rows,
        )
    except Exception:  # noqa: BLE001
        for key, values in pending.items():                    # نرجعها للرام ونحاول بعدين
            row = _DAYS.setdefault(key, [0, 0, 0])
            for i in range(3):
                row[i] += values[i]
        for key, name in names_now.items():
            _NAMES.setdefault(key, name)
        raise
    _prune_ram()
    return len(rows)


def _prune_ram(now: float | None = None) -> None:
    now = time.time() if now is None else now
    today = local_day(now)
    for key in [k for k in _CAPS if k[2] < today]:
        _CAPS.pop(key, None)
    for chat_id, fresh in list(_NEWCOMERS.items()):
        for user_id in [u for u, t in fresh.items() if now - t > NEWCOMER_WINDOW]:
            fresh.pop(user_id, None)
            for key in [k for k in _WELCOMED if k[0] == chat_id and k[2] == user_id]:
                _WELCOMED.discard(key)
        if not fresh:
            _NEWCOMERS.pop(chat_id, None)


def forget(chat_id: int) -> None:
    for store in (_DAYS, _CAPS):
        for key in [k for k in store if k[0] == chat_id]:
            store.pop(key, None)
    for key in [k for k in _NAMES if k[0] == chat_id]:
        _NAMES.pop(key, None)
    _NEWCOMERS.pop(chat_id, None)
    for key in [k for k in _WELCOMED if k[0] == chat_id]:
        _WELCOMED.discard(key)


# ---------------------------------------------------------------- الترتيب
async def names_for(chat_id: int) -> dict[int, str]:
    from zina.social import names

    rows = await db.all_rows("SELECT user_id, name FROM social_member_days WHERE chat_id=? AND name!='' ORDER BY day",
                             (chat_id,))
    found = {int(u): n for u, n in rows}
    found.update({u: n for (c, u), n in _NAMES.items() if c == chat_id})
    for user_id in list(found):
        found[user_id] = names.known(user_id) or found[user_id]
    return found


async def totals(chat_id: int, start_day: int, end_day: int) -> list[tuple[int, int, str]]:
    """[(عضو، نجوم، اسم)] من الأكثر — للفترة [start_day, end_day)."""
    scores: dict[int, int] = {}
    for user_id, stars in await db.all_rows(
            "SELECT user_id, SUM(stars) FROM social_member_days WHERE chat_id=? AND day>=? AND day<? GROUP BY user_id",
            (chat_id, start_day, end_day)):
        scores[int(user_id)] = scores.get(int(user_id), 0) + int(stars or 0)
    for user_id, points in await db.all_rows(
            "SELECT user_id, SUM(points) FROM social_event_points WHERE chat_id=? AND at>=? AND at<? GROUP BY user_id",
            (chat_id, day_epoch(start_day), day_epoch(end_day))):
        scores[int(user_id)] = scores.get(int(user_id), 0) + int(points or 0)
    for (c, u, d), values in _DAYS.items():
        if c == chat_id and start_day <= d < end_day:
            scores[u] = scores.get(u, 0) + values[2]
    found = await names_for(chat_id) if scores else {}
    ranked = sorted(((u, s) for u, s in scores.items() if s > 0), key=lambda item: (-item[1], item[0]))
    return [(u, s, found.get(u) or "عضو") for u, s in ranked]


def _esc(text: str) -> str:
    import html

    return html.escape(text or "", quote=False)


MEDALS = ("🥇", "🥈", "🥉")
HOW = ("<i>النجوم من: الرد على بعض ⭐ · أول رد على سوالف نايا ✨ · الترحيب بالجدد 🤝 · الفعاليات 🎉 — "
       "مو من كثرة الرسائل</i>")


async def board_text(chat_id: int, kind: str = "week", now: float | None = None, limit: int = 10) -> str:
    today = local_day(now)
    start, end = period_range(kind, today)
    ranked = await totals(chat_id, start, end)
    label = "الأسبوع" if kind == "week" else "الشهر"
    lines = [f"🏆 <b>نجوم القروب — {label}</b>"]
    if not ranked:
        lines.append("\nلسا محد جمع نجوم هال" + ("أسبوع" if kind == "week" else "شهر") + " 👀 ردّوا على بعض وشاركوا بالفعاليات!")
    for i, (_uid, stars, name) in enumerate(ranked[:limit]):
        mark = MEDALS[i] if i < 3 else f"{i + 1}."
        lines.append(f"{mark} {_esc(name)} — {stars} ⭐")
    left = max(0, end - today - 1)
    lines.append(f"\n⏳ باقي {left} يوم" if left else "\n⏳ آخر يوم!")
    lines.append(HOW)
    return "\n".join(lines)


async def badges_of(chat_id: int, user_id: int) -> list[tuple[str, int]]:
    rows = await db.all_rows("SELECT badge, COUNT(*) FROM social_badges WHERE chat_id=? AND user_id=? GROUP BY badge",
                             (chat_id, user_id))
    order = {b: i for i, b in enumerate(MONTH_BADGES + WEEK_BADGES)}
    return sorted(((b, int(n)) for b, n in rows), key=lambda item: order.get(item[0], 99))


async def mine_text(chat_id: int, user, now: float | None = None) -> str:
    from zina.social import names

    today = local_day(now)
    lines = [f"⭐ <b>نجومك يا {_esc(names.full(user) or 'عضو')}</b>"]
    for kind, label in (("week", "الأسبوع"), ("month", "الشهر")):
        ranked = await totals(chat_id, *period_range(kind, today))
        place = next((i for i, item in enumerate(ranked) if item[0] == user.id), None)
        if place is None:
            lines.append(f"• {label}: 0 ⭐")
        else:
            lines.append(f"• {label}: {ranked[place][1]} ⭐ (المركز {place + 1} من {len(ranked)})")
    badges = await badges_of(chat_id, user.id)
    lines.append("• أوسمتك: " + ("، ".join(f"{b}{' ×' + str(n) if n > 1 else ''}" for b, n in badges) if badges else "لسا 🤞"))
    return "\n".join(lines)


# ---------------------------------------------------------------- نهاية الأسبوع/الشهر
def period_key(kind: str, start_day: int) -> str:
    d = day_date(start_day)
    return f"M{d:%Y-%m}" if kind == "month" else f"W{d:%Y-%m-%d}"


def due_periods(now: float | None = None) -> list[tuple[str, int, int]]:
    """الفترات اللي خلصت ولازم ينعلن فائزينها: [(نوع، بداية، نهاية)]."""
    now = time.time() if now is None else now
    today = local_day(now)
    found = []
    this_week = week_start(today)
    if today > this_week or local_hour(now) >= ANNOUNCE_HOUR:
        found.append(("week", this_week - 7, this_week))
    month_start, _ = month_bounds(today)
    if today > month_start or local_hour(now) >= ANNOUNCE_HOUR:
        found.append(("month", month_bounds(month_start - 1)[0], month_start))
    return found


async def done(chat_id: int, key: str) -> bool:
    return bool(await db.one("SELECT 1 FROM social_awards WHERE chat_id=? AND period=?", (chat_id, key)))


async def mark_done(chat_id: int, key: str, detail: str = "") -> None:
    await db.execute("INSERT OR IGNORE INTO social_awards(chat_id, period, detail, at) VALUES(?,?,?,?)",
                     (chat_id, key, detail[:300], int(time.time())))


async def award(chat_id: int, kind: str, start_day: int, end_day: int) -> list[tuple[int, int, str]]:
    """يوزع الأوسمة والنقاط للفترة (مرة وحدة بس). يرجّع الفائزين."""
    key = period_key(kind, start_day)
    if await done(chat_id, key):
        return []
    winners = [w for w in await totals(chat_id, start_day, end_day) if w[1] >= MIN_STARS][:3]
    badges, prizes = (MONTH_BADGES, MONTH_PRIZES) if kind == "month" else (WEEK_BADGES, WEEK_PRIZES)
    from zina import bank

    for rank, (user_id, stars, _name) in enumerate(winners):
        await db.execute("INSERT OR IGNORE INTO social_badges(chat_id, user_id, badge, period, rank, stars, at) "
                         "VALUES(?,?,?,?,?,?,?)", (chat_id, user_id, badges[rank], key, rank + 1, stars, int(time.time())))
        try:
            await bank.apply_points(chat_id, user_id, prizes[rank], f"{badges[rank]} (نايا)",
                                    f"naya-stars:{chat_id}:{key}:{rank + 1}")
        except Exception:  # noqa: BLE001
            log.exception("🏆 نقاط البنك ما انصرفت (بتنعاد بنفس المفتاح)")
            raise
    await mark_done(chat_id, key, " | ".join(f"{u}:{s}" for u, s, _ in winners))
    if winners:
        await _announce(chat_id, kind, winners, prizes)
    return winners


async def _announce(chat_id: int, kind: str, winners, prizes) -> None:
    from zina.social.events import core

    label = "الأسبوع" if kind == "week" else "الشهر"
    badges = MONTH_BADGES if kind == "month" else WEEK_BADGES
    lines = [f"🏆 <b>نجوم {label}!</b>\n"]
    for rank, (_uid, stars, name) in enumerate(winners):
        lines.append(f"{badges[rank]}: <b>{_esc(name)}</b> — {stars} ⭐ (+{prizes[rank]} نقطة بالبنك)")
    lines.append("\nمبروك! والفترة الجديدة بدأت من الصفر — «نجومي» تشوف نجومك.")
    message_id = await core.send(chat_id, "\n".join(lines))
    names = "، ".join(name for _u, _s, name in winners)
    core.comment(chat_id, f"انعلن نجوم {label} بالقروب: {names} (الأول {winners[0][2]}). باركي لهم بخفة دم "
                 "وشجعي الباقين يتفاعلوا الفترة الجاية.", reply_to=message_id or None)


async def tick(now: float | None = None) -> int:
    """يتأكد من فائزين الأسبوع/الشهر اللي خلص + التقارير. يرجّع كم فترة انعلنت."""
    from zina.social import report

    count = 0
    for group in await settings.enabled_groups():
        for kind, start, end in due_periods(now):
            try:
                if await award(group.chat_id, kind, start, end):
                    count += 1
            except Exception:  # noqa: BLE001
                log.exception("🏆 توزيع النجوم فشل في %s", group.chat_id)
        try:
            await report.weekly_tick(group.chat_id, now)
        except Exception:  # noqa: BLE001
            log.exception("📊 التقرير الأسبوعي فشل في %s", group.chat_id)
    return count


async def worker() -> None:
    last_check = float("-inf")
    while True:
        await asyncio.sleep(FLUSH_SECONDS)
        try:
            await flush()
        except Exception:  # noqa: BLE001
            log.exception("🏆 حفظ النجوم فشل")
        if time.monotonic() - last_check >= AWARD_CHECK_SECONDS:
            last_check = time.monotonic()
            try:
                await tick()
            except Exception:  # noqa: BLE001
                log.exception("🏆 فحص النجوم فشل")
