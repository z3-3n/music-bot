import html
import json
import logging
import re

import aiosqlite
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, PollAnswer

from zina.db import all_rows, execute, one
from zina.roles import ROLE_POWER, power

router = Router()
logger = logging.getLogger(__name__)


def _parse_options(payload: str, minimum: int):
    if "|" in payload:
        parts = [part.strip() for part in payload.split("|")]
    else:
        parts = [part.strip() for part in (payload or "").splitlines() if part.strip()]
        parts = [re.sub(r"^\s*[0-9٠-٩]+\s*[.)،:\-]\s*", "", part).strip() for part in parts]
    if len(parts) < minimum + 1 or not parts[0]:
        raise ValueError("اكتب السؤال في السطر الأول، ثم كل خيار في سطر مستقل مرقّم.")
    question = parts[0]
    options = parts[1:]
    if len(options) > 10 or any(not option for option in options):
        raise ValueError("يجب إدخال من خيارين إلى 10 خيارات، دون ترك خيار فارغ.")
    if len(question) > 300 or any(len(option) > 100 for option in options):
        raise ValueError("الحد الأقصى للسؤال 300 حرف ولكل خيار 100 حرف.")
    if len({option.casefold() for option in options}) != len(options):
        raise ValueError("لا تكرر خيارات التصويت.")
    return question, options


def parse_poll_payload(payload: str):
    return _parse_options(payload, 2)


def parse_quiz_payload(payload: str):
    # Telegram quiz polls support two or more answer options.
    return _parse_options(payload, 2)


def can_close_poll(actor_id: int, creator_id, actor_power: int) -> bool:
    return (creator_id is not None and actor_id == creator_id) or actor_power >= ROLE_POWER["مدير"]


def format_poll_results(question, options, poll_type, correct_option_id, tally, total):
    lines = [f"📊 <b>نتائج: {html.escape(question)}</b>"]
    for index, option in enumerate(options):
        marker = " ✅" if poll_type == "quiz" and index == correct_option_id else ""
        lines.append(f"{index + 1}. {html.escape(option)}{marker} — {tally.get(index, 0)} صوت")
    lines.append(f"إجمالي المصوتين المسجلين: {total}")
    return "\n".join(lines)


async def _publish_poll(message: Message, question: str, options: list[str], poll_type: str):
    if message.chat.type not in ("group", "supergroup", "channel"):
        await message.reply("هذه الميزة متاحة داخل المجموعات والقنوات فقط.")
        return
    kwargs = {
        "chat_id": message.chat.id,
        "question": question,
        "options": options,
        "type": poll_type,
        "is_anonymous": message.chat.type == "channel",  # تيليجرام يمنع التصويت المكشوف بالقنوات
    }
    correct_option_id = 0 if poll_type == "quiz" else None
    if poll_type == "quiz":
        kwargs.update(correct_option_id=correct_option_id, open_period=300)
    try:
        sent = await message.bot.send_poll(**kwargs)
    except TelegramAPIError:
        await message.reply("تعذر إنشاء التصويت. تحقق من صلاحيات البوت وحاول مجدداً.")
        return
    try:
        await execute(
            "INSERT OR REPLACE INTO poll_registry"
            "(poll_id,chat_id,message_id,question,options_json,poll_type,correct_option_id,created_by) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                sent.poll.id,
                message.chat.id,
                sent.message_id,
                question,
                json.dumps(options, ensure_ascii=False),
                poll_type,
                correct_option_id,
                message.from_user.id if message.from_user else None,
            ),
        )
    except aiosqlite.Error:
        logger.exception("Could not persist poll metadata for poll %s", sent.poll.id)
        # Do not leave an untracked poll open: close it if Telegram still allows it.
        try:
            await message.bot.stop_poll(
                chat_id=message.chat.id,
                message_id=sent.message_id,
            )
        except TelegramAPIError:
            logger.exception("Could not close untracked poll %s", sent.poll.id)
        await message.reply(
            "أُرسل التصويت لكن تعذر حفظ بياناته؛ أوقفته زينا احتياطياً. "
            "أعد المحاولة بعد التأكد من اتصال قاعدة البيانات."
        )


@router.message(F.text.regexp(r"^\.تصويت(?:\s|$)"))
async def create_poll(message: Message):
    payload = message.text[len(".تصويت"):].strip()
    try:
        question, options = parse_poll_payload(payload)
    except ValueError as error:
        await message.reply(f"{error}\nالصيغة:\n.تصويت\nالسؤال\nالخيار 1\nالخيار 2")
        return
    await _publish_poll(message, question, options, "regular")


