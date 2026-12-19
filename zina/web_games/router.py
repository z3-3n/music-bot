"""R80: أوامر وأزرار الألعاب الأونلاين (بالمتصفح) في تلجرام."""
from __future__ import annotations

import logging
import re

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.web_games import rooms
from zina.web_games.draw import DrawGuess

log = logging.getLogger("zina.web_games")
router = Router(name="web_games")

GAMES = {DrawGuess.kind: DrawGuess}
MENU_COMMANDS = ("العاب اونلاين", "العاب أونلاين", "الالعاب الاونلاين", "الألعاب الأونلاين")
START_COMMANDS = {"ارسم وخمن": DrawGuess.kind, "أرسم وخمن": DrawGuess.kind}
ALL_COMMANDS = (*MENU_COMMANDS, *START_COMMANDS)
_CMD = re.compile(r"^\.?(" + "|".join(re.escape(c) for c in sorted(ALL_COMMANDS, key=len, reverse=True)) + r")$")

NO_URL = ("⚠️ الألعاب الأونلاين تحتاج رابط صفحة زينا.\n"
          "المطور يحط بملف <code>.env</code>:\n<code>WEB_PUBLIC_URL=http://IP:المنفذ</code>\n"
          "(نفس العنوان اللي بتبويب Network، مثل <code>http://45.137.70.90:2676</code>) ويسوي ريستارت.")
NO_WEB = ("⚠️ صفحة زينا مو شغالة، فالألعاب الأونلاين متوقفة.\n"
          "المطور يحط <code>WEB_PORT=المنفذ</code> بملف <code>.env</code> (منفذ تبويب Network) ويسوي ريستارت.")


def menu_text() -> str:
    lines = ["🌐 <b>الألعاب الأونلاين</b>",
             "تنلعب بالمتصفح مع الكل على الهواء:",
             "",
             "1️⃣ اختار اللعبة من تحت.",
             "2️⃣ كل واحد يضغط «🎮 ادخل اللعبة» ← زينا ترسل له رابطه بالخاص.",
             "3️⃣ يفتح الرابط ويلعب.",
             "",
             "🎮 <b>الألعاب:</b>"]
    lines += [f"• {cls.emoji} <code>{cls.title}</code> — {cls.rules}" for cls in GAMES.values()]
    lines += ["", "🔜 ألعاب أونلاين ثانية جاية قريب."]
    return "\n".join(lines)


def menu_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{cls.emoji} {cls.title}", callback_data=f"wgm:{kind}")]   # كل زر بسطر
        for kind, cls in GAMES.items()])


async def _games_on(chat) -> bool:
    if chat.type == "private":
        return True
    from zina.group_controls import is_feature_enabled

    return await is_feature_enabled(chat.id, "games_enabled")


def problem() -> str:
    if not rooms.web_running():
        return NO_WEB
    if not rooms.public_base():
        return NO_URL
    return ""


async def open_room(bot, chat, user, kind: str) -> tuple[rooms.Room | None, str]:
    if chat.type not in {"group", "supergroup"}:
        return None, "الألعاب الأونلاين تبدأ من القروب 🙂"
    issue = problem()
    if issue:
        return None, issue
    existing = rooms.room_in_chat(chat.id)
    if existing is not None:
        return None, f"فيه لعبة «{existing.title}» مفتوحة بالقروب — ادخلوها من بطاقتها أو انتظروها تخلص."
    room = GAMES[kind](bot, chat.id, user.id, getattr(user, "full_name", "") or getattr(user, "first_name", ""))
    try:
        me = await bot.get_me()
        room.bot_username = me.username or ""
    except TelegramAPIError:
        room.bot_username = ""
    text, markup = room.card()
    sent = await bot.send_message(chat.id, text, reply_markup=markup, disable_web_page_preview=True)
    room.card_id = sent.message_id
    rooms.register(room)
    return room, ""


@router.message(F.text.regexp(_CMD))
async def web_games_command(message: Message):
    if not message.from_user:
        return
    if not await _games_on(message.chat):
        await message.reply("الألعاب متوقفة بهذا القروب.")
        return
    name = message.text.strip().lstrip(".")
    if name in MENU_COMMANDS:
        issue = problem()
        await message.reply(menu_text() + (f"\n\n{issue}" if issue else ""), reply_markup=menu_markup(),
                            disable_web_page_preview=True)
        return
    _room, issue = await open_room(message.bot, message.chat, message.from_user, START_COMMANDS[name])
    if issue:
        await message.reply(issue, disable_web_page_preview=True)


@router.callback_query(F.data.startswith("wgm:"))
async def menu_button(q: CallbackQuery):
    kind = (q.data or "").split(":", 1)[1]
    if kind not in GAMES or not q.message:
        await q.answer()
        return
    if not await _games_on(q.message.chat):
        await q.answer("الألعاب متوقفة بهذا القروب.", show_alert=True)
        return
    _room, issue = await open_room(q.bot, q.message.chat, q.from_user, kind)
    if issue:
        plain = re.sub(r"<[^>]+>", "", issue)
        await q.answer(plain[:195], show_alert=True)
        return
    await q.answer(GAMES[kind].title)


@router.callback_query(F.data.startswith("wg:"))
async def room_button(q: CallbackQuery):
    parts = (q.data or "").split(":")
    room = rooms.ROOMS.get(parts[1]) if len(parts) > 2 else None
    if room is None or room.phase == "over":
        await q.answer("اللعبة هذي خلصت أو انلغت.", show_alert=True)
        return
    act = parts[2]
    if q.from_user.id != room.owner_id:
        await q.answer("بس اللي بدأ اللعبة يقدر 🙂", show_alert=True)
        return
    if act == "s":
        issue = await room.start()
        await q.answer(issue or "▶️ بدأت! ارجعوا للصفحة", show_alert=bool(issue))
    elif act == "x":
        await room.cancel()
        await q.answer("انلغت.")
    else:
        await q.answer()


async def handle_join_start(message: Message, payload: str) -> None:
    """«/start wg_<الغرفة>» بالخاص ← رابط اللاعب الشخصي."""
    room = rooms.ROOMS.get(payload[len(rooms.JOIN_PREFIX):])
    if room is None or room.phase == "over":
        await message.answer("اللعبة هذي خلصت ⌛ ارجع للقروب واكتبوا «العاب اونلاين» وابدؤوا وحدة جديدة.")
        return
    user = message.from_user
    member = room.add_member(user.id, user.full_name)
    if member is None:
        await message.answer(f"اكتمل العدد ({room.max_players} لاعب) 😅")
        return
    base = rooms.public_base()
    if not base:
        await message.answer(NO_URL)
        return
    url = f"{base}/p/{member.token}"
    text = (f"{room.emoji} <b>{room.title}</b>\n"
            "اضغط الزر تحت وافتح اللعبة بالمتصفح 👇\n"
            "🔒 الرابط هذا لك أنت بس — لا ترسله لأحد.")
    markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{room.emoji} افتح اللعبة", url=url)]])
    try:
        await message.answer(text, reply_markup=markup)
    except TelegramAPIError:                         # لو تلجرام رفض الزر (رابط http) نرسله نص
        await message.answer(f"{text}\n\n{url}", disable_web_page_preview=True)
    await room.refresh_card()
