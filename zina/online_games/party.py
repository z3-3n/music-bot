"""الألعاب الجماعية (من نفس القروب أو «🔎 دور لاعبين» من كل القروبات):
«الجاسوس»، «روليت الإقصاء»، «سلسلة الكلمات».

الكلام (تلميح الجاسوس / كلمة السلسلة) يكتبه صاحب الدور بمحادثته، وزينا توصله لباقي القروبات."""

from __future__ import annotations

import html
import random
import re
import time

from zina.online_games.core import Game, btn, normalize_ar

# ═══════════════════════════ 🕵️ الجاسوس ═══════════════════════════
SPY_WORDS = (
    "المطار", "المستشفى", "المدرسة", "البحر", "السوق", "المطعم", "الملعب", "الحديقة", "السينما", "الجامعة",
    "البنك", "الفندق", "المخبز", "الصيدلية", "الجبل", "الصحراء", "حفلة عرس", "المكتبة", "محطة البنزين",
    "حديقة الحيوان", "الحلاق", "السفينة", "القطار", "مدينة الألعاب", "المزرعة", "الشاطئ", "المختبر",
)


class Spy(Game):
    kind = "spy"
    title = "🕵️ الجاسوس"
    rules = ("كل اللاعبين يعرفون المكان إلا واحد: الجاسوس 🕵️. اضغط «👁 شوف كلمتك».\n"
             "كل واحد بدوره يكتب تلميح عن المكان (بدون ما يقوله)، وبعد جولتين الكل يصوّت مين الجاسوس.")
    min_players, max_players = 3, 8
    HINT_ROUNDS = 2
    TURN = 60.0
    VOTE = 60.0
    win_points = 3

    def setup(self) -> None:
        random.shuffle(self.players)
        self.word = random.choice(SPY_WORDS)
        self.spy = random.choice(self.players).id
        self.stage = "hints"
        self.turn = 0
        self.hint_round = 1
        self.hints: list[str] = []
        self.votes: dict[int, int] = {}
        self.deadline = time.monotonic() + self.TURN

    @property
    def current(self):
        return self.players[self.turn]

    def body(self) -> str:
        lines = [self.rules, "", "👥 " + "، ".join(p.mention for p in self.players)]
        if self.hints:
            lines.append("\n💬 التلميحات:")
            lines += self.hints[-16:]
        if self.phase == "play" and self.stage == "hints":
            lines.append(f"\n✍️ الجولة {self.hint_round}/{self.HINT_ROUNDS} — الدور على {self.current.mention}: "
                         "اكتب تلميحك بالشات.")
        elif self.phase == "play":
            lines.append(f"\n🗳 وقت التصويت! صوّتوا مين الجاسوس ({len(self.votes)}/{len(self.players)} صوّتوا)")
        return "\n".join(lines)

    def buttons(self):
        rows = [[btn("👁 شوف كلمتك", self.gid, "w")]]
        if self.stage == "vote":
            names = [btn(p.name[:20], self.gid, "v", str(p.id)) for p in self.players]
            rows += [names[i:i + 2] for i in range(0, len(names), 2)]
        return rows

    async def on_action(self, user, act, arg):
        if act == "w":
            if not self.player(user.id):
                return "أنت مو باللعبة."
            if user.id == self.spy:
                return "🕵️ أنت الجاسوس! ما تعرف المكان — حاول تفهمه من تلميحاتهم وما تنكشف."
            return f"📍 المكان: {self.word}\nلا تقوله صريح، والجاسوس بينكم 👀"
        if act == "v" and self.stage == "vote":
            if not self.player(user.id):
                return "أنت مو باللعبة."
            try:
                target = int(arg)
            except ValueError:
                return None
            if target == user.id:
                return "ما تقدر تصوّت على نفسك 😅"
            self.votes[user.id] = target
            if len(self.votes) == len(self.players):
                await self._tally()
            else:
                await self.refresh()
            return "✅ انحسب صوتك"
        return None

    def wants_text(self, uid, chat_id, text):
        return (self.phase == "play" and self.stage == "hints" and uid == self.current.id
                and chat_id == self.current.chat_id and 0 < len(text.strip()) <= 80
                and not text.startswith((".", "/")))

    async def on_text(self, message) -> None:
        player = self.current
        hint = html.escape(message.text.strip())
        if normalize_ar(self.word.replace("ال", "")) in normalize_ar(message.text):
            hint = "🤐 (قال المكان صريح!)"
        self.hints.append(f"• {player.mention}: {hint}")
        await self._advance(player, hint, message)

    async def _advance(self, player, hint: str, message=None) -> None:
        self.turn += 1
        if self.turn >= len(self.players):
            self.turn = 0
            self.hint_round += 1
        if self.hint_round > self.HINT_ROUNDS:
            self.stage = "vote"
            self.deadline = time.monotonic() + self.VOTE
            nxt = "🗳 خلصت التلميحات — صوّتوا مين الجاسوس من أزرار اللعبة فوق ⬆️"
        else:
            self.deadline = time.monotonic() + self.TURN
            nxt = f"✍️ الدور على {self.current.mention}"
        await self.refresh()
        reply_to = (message.chat.id, message.message_id) if message else None
        await self.broadcast(f"💬 {player.mention}: {hint}\n{nxt}", reply_to=reply_to, origin_text=nxt)

    async def _tally(self) -> None:
        counts: dict[int, int] = {}
        for target in self.votes.values():
            counts[target] = counts.get(target, 0) + 1
        spy = self.player(self.spy)
        top = max(counts.values()) if counts else 0
        leaders = [uid for uid, n in counts.items() if n == top]
        reveal = f"🕵️ الجاسوس كان {spy.mention} — والمكان: <b>{html.escape(self.word)}</b>"
        if len(leaders) == 1 and leaders[0] == self.spy:
            await self.finish([p for p in self.players if p.id != self.spy], f"🎯 انكشف الجاسوس!\n{reveal}")
        else:
            await self.finish([spy], f"😎 الجاسوس نجا!\n{reveal}", points=6)

    async def on_timeout(self):
        if self.stage == "hints":
            player = self.current
            self.hints.append(f"• {player.mention}: ⏭ (ما كتب)")
            await self._advance(player, "⏭ (ما كتب بالوقت)")
        else:
            await self._tally()

    async def on_leave(self, player):
        if player.id == self.spy:
            await self.finish([p for p in self.players if p.id != player.id],
                              f"🏳️ الجاسوس {player.mention} انسحب! المكان كان <b>{html.escape(self.word)}</b>")
            return
        index = self.players.index(player)
        self.players.remove(player)
        self.votes.pop(player.id, None)
        if len(self.players) < 3:
            spy = self.player(self.spy)
            await self.finish([spy], f"🏳️ ما بقى لاعبين كفاية. الجاسوس كان {spy.mention}.", points=6)
            return
        if index < self.turn:
            self.turn -= 1
        self.turn %= len(self.players)
        self.notice = f"🏳️ {player.mention} انسحب."
        await self.refresh()


