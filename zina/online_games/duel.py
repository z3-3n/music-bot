"""الألعاب الزوجية (لاعب ضد لاعب — من نفس القروب أو «🔎 دور لي خصم» من أي قروب، أو ضد زينا):
«حجرة ورقة مقص»، «أربعة بخط»، «تحدي أسئلة»."""

from __future__ import annotations

import random
import time

from zina.online_games.core import BOT_ID, BOT_NAME, Game, Player, btn

# ═══════════════════════════ ✊ حجرة ورقة مقص ═══════════════════════════
RPS = {"r": "✊ حجرة", "p": "🖐 ورقة", "s": "✌️ مقص"}
BEATS = {"r": "s", "p": "r", "s": "p"}


class RockPaperScissors(Game):
    kind = "rps"
    title = "✊ حجرة ورقة مقص"
    rules = "أول واحد يفوز بجولتين يكسب. كل لاعب يختار بالسر، وزينا تكشف لما الاثنين يختارون."
    vs_bot = True
    TURN = 60.0
    MAX_ROUNDS = 7

    def setup(self) -> None:
        self.round = 1
        self.picks: dict[int, str] = {}
        self.history: list[str] = []
        self.deadline = time.monotonic() + self.TURN

    def body(self) -> str:
        score = " — ".join(f"{p.mention}: {p.score}" for p in self.players)
        lines = [self.rules, "", f"📊 {score}"]
        lines += self.history[-4:]
        if self.phase == "play":
            waiting = [p.mention for p in self.players if p.id not in self.picks]
            lines.append(f"\n🔄 الجولة {self.round} — ننتظر: " + "، ".join(waiting))
        return "\n".join(lines)

    def buttons(self):
        return [[btn(label, self.gid, "c", key) for key, label in RPS.items()]]

    async def on_action(self, user, act, arg):
        if act != "c" or arg not in RPS:
            return None
        if user.id in self.picks:
            return "اخترت خلاص، انتظر خصمك."
        self.picks[user.id] = arg
        for p in self.players:
            if p.id == BOT_ID and BOT_ID not in self.picks:
                self.picks[BOT_ID] = random.choice(list(RPS))
        if len(self.picks) == 2:
            await self._resolve()
        else:
            await self.refresh()
        return f"اخترت {RPS[arg]} 🤫"

    async def _resolve(self, timeout: bool = False) -> None:
        a, b = self.players
        pa, pb = self.picks.get(a.id), self.picks.get(b.id)
        if pa and pb:
            if pa == pb:
                line = f"الجولة {self.round}: {RPS[pa]} ضد {RPS[pb]} ← تعادل"
            else:
                winner = a if BEATS[pa] == pb else b
                winner.score += 1
                line = f"الجولة {self.round}: {a.mention} {RPS[pa]} ضد {RPS[pb]} {b.mention} ← فاز {winner.mention}"
        else:
            winner = a if pa else b
            winner.score += 1
            line = f"الجولة {self.round}: ⌛ {(b if pa else a).mention} ما اختار ← الجولة لـ {winner.mention}"
        self.history.append(line)
        self.picks = {}
        self.round += 1
        best = max(self.players, key=lambda p: p.score)
        if best.score >= 2:
            await self.finish([best], line)
            return
        if self.round > self.MAX_ROUNDS:
            await self.finish([], line + "\n🤝 خلصت الجولات بالتعادل.")
            return
        self.deadline = time.monotonic() + self.TURN
        await self.refresh()

    async def on_timeout(self):
        if not self.picks:
            await self.finish([], "⌛ انتهت اللعبة — ما أحد اختار.")
            return
        await self._resolve(timeout=True)


# ═══════════════════════════ 🔴 أربعة بخط ═══════════════════════════
ROWS, COLS = 6, 7
DISCS = ("🔴", "🟡")
EMPTY = "⚪"
NUMS = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣")


def c4_drop(board: list[list[int]], col: int, who: int) -> int | None:
    for row in range(ROWS - 1, -1, -1):
        if board[row][col] == 0:
            board[row][col] = who
            return row
    return None


def c4_wins(board: list[list[int]], who: int) -> bool:
    for r in range(ROWS):
        for c in range(COLS):
            if board[r][c] != who:
                continue
            for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                if all(0 <= r + dr * k < ROWS and 0 <= c + dc * k < COLS and board[r + dr * k][c + dc * k] == who
                       for k in range(4)):
                    return True
    return False


def c4_ai(board: list[list[int]], me: int = 2, rng=random) -> int:
    """يفوز لو يقدر، يسد لو الخصم بيفوز، وإلا يفضّل الوسط (مع شوية عشوائية)."""
    other = 1 if me == 2 else 2
    free = [c for c in range(COLS) if board[0][c] == 0]
    for who in (me, other):
        for col in free:
            trial = [row[:] for row in board]
            c4_drop(trial, col, who)
            if c4_wins(trial, who):
                return col
    safe = []
    for col in free:                      # لا تحط قطعة تخلي الخصم يفوز فوقها
        trial = [row[:] for row in board]
        c4_drop(trial, col, me)
        if not any(c4_wins(_after(trial, c2, other), other) for c2 in range(COLS) if trial[0][c2] == 0):
            safe.append(col)
    choices = safe or free
    weights = [4 - abs(3 - c) + rng.random() for c in choices]
    return choices[weights.index(max(weights))]


def _after(board, col, who):
    trial = [row[:] for row in board]
    c4_drop(trial, col, who)
    return trial


