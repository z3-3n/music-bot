"""«توب»: لوحات الصدارة العامة (مشتركة لكل القروبات، مو قروب واحد).

اكتب «توب» تطلع أزرار:
- ❤️ توب الأغاني المفضلة   — أكثر أغاني انحفظت بمفضلات الأعضاء (كل عضو ينحسب مرة للأغنية)
- 🔥 توب الأغاني الأكثر تشغيل — عداد تشغيل عام (المكالمة + الملفات المرسلة)
- 👍 توب إعجابات الأعضاء     — أكثر أعضاء أخذوا لايكات على بروفايلهم
- 💬 توب المتفاعلين          — مجموع رسائل العضو في كل القروبات
- 💰 توب أصحاب النقاط بالبنك — الرصيد العالمي في بنك زينا
- 🎮 توب الألعاب الأونلاين  — أكثر الأعضاء فوز (R66)
"""

from __future__ import annotations

import html
import re

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.db import all_rows
from zina.member_names import linked_member_names
from zina.music import engine as music

router = Router(name="tops")

TOP_LIMIT = 10
TOP_WORDS = {"توب", "التوب"}
# «توب المفضلة» وأمثالها تفتح القسم مباشرة
DIRECT = {
    "fav": ("المفضلة", "المفضله", "الاغاني المفضلة", "الأغاني المفضلة", "الاغاني المفضله", "مفضلة", "مفضله"),
    "plays": ("التشغيل", "الاكثر تشغيل", "الأكثر تشغيل", "الاغاني", "الأغاني", "تشغيل", "اغاني"),
    "likes": ("الاعجابات", "الإعجابات", "اعجابات", "إعجابات", "اللايكات", "لايكات", "المعجبين"),
    "active": ("المتفاعلين", "التفاعل", "المتفاعلين بالقروب", "متفاعلين", "الرسائل", "الرسايل"),
    "bank": ("البنك", "النقاط", "الفلوس", "الاغنياء", "الأغنياء", "بنك", "نقاط"),
    "games": ("الالعاب", "الألعاب", "الالعاب الاونلاين", "الألعاب الأونلاين", "العاب", "ألعاب", "الفائزين", "الفايزين"),
}
# المرحلة 6 (R73): كل توب له أمر لحاله — هذي الأسماء الرئيسية (تطلع بالقائمة وبلوحة «توب»)
MAIN_COMMANDS = {
    "likes": "توب الاعجابات", "fav": "توب المفضلة", "plays": "توب التشغيل", "active": "توب المتفاعلين",
    "bank": "توب البنك", "games": "توب الالعاب",
}
SECTIONS = {
    "fav": "❤️ توب الأغاني المفضلة",
    "plays": "🔥 توب الأغاني الأكثر تشغيل",
    "likes": "👍 توب إعجابات الأعضاء",
    "active": "💬 توب المتفاعلين",
    "bank": "💰 توب أصحاب النقاط بالبنك",
    "games": "🎮 توب الألعاب الأونلاين",
}
MEDALS = ("🥇", "🥈", "🥉")