# ═══════════════════════════ 🔫 روليت الإقصاء ═══════════════════════════
class EliminationRoulette(Game):
    kind = "rr"
    title = "🔫 روليت الإقصاء"
    rules = "مسدس فيه 6 خانات وطلقة وحدة. كل واحد بدوره يضغط الزناد — اللي تطلع عليه الطلقة يطلع، وآخر واحد يبقى يفوز."
    min_players, max_players = 2, 10
    TURN = 30.0

    def setup(self) -> None:
        random.shuffle(self.players)
        self.turn = 0
        self._reload()
        self.log: list[str] = []
        self.deadline = time.monotonic() + self.TURN

    def _reload(self) -> None:
        self.bullet = random.randint(1, 6)
        self.pulls = 0

    @property
    def current(self):
        return self.players[self.turn]

    def body(self) -> str:
        alive = "، ".join(p.mention for p in self.players if p.alive)
        out = "، ".join(p.mention for p in self.players if not p.alive)
        lines = [self.rules, "", f"💚 باقين: {alive}"]
        if out:
            lines.append(f"💀 طلعوا: {out}")
        lines += self.log[-5:]
        if self.phase == "play":
            lines.append(f"\n🔫 الدور على {self.current.mention} (الطلقة {self.pulls + 1}/6)")
        return "\n".join(lines)

    def buttons(self):
        return [[btn("🔫 اضغط الزناد", self.gid, "p")]]

    async def on_action(self, user, act, arg):
        if act != "p":
            return None
        if self.current.id != user.id:
            return "مو دورك ⏳"
        await self._pull()
        return None

    async def _pull(self, auto: bool = False) -> None:
        player = self.current
        self.pulls += 1
        prefix = "⌛ (تأخر فانضغط عنه) " if auto else ""
        if self.pulls == self.bullet:
            player.alive = False
            self.log.append(f"{prefix}💥 بوم! {player.mention} طلع")
            self._reload()
        else:
            self.log.append(f"{prefix}😮‍💨 كليك… {player.mention} نجا")
        alive = self.alive
        if len(alive) == 1:
            await self.finish(alive, self.log[-1])
            return
        self._next()
        self.deadline = time.monotonic() + self.TURN
        await self.refresh()

    def _next(self) -> None:
        for _ in range(len(self.players)):
            self.turn = (self.turn + 1) % len(self.players)
            if self.players[self.turn].alive:
                return

    async def on_timeout(self):
        await self._pull(auto=True)

    async def on_leave(self, player):
        was_turn = self.current.id == player.id
        player.alive = False
        alive = self.alive
        if len(alive) <= 1:
            await self.finish(alive, f"🏳️ {player.mention} انسحب.")
            return
        if was_turn:
            self._next()
        self.log.append(f"🏳️ {player.mention} انسحب")
        await self.refresh()


