"""📊 تقرير النشاط اليومي لقناة سجل القروب («ضع قناة السجل»).

كل يوم بعد منتصف الليل (بتوقيت القروب) يوصل قناة السجل ملخص اليوم اللي خلص:
عدد الرسائل والمتفاعلين، أكثر 5 متفاعلين (الاسم كرابط)، إجراءات الإدارة، ونشاط نايا لو مفعلة.
بس للقروبات اللي حددت قناة سجل، ومرة وحدة باليوم، ولو اليوم كان فاضي ما يرسل شي.
"""
from __future__ import annotations

import asyncio
import logging
import time

from zina.db import all_rows, execute, one

logger = logging.getLogger(__name__)

SEND_HOURS = range(0, 6)          # يرسل بين 12 و6 الفجر بتوقيت القروب (عشان أول تشغيل بالنهار ما يرسل تقرير قديم)
CHECK_SECONDS = 600
_ACTIONS = {"ban": "حظر", "kick": "طرد", "mute": "كتم", "unban": "فك حظر", "unmute": "فك كتم", "warn": "تحذير"}
_MEDALS = ("🥇", "🥈", "🥉", "4️⃣", "5️⃣")


def _utc(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ts))   # نفس صيغة CURRENT_TIMESTAMP


async def build(chat_id: int, start_ts: float, end_ts: float) -> str | None:
    """نص التقرير، أو None لو ما فيه نشاط."""
    from zina.member_names import member_link

    start, end = _utc(start_ts), _utc(end_ts)
    totals = await one(
        "SELECT COUNT(*), COUNT(DISTINCT user_id) FROM points_ledger "
        "WHERE chat_id=? AND reason='مشاركة برسالة' AND created_at>=? AND created_at<?", (chat_id, start, end))
    messages, members = int(totals[0] or 0), int(totals[1] or 0)
    actions = await all_rows(
        "SELECT action, COUNT(*) FROM audit WHERE chat_id=? AND created_at>=? AND created_at<? GROUP BY action",
        (chat_id, start, end))
    if not messages and not actions:
        return None
    lines = ["📊 <b>تقرير نشاط اليوم</b>", f"💬 الرسائل: {messages} — 👥 المتفاعلين: {members}"]
    top = await all_rows(
        "SELECT p.user_id, COUNT(*) AS n, MAX(d.display_name) FROM points_ledger p "
        "LEFT JOIN user_group_directory d ON d.chat_id=p.chat_id AND d.user_id=p.user_id "
        "WHERE p.chat_id=? AND p.reason='مشاركة برسالة' AND p.created_at>=? AND p.created_at<? "
        "GROUP BY p.user_id ORDER BY n DESC LIMIT 5", (chat_id, start, end))
    if top:
        lines.append("\n🏆 <b>أكثر المتفاعلين:</b>")
        lines += [f"{_MEDALS[i]} {member_link(uid, name)} — {n} رسالة" for i, (uid, n, name) in enumerate(top)]
    counts: dict[str, int] = {}
    for action, n in actions:
        action = str(action or "")
        if action in _ACTIONS:
            label = _ACTIONS[action]
        elif action.startswith("رفع رتبة"):
            label = "رفع رتب"
        elif action.startswith("تنزيل رتبة"):
            label = "تنزيل رتب"
        else:
            continue
        counts[label] = counts.get(label, 0) + int(n)
    if counts:
        lines.append("\n🛡 <b>إجراءات الإدارة:</b> " + "، ".join(f"{k} {v}" for k, v in counts.items()))
    naya = await _naya_line(chat_id, start_ts, end_ts)
    if naya:
        lines.append("\n" + naya)
    return "\n".join(lines)


async def _naya_line(chat_id: int, start_ts: float, end_ts: float) -> str:
    try:
        from zina.social import report, settings

        if not settings.is_enabled_cached(chat_id):
            return ""
        data = await report.collect(chat_id, start_ts, end_ts)
    except Exception:  # noqa: BLE001 — نايا إضافة؛ لو تعطلت يطلع التقرير بدونها
        return ""
    if not (data["topics"] or data["events"]):
        return ""
    return (f"🌸 <b>نايا:</b> فتحت {data['topics']} سالفة (انرد على {data['answered']})، "
            f"وسوّت {data['events']} فعالية شارك فيها {data['players']}")


async def tick(bot, now: float | None = None) -> int:
    from zina.developer_alerts import send_group_log
    from zina.social import stars

    now = time.time() if now is None else now
    if stars.local_hour(now) not in SEND_HOURS:
        return 0
    today = stars.local_day(now)
    end_ts = stars.day_epoch(today)
    start_ts = end_ts - 86400
    sent = 0
    rows = await all_rows("SELECT source_chat_id FROM developer_alert_destinations WHERE scope='group'")
    for (chat_id,) in rows:
        if await one("SELECT 1 FROM group_daily_reports WHERE chat_id=? AND day=?", (chat_id, today)):
            continue
        await execute("INSERT OR IGNORE INTO group_daily_reports(chat_id, day) VALUES(?,?)", (chat_id, today))
        try:
            text = await build(chat_id, start_ts, end_ts)
            if text and await send_group_log(bot, chat_id, text):
                sent += 1
        except Exception:  # noqa: BLE001
            logger.exception("📊 تقرير النشاط اليومي فشل في %s", chat_id)
    return sent


async def worker(bot) -> None:
    while True:
        await asyncio.sleep(CHECK_SECONDS)
        try:
            await tick(bot)
        except Exception:  # noqa: BLE001
            logger.exception("📊 group daily report worker")
