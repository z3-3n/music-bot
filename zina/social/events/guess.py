"""«خمن المشهور 🎭»: 4 تلميحات من الأصعب للأسهل (كل 40 ثانية)، والأعضاء يكتبوا الاسم بالشات.

أول واحد يكتبه صح يفوز، والنقاط حسب التلميح: الأول 4، الثاني 3، الثالث 2، الرابع 1.
المعلومات من data/celebrities.json (معلومات مؤكدة ومعروفة بس — ما نخلي الذكاء يخترع).
الرسائل الغلط تكمل عادي لزينا (ما نمسك إلا الإجابة الصح).
"""
from __future__ import annotations

import json
import random
import re
from collections import deque
from functools import lru_cache
from pathlib import Path

from zina.social.events import core

KIND = "guess"
TITLE = "اكتشف الشخصية المشهورة 🎭"
HINT_SECONDS = 40
PATH = Path(__file__).resolve().parents[1] / "data" / "celebrities.json"
_USED: dict[int, deque] = {}

_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u0640]")
_NON_WORD = re.compile(r"[^\w\s]")


@lru_cache(maxsize=1)
def people() -> tuple[dict, ...]:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        return tuple(p for p in data.get("people", []) if len(p.get("hints", [])) == 4 and p.get("aliases"))
    except (OSError, ValueError):
        return ()


def normalize(text: str) -> str:
    text = _MARKS.sub("", (text or "").lower())
    text = text.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي"}))
    text = _NON_WORD.sub(" ", text)
    words = []
    for word in text.split():
        if word.startswith("ال") and len(word) > 4:
            word = word[2:]                       # «البردوني» = «بردوني»
        words.append(word)
    return " ".join(words)


def matches(text: str, person: dict) -> bool:
    message = f" {normalize(text)} "
    if len(message.split()) > 8:
        return False
    return any(f" {normalize(alias)} " in message for alias in person["aliases"] if normalize(alias))


def pick(chat_id: int, rng=random) -> dict:
    used = _USED.setdefault(chat_id, deque(maxlen=max(1, len(people()) - 5)))
    pool = [p for p in people() if p["name"] not in used] or list(people())
    choice = rng.choice(pool)
    used.append(choice["name"])
    return choice


def _hint_text(person: dict, index: int) -> str:
    return f"💡 التلميح {index + 1}/4: {core.esc(person['hints'][index])}"


async def start(chat_id: int, started_by: int = 0, person: dict | None = None) -> core.Event | None:
    person = person or pick(chat_id)
    ev = core.Event(KIND, chat_id, started_by, data={"person": person, "hint": 0, "winner": None})
    text = (f"🎭 <b>اكتشف الشخصية المشهورة</b>\nاكتبوا اسمه بالشات — كل ما بدري جاوبت أخذت نقاط أكثر (4 ← 1)\n\n"
            f"{_hint_text(person, 0)}")
    ev.card_id = await core.send(chat_id, text)
    if not ev.card_id:
        return None
    return core.begin(ev, timeline)


async def timeline(ev: core.Event) -> None:
    core.comment(ev.chat_id, "الفعالية: «خمن المشهور» — تلميحات عن شخصية مشهورة وأول واحد يكتب اسمها يفوز. "
                 "حمسيهم يخمنوا (بدون ما تعطي أي تلميح أو اسم).", reply_to=ev.card_id)
    person = ev.data["person"]
    for index in range(1, 4):
        await core.sleep(HINT_SECONDS)
        if ev.stage != "open":
            return
        ev.data["hint"] = index
        await core.send(ev.chat_id, _hint_text(person, index), reply_to=ev.card_id)
    await core.sleep(HINT_SECONDS)
    if ev.stage != "open":
        return
    ev.stage = "closed"
    await core.send(ev.chat_id, f"🎭 محد عرفه! كان: <b>{core.esc(person['name'])}</b>", reply_to=ev.card_id)
    core.comment(ev.chat_id, f"انتهت «خمن المشهور» ومحد عرف إنه {person['name']}. علّقي بمزح خفيف.")
    await core.record(ev, 0, detail=person["name"])


async def answer(ev: core.Event, message) -> bool:
    """إجابة صح؟ (تنادى بس لما matches يصدق)."""
    if ev.stage != "open":
        return False
    ev.stage = "won"
    person, hint = ev.data["person"], ev.data["hint"]
    points = 4 - hint
    name = core.name_of(message.from_user)
    ev.data["winner"] = message.from_user.id
    await core.send(ev.chat_id, f"✅ صح! <b>{core.esc(name)}</b> عرف إنه {core.esc(person['name'])} "
                    f"من التلميح {hint + 1} (+{points} نقاط)", reply_to=message.message_id)
    core.comment(ev.chat_id, f"{name} عرف شخصية «خمن المشهور» ({person['name']}) من التلميح {hint + 1} من 4. "
                 "باركي له بخفة دم.")
    await core.record(ev, 1, {message.from_user.id: points}, detail=person["name"])
    if ev.task and not ev.task.done():
        ev.task.cancel()
    core.finish(ev)
    return True