# ═══════════════════════════ 🔗 سلسلة الكلمات ═══════════════════════════
START_LETTERS = "ابتجحدرسشصعفقكلمنهوي"
_WORD = re.compile(r"^[\u0621-\u064A]{2,15}$")


def last_letter(word: str) -> str:
    word = normalize_ar(word)
    for ch in reversed(word):
        if ch in "ءئؤ":
            continue
        return ch                       # (ة صارت ه بالتوحيد، والهمزة بالآخر تنتخطى)
    return word[-1]


class WordChain(Game):
    kind = "chain"
    title = "🔗 سلسلة الكلمات"
    rules = ("كل واحد بدوره يكتب كلمة تبدأ بآخر حرف من الكلمة اللي قبلها. ممنوع التكرار، "
             "وعندك 30 ثانية — اللي يتأخر يطلع، وآخر واحد يبقى يفوز.")
    min_players, max_players = 2, 10
    TURN = 30.0

    def setup(self) -> None:
        random.shuffle(self.players)
        self.turn = 0
        self.letter = random.choice(START_LETTERS)
        self.used: set[str] = set()
        self.chain: list[str] = []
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
        if self.chain:
            lines.append("🔗 " + " ← ".join(self.chain[-8:]))
        if self.phase == "play":
            lines.append(f"\n✍️ الدور على {self.current.mention} — كلمة تبدأ بحرف «<b>{self.letter}</b>»")
        return "\n".join(lines)

    def wants_text(self, uid, chat_id, text):
        return (self.phase == "play" and uid == self.current.id and chat_id == self.current.chat_id
                and bool(_WORD.match(normalize_ar(text or ""))))

    async def on_text(self, message) -> None:
        word = normalize_ar(message.text)
        if word[0] != self.letter:
            await message.reply(f"❌ لازم تبدأ بحرف «{self.letter}».")
            return
        if word in self.used:
            await message.reply("❌ الكلمة هذي انقالت قبل، جرّب غيرها.")
            return
        player = self.current
        self.used.add(word)
        self.chain.append(html.escape(message.text.strip()))
        self.letter = last_letter(word)
        self._next()
        self.deadline = time.monotonic() + self.TURN
        await self.refresh()
        nxt = f"✍️ الدور على {self.current.mention} — حرف «<b>{self.letter}</b>»"
        await self.broadcast(f"🔗 {player.mention}: <b>{html.escape(message.text.strip())}</b>\n{nxt}",
                             reply_to=(message.chat.id, message.message_id), origin_text="✅ " + nxt)

    def _next(self) -> None:
        for _ in range(len(self.players)):
            self.turn = (self.turn + 1) % len(self.players)
            if self.players[self.turn].alive:
                return

    async def on_timeout(self):
        player = self.current
        player.alive = False
        alive = self.alive
        if len(alive) == 1:
            await self.finish(alive, f"⌛ {player.mention} تأخر وطلع.")
            return
        self._next()
        self.deadline = time.monotonic() + self.TURN
        await self.refresh()
        await self.broadcast(f"⌛ {player.mention} تأخر وطلع.\n✍️ الدور على {self.current.mention} — "
                             f"حرف «<b>{self.letter}</b>»")

    async def on_leave(self, player):
        was_turn = self.current.id == player.id
        player.alive = False
        alive = self.alive
        if len(alive) <= 1:
            await self.finish(alive, f"🏳️ {player.mention} انسحب.")
            return
        if was_turn:
            self._next()
            self.deadline = time.monotonic() + self.TURN
        self.notice = f"🏳️ {player.mention} انسحب."
        await self.refresh()
