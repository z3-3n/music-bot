"""ألعاب أزرار سريعة داخل القروب (ضمن «ألعاب التحدي» الجماعية) — نفس فكرة «الغام» و«المشابه»:

🎁 «الكنز»       — بالدور: لوحة 8×8 فيها كنز مخفي. كل مربع ينفتح يعطي تلميح: 🟩 الكنز جنبه، 🟨 قريب، 🟧 بعيد شوي،
                  🟥 بعيد. أول واحد يلقى الكنز يفوز.
🔢 «رتب الارقام» — بالسرعة: أرقام 1–16 مخلوطة، كل واحد يضغطها بالترتيب من 1 إلى 16، وأول واحد يخلّصها ياخذ الجولة.
                  3 جولات بس، وكل جولة اللوحة تنرسل من جديد تحت.
🧠 «الذاكرة»     — بالدور: 20 بطاقة مقلوبة (10 أزواج). صاحب الدور يقلب ثنتين: متطابقة ← نقطة ويكمل،
                  غلط ← تنقلب بعد ثانيتين والدور للي بعده. الأكثر أزواج يفوز.
                  الدور ينتقل لشخص ثاني ← اللوحة القديمة تنحذف وتنرسل من جديد تحت.
🎯 «وين المختلف» — بالسرعة: كل اللوحة نفس الايموجي إلا واحد يشبهه (مثل 😀 و😃). الأسرع يلقاه ياخذ نقطة.
⚡ «اللون»       — بالسرعة: زينا تكتب اسم لون (مثلاً «الأخضر») واللوحة ألوان، واللون المطلوب موجود مرة وحدة بس.
🥔 «البطاطا»     — البطاطا الحارة عند واحد، ولازم يرميها على غيره بسرعة. محد يعرف متى تنفجر (15–35 ثانية)؛
                  اللي تنفجر بيده يطلع، وآخر واحد يبقى يفوز.

(«الأسرع» و«المختلف» أسماء ألعاب أسئلة موجودة من قبل ← هذي أوامرها «رتب الارقام» و«وين المختلف».)
"""
from __future__ import annotations

import asyncio
import random
import time

from zina.online_games.core import btn
from zina.online_games.grid import CELLS, EMOJI_POOL, SIZE, GridGame, Match, grid_rows


class TurnGame(GridGame):
    """أساس ألعاب الدور: قرعة الأدوار، مهلة الدور، الانسحاب."""

    TURN = 30.0

    def _start_turns(self) -> None:
        random.shuffle(self.players)           # القرعة: ترتيب الأدوار
        self.turn = 0
        self.log: list[str] = []
        self.deadline = time.monotonic() + self.TURN

    @property
    def current(self):
        return self.players[self.turn]

    def _next(self) -> None:
        for _ in range(len(self.players)):
            self.turn = (self.turn + 1) % len(self.players)
            if self.players[self.turn].alive:
                return

    def _turn_check(self, user, arg: str, cells: int) -> int | str:
        """رقم المربع لو الضغطة صحيحة، وإلا نص التنبيه."""
        if self.current.id != user.id:
            return "مو دورك ⏳"
        if not arg.isdigit() or not 0 <= int(arg) < cells:
            return ""
        return int(arg)

    def names_line(self) -> list[str]:
        alive = "، ".join(p.mention for p in self.players if p.alive)
        out = "، ".join(p.mention for p in self.players if not p.alive)
        return [f"💚 باقين: {alive}"] + ([f"💀 طلعوا: {out}"] if out else [])


# ═══════════════════════════ 🎁 الكنز ═══════════════════════════
HEAT = ((1, "🟩", "الكنز جنبه! 💚"), (2, "🟨", "قريب"), (3, "🟧", "بعيد شوي"))
COLD = ("🟥", "بعيد ❌")


