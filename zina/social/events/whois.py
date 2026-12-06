"""«من معنا؟ 👀»: زر «أنا موجود» والأسماء تنضاف للبطاقة، وبعد 10 دقايق نايا ترحب وتعرّف الحاضرين على بعض.

أسماء بحروف عادية بس — بدون منشن ولا أرقام، وما أحد يوصله خاص.
"""
from __future__ import annotations

from zina.social.events import core

KIND = "whois"
TITLE = "من معنا؟ 👀"
SECONDS = 10 * 60
SHOW_NAMES = 40


def render(ev: core.Event):
    names = list(ev.data["names"].values())
    listed = "\n".join(f"• {core.esc(n)}" for n in names[:SHOW_NAMES])
    more = f"\n… و{len(names) - SHOW_NAMES} غيرهم" if len(names) > SHOW_NAMES else ""
    body = f"\n\n<b>الحاضرين ({len(names)}):</b>\n{listed}{more}" if names else "\n\nلسا محد ضغط 👀"
    text = f"👀 <b>من معنا؟</b>\nاللي موجود يضغط الزر 👇{body}\n\n<i>10 دقايق</i>"
    return text, core.markup([[core.button("🙋 أنا موجود", "nev:who:here")]])


async def start(chat_id: int, started_by: int = 0) -> core.Event | None:
    ev = core.Event(KIND, chat_id, started_by, data={"names": {}})
    text, keyboard = render(ev)
    ev.card_id = await core.send(chat_id, text, reply_markup=keyboard)
    if not ev.card_id:
        return None
    return core.begin(ev, timeline)


async def timeline(ev: core.Event) -> None:
    core.comment(ev.chat_id, "الفعالية: «من معنا؟» — كل واحد موجود يضغط «أنا موجود». نادي الناس يبينوا.",
                 reply_to=ev.card_id)
    await core.sleep(SECONDS)
    await close(ev)


def here(ev: core.Event, user) -> str:
    if user.id in ev.data["names"]:
        return "اسمك موجود من قبل 👀"
    ev.data["names"][user.id] = core.name_of(user)
    core.refresh_later(ev, render)
    return "حياك 🙋"


async def close(ev: core.Event) -> None:
    ev.stage = "closed"
    names = list(ev.data["names"].values())
    text, _ = render(ev)
    await core.edit(ev, text.replace("اللي موجود يضغط الزر 👇", "(انتهت)").replace("\n\n<i>10 دقايق</i>", ""))
    if names:
        core.comment(ev.chat_id, f"انتهت «من معنا؟» وحضر {len(names)}: {core.names_line(names, 6)}. رحبي فيهم "
                     "واقترحي على اثنين منهم بالاسم يسولفوا مع بعض عن شي.", reply_to=ev.card_id)
    else:
        await core.send(ev.chat_id, "👀 محد بيّن… القروب نايم 💤", reply_to=ev.card_id)
    await core.record(ev, len(names))
