"""روليت خارجي: روابط إحالة لكل متسابق.

- المشرف يكتب «روليت خارجي [عنوان]» في المجموعة (أو من قسم السحوبات).
- البوت ينشر رسالة فيها زر «🎟 مشاركة» يفتح البوت مباشرة؛ المشاركة لا تكتمل
  إلا بضغط Start في البوت (نمو مشتركي البوت).
- كل مشارك يستلم رابطاً خاصاً فيه كود ``?start=r_<code>`` يضعه في بوت الروليت
  الخارجي. أي شخص يدخل البوت عبر هذا الرابط يُحتسب لذلك المتسابق (مرة واحدة
  لكل شخص في كل روليت).
- «نتائج الروليت» أو زر «📊 العدادات» يعرض عدد الداخلين لكل متسابق.
"""

from __future__ import annotations

import html
import logging
import re
import secrets
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.db import all_rows, execute, one
from zina.roles import ROLE_POWER, power

router = Router(name="roulette_refs")
log = logging.getLogger(__name__)

JOIN_PREFIX = "rj_"
REF_PREFIX = "r_"
CREATE_RE = re.compile(r"^\.?(?:روليت خارجي|روليت المتسابقين|روليت الروابط)(?:\s+(.{1,80}))?\s*$", re.S)
RESULTS_TEXTS = {"نتائج الروليت", "عداد الروليت", "عدادات الروليت"}
FINISH_TEXTS = {"انهاء الروليت", "إنهاء الروليت", "قفل الروليت"}


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def init_roulette_db():
    await execute("""CREATE TABLE IF NOT EXISTS ref_roulettes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        creator_id INTEGER NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        message_id INTEGER,
        created_at REAL NOT NULL,
        ended_at REAL
    )""")
    await execute("""CREATE TABLE IF NOT EXISTS ref_participants(
        roulette_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        code TEXT NOT NULL UNIQUE,
        joined_at REAL NOT NULL,
        PRIMARY KEY(roulette_id,user_id)
    )""")
    await execute("""CREATE TABLE IF NOT EXISTS ref_visits(
        roulette_id INTEGER NOT NULL,
        visitor_id INTEGER NOT NULL,
        participant_id INTEGER NOT NULL,
        is_new INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        PRIMARY KEY(roulette_id,visitor_id)
    )""")


async def can_manage(bot, chat_id: int, user_id: int) -> bool:
    try:
        if await power(bot, chat_id, user_id) >= ROLE_POWER["مدير"]:
            return True
    except TelegramAPIError:
        pass
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in {"creator", "administrator"}
    except TelegramAPIError:
        return False


def _display_name(user) -> str:
    name = getattr(user, "full_name", None) or getattr(user, "first_name", None) or ""
    username = getattr(user, "username", None)
    return (name or (f"@{username}" if username else str(user.id)))[:64]


async def _bot_username(bot) -> str | None:
    try:
        return (await bot.get_me()).username
    except TelegramAPIError:
        return None


def ref_link(username: str, code: str) -> str:
    return f"https://t.me/{username}?start={REF_PREFIX}{code}"


async def _participant_count(roulette_id: int) -> int:
    row = await one("SELECT COUNT(*) FROM ref_participants WHERE roulette_id=?", (roulette_id,))
    return int(row[0]) if row else 0


def _post_text(roulette_id: int, title: str, participants: int, active: bool = True) -> str:
    head = f"🎡 <b>روليت #{roulette_id}</b>" + (f" — {html.escape(title)}" if title else "")
    if not active:
        return f"{head}\n🏁 انتهى التسجيل والعدّ.\nالمشاركون: {participants}"
    return (
        f"{head}\n"
        "للمشاركة: اضغط «🎟 مشاركة» ثم <b>Start</b> (ابدأ) في البوت.\n"
        "بيوصلك رابط خاص فيه كودك؛ حطه في بوت الروليت، وكل شخص يدخل البوت من رابطك ينحسب لك.\n\n"
        f"👥 المشاركون: {participants}"
    )


def _post_keyboard(username: str | None, roulette_id: int):
    rows = []
    if username:
        rows.append([InlineKeyboardButton(text="🎟 مشاركة", url=f"https://t.me/{username}?start={JOIN_PREFIX}{roulette_id}")])
    rows.append([
        InlineKeyboardButton(text="📊 العدادات", callback_data=f"rr:stats:{roulette_id}"),
        InlineKeyboardButton(text="🏁 إنهاء", callback_data=f"rr:end:{roulette_id}"),
    ])
    return _kb(rows)


