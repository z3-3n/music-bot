"""لعبة «احكام» (قسم الألعاب).

- أي عضو يكتب «احكام» بالقروب ← «⚖️ تم بدأ لعبة احكام» وتحتها زر «🎮 ادخل اللعبة».
- الزر يفتح البوت بالخاص، والعضو يضغط Start ← البوت يكتب بالقروب «🎮 <اسمه> دخل في اللعبة».
- اللي بدأ اللعبة يكتب «نعم» ← البوت يختار شخصين عشوائياً:
  «⚖️ تم اختيار <الأول> ليتم الحكم عليه من قبل <الثاني>».
  «نعم» مرة ثانية = جولة جديدة (يتجنب نفس الزوج مرتين ورا بعض)، و«انهاء احكام» ينهيها.
- أكثر من لعبة بنفس القروب عادي (كل واحد لعبته)؛ لو نفس الشخص بدأ لعبة جديدة تحل محل لعبته القديمة.
- الأسماء روابط باسم العضو — بدون @يوزر ولا آيدي.
"""

from __future__ import annotations

import logging
import random
import secrets
import time
from dataclasses import dataclass, field

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.group_controls import is_feature_enabled
from zina.member_names import member_link
from zina.roles import ROLE_POWER, power

router = Router(name="judgment_game")
log = logging.getLogger(__name__)

JOIN_PREFIX = "hk_"
START_TEXTS = {"احكام", "أحكام", ".احكام", ".أحكام"}
GO_TEXTS = {"نعم", ".نعم"}
END_TEXTS = {"انهاء احكام", "إنهاء احكام", "انهاء الاحكام", "إنهاء الأحكام", "انهاء أحكام", "إنهاء أحكام"}
IDLE_SECONDS = 60 * 60
MAX_GAMES = 500


@dataclass
class JudgmentGame:
    game_id: str
    chat_id: int
    starter_id: int
    message_id: int | None = None
    players: dict[int, str] = field(default_factory=dict)  # بالترتيب: آيدي ← اسم
    rounds: int = 0
    last_pair: tuple[int, int] | None = None
    touched: float = field(default_factory=time.monotonic)


GAMES: dict[str, JudgmentGame] = {}


def _cleanup() -> None:
    now = time.monotonic()
    for game_id in [g for g, game in GAMES.items() if now - game.touched > IDLE_SECONDS]:
        GAMES.pop(game_id, None)
    if len(GAMES) > MAX_GAMES:
        for game_id in sorted(GAMES, key=lambda g: GAMES[g].touched)[: len(GAMES) - MAX_GAMES]:
            GAMES.pop(game_id, None)


def _game_of(chat_id: int, starter_id: int) -> JudgmentGame | None:
    _cleanup()
    for game in GAMES.values():
        if game.chat_id == chat_id and game.starter_id == starter_id:
            return game
    return None


async def _bot_username(bot) -> str | None:
    try:
        return (await bot.get_me()).username
    except TelegramAPIError:
        return None


def _post_text(game: JudgmentGame) -> str:
    lines = [
        "⚖️ <b>تم بدأ لعبة احكام</b>",
        "",
        "اضغطوا «🎮 ادخل اللعبة» وبعدها Start.",
        "اللي بدأ اللعبة يكتب «نعم» للبدء.",
        "",
        f"👥 اللاعبين ({len(game.players)})",
    ]
    lines += [f"{n}. {member_link(uid, name)}" for n, (uid, name) in enumerate(game.players.items(), 1)][:50]
    return "\n".join(lines)


def _post_keyboard(username: str | None, game: JudgmentGame) -> InlineKeyboardMarkup | None:
    if not username:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎮 ادخل اللعبة", url=f"https://t.me/{username}?start={JOIN_PREFIX}{game.game_id}")
    ]])


class _GroupText(BaseFilter):
    def __init__(self, texts: set[str]):
        self.texts = texts

    async def __call__(self, message: Message) -> bool:
        return bool(
            message.from_user
            and message.chat.type in ("group", "supergroup", "channel")
            and (message.text or "").strip().lstrip(".") in {t.lstrip(".") for t in self.texts}
        )


