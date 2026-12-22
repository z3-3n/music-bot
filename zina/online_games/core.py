"""R66 الألعاب الأونلاين — الأساس المشترك.

- كل لعبة تبدأ «غرفة انتظار» بالمحادثة اللي انكتب فيها الأمر (قروب أو خاص).
  الأزرار: «🎮 ادخل» (من نفس القروب)، «🔎 دور لي خصم» (من أي قروب ثاني أو الخاص)، «🤖 ضد زينا» لبعض الألعاب،
  «▶️ ابدأ» (للجماعية)، «❌ إلغاء».
- «🔎 دور لي خصم»: لو فيه أحد بأي محادثة ثانية يدور لنفس اللعبة ← ينضمون لنفس اللعبة، وكل واحد يلعب من محادثته
  (رسالة اللعبة تتحدث عند الكل). لو ما فيه ← غرفته تصير مفتوحة للبحث لين يجي أحد.
- اللعبة بالذاكرة بس (قصيرة)، والفايز ياخذ نقاط بالبنك (bank.apply_points) وتنحسب له فوز في «توب الألعاب».
"""

from __future__ import annotations

import asyncio
import html
import itertools
import logging
import random
import time
from dataclasses import dataclass, field

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

LOBBY_TTL = 300.0           # غرفة انتظار ما بدأت ← تنلغى بعد 5 دقايق
MAX_GAMES_PER_CHAT = 12
BOT_ID = 0                  # «زينا 🤖» كلاعب
BOT_NAME = "زينا 🤖"

GAMES: dict[int, "Game"] = {}
_ids = itertools.count(random.randint(1000, 9000) * 10)
_SWEEPER: asyncio.Task | None = None


def link(uid: int, name: str) -> str:
    if uid == BOT_ID:
        return html.escape(name)
    return f'<a href="tg://user?id={int(uid)}">{html.escape(name or "لاعب")}</a>'


def full_name(user) -> str:
    return (getattr(user, "full_name", None) or getattr(user, "first_name", None) or "لاعب")[:40]


def btn(text: str, gid: int, act: str, arg: str = "") -> InlineKeyboardButton:
    data = f"og:{gid}:{act}" + (f":{arg}" if arg else "")
    return InlineKeyboardButton(text=text, callback_data=data)


ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_TASHKEEL = dict.fromkeys(map(ord, "ًٌٍَُِّْـ"), None)


def normalize_ar(text: str) -> str:
    """توحيد الحروف للمقارنة: أإآ←ا، ى←ي، ة←ه، بدون تشكيل."""
    text = (text or "").translate(_TASHKEEL).strip()
    for src, dst in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"), ("ى", "ي"), ("ة", "ه")):
        text = text.replace(src, dst)
    return text


@dataclass
class Player:
    id: int
    name: str
    chat_id: int
    alive: bool = True
    score: int = 0
    data: dict = field(default_factory=dict)

    @property
    def mention(self) -> str:
        return link(self.id, self.name)