async def create_roulette(bot, chat_id: int, creator_id: int, title: str = "") -> int | None:
    result = await execute(
        "INSERT INTO ref_roulettes(chat_id,creator_id,title,created_at) VALUES(?,?,?,?)",
        (chat_id, creator_id, title.strip()[:80], time.time()),
    )
    roulette_id = result.lastrowid
    username = await _bot_username(bot)
    try:
        sent = await bot.send_message(chat_id, _post_text(roulette_id, title.strip(), 0), reply_markup=_post_keyboard(username, roulette_id))
    except TelegramAPIError:
        await execute("DELETE FROM ref_roulettes WHERE id=?", (roulette_id,))
        log.exception("Could not publish roulette %s", roulette_id)
        return None
    await execute("UPDATE ref_roulettes SET message_id=? WHERE id=?", (sent.message_id, roulette_id))
    return roulette_id


async def _refresh_post(bot, roulette_id: int):
    row = await one("SELECT chat_id,title,status,message_id FROM ref_roulettes WHERE id=?", (roulette_id,))
    if not row or not row[3]:
        return
    chat_id, title, status, message_id = row
    active = status == "active"
    try:
        await bot.edit_message_text(
            text=_post_text(roulette_id, title, await _participant_count(roulette_id), active),
            chat_id=chat_id, message_id=message_id,
            reply_markup=_post_keyboard(await _bot_username(bot), roulette_id) if active else None,
        )
    except TelegramAPIError:
        log.info("Could not refresh roulette post %s", roulette_id)


async def standings_text(roulette_id: int) -> str:
    roulette = await one("SELECT title,status FROM ref_roulettes WHERE id=?", (roulette_id,))
    if not roulette:
        return "الروليت غير موجود."
    rows = await all_rows(
        "SELECT p.user_id,p.display_name,COUNT(v.visitor_id),COALESCE(SUM(v.is_new),0) "
        "FROM ref_participants p LEFT JOIN ref_visits v ON v.roulette_id=p.roulette_id AND v.participant_id=p.user_id "
        "WHERE p.roulette_id=? GROUP BY p.user_id ORDER BY COUNT(v.visitor_id) DESC, p.joined_at ASC",
        (roulette_id,),
    )
    title = f" — {html.escape(roulette[0])}" if roulette[0] else ""
    lines = [f"📊 <b>عدادات روليت #{roulette_id}</b>{title}", f"الحالة: {'جاري' if roulette[1] == 'active' else 'منتهي'}"]
    if not rows:
        lines.append("ما فيه مشاركين للحين.")
        return "\n".join(lines)
    lines.append("")
    medals = ("🥇", "🥈", "🥉")
    total = 0
    for index, (user_id, name, visits, new) in enumerate(rows, 1):
        badge = medals[index - 1] if index <= 3 and visits else f"{index}."
        linked = f'<a href="tg://user?id={user_id}">{html.escape(name or str(user_id))}</a>'
        lines.append(f"{badge} {linked} — {visits} داخل عبر رابطه (جدد على البوت: {new})")
        total += visits
    lines += ["", f"👥 المشاركون: {len(rows)}", f"🔗 مجموع الداخلين عبر الروابط: {total}"]
    return "\n".join(lines)


async def handle_join_start(message: Message, payload: str) -> None:
    """``/start rj_<id>`` — the participant pressed «مشاركة» then Start."""
    try:
        roulette_id = int(payload[len(JOIN_PREFIX):])
    except ValueError:
        await message.answer("رابط المشاركة غير صالح.")
        return
    roulette = await one("SELECT title,status FROM ref_roulettes WHERE id=?", (roulette_id,))
    if not roulette:
        await message.answer("الروليت غير موجود.")
        return
    user = message.from_user
    existing = await one("SELECT code FROM ref_participants WHERE roulette_id=? AND user_id=?", (roulette_id, user.id))
    if roulette[1] != "active" and not existing:
        await message.answer("انتهى التسجيل في هذا الروليت.")
        return
    code = existing[0] if existing else None
    if not code:
        for _ in range(5):
            code = secrets.token_hex(4)
            try:
                await execute(
                    "INSERT INTO ref_participants(roulette_id,user_id,display_name,code,joined_at) VALUES(?,?,?,?,?)",
                    (roulette_id, user.id, _display_name(user), code, time.time()),
                )
                break
            except Exception:  # code collision (UNIQUE) — try another
                code = None
        if not code:
            await message.answer("صار خطأ بسيط، اضغط زر المشاركة مرة ثانية.")
            return
        await _refresh_post(message.bot, roulette_id)
    username = await _bot_username(message.bot)
    link = ref_link(username, code) if username else f"{REF_PREFIX}{code}"
    await message.answer(
        f"{'✅ تم تسجيلك' if not existing else 'أنت مسجل من قبل'} في روليت #{roulette_id}.\n\n"
        f"🔗 رابطك الخاص:\n<code>{html.escape(link)}</code>\n"
        f"🎟 كودك: <code>{code}</code>\n\n"
        "حط الرابط في بوت الروليت؛ كل شخص يدخل البوت من رابطك ينحسب لك."
    )


