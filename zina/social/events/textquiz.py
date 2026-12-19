"""ألعاب نايا الكتابية (R72): أكمل المثل 📜 · من القائل؟ 🖋️ · اكتشف المسلسل/الفيلم 🎬 · أكمل الأغنية 🎤.

نفس طريقة «اكتشف الشخصية المشهورة»: زينا ينزل البطاقة، وتلميحات كل HINT_SECONDS، وأول واحد يكتب الجواب صح يفوز
(النقاط تقل مع كل تلميح وتنحسب بنجوم القروب). الرسائل الغلط تكمل عادي لزينا. المعلومات من data/naya_games.json.
"""
from __future__ import annotations

import json
import random
from collections import deque
from functools import lru_cache
from pathlib import Path

from zina.social.events import core
from zina.social.events.guess import normalize

PATH = Path(__file__).resolve().parents[1] / "data" / "naya_games.json"
HINT_SECONDS = 30


@lru_cache(maxsize=1)
def data() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def letter_hint(item: dict) -> str:
    words = item["reveal"].split()
    count = f" ({len(words)} كلمات)" if len(words) > 2 else (" (كلمتين)" if len(words) == 2 else "")
    return f"🔤 يبدأ بحرف «{item['reveal'].lstrip('(').strip()[0]}»{count}"


class TextQuiz:
    def __init__(self, kind: str, title: str, header: str, ask: str, max_words: int, situation: str):
        self.KIND = kind
        self.TITLE = title
        self.header = header
        self.ask = ask
        self.max_words = max_words
        self.situation = situation
        self.used: dict[int, deque] = {}

    def items(self) -> list[dict]:
        return [i for i in data().get(self.KIND, []) if i.get("prompt") and i.get("answers") and i.get("reveal")]

    def matches(self, text: str, item: dict) -> bool:
        message = f" {normalize(text)} "
        if len(message.split()) > self.max_words:
            return False
        return any(f" {normalize(a)} " in message for a in item["answers"] if normalize(a))

    def pick(self, chat_id: int, rng=random) -> dict:
        items = self.items()
        used = self.used.setdefault(chat_id, deque(maxlen=max(1, len(items) - 5)))
        pool = [i for i in items if i["prompt"] not in used] or items
        choice = rng.choice(pool)
        used.append(choice["prompt"])
        return choice

    def hints(self, item: dict) -> list[str]:
        return [*item.get("hints", []), letter_hint(item)]

    def points_at(self, item: dict, hint: int) -> int:
        return len(self.hints(item)) + 1 - hint

    async def start(self, chat_id: int, started_by: int = 0, item: dict | None = None) -> core.Event | None:
        if not self.items() and item is None:
            return None
        item = item or self.pick(chat_id)
        ev = core.Event(self.KIND, chat_id, started_by, data={"item": item, "hint": 0})
        top = self.points_at(item, 0)
        how = f"\n{self.ask} — كل ما بدري جاوبت أخذت نقاط أكثر ({top} ← 1)" if self.ask else ""
        text = f"{self.header}{how}\n\n<b>{core.esc(item['prompt'])}</b>"     # R79: «أكمل المثل» بدون سطر الشرح
        ev.card_id = await core.send(chat_id, text)
        if not ev.card_id:
            return None
        return core.begin(ev, self.timeline)

    async def timeline(self, ev: core.Event) -> None:
        core.comment(ev.chat_id, f"الفعالية: «{self.TITLE}» — {self.situation} حمسيهم يجاوبوا (بدون ما تعطي الجواب).",
                     reply_to=ev.card_id)
        item = ev.data["item"]
        hints = self.hints(item)
        for index, hint in enumerate(hints, start=1):
            await core.sleep(HINT_SECONDS)
            if ev.stage != "open":
                return
            ev.data["hint"] = index
            await core.send(ev.chat_id, f"💡 التلميح {index}/{len(hints)}: {core.esc(hint)}", reply_to=ev.card_id)
        await core.sleep(HINT_SECONDS)
        if ev.stage != "open":
            return
        ev.stage = "closed"
        await core.send(ev.chat_id, f"⌛ محد عرفها! الجواب: <b>{core.esc(item['reveal'])}</b>", reply_to=ev.card_id)
        core.comment(ev.chat_id, f"انتهت «{self.TITLE}» ومحد عرف الجواب ({item['reveal']}). علّقي بمزح خفيف.")
        await core.record(ev, 0, detail=item["reveal"])

    async def answer(self, ev: core.Event, message) -> bool:
        if ev.stage != "open":
            return False
        ev.stage = "won"
        item, hint = ev.data["item"], ev.data["hint"]
        points = self.points_at(item, hint)
        name = core.name_of(message.from_user)
        await core.send(ev.chat_id, f"✅ صح! <b>{core.esc(name)}</b> جابها: {core.esc(item['reveal'])} (+{points} نقاط)",
                        reply_to=message.message_id)
        core.comment(ev.chat_id, f"{name} فاز في «{self.TITLE}» (الجواب: {item['reveal']}). باركي له بخفة دم.")
        await core.record(ev, 1, {message.from_user.id: points}, detail=item["reveal"])
        if ev.task and not ev.task.done():
            ev.task.cancel()
        core.finish(ev)
        return True


proverb = TextQuiz("proverb", "أكمل المثل 📜", "📜 <b>أكمل المثل</b>", "", 7,
                   "زينا كتب أول المثل وأول واحد يكمله يفوز.")
quote = TextQuiz("quote", "من القائل؟ 🖋️", "🖋️ <b>من القائل؟</b>", "اكتبوا اسم اللي قالها", 6,
                 "زينا كتب بيت شعر أو جملة مشهورة وأول واحد يعرف قائلها يفوز.")
movie = TextQuiz("movie", "اكتشف المسلسل/الفيلم 🎬", "🎬 <b>اكتشف المسلسل/الفيلم</b>", "اكتبوا اسمه من الإيموجي", 6,
                 "إيموجيات عن فيلم أو مسلسل أو كرتون وأول واحد يعرفه يفوز.")
lyric = TextQuiz("lyric", "أكمل الأغنية 🎤", "🎤 <b>أكمل الأغنية</b>", "اكتبوا الكلمة الناقصة", 4,
                 "زينا كتب مقطع من أغنية معروفة ناقص آخره وأول واحد يكمله يفوز.")

QUIZZES = {q.KIND: q for q in (proverb, quote, movie, lyric)}
