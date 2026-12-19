"""R80 🎨 «ارسم وخمن» — أول لعبة أونلاين بالمتصفح.

كل لاعب يرسم مرة (أو مرتين لو 3 لاعبين وأقل): يختار كلمة من 3، ويرسمها، والباقي يكتبون تخمينهم.
اللي يعرفها ياخذ نقاط على حسب سرعته (3–10)، والرسام ياخذ 2 عن كل واحد عرف. تلميح حرف عند نص الوقت وثلاثة أرباعه.
التخمين القريب (حرف واحد غلط) يوصل «قريبة! 🔥» لصاحبه بس، والجواب الصح ما ينكشف للباقين.
"""
from __future__ import annotations

import asyncio
import html
import json
import random
import re
import time
from functools import lru_cache
from pathlib import Path

from zina.web_games.rooms import Member, Room

DATA = Path(__file__).with_name("data") / "draw_words.json"
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_POINTS_PER_CHUNK = 400
MAX_STROKES = 4000
_TASHKEEL = dict.fromkeys(map(ord, "ًٌٍَُِّْـ"), None)


@lru_cache(maxsize=1)
def words() -> tuple[str, ...]:
    return tuple(json.loads(DATA.read_text(encoding="utf-8"))["words"])


def normalize(text: str) -> str:
    text = (text or "").translate(_TASHKEEL).strip().lower()
    for src, dst in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"), ("ى", "ي"), ("ة", "ه"), ("ؤ", "و"), ("ئ", "ي")):
        text = text.replace(src, dst)
    return "".join(ch for ch in text if ch.isalnum())


def variants(text: str) -> set[str]:
    base = normalize(text)
    out = {base}
    if base.startswith("ال") and len(base) > 3:
        out.add(base[2:])
    return out


