"""ألعاب لوحة 8×8 بأزرار داخل القروب (ضمن «ألعاب التحدي» الجماعية):

💣 «الغام» — لوحة 8×8 مربعات بيضاء، وفيها 13 أو 16 لغم مخفي (خُمس أو ربع اللوحة — يختاره اللي بدأ اللعبة). زينا تحدد دور كل لاعب (بالقرعة)، وصاحب الدور
   يختار مربع أبيض: لو لغم ← يطلع، ومكانه ما يبين لأحد (المربع يبقى أبيض عشان محد يعرف وين الألغام)،
   ولو سليم ← يصير 🟩. آخر واحد يبقى هو الفايز. بعد كل اختيار تنحذف اللوحة وتنرسل من جديد (تبقى آخر الشات).

👀 «المشابه» — لوحة 8×8 ايموجيات عشوائية، وزينا تكتب «الأسرع يختار المشابه لـ 🦦» (موجود مرة وحدة بس).
   كل واحد يقدر يحاول كم مرة يبي. أول واحد يضغطه ← زينا تحذف اللوحة، وترسل اسمه برسالة لحالها، وبعدها لوحة
   جديدة. عدد الجولات 10 أو 15 أو 20 (يختاره اللي بدأ اللعبة)، واللي يجمع أكثر يفوز (التعادل ← يفوزون كلهم).
"""
from __future__ import annotations

import asyncio
import logging
import random
import time

from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter

from zina.online_games.core import Game, btn

logger = logging.getLogger(__name__)

SIZE = 8                                   # 8×8 = 64 زر (حد تلجرام 100 زر بالرسالة)
CELLS = SIZE * SIZE


def grid_rows(gid: int, labels: list[str], act: str, prefix: str = "", cols: int = SIZE) -> list[list]:
    return [[btn(labels[i], gid, act, f"{prefix}{i}") for i in range(r, min(r + cols, len(labels)))]
            for r in range(0, len(labels), cols)]


class GridGame(Game):
    """أساس ألعاب اللوحة: بعد كل اختيار تنحذف اللوحة وتنرسل من جديد عشان تبقى آخر شي بالشات."""

    async def _repost(self) -> None:
        text, markup = self.render()
        old, self.views = self.views, []
        for chat_id, message_id in old:
            await self._delete(chat_id, message_id)
            sent = await self._send(chat_id, text, markup)
            if sent:
                self.views.append((chat_id, sent.message_id))

    async def _announce(self, text: str) -> None:
        """رسالة لحالها (مو داخل اللوحة) لكل قروب فيه اللعبة."""
        for chat_id in dict.fromkeys(chat_id for chat_id, _ in self.views):
            await self._send(chat_id, text, None)

    async def _final(self, winners, line: str) -> None:
        """النتيجة برسالة جديدة آخر الشات (واللوحة القديمة تنحذف)."""
        old, self.views = self.views, []
        await self.finish(winners, line)                 # النقاط والإحصائيات (ما فيه رسائل تتعدل)
        text, _markup = self.render()
        for chat_id, message_id in old:
            await self._delete(chat_id, message_id)
            sent = await self._send(chat_id, text, None)
            if sent:
                self.views.append((chat_id, sent.message_id))

    async def _delete(self, chat_id: int, message_id: int) -> None:
        try:
            await self.bot.delete_message(chat_id, message_id)
        except TelegramAPIError:
            logger.debug("grid %s: delete failed in %s", self.gid, chat_id)

    async def _send(self, chat_id: int, text: str, markup):
        for attempt in range(2):
            try:
                return await self.bot.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=True)
            except TelegramRetryAfter as error:              # حد تلجرام للرسائل بالقروب
                if attempt:
                    break
                await asyncio.sleep(min(float(error.retry_after), 10.0))
            except TelegramAPIError:
                logger.debug("grid %s: send failed in %s", self.gid, chat_id, exc_info=True)
                break
        return None


