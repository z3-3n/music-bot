"""أوامر وأزرار الألعاب الأونلاين."""

from __future__ import annotations

import asyncio
import logging
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from zina.group_controls import is_feature_enabled
from zina.online_games.core import (GAMES, MAX_GAMES_PER_CHAT, Player, ensure_sweeper, find_public, full_name,
                                    publish, unpublish)
from zina.online_games.duel import bot_player
from zina.online_games.registry import ALL_COMMANDS, COMMAND_OF, COMMANDS, DUEL, KINDS, MENU_COMMANDS, PARTY, SOLO

router = Router(name="online_games")
logger = logging.getLogger(__name__)

SOLO_IDLE = 600.0
_CMD = re.compile(r"^\.?(" + "|".join(re.escape(c) for c in sorted(ALL_COMMANDS, key=len, reverse=True)) + r")$")
MATCH_LOCK = asyncio.Lock()

GROUP_TITLES = (("👤", "ضد زينا"), ("⚔️", "بين اثنين (أو ضد زينا 🤖)"), ("👥", "جماعية"))


def challenge_lines() -> list[str]:
    """R80: ألعاب التحدي واحدة تحت الثانية (تنعرض بـ«الالعاب» و«العاب التحدي»)."""
    lines = []
    for (icon, label), group in zip(GROUP_TITLES, (SOLO, DUEL, PARTY)):
        lines.append(f"{icon} <b>{label}:</b>")
        lines += [f"• <code>{COMMAND_OF[cls.kind]}</code>" for cls in group]
    return lines


MENU_TEXT = "\n".join([
    "🕹 <b>ألعاب التحدي</b>",
    "العب مع أحد من نفس القروب، أو اضغط «🔎 دور لي خصم» وزينا تجيب لك لاعب من أي قروب ثاني أو من الخاص.",
    "الفايز ياخذ نقاط بالبنك وينحسب له فوز في «توب الألعاب».",
    "",
    *challenge_lines(),
    "",
    "اختار اللعبة 👇",
])


def challenge_buttons() -> list[list[InlineKeyboardButton]]:
    """زر لكل لعبة، كل زر بسطر لحاله (R80: واحدة فوق الثانية)."""
    return [[InlineKeyboardButton(text=cls.title, callback_data=f"ogm:{cls.kind}")] for cls in (*SOLO, *DUEL, *PARTY)]


def menu_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=challenge_buttons())


async def _allowed(chat) -> bool:
    return chat.type == "private" or await is_feature_enabled(chat.id, "games_enabled")


async def open_game(bot, chat_id: int, user, kind: str, reply_to: int | None = None, join: bool = True):
    """join=False: اللي بدأ ما ينضاف لاعب تلقائي (منشور القناة: تلجرام ما يقول مين المشرف اللي نشر،
    فالأمر يوصل باسم مالك القناة ← كل واحد، والمالك معهم، يدخل بزر «🎮 ادخل»)."""
    cls = KINDS[kind]
    if sum(1 for g in GAMES.values() if chat_id in g.chats()) >= MAX_GAMES_PER_CHAT:
        await bot.send_message(chat_id, "فيه ألعاب كثير شغالة هنا الحين، انتظروا وحدة تخلص 🙂")
        return None
    for old in list(GAMES.values()):          # لعبته القديمة من نفس النوع اللي ما بدأت (أو الفردية) تنلغى
        if old.kind == kind and old.owner_id == user.id and (old.solo or (old.phase == "lobby" and len(old.players) == 1)):
            async with old.lock:
                await old.cancel("🎮 انلغت — بدأ لعبة جديدة.")
    game = cls(bot, Player(user.id, full_name(user), chat_id))
    if not join and not game.solo:
        game.players.clear()
    if game.solo:
        game.phase = "play"
        game.started = True
        game.setup()
        game.deadline = time.monotonic() + SOLO_IDLE
    text, markup = game.render()
    kwargs = {"reply_to_message_id": reply_to, "allow_sending_without_reply": True} if reply_to else {}
    sent = await bot.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=True, **kwargs)
    game.views.append((chat_id, sent.message_id))
    GAMES[game.gid] = game
    ensure_sweeper()
    return game


