"""«الكلمة الممنوعة 🚫» (R72): زينا يعلن كلمة عادية ممنوعة لمدة DURATION، والأعضاء يسولفوا عادي.

اللي يكتبها يطلع من اللعبة (زينا ينبه مرة لكل واحد). بالنهاية اللي كتب MIN_MESSAGES رسايل وأكثر وما قالها
ياخذ WIN_POINTS نقاط (نجوم القروب). الرسائل كلها تكمل عادي لزينا.
"""
from __future__ import annotations

import random

from zina.social.events import core
from zina.social.events.guess import normalize
from zina.social.events.textquiz import data

KIND = "forbid"
TITLE = "الكلمة الممنوعة 🚫"
DURATION = 180
MIN_MESSAGES = 3
WIN_POINTS = 2


def words() -> list[str]:
    return list(data().get("forbidden_words") or ["والله", "طيب", "يعني"])


def says(text: str, word: str) -> bool:
    target = normalize(word)
    for token in normalize(text).split():
        if token == target or (token[:1] in {"و", "ف"} and token[1:] == target):
            return True
    return False


async def start(chat_id: int, started_by: int = 0, word: str | None = None) -> core.Event | None:
    word = word or random.choice(words())
    ev = core.Event(KIND, chat_id, started_by, data={"word": word, "out": {}, "talk": {}, "names": {}})
    text = (f"🚫 <b>الكلمة الممنوعة</b>: «{core.esc(word)}»\n"
            f"سولفوا عادي {DURATION // 60} دقايق، واللي يكتبها يطلع! 😈\n"
            f"اللي يكتب {MIN_MESSAGES} رسايل وأكثر وما قالها ياخذ {WIN_POINTS} نقاط.")
    ev.card_id = await core.send(chat_id, text)
    if not ev.card_id:
        return None
    return core.begin(ev, timeline)


async def observe(ev: core.Event, message) -> None:
    """كل رسالة بالقروب وقت اللعبة."""
    if ev.stage != "open" or not message.text:
        return
    user = message.from_user
    if user.id in ev.data["out"]:
        return
    ev.data["names"][user.id] = core.name_of(user)
    if says(message.text, ev.data["word"]):
        ev.data["out"][user.id] = ev.data["names"][user.id]
        await core.send(ev.chat_id, f"💥 <b>{core.esc(ev.data['names'][user.id])}</b> قال «{core.esc(ev.data['word'])}» "
                        "وطلع من اللعبة!", reply_to=message.message_id)
        return
    ev.data["talk"][user.id] = ev.data["talk"].get(user.id, 0) + 1


def winners(ev: core.Event) -> list[int]:
    return [uid for uid, count in ev.data["talk"].items() if count >= MIN_MESSAGES and uid not in ev.data["out"]]


async def timeline(ev: core.Event) -> None:
    core.comment(ev.chat_id, f"الفعالية: «الكلمة الممنوعة» — ممنوع أحد يقول «{ev.data['word']}» واللي يقولها يطلع. "
                 "افتحي سالفة تخليهم يتكلموا كثير (بدون ما تقولي الكلمة نفسها).", reply_to=ev.card_id)
    await core.sleep(DURATION // 2)
    if ev.stage != "open":
        return
    await core.send(ev.chat_id, f"⏳ باقي {DURATION // 2 // 60} دقيقة ونص — انتبهوا من «{core.esc(ev.data['word'])}» 👀",
                    reply_to=ev.card_id)
    await core.sleep(DURATION - DURATION // 2)
    if ev.stage != "open":
        return
    ev.stage = "closed"
    won = winners(ev)
    out = list(ev.data["out"].values())
    lines = [f"🏁 <b>انتهت الكلمة الممنوعة</b> («{core.esc(ev.data['word'])}»)"]
    if won:
        lines.append(f"🏆 صمدوا: {core.esc(core.names_line([ev.data['names'][u] for u in won], 8))} (+{WIN_POINTS} نقاط)")
    else:
        lines.append(f"محد صمد ({MIN_MESSAGES} رسايل بدون الكلمة) 😅")
    if out:
        lines.append(f"💥 طلعوا: {core.esc(core.names_line(out, 8))}")
    await core.send(ev.chat_id, "\n".join(lines), reply_to=ev.card_id)
    core.comment(ev.chat_id, f"انتهت «الكلمة الممنوعة»: صمد {len(won)} وطلع {len(out)}. علّقي بمزح خفيف.")
    await core.record(ev, len(ev.data["names"]), {uid: WIN_POINTS for uid in won}, detail=ev.data["word"])