def distance(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 1:
        return 2
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


class DrawGuess(Room):
    kind = "draw"
    title = "ارسم وخمن"
    emoji = "🎨"
    rules = "واحد يرسم والباقي يخمنون الكلمة — كل ما خمنت أسرع أخذت نقاط أكثر."
    choose_seconds = 12.0
    round_seconds = 80.0
    gap_seconds = 6.0

    def __init__(self, *args, **kwargs):
        self.order: list[int] = []
        self.turn = 0
        self.turns_total = 0
        self.drawer: int | None = None
        self.word = ""
        self.options: list[str] = []
        self.revealed: set[int] = set()
        self.guessed: dict[int, int] = {}            # من عرفها ← نقاطه بالجولة
        self.strokes: list[dict] = []
        self.stage = "lobby"                          # lobby / choosing / drawing / reveal / over
        self.deadline = 0.0
        self._chosen = asyncio.Event()
        self._all_guessed = asyncio.Event()
        self.used_words: set[str] = set()
        super().__init__(*args, **kwargs)

    # ─────────── الأعضاء ───────────
    def on_member_added(self, member: Member) -> None:
        if self.phase == "play" and member.id not in self.order:
            self.order.append(member.id)            # اللي يدخل متأخر ياخذ دوره بالآخر
            self.turns_total += 1

    # ─────────── الحالة للصفحة ───────────
    def left(self) -> int:
        return max(0, int(round(self.deadline - time.monotonic()))) if self.deadline else 0

    def mask(self) -> list[str]:
        return [ch if ch == " " or i in self.revealed else "" for i, ch in enumerate(self.word)]

    def state_for(self, member: Member) -> dict:
        state = super().state_for(member)
        drawer = member.id == self.drawer
        state.update({
            "stage": self.stage, "turn": self.turn, "turns": self.turns_total, "drawer": self.drawer,
            "left": self.left(), "guessed": list(self.guessed),
            "word": self.word if (drawer or self.stage == "reveal" or member.id in self.guessed) else "",
            "mask": self.mask() if self.stage in {"drawing", "reveal"} else [],
            "options": self.options if drawer and self.stage == "choosing" else [],
            "canStart": member.id == self.owner_id and self.phase == "lobby",
            "minPlayers": self.min_players,
        })
        return state

    async def on_connect(self, member: Member) -> None:
        if self.strokes:
            await self.send(member, {"t": "strokes", "list": self.strokes})

    # ─────────── رسائل الصفحة ───────────
    async def on_message(self, member: Member, data: dict) -> None:
        kind = data.get("t")
        if kind == "start":
            if member.id != self.owner_id:
                await self.send(member, {"t": "toast", "text": "بس اللي بدأ اللعبة يبدأها 🙂"})
                return
            problem = await self.start()
            if problem:
                await self.send(member, {"t": "toast", "text": problem})
            return
        if kind == "choose" and member.id == self.drawer and self.stage == "choosing":
            if data.get("word") in self.options:
                self.word = data["word"]
                self._chosen.set()
            return
        if kind in {"stroke", "clear", "undo"}:
            if member.id == self.drawer and self.stage == "drawing":
                await self.draw_action(member, kind, data)
            return
        if kind == "guess":
            await self.guess(member, str(data.get("text") or ""))

    async def draw_action(self, member: Member, kind: str, data: dict) -> None:
        if kind == "clear":
            self.strokes.clear()
            await self.broadcast({"t": "clear"}, skip=member.id)
            return
        if kind == "undo":
            if self.strokes:
                last = self.strokes[-1]["id"]
                self.strokes = [s for s in self.strokes if s["id"] != last]
            await self.broadcast({"t": "undo"}, skip=member.id)
            return
        points = data.get("p")
        color = str(data.get("c") or "#000000")
        try:
            width = int(data.get("w") or 4)
            stroke_id = int(data.get("id") or 0)
        except (TypeError, ValueError):
            return
        if (not isinstance(points, list) or not 2 <= len(points) <= MAX_POINTS_PER_CHUNK or len(points) % 2
                or not all(isinstance(v, (int, float)) and -50 <= v <= 1050 for v in points)
                or not COLOR_RE.match(color) or not 1 <= width <= 60 or len(self.strokes) >= MAX_STROKES):
            return
        stroke = {"id": stroke_id, "p": [int(v) for v in points], "c": color, "w": width}
        self.strokes.append(stroke)
        await self.broadcast({"t": "stroke", **stroke}, skip=member.id)

    async def guess(self, member: Member, text: str) -> str:
        text = " ".join(text.split())[:60]
        if not text:
            return "ignored"
        chat = {"t": "chat", "id": member.id, "name": member.name, "text": text}
        if self.stage != "drawing" or member.id == self.drawer or member.id in self.guessed:
            # الرسام واللي عرفوها يسولفون بينهم بس (ما يكشفون الجواب للباقين)
            if self.stage == "drawing" and (member.id == self.drawer or member.id in self.guessed):
                await self.broadcast({**chat, "secret": True}, only={self.drawer, *self.guessed})
                return "secret"
            await self.broadcast(chat)
            return "chat"
        said, answer = variants(text), variants(self.word)
        if said & answer:
            points = 3 + round(7 * self.left() / self.round_seconds)
            self.guessed[member.id] = points
            member.score += points
            drawer = self.members.get(self.drawer)
            if drawer:
                drawer.score += 2
            await self.broadcast({"t": "chat", "system": True, "text": f"✅ {member.name} عرفها! (+{points})"})
            await self.push_state()
            guessers = [m for m in self.online if m.id != self.drawer]
            if guessers and all(m.id in self.guessed for m in guessers):
                self._all_guessed.set()
            return "correct"
        if len(normalize(self.word)) >= 3 and min(distance(a, b) for a in said for b in answer) == 1:
            await self.send(member, {"t": "chat", "system": True, "text": f"🔥 «{text}» قريبة مرة!"})
            return "close"
        await self.broadcast(chat)
        return "wrong"

    # ─────────── سير اللعبة ───────────
    async def run(self) -> None:
        ids = [m.id for m in self.members.values()]
        repeat = 2 if len(ids) <= 3 else 1
        self.order = ids * repeat
        self.turns_total = len(self.order)
        index = 0
        while index < len(self.order):
            uid = self.order[index]
            index += 1
            member = self.members.get(uid)
            if member is None or not member.online:
                continue                              # الرسام مو فاتح الصفحة ← الدور للي بعده
            if len([m for m in self.online if m.id != uid]) < 1:
                break                                 # ما بقى أحد يخمن
            self.turn = index
            await self.play_turn(member)
        self.stage = "over"
        self.drawer = None
        await self.finish()

    async def play_turn(self, member: Member) -> None:
        self.drawer = member.id
        self.word, self.revealed, self.guessed = "", set(), {}
        self.strokes.clear()
        pool = [w for w in words() if w not in self.used_words] or list(words())
        self.options = random.sample(pool, min(3, len(pool)))
        self.stage = "choosing"
        self._chosen = asyncio.Event()
        self.deadline = time.monotonic() + self.choose_seconds
        await self.broadcast({"t": "clear"})
        await self.push_state()
        await self.refresh_card()
        try:
            await asyncio.wait_for(self._chosen.wait(), self.choose_seconds)
        except asyncio.TimeoutError:
            self.word = random.choice(self.options)
        self.used_words.add(self.word)
        self.options = []
        self.stage = "drawing"
        self._all_guessed = asyncio.Event()
        start = time.monotonic()
        self.deadline = start + self.round_seconds
        await self.broadcast({"t": "chat", "system": True, "text": f"🎨 {member.name} يرسم الحين!"})
        await self.push_state()
        for fraction in (0.5, 0.75, 1.0):
            wait = start + self.round_seconds * fraction - time.monotonic()
            try:
                await asyncio.wait_for(self._all_guessed.wait(), max(0.0, wait))
                break
            except asyncio.TimeoutError:
                if fraction < 1.0:
                    self.reveal_letter()
                    await self.push_state()
        self.stage = "reveal"
        self.deadline = time.monotonic() + self.gap_seconds
        who = len(self.guessed)
        await self.broadcast({"t": "chat", "system": True,
                              "text": f"💡 الكلمة كانت «{self.word}» — عرفها {who}" if who else
                                      f"💡 الكلمة كانت «{self.word}» — محد عرفها 😅"})
        await self.push_state()
        await asyncio.sleep(self.gap_seconds)

    def reveal_letter(self) -> None:
        hidden = [i for i, ch in enumerate(self.word) if ch != " " and i not in self.revealed]
        letters = len(self.word.replace(" ", ""))
        if len(hidden) > 1 and len(self.revealed) < max(1, letters // 3):
            self.revealed.add(random.choice(hidden))

    def progress_lines(self) -> list[str]:
        drawer = self.members.get(self.drawer) if self.drawer else None
        lines = [f"🎮 الدور {self.turn}/{self.turns_total}" + (f" — يرسم: {html.escape(drawer.name)}" if drawer else "")]
        top = [m for m in self.ranking() if m.score > 0][:5]
        if top:
            lines += ["", "🏆 النقاط:"] + [f"{i}. {html.escape(m.name)} — {m.score}" for i, m in enumerate(top, 1)]
        return lines