async def handle_ref_start(message: Message, payload: str, is_new: bool) -> bool:
    """``/start r_<code>`` — count the visitor for the code owner. Returns True when handled."""
    code = payload[len(REF_PREFIX):]
    if not re.fullmatch(r"[0-9a-f]{8}", code):
        return False
    row = await one(
        "SELECT p.roulette_id,p.user_id,p.display_name,r.status FROM ref_participants p "
        "JOIN ref_roulettes r ON r.id=p.roulette_id WHERE p.code=?",
        (code,),
    )
    if not row:
        await message.answer("رابط الروليت غير صالح أو انتهى.")
        return True
    roulette_id, participant_id, name, status = row
    visitor = message.from_user.id
    if status != "active":
        await message.answer(f"روليت #{roulette_id} انتهى، ما يُحتسب دخولك الحين.")
        return True
    if visitor == participant_id:
        await message.answer("هذا رابطك أنت؛ دخولك منه ما ينحسب لك 🙂")
        return True
    try:
        await execute(
            "INSERT INTO ref_visits(roulette_id,visitor_id,participant_id,is_new,created_at) VALUES(?,?,?,?,?)",
            (roulette_id, visitor, participant_id, int(is_new), time.time()),
        )
    except Exception:
        await message.answer(f"دخولك محسوب من قبل في روليت #{roulette_id} ✅")
        return True
    await message.answer(f"🎡 أهلاً فيك! تم احتساب دخولك لـ <b>{html.escape(name)}</b> في روليت #{roulette_id} ✅")
    return True


async def _latest_active(chat_id: int):
    return await one("SELECT id FROM ref_roulettes WHERE chat_id=? AND status='active' ORDER BY id DESC LIMIT 1", (chat_id,))


async def finish_roulette(bot, roulette_id: int) -> bool:
    cur = await execute("UPDATE ref_roulettes SET status='ended',ended_at=? WHERE id=? AND status='active'", (time.time(), roulette_id))
    if cur.rowcount != 1:
        return False
    await _refresh_post(bot, roulette_id)
    row = await one("SELECT chat_id FROM ref_roulettes WHERE id=?", (roulette_id,))
    try:
        await bot.send_message(row[0], "🏁 " + await standings_text(roulette_id))
    except TelegramAPIError:
        log.info("Could not post roulette %s results", roulette_id)
    return True


_GROUP = F.chat.type.in_({"group", "supergroup"})


@router.message(_GROUP, F.text.regexp(CREATE_RE))
async def create_command(message: Message):
    if not message.from_user or not await can_manage(message.bot, message.chat.id, message.from_user.id):
        await message.reply("إنشاء الروليت للمدير فما فوق أو مشرفي المجموعة.")
        return
    match = CREATE_RE.match((message.text or "").strip())
    title = (match.group(1) or "").strip() if match else ""
    if await create_roulette(message.bot, message.chat.id, message.from_user.id, title) is None:
        await message.reply("تعذر نشر رسالة الروليت؛ تأكد من صلاحيات البوت.")


@router.message(_GROUP, F.text.func(lambda t: (t or "").strip().lstrip(".") in RESULTS_TEXTS | FINISH_TEXTS))
async def results_command(message: Message):
    if not message.from_user or not await can_manage(message.bot, message.chat.id, message.from_user.id):
        await message.reply("عدادات الروليت للمدير فما فوق أو مشرفي المجموعة.")
        return
    text = (message.text or "").strip().lstrip(".")
    row = await _latest_active(message.chat.id) if text in FINISH_TEXTS else await one(
        "SELECT id FROM ref_roulettes WHERE chat_id=? ORDER BY id DESC LIMIT 1", (message.chat.id,)
    )
    if not row:
        await message.reply("ما فيه روليت في هذه المجموعة.")
        return
    if text in FINISH_TEXTS:
        await finish_roulette(message.bot, row[0])
        return
    await message.reply(await standings_text(row[0]))


@router.callback_query(F.data.startswith("rr:"))
async def roulette_callbacks(query: CallbackQuery):
    parts = (query.data or "").split(":")
    try:
        action, roulette_id = parts[1], int(parts[2])
    except (IndexError, ValueError):
        await query.answer("زر غير صالح.", show_alert=True)
        return
    row = await one("SELECT chat_id FROM ref_roulettes WHERE id=?", (roulette_id,))
    if not row or not await can_manage(query.bot, row[0], query.from_user.id):
        await query.answer("هذا الزر للمشرفين فقط.", show_alert=True)
        return
    if action == "stats":
        await query.answer()
        try:
            await query.bot.send_message(row[0], await standings_text(roulette_id))
        except TelegramAPIError:
            pass
    elif action == "end":
        done = await finish_roulette(query.bot, roulette_id)
        await query.answer("انتهى الروليت." if done else "الروليت منتهي من قبل.", show_alert=not done)
    else:
        await query.answer("إجراء غير معروف.", show_alert=True)
