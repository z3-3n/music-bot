"""«نبض القروب ❤️»: حالة القروب بأرقام (بدون ذكاء ولا نص رسائل) + اقتراح فعالية.

من عدّاد النشاط (social_activity + اللي بالرام لسا ما انكتب): رسائل آخر 24 ساعة مقابل اللي قبلها،
ردود الأعضاء على بعض (التفاعل الحقيقي)، الأعضاء الجدد، أنشط ساعة، وآخر كلام.
"""
from __future__ import annotations

import time

from zina.social import activity, db

COOLDOWN = 60
_LAST: dict[int, float] = {}


async def stats(chat_id: int, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    hour_now = int(now // 3600)
    rows = await db.all_rows("SELECT hour, messages, replies, joins FROM social_activity WHERE chat_id=? AND hour>?",
                             (chat_id, hour_now - 48))
    per_hour: dict[int, list[int]] = {}
    for hour, messages, replies, joins in rows:
        slot = per_hour.setdefault(int(hour), [0, 0, 0])
        slot[0] += messages
        slot[1] += replies
        slot[2] += joins
    for (cid, hour), counts in activity._COUNTS.items():
        if cid == chat_id and hour > hour_now - 48:
            slot = per_hour.setdefault(hour, [0, 0, 0])
            for i in range(3):
                slot[i] += counts[i]
    today = [v for h, v in per_hour.items() if h > hour_now - 24]
    yesterday = [v for h, v in per_hour.items() if h <= hour_now - 24]
    by_local_hour: dict[int, int] = {}
    for hour, values in per_hour.items():
        if hour > hour_now - 24:
            local = activity.local_hour(hour * 3600)
            by_local_hour[local] = by_local_hour.get(local, 0) + values[0]
    peak = max(by_local_hour.items(), key=lambda item: item[1])[0] if any(by_local_hour.values()) else None
    return {
        "messages": sum(v[0] for v in today),
        "replies": sum(v[1] for v in today),
        "joins": sum(v[2] for v in today),
        "before": sum(v[0] for v in yesterday),
        "peak": peak,
        "silent_for": max(0.0, now - activity.last_human(chat_id)),
    }


def mood(data: dict) -> tuple[str, str]:
    messages, silent = data["messages"], data["silent_for"]
    if messages >= 300 and silent < 30 * 60:
        return "🔥 حي ونار", "القروب صاحي! جربوا «فريق ضد فريق» ⚔️ تزيدها حماس."
    if messages >= 60:
        return "🙂 نشيط", "جربوا «مع أو ضد» ⚖️ تفتح نقاش."
    if messages >= 10:
        return "😐 هادي", "جربوا «خمن المشهور» 🎭 أو «من معنا؟» 👀."
    return "💤 نايم", "صحّوه بـ «ملك الضحك» 😂 أو «من معنا؟» 👀 — ونايا بتفتح سوالف."


def _change(now_count: int, before: int) -> str:
    if before <= 0:
        return "" if now_count <= 0 else " (أمس ما كان فيه شي)"
    percent = round((now_count - before) * 100 / before)
    if percent == 0:
        return " (نفس أمس)"
    return f" ({'↑' if percent > 0 else '↓'} {abs(percent)}% عن أمس)"


def _clock(hour: int) -> str:
    shown = 12 if hour % 12 == 0 else hour % 12
    return f"{shown}{'ص' if hour < 12 else 'م'}"


def _silence(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "دحين"
    if minutes < 60:
        return f"قبل {minutes} دقيقة"
    hours = minutes // 60
    return f"قبل {hours} ساعة" if hours < 48 else f"قبل {hours // 24} يوم"


def render(data: dict) -> str:
    state, tip = mood(data)
    lines = ["❤️ <b>نبض القروب</b>",
             f"• الحالة: {state}",
             f"• آخر 24 ساعة: {data['messages']} رسالة{_change(data['messages'], data['before'])}",
             f"• الأعضاء ردوا على بعض: {data['replies']} مرة",
             f"• أعضاء جدد: {data['joins']}",
             f"• آخر كلام: {_silence(data['silent_for'])}"]
    if data["peak"] is not None:
        lines.append(f"• أنشط ساعة اليوم: {_clock(data['peak'])}")
    lines.append(f"\n💡 {tip}")
    return "\n".join(lines)


def allowed(chat_id: int, now: float | None = None) -> bool:
    now = time.monotonic() if now is None else now
    if now - _LAST.get(chat_id, float("-inf")) < COOLDOWN:
        return False
    _LAST[chat_id] = now
    return True