@router.message(_GroupText(START_TEXTS))
async def start_judgment(message: Message):
    if not await is_feature_enabled(message.chat.id, "games_enabled"):
        await message.reply("الألعاب متوقفة في هذه المجموعة.")
        return
    old = _game_of(message.chat.id, message.from_user.id)
    if old:  # نفس الشخص بدأ لعبة جديدة ← تحل محل القديمة
        GAMES.pop(old.game_id, None)
    game_id = secrets.token_hex(4)
    while game_id in GAMES:
        game_id = secrets.token_hex(4)
    game = JudgmentGame(game_id=game_id, chat_id=message.chat.id, starter_id=message.from_user.id)
    GAMES[game_id] = game
    username = await _bot_username(message.bot)
    try:
        sent = await message.answer(_post_text(game), reply_markup=_post_keyboard(username, game))
        game.message_id = getattr(sent, "message_id", None)
    except TelegramAPIError:
        GAMES.pop(game_id, None)
        log.exception("Could not post the judgment game in %s", message.chat.id)


async def _refresh_post(bot, game: JudgmentGame) -> None:
    if not game.message_id:
        return
    try:
        await bot.edit_message_text(
            _post_text(game), chat_id=game.chat_id, message_id=game.message_id,
            reply_markup=_post_keyboard(await _bot_username(bot), game),
        )
    except TelegramAPIError:
        pass


async def handle_join_start(message: Message, payload: str) -> None:
    """``/start hk_<id>`` بالخاص: العضو ضغط «ادخل اللعبة» ثم Start."""
    _cleanup()
    game = GAMES.get(payload[len(JOIN_PREFIX):])
    if not game:
        await message.answer("لعبة احكام هذي انتهت. اكتبوا «احكام» بالقروب وابدؤوا وحدة جديدة.")
        return
    user = message.from_user
    if user.id in game.players:
        await message.answer("انت داخل اللعبة من قبل ✅ ارجع للقروب.")
        return
    game.players[user.id] = user.full_name
    game.touched = time.monotonic()
    await message.answer("✅ دخلت لعبة احكام، ارجع للقروب.")
    try:
        await message.bot.send_message(game.chat_id, f"🎮 {member_link(user.id, user.full_name)} دخل في اللعبة")
    except TelegramAPIError:
        log.info("Could not announce a judgment player in %s", game.chat_id)
    await _refresh_post(message.bot, game)


class _StarterGo(BaseFilter):
    """«نعم» تنمسك بس من اللي بدأ لعبة احكام بنفس القروب — غيرها يمشي عادي."""

    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.chat.type not in ("group", "supergroup", "channel"):
            return False
        if (message.text or "").strip() not in GO_TEXTS:
            return False
        return _game_of(message.chat.id, message.from_user.id) is not None


def _pick_pair(game: JudgmentGame) -> tuple[int, int]:
    ids = list(game.players)
    for _ in range(10):
        judged, judge = random.sample(ids, 2)
        if (judged, judge) != game.last_pair or len(ids) == 2:
            break
    return judged, judge


@router.message(_StarterGo())
async def judgment_round(message: Message):
    game = _game_of(message.chat.id, message.from_user.id)
    if not game:
        return
    game.touched = time.monotonic()
    if len(game.players) < 2:
        await message.reply(f"لازم يدخل شخصين على الأقل عشان نبدأ (داخل الحين {len(game.players)}).")
        return
    judged, judge = _pick_pair(game)
    game.last_pair = (judged, judge)
    game.rounds += 1
    await message.answer(
        f"⚖️ تم اختيار {member_link(judged, game.players[judged])} "
        f"ليتم الحكم عليه من قبل {member_link(judge, game.players[judge])}"
    )


@router.message(_GroupText(END_TEXTS))
async def end_judgment(message: Message):
    game = _game_of(message.chat.id, message.from_user.id)
    if not game:
        games = [g for g in GAMES.values() if g.chat_id == message.chat.id]
        if games and await power(message.bot, message.chat.id, message.from_user.id) >= ROLE_POWER["مدير"]:
            game = max(games, key=lambda g: g.touched)
    if not game:
        await message.reply("ما عندك لعبة احكام شغالة.")
        return
    GAMES.pop(game.game_id, None)
    try:
        if game.message_id:
            await message.bot.edit_message_reply_markup(chat_id=game.chat_id, message_id=game.message_id, reply_markup=None)
    except TelegramAPIError:
        pass
    await message.reply(f"🏁 انتهت لعبة احكام ({game.rounds} جولة).")
