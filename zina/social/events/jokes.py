"""«ملك الضحك 😂»: الأعضاء يردوا على البطاقة بنكتة (4 دقايق)، وبعدين تصويت (دقيقتين) والفائز ملك الضحك 👑.

ضد التنمر: النكتة اللي فيها سب أو تجريح أو منشن لأحد أو رابط ما تنقبل.
نكتة وحدة لكل عضو، بالكثير 10 نكت، وما أحد يصوّت لنكتته.
النقاط: كل نكتة مقبولة 1، والملك 5.
"""
from __future__ import annotations

import re

from zina.social.events import core

KIND = "jokes"
TITLE = "ملك الضحك 😂"
COLLECT_SECONDS = 4 * 60
VOTE_SECONDS = 2 * 60
MAX_ENTRIES = 10
MIN_LEN, MAX_LEN = 6, 400
# تجريح موجّه لشخص («يا غبي»، «يا سمين»...) — فوق قائمة السب حقت زينا
_BULLY = re.compile(
    r"(?:^|\s)يا\s*(?:غبي|غبيه|غبية|تافه|تافهه|تافهة|سخيف|سخيفه|سخيفة|خبل|خبله|خبلة|ثور|بقره|بقرة|جحش|دب|دبه|دبة|"
    r"متخلف|متخلفه|متخلفة|معاق|معاقه|معاقة|اهبل|أهبل|هبله|هبلة|قزم|دلخ|مخبول|سمين|سمينه|سمينة|قبيح|قبيحه|قبيحة|"
    r"اقرع|أقرع|اعمى|أعمى|فاشل|فاشله|فاشلة|وصخ|وصخه|وصخة)(?=$|[\s،,.!؟?])"
)


def _card_text(ev: core.Event) -> str:
    count = len(ev.data["entries"])
    return ("😂 <b>ملك الضحك</b>\n"
            "ردّوا على ذي الرسالة بأحسن نكتة عندكم (نكتة وحدة لكل واحد).\n"
            "🚫 ممنوع التنمر على أحد أو السب — تنرفض.\n\n"
            f"المشاركات: {count}/{MAX_ENTRIES}\n<i>الاستقبال 4 دقايق، وبعدها التصويت</i>")


async def start(chat_id: int, started_by: int = 0) -> core.Event | None:
    ev = core.Event(KIND, chat_id, started_by, stage="collect", data={"entries": [], "votes": {}})
    ev.card_id = await core.send(chat_id, _card_text(ev))
    if not ev.card_id:
        return None
    return core.begin(ev, timeline)


def problem(message) -> str:
    """سبب رفض النكتة (فاضي = مقبولة)."""
    text = (message.text or "").strip()
    if len(text) < MIN_LEN:
        return "قصيرة مرة"
    if len(text) > MAX_LEN:
        return "طويلة مرة"
    for entity in getattr(message, "entities", None) or []:
        if getattr(entity, "type", "") in {"mention", "text_mention", "url", "text_link"}:
            return "فيها منشن أو رابط"
    if "@" in text or "http" in text.lower() or "t.me" in text.lower():
        return "فيها منشن أو رابط"
    from zina.profanity import find_insult

    if find_insult(text) or _BULLY.search(text):
        return "فيها سب أو تجريح"
    return ""


async def submit(ev: core.Event, message) -> None:
    user = message.from_user
    entries = ev.data["entries"]
    if any(entry["user_id"] == user.id for entry in entries):
        await core.send(ev.chat_id, "نكتة وحدة بس لكل واحد 😅", reply_to=message.message_id)
        return
    if len(entries) >= MAX_ENTRIES:
        await core.send(ev.chat_id, "اكتملت المشاركات 🙏", reply_to=message.message_id)
        return
    reason = problem(message)
    if reason:
        await core.send(ev.chat_id, f"❌ ما تنقبل: {reason}", reply_to=message.message_id)
        return
    entries.append({"user_id": user.id, "name": core.name_of(user), "text": " ".join(message.text.split())})
    core.refresh_later(ev, lambda e: (_card_text(e), None))