class Game:
    kind = ""
    title = ""
    rules = ""
    min_players = 2
    max_players = 2
    vs_bot = False          # فيها «🤖 ضد زينا»
    solo = False            # فردية: تبدأ على طول
    win_points = 5

    def __init__(self, bot, owner: Player):
        self.bot = bot
        self.gid = next(_ids)
        self.players: list[Player] = [owner]
        self.owner_id = owner.id
        self.views: list[tuple[int, int]] = []        # (chat_id, message_id)
        self.phase = "lobby"                          # lobby / play / over
        self.public = False
        self.lock = asyncio.Lock()
        self.touched = time.monotonic()
        self.deadline: float | None = None
        self.notice = ""
        self.result = ""
        self.started = False

    # ─────────── أدوات ───────────
    def player(self, uid: int) -> Player | None:
        return next((p for p in self.players if p.id == uid), None)

    @property
    def humans(self) -> list[Player]:
        return [p for p in self.players if p.id != BOT_ID]

    @property
    def alive(self) -> list[Player]:
        return [p for p in self.players if p.alive]

    def chats(self) -> set[int]:
        return {chat_id for chat_id, _mid in self.views}

    def is_cross_chat(self) -> bool:
        return len({p.chat_id for p in self.humans}) > 1

    # ─────────── تعريف كل لعبة ───────────
    def setup(self) -> None:
        """تجهيز اللعبة لما تبدأ."""

    def body(self) -> str:
        return ""

    def buttons(self) -> list[list[InlineKeyboardButton]]:
        return []

    async def on_action(self, user, act: str, arg: str) -> str | None:
        """زر خاص باللعبة. يرجّع نص تنبيه (أو None)."""
        return None

    # غرفة الانتظار: أزرار/سطر خاص باللعبة (مثل عدد جولات «المشابه») — الافتراضي ولا شي
    def lobby_buttons(self) -> list[list[InlineKeyboardButton]]:
        return []

    def lobby_text(self) -> str:
        return ""

    async def on_lobby(self, user, act: str, arg: str) -> str | None:
        return None

    def wants_text(self, uid: int, chat_id: int, text: str) -> bool:
        return False

    async def on_text(self, message) -> None:
        """رسالة نصية من لاعب دوره (يتأكد منها wants_text)."""

    async def on_timeout(self) -> None:
        """انتهى وقت الدور (deadline)."""
        await self.finish([], "⌛ انتهت اللعبة لعدم التفاعل.")

    async def on_leave(self, player: Player) -> None:
        """لاعب انسحب أثناء اللعب (الافتراضي: الباقي يفوز لو واحد بس)."""
        player.alive = False
        alive = [p for p in self.alive]
        if len(alive) <= 1:
            await self.finish(alive, f"🏳️ {player.mention} انسحب.")
        else:
            self.notice = f"🏳️ {player.mention} انسحب."
            await self.refresh()

    # ─────────── العرض ───────────
    def render(self) -> tuple[str, InlineKeyboardMarkup | None]:
        head = f"🎮 <b>{self.title}</b>"
        if self.phase == "lobby":
            names = "\n".join(f"• {p.mention}" for p in self.players)
            need = (f"{self.min_players}" if self.min_players == self.max_players
                    else f"{self.min_players}–{self.max_players}")
            lines = [head, self.rules, "", f"👥 اللاعبين ({len(self.players)}/{self.max_players}):", names,
                     f"\nيحتاج {need} لاعبين."]
            if self.lobby_text():
                lines.append(self.lobby_text())
            if self.public:
                lines.append("🔎 <b>جاري البحث عن لاعبين من كل القروبات…</b>\n"
                             f"أي أحد بأي قروب أو بالخاص يكتب «{self.command_hint()}» ويضغط 🔎 يدخل معك.")
            rows = [[btn("🎮 ادخل", self.gid, "j"), btn("🔎 دور لي خصم" if self.max_players == 2
                                                         else "🔎 دور لاعبين", self.gid, "f")]]
            if self.vs_bot and len(self.players) == 1:
                rows.append([btn("🤖 ضد زينا", self.gid, "b")])
            rows += self.lobby_buttons()
            if self.max_players > 2:
                rows.append([btn("▶️ ابدأ", self.gid, "s")])
            rows.append([btn("❌ إلغاء / خروج", self.gid, "x")])
            return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)
        if not self.started:                   # انلغت قبل ما تبدأ
            return f"{head}\n\n{self.result}", None
        players = " ضد ".join(p.mention for p in self.players) if self.max_players == 2 else ""
        parts = [head]
        if players:
            parts.append(players)
        if self.is_cross_chat():
            parts.append("🌐 لعبة بين أكثر من قروب")
        parts.append("")
        parts.append(self.body())
        if self.notice:
            parts.append("\n" + self.notice)
        if self.phase == "over":
            parts.append("\n" + self.result)
            return "\n".join(parts), None
        rows = self.buttons()
        if not self.solo:
            rows = rows + [[btn("🏳️ انسحاب", self.gid, "x")]]
        else:
            rows = rows + [[btn("❌ إنهاء", self.gid, "x")]]
        return "\n".join(parts), InlineKeyboardMarkup(inline_keyboard=rows)

    def command_hint(self) -> str:
        from zina.online_games.registry import COMMAND_OF

        return COMMAND_OF.get(self.kind, self.title)

    async def refresh(self) -> None:
        text, markup = self.render()
        for chat_id, message_id in list(self.views):
            try:
                await self.bot.edit_message_text(text, chat_id=chat_id, message_id=message_id,
                                                 reply_markup=markup, disable_web_page_preview=True)
            except TelegramAPIError as error:
                if "not modified" not in str(error).lower():
                    logger.debug("online game %s edit failed in %s: %s", self.gid, chat_id, error)

    async def broadcast(self, text: str, skip_chat: int | None = None, reply_to: tuple[int, int] | None = None,
                        origin_text: str | None = None):
        """رسالة قصيرة لكل محادثات اللعبة (للألعاب اللي تنكتب فيها كلمات).
        origin_text: نص أقصر للمحادثة اللي انكتب فيها الكلام (ما نكرر كلامه تحته)."""
        for chat_id in sorted(self.chats() | {p.chat_id for p in self.humans}):
            if chat_id == skip_chat:
                continue
            try:
                kwargs, body = {}, text
                if reply_to and reply_to[0] == chat_id:
                    kwargs = {"reply_to_message_id": reply_to[1], "allow_sending_without_reply": True}
                    body = origin_text or text
                await self.bot.send_message(chat_id, body, disable_web_page_preview=True, **kwargs)
            except TelegramAPIError:
                logger.debug("online game %s broadcast failed in %s", self.gid, chat_id, exc_info=True)

    # ─────────── المراحل ───────────
    async def start(self) -> None:
        self.phase = "play"
        self.public = False
        unpublish(self)
        self.touched = time.monotonic()
        self.started = True
        self.setup()
        await self.refresh()

    async def finish(self, winners: list[Player], line: str, points: int | None = None) -> None:
        if self.phase == "over":
            return
        self.phase = "over"
        self.deadline = None
        points = self.win_points if points is None else points
        humans_won = [p for p in winners if p.id != BOT_ID]
        if humans_won:
            names = "، ".join(p.mention for p in humans_won)
            self.result = f"{line}\n🏆 الفايز: {names} (+{points} نقطة بالبنك)"
        elif winners:
            self.result = f"{line}\n🤖 فازت زينا!"
        else:
            self.result = line
        GAMES.pop(self.gid, None)
        unpublish(self)
        await self.refresh()
        try:
            await record_result(self, humans_won, points)
        except Exception:  # noqa: BLE001
            logger.exception("online game %s: saving result failed", self.gid)

    async def cancel(self, line: str) -> None:
        self.phase = "over"
        self.result = line
        GAMES.pop(self.gid, None)
        unpublish(self)
        await self.refresh()