# ═══════════════════════════ 💣 الغام ═══════════════════════════
class Mines(GridGame):
    kind = "mines"
    title = "💣 الغام"
    min_players, max_players = 2, 10
    MINE_CHOICES = (round(CELLS / 5), CELLS // 4)   # 13 (خُمس اللوحة) أو 16 (ربعها) — قبل كانت 3 بس
    MINE_NAMES = {round(CELLS / 5): "الخُمس", CELLS // 4: "الربع"}
    TURN = 30.0                            # تأخر ← ينضغط عنه مربع عشوائي (مثل «روليت الإقصاء»)

    def __init__(self, bot, owner):
        super().__init__(bot, owner)
        self.mine_count = self.MINE_CHOICES[0]

    @property
    def rules(self) -> str:
        return (f"لوحة 8×8 فيها {self.mine_count} لغم مخفي. زينا تحدد دور كل واحد، وصاحب الدور يختار مربع أبيض ⬜: "
                "السليم يصير 🟩، واللي يدوس لغم يطلع (ومكانه ما يبين). آخر واحد يبقى يفوز.")

    # ─── غرفة الانتظار: عدد الألغام (للي بدأ اللعبة) ───
    def lobby_buttons(self):
        return [[btn(("✅ " if n == self.mine_count else "") + f"💣 {n} ({self.MINE_NAMES[n]})", self.gid, "m", str(n))
                 for n in self.MINE_CHOICES]]

    def lobby_text(self) -> str:
        return f"💣 عدد الألغام: <b>{self.mine_count}</b> من {CELLS} مربع (اللي بدأ اللعبة يغيّره من الأزرار)"

    async def on_lobby(self, user, act, arg):
        if act != "m":
            return None
        if user.id != self.owner_id:
            return "بس اللي بدأ اللعبة يختار عدد الألغام 🙂"
        if not arg.isdigit() or int(arg) not in self.MINE_CHOICES:
            return None
        self.mine_count = int(arg)
        await self.refresh()
        return f"✅ {self.mine_count} لغم"

    def setup(self) -> None:
        random.shuffle(self.players)       # القرعة: ترتيب الأدوار
        self.turn = 0
        self.mines = set(random.sample(range(CELLS), self.mine_count))
        self.safe: set[int] = set()        # مربعات سليمة انفتحت (🟩)
        self.log: list[str] = []
        self.deadline = time.monotonic() + self.TURN

    @property
    def current(self):
        return self.players[self.turn]

    def body(self) -> str:
        alive = "، ".join(p.mention for p in self.players if p.alive)
        out = "، ".join(p.mention for p in self.players if not p.alive)
        lines = [self.rules, "", f"💚 باقين: {alive}"]
        if out:
            lines.append(f"💀 طلعوا: {out}")
        lines += self.log[-4:]
        if self.phase == "play":
            lines.append(f"\n👆 الدور على {self.current.mention} — اختار مربع ⬜ (عندك {int(self.TURN)} ثانية)")
        elif self.phase == "over":                       # بعد النهاية بس: اللوحة كاملة ووين كانت الألغام
            lines += ["", "🗺 اللوحة:", *("".join(self.cell_face(r * SIZE + c, True) for c in range(SIZE))
                                         for r in range(SIZE))]
        return "\n".join(lines)

    def cell_face(self, cell: int, reveal: bool = False) -> str:
        if cell in self.safe:
            return "🟩"
        return "💣" if reveal and cell in self.mines else "⬜"

    def buttons(self):
        # اللغم ما يبين أبداً وقت اللعب — حتى اللي انداس يبقى ⬜ ويبقى لغم (محد يعرف مكانه)
        labels = [self.cell_face(i) for i in range(CELLS)]
        return grid_rows(self.gid, labels, "c")

    async def on_action(self, user, act, arg):
        if act != "c":
            return None
        if self.current.id != user.id:
            return "مو دورك ⏳"
        try:
            cell = int(arg)
        except ValueError:
            return None
        if not 0 <= cell < CELLS:
            return None
        if cell in self.safe:
            return "هذا المربع مفتوح 🟩 — اختار مربع أبيض ⬜"
        await self._pick(cell)
        return None

    async def _pick(self, cell: int, auto: bool = False) -> None:
        player = self.current
        prefix = "⌛ (تأخر فانضغط عنه) " if auto else ""
        if cell in self.mines:
            player.alive = False
            self.log.append(f"{prefix}💥 {player.mention} داس على لغم وطلع!")
        else:
            self.safe.add(cell)
            self.log.append(f"{prefix}🟩 {player.mention} نجا")
        alive = self.alive
        if len(alive) == 1:
            await self._final(alive, self.log[-1])
            return
        self._next()
        self.deadline = time.monotonic() + self.TURN
        await self._repost()

    def _next(self) -> None:
        for _ in range(len(self.players)):
            self.turn = (self.turn + 1) % len(self.players)
            if self.players[self.turn].alive:
                return

    async def on_timeout(self):
        closed = [i for i in range(CELLS) if i not in self.safe]
        await self._pick(random.choice(closed), auto=True)

    async def on_leave(self, player):
        was_turn = self.current.id == player.id
        player.alive = False
        alive = self.alive
        if len(alive) <= 1:
            await self._final(alive, f"🏳️ {player.mention} انسحب.")
            return
        if was_turn:
            self._next()
            self.deadline = time.monotonic() + self.TURN
        self.log.append(f"🏳️ {player.mention} انسحب")
        await self._repost()


# ═══════════════════════════ 👀 المشابه ═══════════════════════════
# ايموجيات بنقطة وحدة (تنعرض نفس الشي بكل الأجهزة) — 112 ايموجي، واللوحة تاخذ 64 مختلفة منها
EMOJIS = (
    "🐶🐱🐭🐹🐰🦊🐻🐼🐨🐯🦁🐮🐷🐸🐵🐔🐧🐦🐤🦆🦅🦉🦇🐺🐗🐴🦄🐝🐛🦋🐌🐞🐜🦗🦂🐢🐍🦎🦖🦕🐙🦑🦐🦞🦀🐡🐠🐟🐬🐳🐋🦈🐊🐅🐆🦓"
    "🦍🐘🦛🦏🐪🐫🦒🦘🐃🐂🐄🐎🐖🐏🐑🦙🐐🦌🐕🐩🐈🐓🦃🦚🦜🦢🦩🐇🦝🦨🦡🦦🦥🐁🐀🦔🍎🍐🍊🍋🍌🍉🍇🍓🍈🍒🍑🥭🍍🥥🥝🍅"
)
EMOJI_POOL = tuple(dict.fromkeys(ch for ch in EMOJIS if ch not in "\ufe0f"))


class Match(GridGame):
    kind = "match"
    title = "👀 المشابه"
    rules = ("لوحة 8×8 ايموجيات، وزينا تقول لكم ايموجي واحد. الأسرع يلقاه ويضغطه ياخذ نقطة، وتجي لوحة جديدة. "
             "تقدر تحاول كم مرة تبي. بعد آخر جولة: الأكثر نقاط يفوز.")
    min_players, max_players = 2, 20
    ROUND_CHOICES = (10, 15, 20)
    ROUND_TIME = 45.0                       # محد لقاه خلال 45 ثانية ← لوحة جديدة بدون نقطة
    MAX_IDLE = 3                            # 3 جولات ورا بعض محد ضغط فيها شي ← تنتهي اللعبة (ما نزحم القروب)

    def __init__(self, bot, owner):
        super().__init__(bot, owner)
        self.total = self.ROUND_CHOICES[0]

    # ─── غرفة الانتظار: اختيار عدد الجولات (للي بدأ اللعبة) ───
    def lobby_buttons(self):
        return [[btn(("✅ " if n == self.total else "") + f"{n} جولة", self.gid, "n", str(n))
                 for n in self.ROUND_CHOICES]]

    def lobby_text(self) -> str:
        return f"🔢 عدد الجولات: <b>{self.total}</b> (اللي بدأ اللعبة يغيّره من الأزرار)"

    async def on_lobby(self, user, act, arg):
        if act != "n":
            return None
        if user.id != self.owner_id:
            return "بس اللي بدأ اللعبة يختار عدد الجولات 🙂"
        if not arg.isdigit() or int(arg) not in self.ROUND_CHOICES:
            return None
        self.total = int(arg)
        await self.refresh()
        return f"✅ {self.total} جولة"

    # ─── اللعب ───
    def setup(self) -> None:
        self.round = 0
        self.idle = 0
        self._deal()

    def _deal(self) -> None:
        self.round += 1
        self.board = random.sample(EMOJI_POOL, CELLS)     # 64 مختلفة ← المشابه موجود مرة وحدة بس
        self.target = random.randrange(CELLS)
        self.deadline = time.monotonic() + self.ROUND_TIME

    def scores(self) -> str:
        ranked = sorted(self.players, key=lambda p: -p.score)
        return " • ".join(f"{p.mention} {p.score}" for p in ranked)

    def body(self) -> str:
        lines = []
        if self.phase == "play":
            lines += [f"🔁 الجولة {self.round}/{self.total}", self.ask_line()]
        lines += ["", f"🏅 النقاط: {self.scores()}"]
        return "\n".join(lines)

    # ─── نصوص الجولة (الألعاب المشابهة مثل «وين المختلف» و«اللون» تغيّرها بس) ───
    COLS = SIZE

    def ask_line(self) -> str:
        return f"⚡ الأسرع يختار المشابه لـ {self.board[self.target]}"

    def wrong_text(self) -> str:
        return f"❌ غلط! دوّر على {self.board[self.target]} وجرّب مرة ثانية"

    def found_line(self, player) -> str:
        return f"✅ {player.mention} اختار المشابه {self.board[self.target]} (+1)"

    def miss_line(self) -> str:
        return f"⌛ محد لقى المشابه {self.board[self.target]}"

    def buttons(self):
        return grid_rows(self.gid, list(self.board), "c", f"{self.round}.", self.COLS)

    def _cell_of(self, arg: str) -> int | None:
        """رقم المربع من زر هالجولة (None ← لوحة قديمة)."""
        round_no, _, cell = arg.partition(".")
        if round_no == str(self.round):
            self.idle = 0
        if not round_no.isdigit() or not cell.isdigit() or int(round_no) != self.round:
            return None
        return int(cell)

    async def on_action(self, user, act, arg):
        if act != "c":
            return None
        cell = self._cell_of(arg)
        if cell is None:
            return "هالجولة خلصت ⏭"                     # ضغط على لوحة قديمة
        if cell != self.target:
            return self.wrong_text()                    # يقدر يحاول كم مرة يبي
        player = self.player(user.id)
        player.score += 1
        await self._next_round(self.found_line(player))
        return "✅ صح! +1"

    async def on_timeout(self):
        self.idle += 1
        line = self.miss_line()
        if self.idle >= self.MAX_IDLE:
            self.total = self.round                     # يوقف هنا ويحسب النتيجة
            line += "\n💤 محد يلعب — وقفت اللعبة"
        await self._next_round(line)

    async def _next_round(self, line: str) -> None:
        """اسم اللي لقاها برسالة لحالها، وبعدها اللوحة الجديدة (أو النتيجة) برسالة ثانية."""
        await self._announce(line)
        if self.round >= self.total:
            top = max((p.score for p in self.alive), default=0)
            winners = [p for p in self.alive if p.score == top] if top > 0 else []
            outcome = "🤷 محد جمع نقاط." if not winners else ("🤝 تعادل!" if len(winners) > 1 else "🎉 مبروك!")
            await self._final(winners, f"🏁 خلصت الجولات ({self.total})\n{outcome}")
            return
        self._deal()
        await self._repost()

    async def on_leave(self, player):
        player.alive = False
        alive = self.alive
        if len(alive) <= 1:
            await self._final(alive, f"🏳️ {player.mention} انسحب.")
            return
        await self._announce(f"🏳️ {player.mention} انسحب")
        await self._repost()