@router.message(F.text.regexp(_CMD))
async def game_command(m: Message):
    if not m.from_user:
        return
    if not await _allowed(m.chat):
        await m.reply("الألعاب متوقفة بهذا القروب.")
        return
    name = m.text.strip().lstrip(".")
    if name in MENU_COMMANDS:
        await m.answer(MENU_TEXT, reply_markup=menu_markup())
        return
    await open_game(m.bot, m.chat.id, m.from_user, COMMANDS[name], reply_to=m.message_id,
                    join=m.chat.type != "channel")


MANAGE = {"s", "b", "n"}                         # ابدأ / ضد زينا / عدد الجولات (+ «إلغاء» لمشرف مو لاعب)


async def _as_manager(game, q: CallbackQuery, act: str) -> CallbackQuery:
    """بالقناة: أي مشرف يدير اللعبة (يبدأ/يلغي/يختار الجولات) كأنه اللي بدأها — الأمر نفسه وصل باسم المالك.
    الدخول واللعب يبقون باسمه هو (channel_bridge ما يغيّر أزرار og:)."""
    chat = q.message.chat if q.message else None
    if chat is None or chat.type != "channel" or game.phase != "lobby" or q.from_user.id == game.owner_id:
        return q
    if act not in MANAGE and not (act == "x" and not game.player(q.from_user.id)):
        return q
    from zina.channel_bridge import _is_channel_admin

    if not await _is_channel_admin(q.bot, chat.id, q.from_user.id):
        return q
    owner = User(id=game.owner_id, is_bot=False, first_name="مشرف القناة")
    return q.model_copy(update={"from_user": owner})


@router.callback_query(F.data.startswith("ogm:"))
async def menu_button(q: CallbackQuery):
    kind = q.data.split(":", 1)[1]
    if kind not in KINDS or not q.message:
        await q.answer()
        return
    if not await _allowed(q.message.chat):
        await q.answer("الألعاب متوقفة بهذا القروب.", show_alert=True)
        return
    await q.answer(KINDS[kind].title)
    await open_game(q.bot, q.message.chat.id, q.from_user, kind)


async def _find(game, q: CallbackQuery) -> str:
    """«🔎 دور لي خصم»: ينضم للاعب يدور بمحادثة ثانية، أو يفتح غرفته للبحث."""
    uid = q.from_user.id
    async with MATCH_LOCK:
        if game.gid not in GAMES or game.phase != "lobby":
            return "اللعبة بدأت أو انلغت."
        if not game.player(uid):
            return "ادخل اللعبة أول 🙂"
        other = find_public(game.kind, uid, game.gid) if len(game.players) == 1 else None
        if other is None:
            if game.public:
                return "🔎 جاري البحث… أول ما يدخل أحد تبدأ اللعبة."
            publish(game)
            game.touched = time.monotonic()
            await game.refresh()
            return "🔎 جاري البحث عن لاعبين من كل القروبات…"
        # لقينا أحد يدور ← ننضم للعبته، ورسالتنا تصير نسخة منها
        GAMES.pop(game.gid, None)
        unpublish(game)
        other.players.append(Player(uid, full_name(q.from_user), q.message.chat.id))
        other.views.append((q.message.chat.id, q.message.message_id))
        other.touched = time.monotonic()
        if len(other.players) >= other.max_players:
            await other.start()
        else:
            await other.refresh()
        return "🎉 لقينا لك خصم!" if other.max_players == 2 else "🎉 دخلت اللعبة!"


