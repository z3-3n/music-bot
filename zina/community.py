import asyncio
import html
import logging
import random
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from zina.db import all_rows, execute, one
from zina.member_targets import resolve_member_target
from zina.roles import ROLE_POWER, power

router = Router()
logger = logging.getLogger(__name__)
def parse_giveaway_payload(payload: str):
    parts = [part.strip() for part in payload.split("|")]
    if len(parts) != 3 or not parts[0]:
        raise ValueError("الصيغة: .سحب الجائزة | المدة بالدقائق | عدد الفائزين")
    try:
        duration = int(parts[1])
        winners = int(parts[2])
    except ValueError as error:
        raise ValueError("المدة وعدد الفائزين يجب أن يكونا أرقاماً صحيحة.") from error
    if not 1 <= duration <= 10080:
        raise ValueError("مدة السحب من دقيقة واحدة إلى 7 أيام.")
    if len(parts[0]) > 200:
        raise ValueError("اسم الجائزة يجب ألا يتجاوز 200 حرف.")
    if not 1 <= winners <= 10:
        raise ValueError("عدد الفائزين من 1 إلى 10.")
    return parts[0], duration, winners


@router.message(F.text.regexp(r"^\.?صيح(?:\s|$)"))
async def shout_to_member(message: Message):
    if message.chat.type == "private" or not message.from_user:
        await message.answer("استخدم «صيح» بالرد على رسالة العضو داخل المجموعة.")
        return
    target = await resolve_member_target(message)
    if not target:
        await message.answer(
            "رد على رسالة العضو أو اكتب «صيح @username». "
            "لازم يكون البوت قد شاهد العضو يكتب في هذه المجموعة كي يحل اسم المستخدم."
        )
        return
    if target.is_bot or target.id == message.from_user.id:
        await message.answer("اختر عضواً آخر بالرد على رسالته.")
        return
    sender_name = message.from_user.full_name or "عضو"         # الاسم كرابط — مش @يوزر
    actor = f'<a href="tg://user?id={message.from_user.id}">{html.escape(sender_name)}</a>'
    link = ""
    if message.chat.username:
        link = f"https://t.me/{message.chat.username}/{message.message_id}"
    elif str(message.chat.id).startswith("-100"):
        link = f"https://t.me/c/{str(message.chat.id)[4:]}/{message.message_id}"
    text = (
        f"📣 {actor} قاعد يصيح لك في قروب {html.escape(message.chat.title or 'المجموعة')}."
        + (f"\nافتح الرسالة: {link}" if link else "")
    )
    try:
        await message.bot.send_message(target.id, text)
    except TelegramAPIError:
        await message.answer("ما قدرت أوصل له بالخاص؛ خله يبدأ البوت برسالة /start أولاً.")
        return
    await message.answer(f"📣 تم تنبيه {html.escape(target.full_name)} بالخاص.")
    from zina.developer_alerts import notify_owner_shout

    await notify_owner_shout(message.bot, message, target.id)


@router.message(F.text.startswith(".سحب "))
async def create_giveaway(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.reply("السحب متاح داخل المجموعات.")
        return
    if await power(m.bot, m.chat.id, m.from_user.id) < ROLE_POWER["مدير"]:
        await m.reply("إنشاء السحوبات للمدير والرتب الأعلى فقط.")
        return
    try:
        prize, duration, winners = parse_giveaway_payload((m.text or "")[len(".سحب "):])
    except ValueError as error:
        await m.reply(str(error))
        return

    ends_at = time.time() + duration * 60
    cur = await execute(
        "INSERT INTO giveaways(chat_id,created_by,prize,winners_count,ends_at) VALUES(?,?,?,?,?)",
        (m.chat.id, m.from_user.id, prize, winners, ends_at),
    )
    giveaway_id = cur.lastrowid
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 شارك في السحب", callback_data=f"zn:join:{giveaway_id}")]
    ])
    await m.answer(
        f"🎉 <b>سحب جديد #{giveaway_id}</b>\n"
        f"الجائزة: {html.escape(prize)}\n"
        f"عدد الفائزين: {winners}\n"
        f"ينتهي بعد: {duration} دقيقة\n"
        "اضغط الزر للمشاركة.",
        reply_markup=keyboard,
    )