# ─────────── البحث عن خصم ───────────
POOL: dict[str, list[int]] = {}


def publish(game: Game) -> None:
    game.public = True
    ids = POOL.setdefault(game.kind, [])
    if game.gid not in ids:
        ids.append(game.gid)


def unpublish(game: Game) -> None:
    ids = POOL.get(game.kind)
    if ids and game.gid in ids:
        ids.remove(game.gid)


def find_public(kind: str, user_id: int, exclude_gid: int) -> Game | None:
    for gid in list(POOL.get(kind, [])):
        game = GAMES.get(gid)
        if not game or game.phase != "lobby" or not game.public:
            POOL[kind].remove(gid)
            continue
        if gid == exclude_gid or game.player(user_id) or len(game.players) >= game.max_players:
            continue
        return game
    return None


# ─────────── النقاط والإحصائيات ───────────
async def record_result(game: Game, winners: list[Player], points: int) -> None:
    from zina.bank import apply_points
    from zina.db import execute

    winner_ids = {p.id for p in winners}
    for p in game.humans:
        await execute(
            "INSERT INTO online_game_stats(user_id,kind,plays,wins) VALUES(?,?,1,?) "
            "ON CONFLICT(user_id,kind) DO UPDATE SET plays=plays+1, wins=wins+excluded.wins",
            (p.id, game.kind, 1 if p.id in winner_ids else 0),
        )
    for p in winners:
        if points > 0:
            await apply_points(p.chat_id, p.id, points, f"فوز بلعبة {game.title}", f"og:{game.gid}:{p.id}")


# ─────────── التنظيف والمهلة ───────────
async def sweep(now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    for game in list(GAMES.values()):
        try:
            async with game.lock:
                if game.phase == "lobby" and now - game.touched > LOBBY_TTL:
                    await game.cancel("⌛ انلغت اللعبة — ما اكتمل اللاعبين خلال 5 دقايق.")
                elif game.phase == "play" and game.deadline is not None and now > game.deadline:
                    game.deadline = None
                    await game.on_timeout()
        except Exception:  # noqa: BLE001
            logger.exception("online game %s sweep failed", game.gid)


async def _sweeper_loop() -> None:
    while GAMES:
        await asyncio.sleep(3)
        await sweep()


def ensure_sweeper() -> None:
    global _SWEEPER
    if _SWEEPER is not None and not _SWEEPER.done():
        try:
            if _SWEEPER.get_loop() is asyncio.get_running_loop():
                return
        except RuntimeError:
            return
    try:
        _SWEEPER = asyncio.get_running_loop().create_task(_sweeper_loop())
    except RuntimeError:
        _SWEEPER = None


def reset() -> None:
    """للاختبارات."""
    global _SWEEPER
    GAMES.clear()
    POOL.clear()
    if _SWEEPER is not None and not _SWEEPER.done():
        _SWEEPER.cancel()
    _SWEEPER = None