class ConnectFour(Game):
    kind = "c4"
    title = "🔴 أربعة بخط"
    rules = "اختار العمود من الأرقام. أول واحد يصف 4 قطع ورا بعض (أفقي، عمودي أو مايل) يفوز."
    vs_bot = True
    TURN = 90.0

    def setup(self) -> None:
        self.board = [[0] * COLS for _ in range(ROWS)]
        random.shuffle(self.players)
        if self.players[0].id == BOT_ID:          # الإنسان يبدأ ضد زينا
            self.players.reverse()
        self.turn = 0
        self.deadline = time.monotonic() + self.TURN

    def body(self) -> str:
        grid = "\n".join("".join(DISCS[v - 1] if v else EMPTY for v in row) for row in self.board)
        lines = [f"{DISCS[0]} {self.players[0].mention}   {DISCS[1]} {self.players[1].mention}", "",
                 grid, "".join(NUMS)]
        if self.phase == "play":
            p = self.players[self.turn]
            lines.append(f"\n🔄 الدور على {DISCS[self.turn]} {p.mention}")
        return "\n".join(lines)

    def buttons(self):
        return [[btn(str(c + 1), self.gid, "m", str(c)) for c in range(COLS)]]

    async def on_action(self, user, act, arg):
        if act != "m":
            return None
        if self.players[self.turn].id != user.id:
            return "مو دورك ⏳"
        try:
            col = int(arg)
        except ValueError:
            return None
        if not 0 <= col < COLS or self.board[0][col]:
            return "العمود هذا مليان."
        if await self._move(col):
            return None
        if self.players[self.turn].id == BOT_ID:
            await self._move(c4_ai(self.board, self.turn + 1))
        return None

    async def _move(self, col: int) -> bool:
        who = self.turn + 1
        c4_drop(self.board, col, who)
        if c4_wins(self.board, who):
            await self.finish([self.players[self.turn]], f"{DISCS[self.turn]} صفّ أربعة!")
            return True
        if all(self.board[0][c] for c in range(COLS)):
            await self.finish([], "🤝 تعادل — اللوحة امتلت.")
            return True
        self.turn = 1 - self.turn
        self.deadline = time.monotonic() + self.TURN
        await self.refresh()
        return False

    async def on_timeout(self):
        late = self.players[self.turn]
        await self.finish([self.players[1 - self.turn]], f"⌛ {late.mention} تأخر على دوره.")


# ═══════════════════════════ 🧠 تحدي أسئلة ═══════════════════════════
class QuizDuel(Game):
    kind = "quiz"
    title = "🧠 تحدي أسئلة"
    rules = "5 أسئلة، كل لاعب يجاوب بالأزرار. الجواب الصح بنقطة، وأول واحد يجاوب صح ياخذ نقطة زيادة."
    vs_bot = True
    QUESTIONS = 5
    TURN = 25.0

    def setup(self) -> None:
        from zina.general_questions import GENERAL_QUESTIONS

        picked = random.sample(GENERAL_QUESTIONS, self.QUESTIONS)
        self.questions = []
        for question, correct, *wrong in picked:
            options = [correct, *wrong][:4]
            random.shuffle(options)
            self.questions.append((question, options, options.index(correct)))
        self.index = 0
        self.answers: dict[int, int] = {}
        self.first_right: int | None = None
        self.last = ""
        self.deadline = time.monotonic() + self.TURN

    def body(self) -> str:
        score = " — ".join(f"{p.mention}: {p.score}" for p in self.players)
        lines = [self.rules, "", f"📊 {score}"]
        if self.last:
            lines.append(self.last)
        if self.phase == "play":
            question = self.questions[self.index][0]
            answered = "، ".join(p.mention for p in self.players if p.id in self.answers)
            lines.append(f"\n❓ <b>السؤال {self.index + 1}/{self.QUESTIONS}:</b> {question}")
            if answered:
                lines.append(f"✅ جاوب: {answered}")
        return "\n".join(lines)

    def buttons(self):
        _q, options, _right = self.questions[self.index]
        buttons = [btn(option[:30], self.gid, "a", str(i)) for i, option in enumerate(options)]
        return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]

    async def on_action(self, user, act, arg):
        if act != "a":
            return None
        if user.id in self.answers:
            return "جاوبت خلاص ⏳"
        try:
            choice = int(arg)
        except ValueError:
            return None
        reply = self._answer(user.id, choice)
        bot = self.player(BOT_ID)
        if bot and BOT_ID not in self.answers:
            right = self.questions[self.index][2]
            self._answer(BOT_ID, right if random.random() < 0.6 else (right + 1) % 4)
        if len(self.answers) == len(self.players):
            await self._next()
        else:
            await self.refresh()
        return reply

    def _answer(self, uid: int, choice: int) -> str:
        self.answers[uid] = choice
        if choice == self.questions[self.index][2]:
            player = self.player(uid)
            player.score += 1
            if self.first_right is None:
                self.first_right = uid
                player.score += 1
                return "✅ صح! وأنت الأول (+2)"
            return "✅ صح! (+1)"
        return "❌ غلط"

    async def _next(self) -> None:
        _q, options, right = self.questions[self.index]
        self.last = f"✔️ جواب السؤال {self.index + 1}: <b>{options[right]}</b>"
        self.index += 1
        self.answers, self.first_right = {}, None
        if self.index >= self.QUESTIONS:
            a, b = self.players
            if a.score == b.score:
                await self.finish([], self.last + "\n🤝 تعادل!")
            else:
                await self.finish([a if a.score > b.score else b], self.last)
            return
        self.deadline = time.monotonic() + self.TURN
        await self.refresh()

    async def on_timeout(self):
        if not self.answers and self.index == 0:
            await self.finish([], "⌛ انتهت اللعبة — ما أحد جاوب.")
            return
        await self._next()


def bot_player(chat_id: int) -> Player:
    return Player(BOT_ID, BOT_NAME, chat_id)