@router.message(F.text == ".السحوبات")
async def list_giveaways(m: Message):
    rows = await all_rows(
        "SELECT g.id,g.prize,g.winners_count,g.ends_at,COUNT(e.user_id) "
        "FROM giveaways g LEFT JOIN giveaway_entries e ON e.giveaway_id=g.id "
        "WHERE g.chat_id=? AND g.status='active' "
        "GROUP BY g.id ORDER BY g.ends_at ASC LIMIT 20",
        (m.chat.id,),
    )
    if not rows:
        await m.reply("لا توجد سحوبات نشطة في هذه المجموعة.")
        return
    now = time.time()
    lines = ["🎁 <b>السحوبات النشطة</b>"]
    for giveaway_id, prize, winners, ends_at, entries in rows:
        remaining = max(0, int((ends_at - now + 59) // 60))
        lines.append(
            f"#{giveaway_id} — {html.escape(prize)} | "
            f"الفائزون: {winners} | المشاركون: {entries} | المتبقي: {remaining} د"
        )
    await m.reply("\n".join(lines))


@router.message(F.text.startswith(".الغاء السحب "))
async def cancel_giveaway(m: Message):
    if not m.from_user or await power(m.bot, m.chat.id, m.from_user.id) < ROLE_POWER["مدير"]:
        await m.reply("إلغاء السحوبات للمدير والرتب الأعلى فقط.")
        return
    try:
        giveaway_id = int((m.text or "").split(maxsplit=2)[2])
        if giveaway_id < 1:
            raise ValueError
    except (ValueError, IndexError):
        await m.reply("الصيغة: الغاء السحب رقم")
        return
    result = await execute(
        "UPDATE giveaways SET status='cancelled' "
        "WHERE id=? AND chat_id=? AND status='active'",
        (giveaway_id, m.chat.id),
    )
    if result.rowcount:
        await m.reply(f"تم إلغاء السحب #{giveaway_id}.")
    else:
        await m.reply("السحب غير موجود أو انتهى أو سبق إلغاؤه.")


@router.callback_query(F.data.startswith("zn:join:"))
async def join_giveaway(q: CallbackQuery):
    if not q.message or q.message.chat.type == "private" or not q.from_user or q.from_user.is_bot:
        await q.answer("المشاركة متاحة لأعضاء المجموعة فقط.", show_alert=True)
        return
    try:
        giveaway_id = int(q.data.rsplit(":", 1)[1])
    except (ValueError, AttributeError):
        await q.answer("السحب غير صالح.", show_alert=True)
        return

    giveaway = await one(
        "SELECT chat_id,ends_at,status FROM giveaways WHERE id=?",
        (giveaway_id,),
    )
    if not giveaway or giveaway[0] != q.message.chat.id:
        await q.answer("هذا السحب غير موجود في هذه المجموعة.", show_alert=True)
        return
    if giveaway[2] != "active" or giveaway[1] <= time.time():
        await q.answer("انتهى وقت المشاركة في هذا السحب.", show_alert=True)
        return

    await execute(
        "INSERT OR IGNORE INTO giveaway_entries(giveaway_id,user_id) VALUES(?,?)",
        (giveaway_id, q.from_user.id),
    )
    count = await one(
        "SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id=?",
        (giveaway_id,),
    )
    await q.answer(f"تم تسجيل مشاركتك. عدد المشاركين: {count[0]}")


async def giveaway_worker(bot: Bot):
    # Recover interrupted draws once at startup. Retry if the database is temporarily
    # unavailable; an exception here must not silently kill the background worker.
    recovery_done = False
    while True:
        try:
            if not recovery_done:
                await execute("UPDATE giveaways SET status='active' WHERE status='drawing'")
                recovery_done = True
            due = await all_rows(
                "SELECT id,chat_id,prize,winners_count FROM giveaways "
                "WHERE status='active' AND ends_at<=?",
                (time.time(),),
            )
            for giveaway_id, chat_id, prize, winners_count in due:
                claimed = await execute(
                    "UPDATE giveaways SET status='drawing' WHERE id=? AND status='active'",
                    (giveaway_id,),
                )
                if claimed.rowcount != 1:
                    continue
                entries = await all_rows(
                    "SELECT user_id FROM giveaway_entries WHERE giveaway_id=?",
                    (giveaway_id,),
                )
                participants = [row[0] for row in entries]
                winners = random.SystemRandom().sample(participants, min(winners_count, len(participants)))
                if winners:
                    winner_lines = [
                        f"• <a href=\"tg://user?id={user_id}\">الفائز {index}</a>"
                        for index, user_id in enumerate(winners, 1)
                    ]
                    result = "\n".join(winner_lines)
                    message = (
                        f"🏆 <b>انتهى السحب #{giveaway_id}</b>\n"
                        f"الجائزة: {html.escape(prize)}\nالفائزون:\n{result}"
                    )
                else:
                    message = (
                        f"🎁 انتهى السحب #{giveaway_id} للجائزة "
                        f"{html.escape(prize)}، ولم يشارك أحد."
                    )
                try:
                    await bot.send_message(chat_id, message)
                except TelegramAPIError:
                    logger.exception("Could not publish giveaway result for %s", giveaway_id)
                    # Keep it retryable instead of silently closing a giveaway
                    # whose result was never delivered to the group.
                    await execute(
                        "UPDATE giveaways SET status='active' WHERE id=?",
                        (giveaway_id,),
                    )
                    continue
                await execute(
                    "UPDATE giveaways SET status='ended' WHERE id=?",
                    (giveaway_id,),
                )
        except Exception:
            logger.exception("Giveaway worker iteration failed")
        await asyncio.sleep(15)