def render_vote(ev: core.Event):
    entries, votes = ev.data["entries"], ev.data["votes"]
    lines = ["😂 <b>ملك الضحك — صوّتوا لأحسن نكتة!</b>\n"]
    for number, entry in enumerate(entries, 1):
        text = entry["text"] if len(entry["text"]) <= 160 else entry["text"][:157] + "…"
        lines.append(f"<b>{number})</b> {core.esc(text)} — <i>{core.esc(entry['name'])}</i>")
    lines.append("\n<i>التصويت دقيقتين — وما تصوّت لنكتتك</i>")
    counts = [sum(1 for choice in votes.values() if choice == i) for i in range(len(entries))]
    buttons = [core.button(f"{i + 1} · {counts[i]}", f"nev:jok:{i}") for i in range(len(entries))]
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    return "\n".join(lines), core.markup(rows)


async def timeline(ev: core.Event) -> None:
    core.comment(ev.chat_id, "الفعالية: «ملك الضحك» — كل واحد يرد على البطاقة بنكتة وبعدين يصوّتوا. "
                 "حمسيهم وقولي إنك أنتِ الحكم الجالس يضحك.", reply_to=ev.card_id)
    await core.sleep(COLLECT_SECONDS)
    entries = ev.data["entries"]
    await core.edit(ev, _card_text(ev).replace("<i>الاستقبال 4 دقايق، وبعدها التصويت</i>", "<i>انتهى الاستقبال</i>"))
    if len(entries) < 2:
        ev.stage = "closed"
        await core.send(ev.chat_id, "😂 المشاركات أقل من اثنين… ملك الضحك يتأجل 🥱", reply_to=ev.card_id)
        await core.record(ev, len(entries), {e["user_id"]: 1 for e in entries})
        return
    ev.stage = "vote"
    text, keyboard = render_vote(ev)
    vote_card = await core.send(ev.chat_id, text, reply_markup=keyboard, reply_to=ev.card_id)
    if not vote_card:
        return
    ev.card_id = vote_card
    await core.sleep(VOTE_SECONDS)
    await close(ev)


def vote(ev: core.Event, user, index: int) -> str:
    entries = ev.data["entries"]
    if not 0 <= index < len(entries):
        return "رقم غلط"
    if entries[index]["user_id"] == user.id:
        return "ما تصوّت لنكتتك 😏"
    previous = ev.data["votes"].get(user.id)
    ev.data["votes"][user.id] = index
    core.refresh_later(ev, render_vote)
    if previous == index:
        return f"صوتك للنكتة {index + 1} محسوب"
    return f"صوتك للنكتة {index + 1} ✅"


async def close(ev: core.Event) -> None:
    ev.stage = "closed"
    entries, votes = ev.data["entries"], ev.data["votes"]
    counts = [sum(1 for choice in votes.values() if choice == i) for i in range(len(entries))]
    text, _ = render_vote(ev)
    await core.edit(ev, text.replace("<i>التصويت دقيقتين — وما تصوّت لنكتتك</i>", "<i>انتهى التصويت</i>"))
    points = {entry["user_id"]: 1 for entry in entries}
    if not votes:
        await core.send(ev.chat_id, "😂 محد صوّت… كلكم ملوك هالمرة 🤞", reply_to=ev.card_id)
        await core.record(ev, len(entries), points)
        return
    best = max(counts)
    winner = entries[counts.index(best)]                          # التعادل: الأسبق
    points[winner["user_id"]] = 5
    await core.send(ev.chat_id, f"👑 <b>ملك الضحك: {core.esc(winner['name'])}</b> بـ {best} صوت!\n"
                    f"«{core.esc(winner['text'][:200])}»", reply_to=ev.card_id)
    core.comment(ev.chat_id, f"{winner['name']} فاز بلقب «ملك الضحك» بنكتته: «{winner['text'][:150]}». "
                 "توّجيه بخفة دم وعلّقي على النكتة.")
    await core.record(ev, len(entries) + len(votes), points, detail=winner["name"])