async def _lobby_action(game, q: CallbackQuery, act: str, arg: str = "") -> str | None:
    uid = q.from_user.id
    if act == "j":
        if game.player(uid):
            return "أنت داخل ✅"
        if len(game.players) >= game.max_players:
            return "اكتمل العدد."
        game.players.append(Player(uid, full_name(q.from_user), q.message.chat.id))
        if all(chat_id != q.message.chat.id for chat_id, _ in game.views):
            game.views.append((q.message.chat.id, q.message.message_id))
        if len(game.players) >= game.max_players:
            await game.start()
        else:
            await game.refresh()
        return "✅ دخلت اللعبة"
    if act == "b":
        if uid != game.owner_id:
            return "بس اللي بدأ اللعبة يختار 🙂"
        if not game.vs_bot or len(game.players) != 1:
            return None
        game.players.append(bot_player(q.message.chat.id))
        await game.start()
        return "🤖 يلا ضد زينا!"
    if act == "s":
        if uid != game.owner_id:
            return "بس اللي بدأ اللعبة يبدأها."
        if len(game.players) < game.min_players:
            return f"تحتاج {game.min_players} لاعبين على الأقل."
        await game.start()
        return "▶️ بدأت!"
    if act == "x":
        if uid == game.owner_id:
            await game.cancel("❌ انلغت اللعبة.")
            return "انلغت."
        player = game.player(uid)
        if not player:
            return None
        game.players.remove(player)
        await game.refresh()
        return "طلعت من اللعبة."
    return await game.on_lobby(q.from_user, act, arg)     # أزرار خاصة باللعبة بغرفة الانتظار


@router.callback_query(F.data.startswith("og:"))
async def game_button(q: CallbackQuery):
    parts = (q.data or "").split(":")
    try:
        gid = int(parts[1])
        act = parts[2]
    except (IndexError, ValueError):
        await q.answer()
        return
    arg = parts[3] if len(parts) > 3 else ""
    game = GAMES.get(gid)
    if not game or not q.message or not q.from_user:
        await q.answer("اللعبة هذي خلصت أو انلغت.", show_alert=True)
        return
    if act == "f" and game.phase == "lobby":
        alert = await _find(game, q)
    else:
        async with game.lock:
            if game.phase == "over" or gid not in GAMES:
                alert = "اللعبة هذي خلصت."
            elif game.phase == "lobby":
                game.touched = time.monotonic()
                alert = await _lobby_action(game, await _as_manager(game, q, act), act, arg)
            else:
                player = game.player(q.from_user.id)
                if not player or not player.alive:
                    alert = f"أنت مو باللعبة 🙂 اكتب «{COMMAND_OF.get(game.kind, '')}» وابدأ لعبتك."
                elif act == "x":
                    if game.solo:
                        await game.finish([], "❌ انتهت اللعبة.")
                    else:
                        await game.on_leave(player)
                    alert = "تم."
                else:
                    alert = await game.on_action(q.from_user, act, arg)
    try:
        await q.answer(alert or "", show_alert=bool(alert) and (act == "w" or len(alert) > 45))
    except TelegramAPIError:
        pass


class TurnText(BaseFilter):
    """ياخذ بس رسالة صاحب الدور بلعبة شغالة (رقم/كلمة/تلميح) — باقي الكلام يمشي عادي."""

    async def __call__(self, message: Message):
        if not GAMES or not message.text or not message.from_user:
            return False
        for game in list(GAMES.values()):
            try:
                if game.phase == "play" and game.wants_text(message.from_user.id, message.chat.id, message.text):
                    return {"online_game": game}
            except Exception:  # noqa: BLE001
                logger.debug("wants_text failed", exc_info=True)
        return False


@router.message(TurnText())
async def turn_text(message: Message, online_game):
    async with online_game.lock:
        if online_game.phase != "play" or not online_game.wants_text(
                message.from_user.id, message.chat.id, message.text):
            return
        online_game.touched = time.monotonic()
        await online_game.on_text(message)
        if online_game.solo and online_game.phase == "play":
            online_game.deadline = time.monotonic() + SOLO_IDLE
