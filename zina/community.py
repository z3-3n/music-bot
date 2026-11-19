import asyncio
import html
import logging
import random
import time
from collections import defaultdict, deque

from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramAPIError

from zina.db import execute, one, all_rows
from zina.roles import power, ROLE_POWER

router = Router()
_whisper_rate = defaultdict(lambda: deque(maxlen=4))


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


def parse_quiz_payload(payload: str):
    parts = [part.strip() for part in payload.split("|")]
    if len(parts) < 4 or not parts[0]:
        raise ValueError("الصيغة: .مسابقة السؤال | الإجابة الصحيحة | خيار خاطئ 1 | خيار خاطئ 2")
    options = [option for option in parts[1:11] if option]
    if not 3 <= len(options) <= 10:
        raise ValueError("أدخل الإجابة الصحيحة وخيارين خاطئين على الأقل، وبحد أقصى 10 خيارات.")
    if len(parts[0]) > 300 or any(len(option) > 100 for option in options):
        raise ValueError("السؤال يجب ألا يتجاوز 300 حرف، وكل خيار 100 حرف.")
    if len(set(option.casefold() for option in options)) != len(options):
        raise ValueError("لا تكرر الخيارات.")
    return parts[0], options


@router.message(F.text.regexp(r"^\.(همس|همسة|اهمس|اهمسلي|ه)(?:\s|$)"))
async def whisper(m: Message):
    if m.chat.type == "private" or not m.from_user or m.from_user.is_bot:
        return
    # Hide every whisper command before any response can expose its text.
    try:
        await m.delete()
    except TelegramAPIError:
        await m.reply("الهمس يتطلب منح زينا صلاحية حذف الرسائل حتى لا يظهر نصها في المجموعة.")
        return
    if not m.reply_to_message or not m.reply_to_message.from_user:
        await m.reply("استخدم الأمر بالرد على رسالة العضو: .همس نص الرسالة")
        return
    target = m.reply_to_message.from_user
    payload = (m.text or "").split(maxsplit=1)[1].strip() if len((m.text or "").split(maxsplit=1)) > 1 else ""
    if not payload:
        await m.reply("اكتب نص الهمسة بعد الأمر.")
        return
    if len(payload) > 500:
        await m.reply("الهمسة طويلة. الحد الأقصى 500 حرف.")
        return
    if target.is_bot or target.id == m.from_user.id:
        await m.reply("اختر عضواً آخر من المجموعة.")
        return

    now = time.monotonic()
    rate = _whisper_rate[(m.chat.id, m.from_user.id)]
    while rate and now - rate[0] > 60:
        rate.popleft()
    if len(rate) >= 3:
        await m.reply("وصلت إلى الحد المؤقت: 3 همسات في الدقيقة.")
        return

    sender_name = html.escape(m.from_user.full_name)
    group_name = html.escape(m.chat.title or "المجموعة")
    try:
        await m.bot.send_message(
            target.id,
            f"📩 <b>همسة من {sender_name}</b> في مجموعة <b>{group_name}</b>:\n"
            f"{html.escape(payload)}",
        )
    except TelegramAPIError:
        await m.reply("تعذر إرسال الهمسة. على العضو فتح البوت الخاص وإرسال /start أولاً.")
        return
    rate.append(now)
    await m.reply("📨 تم إرسال الهمسة بشكل خاص.")


@router.message(F.text.startswith(".مسابقة"))
async def quiz(m: Message):
    if m.chat.type == "private":
        await m.reply("المسابقة متاحة داخل المجموعات.")
        return
    payload = (m.text or "")[len(".مسابقة"):].strip()
    try:
        question, options = parse_quiz_payload(payload)
    except ValueError as error:
        await m.reply(str(error))
        return
    await m.bot.send_poll(
        m.chat.id,
        question,
        options,
        type="quiz",
        correct_option_id=0,
        is_anonymous=False,
        open_period=300,
    )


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
        [InlineKeyboardButton(text="🎁 شارك في السحب", callback_data=f"bg:join:{giveaway_id}")]
    ])
    await m.answer(
        f"🎉 <b>سحب جديد #{giveaway_id}</b>\n"
        f"الجائزة: {html.escape(prize)}\n"
        f"عدد الفائزين: {winners}\n"
        f"ينتهي بعد: {duration} دقيقة\n"
        "اضغط الزر للمشاركة.",
        reply_markup=keyboard,
    )


@router.callback_query(F.data.startswith("bg:join:"))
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
    while True:
        try:
            # Recover a giveaway interrupted while the process was restarting.
            await execute("UPDATE giveaways SET status='active' WHERE status='drawing'")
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
                    logging.exception("Could not publish giveaway result for %s", giveaway_id)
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
            logging.exception("Giveaway worker iteration failed")
        await asyncio.sleep(15)