class Treasure(TurnGame):
    kind = "treasure"
    title = "🎁 الكنز"
    rules = ("لوحة 8×8 فيها كنز مخفي 💎. بالدور كل واحد يفتح مربع ⬜ ويطلع له تلميح: "
             "🟩 الكنز جنبه، 🟨 قريب، 🟧 بعيد شوي، 🟥 بعيد. أول واحد يلقى الكنز يفوز.")
    min_players, max_players = 2, 10

    def setup(self) -> None:
        self._start_turns()
        self.treasure = random.randrange(CELLS)
        self.opened: dict[int, str] = {}

    @staticmethod
    def heat(cell: int, treasure: int) -> tuple[str, str]:
        distance = max(abs(cell // SIZE - treasure // SIZE), abs(cell % SIZE - treasure % SIZE))
        for limit, face, word in HEAT:
            if distance <= limit:
                return face, word
        return COLD

    def body(self) -> str:
        lines = [self.rules, "", *self.names_line(), *self.log[-4:]]
        if self.phase == "play":
            lines.append(f"\n👆 الدور على {self.current.mention} — افتح مربع ⬜ (عندك {int(self.TURN)} ثانية)")
        return "\n".join(lines)

    def buttons(self):
        labels = ["💎" if self.phase == "over" and i == self.treasure else self.opened.get(i, "⬜")
                  for i in range(CELLS)]
        return grid_rows(self.gid, labels, "c")

    async def on_action(self, user, act, arg):
        if act != "c":
            return None
        cell = self._turn_check(user, arg, CELLS)
        if isinstance(cell, str):
            return cell or None
        if cell in self.opened:
            return "هذا المربع مفتوح — اختار مربع أبيض ⬜"
        await self._pick(cell)
        return None

    async def _pick(self, cell: int, auto: bool = False) -> None:
        player = self.current
        prefix = "⌛ (تأخر فانفتح عنه) " if auto else ""
        if cell == self.treasure:
            self.opened[cell] = "💎"
            self.log.append(f"{prefix}💎 {player.mention} لقى الكنز!")
            await self._final([player], self.log[-1])
            return
        face, word = self.heat(cell, self.treasure)
        self.opened[cell] = face
        self.log.append(f"{prefix}{face} {player.mention}: {word}")
        self._next()
        self.deadline = time.monotonic() + self.TURN
        await self._repost()

    async def on_timeout(self):
        closed = [i for i in range(CELLS) if i not in self.opened]
        await self._pick(random.choice(closed), auto=True)

    async def on_leave(self, player):
        was_turn = self.current.id == player.id
        player.alive = False
        if len(self.alive) <= 1:
            await self._final(self.alive, f"🏳️ {player.mention} انسحب.")
            return
        if was_turn:
            self._next()
            self.deadline = time.monotonic() + self.TURN
        self.log.append(f"🏳️ {player.mention} انسحب")
        await self._repost()


# ═══════════════════════════ 🧠 الذاكرة ═══════════════════════════
class Memory(TurnGame):
    kind = "memory"
    title = "🧠 الذاكرة"
    rules = ("20 بطاقة مقلوبة ❔ (10 أزواج). بالدور كل واحد يقلب بطاقتين: لو متطابقة ← نقطة ويلعب مرة ثانية، "
             "ولو لا ← ترجع تنقلب والدور للي بعده. احفظوا الأماكن! الأكثر أزواج يفوز.")
    min_players, max_players = 2, 6
    PAIRS, COLS = 10, 5
    SHOW = 2.0                                  # البطاقتين الغلط يبينون ثانيتين قبل ما ينقلبون

    def setup(self) -> None:
        self._start_turns()
        faces = random.sample(EMOJI_POOL, self.PAIRS) * 2
        random.shuffle(faces)
        self.cards = faces
        self.matched: set[int] = set()
        self.flipped: list[int] = []
        self.idle = 0

    def scores(self) -> str:
        return " • ".join(f"{p.mention} {p.score}" for p in sorted(self.players, key=lambda p: -p.score))

    def body(self) -> str:
        lines = [self.rules, "", f"🏅 الأزواج: {self.scores()}", *self.log[-3:]]
        if self.phase == "play":
            step = "اقلب بطاقة ثانية" if self.flipped else "اقلب بطاقتين"
            lines.append(f"\n👆 الدور على {self.current.mention} — {step} ❔ (عندك {int(self.TURN)} ثانية)")
        return "\n".join(lines)

    def buttons(self):
        show = self.matched | set(self.flipped) | (set(range(len(self.cards))) if self.phase == "over" else set())
        labels = [self.cards[i] if i in show else "❔" for i in range(len(self.cards))]
        return grid_rows(self.gid, labels, "c", cols=self.COLS)

    async def on_action(self, user, act, arg):
        if act != "c":
            return None
        cell = self._turn_check(user, arg, len(self.cards))
        if isinstance(cell, str):
            return cell or None
        if cell in self.matched or cell in self.flipped:
            return "اختار بطاقة مقلوبة ❔"
        self.idle = 0
        self.flipped.append(cell)
        if len(self.flipped) == 1:
            await self.refresh()                       # البطاقة الأولى تبين بنفس اللوحة
            return self.cards[cell]
        player, (a, b) = self.current, self.flipped
        if self.cards[a] == self.cards[b]:
            self.matched |= {a, b}
            self.flipped = []
            player.score += 1
            self.log.append(f"✅ {player.mention} لقى زوج {self.cards[a]} (+1) ويلعب مرة ثانية")
            if len(self.matched) == len(self.cards):
                await self._end("🏁 انكشفت كل البطاقات")
                return "✅ زوج!"
            self.deadline = time.monotonic() + self.TURN
            await self.refresh()                       # نفس اللاعب يكمل ← بنفس اللوحة
            return "✅ زوج! العب مرة ثانية"
        await self.refresh()                           # يشوفون البطاقتين شوي
        await asyncio.sleep(self.SHOW)
        if self.phase != "play":
            return None
        self.flipped = []
        self.log.append(f"❌ {player.mention} قلب {self.cards[a]} و{self.cards[b]}")
        self._next()
        self.deadline = time.monotonic() + self.TURN
        await self._repost()
        return "❌ مو متطابقة"

    async def _end(self, line: str) -> None:
        top = max((p.score for p in self.alive), default=0)
        winners = [p for p in self.alive if p.score == top] if top > 0 else []
        outcome = "🤷 محد لقى أزواج." if not winners else ("🤝 تعادل!" if len(winners) > 1 else "🎉 مبروك!")
        await self._final(winners, f"{line}\n{outcome}")

    async def on_timeout(self):
        self.flipped = []
        self.idle += 1
        self.log.append(f"⌛ {self.current.mention} تأخر")
        if self.idle >= 2 * len(self.alive):          # محد يلعب ← تنتهي بالنتيجة الحالية
            await self._end("💤 محد يلعب — وقفت اللعبة")
            return
        self._next()
        self.deadline = time.monotonic() + self.TURN
        await self._repost()

    async def on_leave(self, player):
        was_turn = self.current.id == player.id
        player.alive = False
        if len(self.alive) <= 1:
            await self._final(self.alive, f"🏳️ {player.mention} انسحب.")
            return
        if was_turn:
            self.flipped = []
            self._next()
            self.deadline = time.monotonic() + self.TURN
        self.log.append(f"🏳️ {player.mention} انسحب")
        await self._repost()


# ═══════════════════════════ ⚡ ألعاب السرعة (نفس جولات «المشابه») ═══════════════════════════
class OrderRace(Match):
    kind = "order"
    title = "🔢 الأسرع بالترتيب"
    rules = ("أرقام من 1 إلى 16 مخلوطة. كل واحد يضغطها بالترتيب 1 ← 2 ← 3 … ← 16 (الغلط ما يحسب)، "
             "وأول واحد يخلّصها ياخذ نقطة وتجي لوحة جديدة. 3 جولات، والأكثر نقاط يفوز.")
    ROUND_CHOICES = (3,)                        # 3 جولات بس (بدون اختيار)، وكل جولة اللوحة تنرسل من جديد تحت
    ROUND_TIME = 60.0
    NUMBERS, COLS = 16, 4

    def lobby_buttons(self):
        return []

    def lobby_text(self) -> str:
        return f"🔢 {self.total} جولات"

    def _deal(self) -> None:
        self.round += 1
        self.board = [str(n) for n in random.sample(range(1, self.NUMBERS + 1), self.NUMBERS)]
        self.target = -1
        self.progress: dict[int, int] = {}            # وين وصل كل لاعب (الرقم الجاي له)
        self.deadline = time.monotonic() + self.ROUND_TIME

    def ask_line(self) -> str:
        return f"⚡ اضغطوا من 1 إلى {self.NUMBERS} بالترتيب — أول واحد يخلّص ياخذ الجولة"

    def miss_line(self) -> str:
        return "⌛ محد خلّص الأرقام"

    async def on_action(self, user, act, arg):
        if act != "c":
            return None
        cell = self._cell_of(arg)
        if cell is None or not 0 <= cell < len(self.board):
            return "هالجولة خلصت ⏭"
        expected = self.progress.get(user.id, 1)
        if int(self.board[cell]) != expected:
            return f"❌ الجاي لك {expected}"
        if expected < self.NUMBERS:
            self.progress[user.id] = expected + 1
            return f"✅ {expected}"
        player = self.player(user.id)
        player.score += 1
        await self._next_round(f"✅ {player.mention} خلّص الأرقام 1–{self.NUMBERS} أول واحد (+1)")
        return "🏁 خلّصتها! +1"


# أزواج تتشابه (ايموجي بنقطة وحدة ← تنعرض نفس الشي بكل الأجهزة)
LOOKALIKES = (
    "😀😃", "😄😁", "😗😙", "😚😙", "😐😑", "🙂🙃", "😕🙁", "😦😧", "😮😯", "😺😸", "😸😹", "🙉🙊",
    "🌑🌚", "🌕🌝", "🌓🌗", "🌔🌖", "🌒🌘", "🕐🕑", "🕒🕓", "🕔🕕", "🕖🕗", "🕘🕙", "🕚🕛",
    "🔵🟦", "🟠🟧", "🟡🟨", "🌲🌳", "🍏🍎", "🐁🐀", "🐂🐃", "🐪🐫", "💛🧡", "💙💜", "🐊🦎",
)


class OddOne(Match):
    kind = "odd"
    title = "🎯 وين المختلف"
    rules = ("كل اللوحة نفس الايموجي إلا واحد يشبهه (مثل 😀 و😃). الأسرع يلقاه ويضغطه ياخذ نقطة، "
             "وتجي لوحة جديدة. تقدر تحاول كم مرة تبي. بعد آخر جولة: الأكثر نقاط يفوز.")
    COLS = 6
    BOARD = 36
    ROUND_CHOICES = (7, 8, 9, 10)

    def _deal(self) -> None:
        self.round += 1
        common, odd = random.sample(random.choice(LOOKALIKES), 2)
        self.board = [common] * self.BOARD
        self.target = random.randrange(self.BOARD)
        self.board[self.target] = odd
        self.common = common
        self.deadline = time.monotonic() + self.ROUND_TIME

    def ask_line(self) -> str:
        return "🎯 الأسرع يلقى الايموجي المختلف 👀"

    def wrong_text(self) -> str:
        return "❌ هذا مو المختلف — دقق زين 👀"

    def found_line(self, player) -> str:
        return f"✅ {player.mention} لقى المختلف {self.board[self.target]} بين {self.common} (+1)"

    def miss_line(self) -> str:
        return f"⌛ محد لقى المختلف {self.board[self.target]}"


COLORS = (("الأحمر", "🔴"), ("البرتقالي", "🟠"), ("الأصفر", "🟡"), ("الأخضر", "🟢"), ("الأزرق", "🔵"),
          ("البنفسجي", "🟣"), ("البني", "🟤"), ("الأسود", "⚫"), ("الأبيض", "⚪"))


class ColorRush(Match):
    kind = "color"
    title = "⚡ اللون"
    rules = ("زينا تكتب اسم لون (مثلاً «الأخضر»)، واللوحة كلها ألوان واللون المطلوب موجود مرة وحدة بس. "
             "الأسرع يضغطه ياخذ نقطة وتجي لوحة جديدة. بعد آخر جولة: الأكثر نقاط يفوز.")
    COLS = 6
    BOARD = 36
    ROUND_CHOICES = (7, 8, 9, 10)

    def _deal(self) -> None:
        self.round += 1
        self.color, face = random.choice(COLORS)
        others = [f for _name, f in COLORS if f != face]
        self.board = [random.choice(others) for _ in range(self.BOARD)]
        self.target = random.randrange(self.BOARD)
        self.board[self.target] = face
        self.deadline = time.monotonic() + self.ROUND_TIME

    def ask_line(self) -> str:
        return f"⚡ الأسرع يضغط اللون: <b>{self.color}</b>"

    def wrong_text(self) -> str:
        return f"❌ هذا مو {self.color}! دوّر زين"

    def found_line(self, player) -> str:
        return f"✅ {player.mention} ضغط {self.color} {self.board[self.target]} (+1)"

    def miss_line(self) -> str:
        return f"⌛ محد ضغط {self.color} {self.board[self.target]}"


# ═══════════════════════════ 🥔 البطاطا الحارة ═══════════════════════════
class HotPotato(GridGame):
    kind = "potato"
    title = "🥔 البطاطا الحارة"
    rules = ("البطاطا الحارة 🥔🔥 عند واحد، ولازم يرميها بسرعة على غيره من الأزرار. محد يعرف متى تنفجر 💥 — "
             "اللي تنفجر بيده يطلع، وآخر واحد يبقى يفوز.")
    min_players, max_players = 3, 12
    FUSE = (15.0, 35.0)                         # وقت الانفجار عشوائي ومخفي

    def setup(self) -> None:
        self.log: list[str] = []
        self.holder = random.choice(self.players)
        self._light()

    def _light(self) -> None:
        self.deadline = time.monotonic() + random.uniform(*self.FUSE)

    def body(self) -> str:
        alive = "، ".join(p.mention for p in self.players if p.alive)
        out = "، ".join(p.mention for p in self.players if not p.alive)
        lines = [self.rules, "", f"💚 باقين: {alive}"] + ([f"💀 طلعوا: {out}"] if out else []) + self.log[-3:]
        if self.phase == "play":
            lines.append(f"\n🥔🔥 البطاطا عند {self.holder.mention} — ارمها بسرعة!")
        return "\n".join(lines)

    def buttons(self):
        names = [btn(f"🥔 ← {p.name[:20]}", self.gid, "p", str(p.id)) for p in self.alive if p.id != self.holder.id]
        return [names[i:i + 2] for i in range(0, len(names), 2)]

    async def on_action(self, user, act, arg):
        if act != "p":
            return None
        if user.id != self.holder.id:
            return "البطاطا مو عندك 😅"
        target = self.player(int(arg)) if arg.lstrip("-").isdigit() else None
        if not target or not target.alive or target.id == user.id:
            return None
        self.holder = target
        await self.refresh()                           # تتعدل بمكانها (الرمي سريع — إعادة الإرسال تزحم القروب)
        return "🥔 رميتها!"

    async def on_timeout(self):
        loser = self.holder
        loser.alive = False
        line = f"💥 البطاطا انفجرت بيد {loser.mention} وطلع!"
        alive = self.alive
        if len(alive) == 1:
            await self._final(alive, line)
            return
        self.log.append(line)
        await self._announce(line)
        self.holder = random.choice(alive)
        self._light()
        await self._repost()

    async def on_leave(self, player):
        player.alive = False
        alive = self.alive
        if len(alive) <= 1:
            await self._final(alive, f"🏳️ {player.mention} انسحب.")
            return
        if self.holder.id == player.id:
            self.holder = random.choice(alive)
        self.log.append(f"🏳️ {player.mention} انسحب")
        await self._repost()
