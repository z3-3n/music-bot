"""«صح ولا خطأ ✅❌» (R72): ROUNDS معلومات ورا بعض، كل وحدة بزرين (صح/خطأ) ووقت ROUND_SECONDS.

كل عضو صوت واحد بالجولة. بعد الوقت زينا يعدل البطاقة بالجواب وكم واحد جابها، وكل جواب صح = نقطة (نجوم القروب).
"""
from __future__ import annotations

import random

from zina.social.events import core
from zina.social.events.textquiz import data

KIND = "tf"
TITLE = "صح ولا خطأ ✅❌"
ROUNDS = 5
ROUND_SECONDS = 20


def facts() -> list[dict]:
    return [f for f in data().get("true_false", []) if f.get("text") and isinstance(f.get("answer"), bool)]


def _markup(ev: core.Event):
    r = ev.data["round"]
    return core.markup([[core.button("✅ صح", f"nev:tf:{r}:t"), core.button("❌ خطأ", f"nev:tf:{r}:f")]])


def _card(ev: core.Event, footer: str = "") -> str:
    fact = ev.data["facts"][ev.data["round"]]
    footer = footer or f"⏳ {ROUND_SECONDS} ثانية — صوت واحد لكل عضو"
    return (f"✅❌ <b>صح ولا خطأ</b> — الجولة {ev.data['round'] + 1}/{len(ev.data['facts'])}\n\n"
            f"<b>{core.esc(fact['text'])}</b>\n\n{footer}")


async def start(chat_id: int, started_by: int = 0, chosen: list[dict] | None = None) -> core.Event | None:
    pool = facts()
    chosen = chosen or random.sample(pool, min(ROUNDS, len(pool)))
    if not chosen:
        return None
    ev = core.Event(KIND, chat_id, started_by, data={"facts": chosen, "round": 0, "votes": {}, "score": {}, "names": {}})
    ev.card_id = await core.send(chat_id, _card(ev), reply_markup=_markup(ev))
    if not ev.card_id:
        return None
    return core.begin(ev, timeline)


def vote(ev: core.Event, user, round_index: int, choice: str) -> str:
    if ev.stage != "open" or round_index != ev.data["round"]:
        return "الجولة هذي خلصت ⌛"
    votes = ev.data["votes"]
    if user.id in votes:
        return "صوتك محسوب 👍"
    votes[user.id] = choice == "t"
    ev.data["names"][user.id] = core.name_of(user)
    return "✅ صوتك: صح" if choice == "t" else "❌ صوتك: خطأ"


async def timeline(ev: core.Event) -> None:
    core.comment(ev.chat_id, "الفعالية: «صح ولا خطأ» — معلومات وكل واحد يصوت صح أو خطأ. حمسيهم يصوتوا.",
                 reply_to=ev.card_id)
    for index, fact in enumerate(ev.data["facts"]):
        if index:
            ev.data["round"], ev.data["votes"], ev.stage = index, {}, "open"
            ev.card_id = await core.send(ev.chat_id, _card(ev), reply_markup=_markup(ev))
            if not ev.card_id:
                return
        await core.sleep(ROUND_SECONDS)
        if core.running(ev.chat_id) is not ev:
            return
        ev.stage = "reveal"
        right = [uid for uid, said in ev.data["votes"].items() if said == fact["answer"]]
        for uid in right:
            ev.data["score"][uid] = ev.data["score"].get(uid, 0) + 1
        verdict = "✅ صح" if fact["answer"] else "❌ خطأ"
        await core.edit(ev, _card(ev, f"الجواب: <b>{verdict}</b> — جابها {len(right)} من {len(ev.data['votes'])}"))
    ev.stage = "closed"
    score = sorted(ev.data["score"].items(), key=lambda kv: -kv[1])
    if score:
        board = "\n".join(f"{i}. {core.esc(ev.data['names'].get(uid, 'عضو'))} — {pts}"
                          for i, (uid, pts) in enumerate(score[:5], start=1))
        await core.send(ev.chat_id, f"🏁 <b>انتهت صح ولا خطأ</b>\n{board}")
    else:
        await core.send(ev.chat_id, "🏁 انتهت «صح ولا خطأ» ومحد جاب ولا وحدة 😅")
    core.comment(ev.chat_id, f"انتهت «صح ولا خطأ» وشارك فيها {len(ev.data['names'])}. علّقي بمزح خفيف.")
    await core.record(ev, len(ev.data["names"]), dict(score), detail=f"{len(ev.data['facts'])} جولات")

