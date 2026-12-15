"""تقرير صاحب القروب 📊 (المرحلة 5).

- بالخاص من زينا، وبطلب صاحب القروب بس (اشتراك يدوي «تفعيل تقرير نايا»، ويوقفه «تعطيل تقرير نايا»).
- أرقام بس: بدون نص أي رسالة، بدون أرقام جوالات ولا معرفات ولا منشن — أسماء أول 3 نجوم بس.
- مقارنة بالفترة اللي قبلها (الأسبوع باللي قبله). يوصل كل سبت الصبح، و«تقرير نايا» يرسله دحين (آخر 7 أيام).
"""
from __future__ import annotations

import html
import logging
import time

from zina.social import activity, db, stars

log = logging.getLogger("zina.social.report")

COOLDOWN = 10 * 60
_LAST: dict[tuple[int, int], float] = {}


# ---------------------------------------------------------------- الاشتراك
async def subscribe(chat_id: int, user_id: int) -> None:
    await db.execute("INSERT OR IGNORE INTO social_report_subs(chat_id, user_id, created_at) VALUES(?,?,?)",
                     (chat_id, user_id, int(time.time())))


async def unsubscribe(chat_id: int, user_id: int) -> bool:
    found = await is_subscribed(chat_id, user_id)
    await db.execute("DELETE FROM social_report_subs WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return found


async def is_subscribed(chat_id: int, user_id: int) -> bool:
    return bool(await db.one("SELECT 1 FROM social_report_subs WHERE chat_id=? AND user_id=?", (chat_id, user_id)))


async def subscribers(chat_id: int) -> list[int]:
    return [int(r[0]) for r in await db.all_rows("SELECT user_id FROM social_report_subs WHERE chat_id=?", (chat_id,))]


def allowed(chat_id: int, user_id: int, now: float | None = None) -> bool:
    now = time.monotonic() if now is None else now
    if now - _LAST.get((chat_id, user_id), float("-inf")) < COOLDOWN:
        return False
    _LAST[(chat_id, user_id)] = now
    return True


# ---------------------------------------------------------------- الأرقام
async def collect(chat_id: int, start_ts: float, end_ts: float) -> dict:
    first_hour, last_hour = int(start_ts // 3600), int(end_ts // 3600)
    messages = replies = joins = 0
    by_hour: dict[int, int] = {}
    rows = await db.all_rows("SELECT hour, messages, replies, joins FROM social_activity "
                             "WHERE chat_id=? AND hour>=? AND hour<?", (chat_id, first_hour, last_hour))
    extra = [(h, *v) for (c, h), v in activity._COUNTS.items() if c == chat_id and first_hour <= h < last_hour]
    for hour, m, r, j in [*rows, *extra]:
        messages, replies, joins = messages + m, replies + r, joins + j
        local = activity.local_hour(int(hour) * 3600)
        by_hour[local] = by_hour.get(local, 0) + m
    first_day, last_day = stars.local_day(start_ts), stars.local_day(end_ts - 1) + 1      # يشمل يوم النهاية لو وسط اليوم
    active = {int(r[0]) for r in await db.all_rows(
        "SELECT DISTINCT user_id FROM social_member_days WHERE chat_id=? AND day>=? AND day<? AND msgs>0",
        (chat_id, first_day, last_day))}
    active |= {u for (c, u, d), v in stars._DAYS.items() if c == chat_id and first_day <= d < last_day and v[0]}
    topics = await db.one("SELECT COUNT(*), COALESCE(SUM(answered), 0) FROM social_initiatives "
                          "WHERE chat_id=? AND at>=? AND at<?", (chat_id, int(start_ts), int(end_ts)))
    events = await db.one("SELECT COUNT(*), COALESCE(SUM(participants), 0) FROM social_events "
                          "WHERE chat_id=? AND started_at>=? AND started_at<?", (chat_id, int(start_ts), int(end_ts)))
    ranked = await stars.totals(chat_id, first_day, last_day)
    peak = max(by_hour.items(), key=lambda item: item[1])[0] if any(by_hour.values()) else None
    return {
        "messages": messages, "replies": replies, "joins": joins, "active": len(active),
        "topics": int(topics[0] or 0), "answered": int(topics[1] or 0),
        "events": int(events[0] or 0), "players": int(events[1] or 0),
        "stars": sum(s for _u, s, _n in ranked), "top": [(n, s) for _u, s, n in ranked[:3]], "peak": peak,
    }


def _change(now_value: int, before: int) -> str:
    if before <= 0:
        return " (جديد)" if now_value > 0 else ""
    percent = round((now_value - before) * 100 / before)
    if percent == 0:
        return " (نفس اللي قبل)"
    return f" ({'↑' if percent > 0 else '↓'} {abs(percent)}%)"


def _clock(hour: int) -> str:
    shown = 12 if hour % 12 == 0 else hour % 12
    return f"{shown}{'ص' if hour < 12 else 'م'}"


def tip(cur: dict) -> str:
    if cur["messages"] < 30:
        return "القروب هادي — شغّلوا فعالية مثل «من معنا» أو «ملك الضحك»، ونايا بتكمل تفتح سوالف."
    if cur["replies"] * 5 < cur["messages"]:
        return "الأعضاء يكتبوا بس قليل يردوا على بعض — «مع أو ضد» تفتح نقاش بينهم."
    if cur["topics"] and cur["answered"] * 3 < cur["topics"]:
        return "أغلب سوالف نايا محد رد عليها — جرّبوا «فريق ضد فريق» تحمّس الناس."
    if cur["events"] == 0:
        return "ما صار ولا فعالية — اكتبوا «فعاليات» بالقروب وجرّبوا وحدة."
    return "القروب ماشي زين 👏 كمّلوا على الفعاليات."


def render(title: str, label: str, cur: dict, prev: dict) -> str:
    def line(icon, text, key):
        return f"{icon} {text}: {cur[key]}{_change(cur[key], prev[key])}"

    lines = [f"📊 <b>تقرير نايا — {html.escape(title, quote=False)}</b>", f"<i>{label} (مقارنة باللي قبله)</i>\n",
             line("💬", "الرسائل", "messages"),
             line("🔁", "ردود الأعضاء على بعض", "replies"),
             line("👥", "أعضاء تكلموا", "active"),
             line("🆕", "أعضاء جدد", "joins"),
             line("⭐", "نجوم التفاعل", "stars"),
             f"🌸 سوالف نايا: {cur['topics']} (رد عليها الأعضاء: {cur['answered']})",
             f"🎉 فعاليات: {cur['events']} (المشاركات: {cur['players']})"]
    if cur["peak"] is not None:
        lines.append(f"🕘 أنشط ساعة: {_clock(cur['peak'])}")
    if cur["top"]:
        lines.append("🏆 الأكثر تفاعل: " + "، ".join(f"{html.escape(n, quote=False)} ({s}⭐)" for n, s in cur["top"]))
    lines.append(f"\n💡 {tip(cur)}")
    lines.append("<i>أرقام بس — بدون نص رسائل ولا أرقام أحد. لإيقاف التقرير: «تعطيل تقرير نايا» بالقروب.</i>")
    return "\n".join(lines)


async def _title(chat_id: int) -> str:
    from zina.social import service

    try:
        chat = await service.BOT.get_chat(chat_id)
        return chat.title or "القروب"
    except Exception:  # noqa: BLE001
        return "القروب"


async def build(chat_id: int, start_ts: float, end_ts: float, label: str) -> str:
    cur = await collect(chat_id, start_ts, end_ts)
    prev = await collect(chat_id, start_ts - (end_ts - start_ts), start_ts)
    return render(await _title(chat_id), label, cur, prev)


async def build_recent(chat_id: int, now: float | None = None) -> str:
    now = time.time() if now is None else now
    await stars.flush()
    return await build(chat_id, now - 7 * 86400, now, "آخر 7 أيام")


async def send_private(user_id: int, text: str) -> bool:
    """زينا يرسل بالخاص. يفشل لو العضو ما فتح خاص البوت (ما نقدر نبدأ محادثة)."""
    from zina.social import service

    if service.BOT is None:
        return False
    try:
        await service.BOT.send_message(user_id, text)
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("📊 ما قدرت أرسل التقرير بالخاص لـ %s: %s", user_id, exc)
        return False


async def _group_log_target(chat_id: int) -> int | None:
    from zina.db import one as main_one      # الوجهات بقاعدة زينا الأساسية (مش قاعدة نايا)

    try:
        row = await main_one("SELECT target_chat_id FROM developer_alert_destinations WHERE scope='group' "
                             "AND source_chat_id=?", (chat_id,))
    except Exception:  # noqa: BLE001
        return None
    return int(row[0]) if row else None


async def _send_group_log(chat_id: int, text: str) -> bool:
    from zina.developer_alerts import send_group_log
    from zina.social import service

    if service.BOT is None:
        return False
    try:
        return await send_group_log(service.BOT, chat_id, "🌸 <b>تقرير نايا الأسبوعي</b>\n\n" + text)
    except Exception as exc:  # noqa: BLE001
        log.info("📊 ما قدرت أرسل التقرير لقناة سجل %s: %s", chat_id, exc)
        return False


async def weekly_tick(chat_id: int, now: float | None = None) -> int:
    """كل سبت الصبح: تقرير الأسبوع اللي خلص للمشتركين. يرجّع كم واحد وصله."""
    due = [p for p in stars.due_periods(now) if p[0] == "week"]
    if not due:
        return 0
    _kind, start_day, end_day = due[0]
    key = "R" + stars.period_key("week", start_day)
    if await stars.done(chat_id, key):
        return 0
    subs = await subscribers(chat_id)
    sent = 0
    log_target = await _group_log_target(chat_id)
    if subs or log_target:
        await stars.flush()
        text = await build(chat_id, stars.day_epoch(start_day), stars.day_epoch(end_day), "الأسبوع اللي خلص")
        for user_id in subs:
            sent += await send_private(user_id, text)
        if log_target:                          # «ضع قناة السجل»: التقرير يوصل قناة القروب كمان
            await _send_group_log(chat_id, text)
    await stars.mark_done(chat_id, key, f"sent {sent}/{len(subs)}")
    return sent