def _kb(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_markup() -> InlineKeyboardMarkup:
    return _kb([[InlineKeyboardButton(text=label, callback_data=f"top:{key}")] for key, label in SECTIONS.items()])


MENU_TEXT = ("🏆 <b>التوب</b>\n🌍 الإحصائيات عامة لكل القروبات اللي فيها البوت.\n"
             "كل توب له أمر لحاله: " + "، ".join(f"<code>{c}</code>" for c in MAIN_COMMANDS.values())
             + "\nأو اختر القائمة:")


def _back() -> InlineKeyboardMarkup:
    return _kb([[InlineKeyboardButton(text="🔙 رجوع للتوب", callback_data="top:menu")]])


def _badge(index: int) -> str:
    return MEDALS[index - 1] if index <= 3 else f"{index}."


def _songs_lines(rows: list[tuple[str, int]], unit: str) -> list[str]:
    return [f"{_badge(i)} {html.escape(music.short(title, 50))} — {count} {unit}"
            for i, (title, count) in enumerate(rows, 1)]


async def _members_lines(rows, unit: str) -> list[str]:
    names = await linked_member_names([int(user_id) for user_id, _value in rows])
    return [f"{_badge(i)} {names[int(user_id)]} — {int(value):,} {unit}"
            for i, (user_id, value) in enumerate(rows, 1)]


async def section_text(key: str) -> str:
    title = SECTIONS.get(key)
    if not title:
        return MENU_TEXT
    if key == "fav":
        lines = _songs_lines(music.fav_global_top(TOP_LIMIT), "عضو حفظها")
        empty = "ما أحد حفظ أغاني بالمفضلة للحين."
    elif key == "plays":
        lines = _songs_lines(music.plays_top(TOP_LIMIT), "مرة")
        empty = "ما انحسب تشغيل أغاني للحين."
    elif key == "likes":
        from zina.like_gifts import top_rows

        rows = await top_rows(TOP_LIMIT)          # الإعجابات + الإهداءات
        lines = await _members_lines(rows, "إعجاب")
        empty = "ما فيه إعجابات للحين."
    elif key == "active":
        rows = await all_rows(
            "SELECT user_id,SUM(messages) m FROM stats WHERE chat_id<>0 GROUP BY user_id HAVING m>0 "
            "ORDER BY m DESC,user_id LIMIT ?", (TOP_LIMIT,),
        )
        lines = await _members_lines(rows, "رسالة")
        empty = "ما فيه تفاعل مسجل للحين."
    elif key == "games":
        rows = await all_rows(
            "SELECT user_id,SUM(wins) w FROM online_game_stats GROUP BY user_id HAVING w>0 "
            "ORDER BY w DESC,user_id LIMIT ?", (TOP_LIMIT,),
        )
        lines = await _members_lines(rows, "فوز")
        empty = "ما أحد فاز بالألعاب الأونلاين للحين."
    else:
        rows = await all_rows(
            "SELECT user_id,points FROM points WHERE chat_id=0 AND points>0 ORDER BY points DESC,user_id LIMIT ?",
            (TOP_LIMIT,),
        )
        lines = await _members_lines(rows, "نقطة")
        empty = "ما فيه أرصدة بالبنك للحين."
    body = "\n".join(lines) if lines else empty
    return f"<b>{title}</b>\n🌍 كل القروبات\n\n{body}"


def _direct_key(rest: str) -> str | None:
    rest = " ".join(rest.split())
    for key, words in DIRECT.items():
        if rest in words:
            return key
    return None


_ZEENA_PREFIX = re.compile(r"^(?:يا\s*)?زينا\s*[،,:]?\s+(?=(?:ال)?توب)")


def parse_top(text: str | None) -> tuple[bool, str | None]:
    """(هل هو أمر توب، القسم المباشر لو موجود)."""
    text = " ".join((text or "").strip().lstrip(".").rstrip(".!؟?،,").split())
    text = _ZEENA_PREFIX.sub("", text)                    # «زينا توب الاعجابات»
    first, _, rest = text.partition(" ")
    if first not in TOP_WORDS:
        return False, None
    if not rest:
        return True, None
    key = _direct_key(rest)
    return (key is not None), key


@router.message(F.text.func(lambda t: parse_top(t)[0]))
async def top_command(message: Message):
    _is_top, key = parse_top(message.text)
    if key:
        await message.reply(await section_text(key), reply_markup=_back(), disable_web_page_preview=True)
        return
    await message.reply(MENU_TEXT, reply_markup=menu_markup())


@router.callback_query(F.data.startswith("top:"))
async def top_callback(query: CallbackQuery):
    key = (query.data or "").split(":", 1)[1]
    if key == "menu":
        text, markup = MENU_TEXT, menu_markup()
    elif key in SECTIONS:
        text, markup = await section_text(key), _back()
    else:
        await query.answer("زر غير معروف.", show_alert=True)
        return
    await query.answer()
    try:
        await query.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except TelegramAPIError:
        pass