@router.message(F.text.regexp(r"^\.مسابقة(?:\s|$)"))
async def create_quiz(message: Message):
    payload = message.text[len(".مسابقة"):].strip()
    try:
        question, options = parse_quiz_payload(payload)
    except ValueError as error:
        await message.reply(
            f"{error}\nالصيغة:\n.مسابقة\nالسؤال\nالإجابة الصحيحة\nخيار خاطئ 1\nخيار خاطئ 2"
        )
        return
    await _publish_poll(message, question, options, "quiz")


@router.poll_answer()
async def record_poll_answer(answer: PollAnswer):
    if not answer.user or answer.user.is_bot:
        return
    poll = await one(
        "SELECT chat_id FROM poll_registry WHERE poll_id=?",
        (answer.poll_id,),
    )
    if not poll:
        return
    if not answer.option_ids:
        await execute(
            "DELETE FROM votes WHERE chat_id=? AND poll_id=? AND user_id=?",
            (poll[0], answer.poll_id, answer.user.id),
        )
        return
    # ZINA polls are single-choice; Telegram may send an empty list when a vote is withdrawn.
    await execute(
        "INSERT INTO votes(chat_id,poll_id,user_id,option_id) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,poll_id,user_id) DO UPDATE SET option_id=excluded.option_id",
        (poll[0], answer.poll_id, answer.user.id, answer.option_ids[0]),
    )



@router.message(F.text.in_({".اغلاق التصويت", ".إنهاء التصويت", ".انهاء التصويت"}))
async def close_poll(message: Message):
    if not message.reply_to_message or not message.reply_to_message.poll:
        await message.reply("استخدم الأمر بالرد على رسالة التصويت أو المسابقة.")
        return
    poll_id = message.reply_to_message.poll.id
    record = await one(
        "SELECT created_by FROM poll_registry WHERE poll_id=? AND chat_id=?",
        (poll_id, message.chat.id),
    )
    if not record:
        await message.reply("لا توجد بيانات محفوظة لهذا التصويت.")
        return
    actor_id = message.from_user.id if message.from_user else 0
    actor_power = await power(message.bot, message.chat.id, actor_id)
    if not can_close_poll(actor_id, record[0], actor_power):
        await message.reply("إنهاء التصويت متاح لمنشئه أو المدير والرتب الأعلى.")
        return
    try:
        stopped = await message.bot.stop_poll(
            chat_id=message.chat.id,
            message_id=message.reply_to_message.message_id,
        )
    except TelegramAPIError:
        await message.reply("تعذر إنهاء التصويت؛ ربما انتهى مسبقاً أو لا يملك البوت الصلاحية.")
        return
    counts = {index: option.voter_count for index, option in enumerate(stopped.options)}
    total = sum(counts.values())
    await message.reply(
        format_poll_results(
            stopped.question,
            [option.text for option in stopped.options],
            stopped.type,
            stopped.correct_option_id,
            counts,
            total,
        )
    )

@router.message(F.text == ".نتائج التصويت")
async def poll_results(message: Message):
    if not message.reply_to_message or not message.reply_to_message.poll:
        await message.reply("استخدم الأمر بالرد على رسالة التصويت أو المسابقة.")
        return
    poll_id = message.reply_to_message.poll.id
    record = await one(
        "SELECT chat_id,question,options_json,poll_type,correct_option_id "
        "FROM poll_registry WHERE poll_id=?",
        (poll_id,),
    )
    if not record or record[0] != message.chat.id:
        await message.reply("لا توجد بيانات محفوظة لهذا التصويت.")
        return
    rows = await one(
        "SELECT COUNT(*) FROM votes WHERE chat_id=? AND poll_id=?",
        (message.chat.id, poll_id),
    )
    counts = await all_rows(
        "SELECT option_id,COUNT(*) FROM votes WHERE chat_id=? AND poll_id=? "
        "GROUP BY option_id ORDER BY option_id",
        (message.chat.id, poll_id),
    )
    tally = {int(option_id): int(count) for option_id, count in counts}
    options = json.loads(record[2])
    result_text = format_poll_results(
        record[1], options, record[3], record[4], tally, rows[0]
    )
    await message.reply(result_text)
