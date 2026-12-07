"""«مع أو ضد ⚖️»: عبارة + زرين للتصويت، وبعد 5 دقايق النتيجة ونايا تشجع النقاش.

كل عضو صوت واحد (يقدر يغيّره). الأسماء تنعرض بالنتيجة عشان يتناقشوا مع بعض.
"""
from __future__ import annotations

import json
import random
from collections import deque
from functools import lru_cache
from pathlib import Path

from zina.social.events import core

KIND = "debate"
TITLE = "مع أو ضد ⚖️"
SECONDS = 5 * 60
PATH = Path(__file__).resolve().parents[1] / "data" / "debates.json"
_USED: dict[int, deque] = {}


@lru_cache(maxsize=1)
def statements() -> tuple[str, ...]:
    try:
        return tuple(json.loads(PATH.read_text(encoding="utf-8")).get("statements", []))
    except (OSError, ValueError):
        return ()


def pick(chat_id: int, rng=random) -> str:
    used = _USED.setdefault(chat_id, deque(maxlen=max(1, len(statements()) - 5)))
    pool = [s for s in statements() if s not in used] or list(statements())
    choice = rng.choice(pool)
    used.append(choice)
    return choice


def render(ev: core.Event):
    votes = ev.data["votes"]
    pro = sum(1 for side in votes.values() if side == "pro")
    con = len(votes) - pro
    text = (f"⚖️ <b>مع أو ضد؟</b>\n\n«{core.esc(ev.data['statement'])}»\n\n"
            "صوّتوا، وبعدين قولوا ليش بالشات 👇\n<i>التصويت 5 دقايق</i>")
    keyboard = core.markup([[core.button(f"👍 مع · {pro}", "nev:deb:pro"), core.button(f"👎 ضد · {con}", "nev:deb:con")]])
    return text, keyboard


async def start(chat_id: int, started_by: int = 0, statement: str | None = None) -> core.Event | None:
    ev = core.Event(KIND, chat_id, started_by, data={"statement": statement or pick(chat_id), "votes": {}, "names": {}})
    text, keyboard = render(ev)
    ev.card_id = await core.send(chat_id, text, reply_markup=keyboard)
    if not ev.card_id:
        return None
    return core.begin(ev, timeline)


async def timeline(ev: core.Event) -> None:
    core.comment(ev.chat_id, f"الفعالية: «مع أو ضد» على عبارة: «{ev.data['statement']}». قولي رأيك أنتِ بخفة.",
                 reply_to=ev.card_id)
    await core.sleep(SECONDS)
    await close(ev)


def vote(ev: core.Event, user, side: str) -> str:
    """يرجّع نص التنبيه للي ضغط."""
    previous = ev.data["votes"].get(user.id)
    ev.data["votes"][user.id] = side
    ev.data["names"][user.id] = core.name_of(user)
    core.refresh_later(ev, render)
    label = "مع 👍" if side == "pro" else "ضد 👎"
    if previous == side:
        return f"صوتك {label} محسوب من قبل"
    return f"تغيّر صوتك: {label}" if previous else f"صوتك: {label} — قول ليش بالشات"


async def close(ev: core.Event) -> None:
    ev.stage = "closed"
    votes, names = ev.data["votes"], ev.data["names"]
    pro = [names[u] for u, s in votes.items() if s == "pro"]
    con = [names[u] for u, s in votes.items() if s == "con"]
    statement = ev.data["statement"]
    await core.edit(ev, f"⚖️ <b>مع أو ضد؟</b> (انتهى التصويت)\n\n«{core.esc(statement)}»\n\n👍 مع: {len(pro)} · 👎 ضد: {len(con)}")
    if not votes:
        await core.send(ev.chat_id, "⚖️ محد صوّت هالمرة 🥱", reply_to=ev.card_id)
        await core.record(ev, 0, detail=statement)
        return
    if len(pro) == len(con):
        verdict = "تعادل! ⚖️"
    else:
        verdict = "الأغلبية مع 👍" if len(pro) > len(con) else "الأغلبية ضد 👎"
    lines = [f"⚖️ <b>النتيجة:</b> {verdict}", f"👍 مع ({len(pro)}): {core.esc(core.names_line(pro))}" if pro else "👍 مع: محد",
             f"👎 ضد ({len(con)}): {core.esc(core.names_line(con))}" if con else "👎 ضد: محد"]
    result_id = await core.send(ev.chat_id, "\n".join(lines), reply_to=ev.card_id)
    side_small = con if 0 < len(con) < len(pro) else (pro if 0 < len(pro) < len(con) else [])
    ask = f" اطلبي من {core.names_line(side_small, 2)} (الأقلية) يقولوا ليش." if side_small else ""
    core.comment(ev.chat_id, f"نتيجة «مع أو ضد» على «{statement}»: مع {len(pro)} وضد {len(con)}.{ask} "
                 "شجعيهم يتناقشوا بالشات.", reply_to=result_id or ev.card_id)
    await core.record(ev, len(votes), detail=f"{statement} | مع {len(pro)} ضد {len(con)}")
