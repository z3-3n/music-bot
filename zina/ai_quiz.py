"""Standalone AI-generated, button-based one-question game for group chats."""
import asyncio
import html
import json
import logging
import os
import re
import time
import unicodedata

import aiosqlite
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from zina import ai_pool

from zina.bank import apply_points_in_transaction
from zina.db import _connect, execute
from zina.group_controls import is_feature_enabled

router = Router()
logger = logging.getLogger(__name__)
REWARD_POINTS = 5
QUIZ_DURATION_SECONDS = 180
CORRECT_RESULT_TEXT = "ياخطيييير جاوبت صح انت ذكي😉 مبروك عليك حصلت خمس نقاط"
WRONG_ANSWER_TEXT = "خطأ ياتنح روح قوي معلوماتك اكثر وارجع تعال عندي اسأل😏😜"
AI_QUIZ_COMMANDS = {".سؤال ذكاء", ".سؤال الذكاء", ".سؤال بالذكاء"}
_AI = ai_pool.client(timeout=25.0)
_AI_MODEL = os.getenv("AI_MODEL", "openai/gpt-oss-20b")
_chat_start_locks: dict[int, asyncio.Lock] = {}
_timeout_tasks: set[asyncio.Task] = set()


def _correct_answer_text(options_json, correct_option_id) -> str:
    try:
        return str(json.loads(options_json)[int(correct_option_id)])
    except (IndexError, TypeError, ValueError, json.JSONDecodeError):
        return "تعذر تحديدها"


def _timeout_text(correct_answer: str) -> str:
    return (
        "⌛ <b>انتهى وقت سؤال الذكاء</b> ولا أحد جاوب صح.\n"
        f"✅ الإجابة الصحيحة: <b>{html.escape(correct_answer)}</b>"
    )


async def _expire_after(bot, chat_id: int, message_id: int, quiz_id: int, delay: float) -> None:
    """Reveal the correct answer when time runs out without a correct answer."""
    try:
        await asyncio.sleep(delay)
    except asyncio.CancelledError:
        return
    async with _connect() as db:
        cursor = await db.execute(
            "SELECT options_json,correct_option_id FROM ai_quiz_sessions WHERE id=? AND status='active'",
            (quiz_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return
        changed = await db.execute(
            "UPDATE ai_quiz_sessions SET status='expired' WHERE id=? AND status='active'", (quiz_id,)
        )
        await db.commit()
        if changed.rowcount != 1:
            return
    try:
        await bot.edit_message_text(
            text=_timeout_text(_correct_answer_text(row[0], row[1])),
            chat_id=chat_id, message_id=message_id, reply_markup=None,
        )
    except TelegramAPIError:
        logger.info("Could not reveal expired AI quiz %s", quiz_id)


def _schedule_expiry(bot, chat_id: int, message_id: int, quiz_id: int) -> None:
    task = asyncio.create_task(_expire_after(bot, chat_id, message_id, quiz_id, QUIZ_DURATION_SECONDS))
    _timeout_tasks.add(task)
    task.add_done_callback(_timeout_tasks.discard)


class AIQuizFormatError(ValueError):
    pass


def _normalize_option(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", (value or "").casefold())
    normalized = "".join(
        char for char in normalized
        if char != "ـ" and not unicodedata.category(char).startswith("M")
    )
    normalized = normalized.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي"}))
    return " ".join(normalized.split())


def parse_ai_quiz_response(content: str) -> tuple[str, list[str], int]:
    """Validate the AI response before publishing any interactive buttons."""
    raw = (content or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise AIQuizFormatError("AI did not return a JSON quiz object")
    try:
        payload = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise AIQuizFormatError("AI returned malformed quiz JSON") from exc

    question = str(payload.get("question", "")).strip()
    options = payload.get("options")
    if not question or len(question) > 240:
        raise AIQuizFormatError("AI quiz question is empty or too long")
    if not isinstance(options, list) or len(options) != 4:
        raise AIQuizFormatError("AI quiz must contain exactly four options")
    options = [str(option).strip() for option in options]
    if any(not option or len(option) > 55 for option in options):
        raise AIQuizFormatError("AI quiz option is empty or too long")
    if len({_normalize_option(option) for option in options}) != 4:
        raise AIQuizFormatError("AI quiz options must be distinct")
    try:
        correct_index = int(payload["correct_index"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AIQuizFormatError("AI quiz correct_index is invalid") from exc
    if not 0 <= correct_index < 4:
        raise AIQuizFormatError("AI quiz correct_index must be between zero and three")
    return question, options, correct_index


def quiz_keyboard(quiz_id: int, options: list[str]) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text=option, callback_data=f"aiquiz:{quiz_id}:{index}")
        for index, option in enumerate(options)
    ]
    return InlineKeyboardMarkup(inline_keyboard=[buttons[:2], buttons[2:]])


def _question_text(question: str) -> str:
    return (
        "🧠 <b>سؤال ذكاء زينا</b>\n\n"
        f"{html.escape(question)}\n\n"
        "اختر إجابة واحدة — لكل عضو محاولة واحدة.\n"
        f"🏦 الإجابة الصحيحة تمنح {REWARD_POINTS} نقاط في بنك المجموعة."
    )


async def _generate_question() -> tuple[str, list[str], int]:
    if not _AI:
        raise RuntimeError("لم يتم إعداد مفتاح خدمة الذكاء الاصطناعي")
    response = await _AI.chat.completions.create(
        model=_AI_MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    "أنشئ سؤال معلومات عامة عربي واحداً واضحاً بإجابة صحيحة واحدة وأربعة خيارات قصيرة ومختلفة. "
                    "يجب أن يكون السؤال دقيقاً وغير ملتبس، والإجابة الصحيحة واحدة فقط. "
                    "أعد JSON صالحاً فقط بهذا الشكل: "
                    '{"question":"...","options":["...","...","...","..."],"correct_index":0}. '
                    "correct_index رقم من صفر إلى ثلاثة ويشير إلى الخيار الصحيح. لا تضف شرحاً أو نصاً خارج JSON."
                ),
            },
            {"role": "user", "content": "أنشئ سؤالاً ثقافياً خفيفاً ومناسباً لكل الأعمار."},
        ],
        max_tokens=350,
        temperature=0.65,
    )
    content = response.choices[0].message.content or ""
    return parse_ai_quiz_response(content)


async def _reserve_quiz(chat_id: int, creator_id: int) -> int | None:
    now = time.time()
    try:
        async with _connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                "UPDATE ai_quiz_sessions SET status='expired' "
                "WHERE chat_id=? AND status IN ('generating','active') AND expires_at<=?",
                (chat_id, now),
            )
            await db.execute(
                "DELETE FROM ai_quiz_sessions WHERE status IN ('completed','failed','cancelled','expired') "
                "AND created_at<?",
                (now - 60 * 24 * 60 * 60,),
            )
            current = await db.execute(
                "SELECT id FROM ai_quiz_sessions WHERE chat_id=? AND status IN ('generating','active') LIMIT 1",
                (chat_id,),
            )
            if await current.fetchone():
                await db.commit()
                return None
            cursor = await db.execute(
                "INSERT INTO ai_quiz_sessions(chat_id,created_by,status,created_at,expires_at) "
                "VALUES(?,?,'generating',?,?)",
                (chat_id, creator_id, now, now + 90),
            )
            quiz_id = cursor.lastrowid
            await db.commit()
            return quiz_id
    except aiosqlite.IntegrityError:
        return None


async def start_ai_quiz(message: Message):
    if message.chat.type == "private" or not message.from_user:
        await message.reply("لعبة سؤال الذكاء تعمل داخل المجموعات فقط.")
        return
    if not await is_feature_enabled(message.chat.id, "games_enabled"):
        await message.reply("الألعاب متوقفة في هذه المجموعة.")
        return
    lock = _chat_start_locks.setdefault(message.chat.id, asyncio.Lock())
    async with lock:
        quiz_id = await _reserve_quiz(message.chat.id, message.from_user.id)
        if quiz_id is None:
            await message.reply("يوجد سؤال ذكاء جارٍ أو مفتوح في المجموعة؛ أجيبوا عنه أولاً.")
            return
        try:
            question, options, correct_index = await _generate_question()
            await execute(
                "UPDATE ai_quiz_sessions SET question=?,options_json=?,correct_option_id=?,expires_at=? "
                "WHERE id=? AND status='generating'",
                (question, json.dumps(options, ensure_ascii=False), correct_index,
                 time.time() + QUIZ_DURATION_SECONDS, quiz_id),
            )
            sent = await message.answer(
                _question_text(question),
                reply_markup=quiz_keyboard(quiz_id, options),
            )
            await execute(
                "UPDATE ai_quiz_sessions SET status='active',message_id=?,expires_at=? "
                "WHERE id=? AND status='generating'",
                (sent.message_id, time.time() + QUIZ_DURATION_SECONDS, quiz_id),
            )
            _schedule_expiry(message.bot, message.chat.id, sent.message_id, quiz_id)
        except Exception as exc:  # noqa: BLE001 - normalize provider, format, DB, and Telegram failures
            await execute(
                "UPDATE ai_quiz_sessions SET status='failed' WHERE id=? AND status='generating'",
                (quiz_id,),
            )
            logger.warning("Could not create AI quiz in chat %s: %s", message.chat.id, exc)
            await message.reply(
                "ما قدرت أجهز سؤال الذكاء الآن. تأكد من إعداد GROQ_API_KEY وحاول مرة ثانية."
            )


@router.message(F.text.in_(AI_QUIZ_COMMANDS | {name[1:] for name in AI_QUIZ_COMMANDS}))
async def ai_quiz_command(message: Message):
    await start_ai_quiz(message)


@router.callback_query(F.data.startswith("aiquiz:"))
async def ai_quiz_answer(query: CallbackQuery):
    try:
        _, quiz_id_text, option_text = (query.data or "").split(":", 2)
        quiz_id, option_id = int(quiz_id_text), int(option_text)
    except (ValueError, AttributeError):
        await query.answer("زر الإجابة غير صالح.", show_alert=True)
        return
    if not query.message or not query.from_user or query.from_user.is_bot:
        await query.answer("تعذر تسجيل هذه الإجابة.", show_alert=True)
        return

    status = None
    outcome = None
    now = time.time()
    async with _connect() as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "SELECT chat_id,message_id,correct_option_id,options_json,status,expires_at "
            "FROM ai_quiz_sessions WHERE id=?",
            (quiz_id,),
        )
        session = await cursor.fetchone()
        if not session:
            await db.rollback()
            await query.answer("انتهى هذا السؤال أو لم يعد متاحاً.", show_alert=True)
            return
        chat_id, message_id, correct_option_id, options_json, status, expires_at = session
        if query.message.chat.id != chat_id:
            await db.rollback()
            await query.answer("هذا الزر لا يخص هذه المجموعة.", show_alert=True)
            return
        if status == "generating":
            await db.rollback()
            await query.answer("لحظة، السؤال ما زال يجهز. جرّب الضغط مرة ثانية.")
            return
        if query.message.message_id != message_id:
            await db.rollback()
            await query.answer("هذا الزر لا يخص هذه الرسالة.", show_alert=True)
            return
        if status != "active":
            await db.rollback()
            await query.answer("انتهى هذا السؤال بالفعل.", show_alert=True)
            return
        if expires_at <= now:
            await db.execute(
                "UPDATE ai_quiz_sessions SET status='expired' WHERE id=? AND status='active'",
                (quiz_id,),
            )
            await db.commit()
            status = "expired"
        elif not 0 <= option_id < 4:
            await db.rollback()
            await query.answer("الخيار المحدد غير صالح.", show_alert=True)
            return
        else:
            previous = await db.execute(
                "SELECT 1 FROM ai_quiz_answers WHERE quiz_id=? AND user_id=?",
                (quiz_id, query.from_user.id),
            )
            if await previous.fetchone():
                await db.rollback()
                await query.answer("سبق وأجبت على هذا السؤال؛ لكل عضو محاولة واحدة.", show_alert=True)
                return
            is_correct = option_id == correct_option_id
            await db.execute(
                "INSERT INTO ai_quiz_answers(quiz_id,user_id,option_id,is_correct,answered_at) "
                "VALUES(?,?,?,?,?)",
                (quiz_id, query.from_user.id, option_id, int(is_correct), now),
            )
            changed = await db.execute(
                "UPDATE ai_quiz_sessions SET status='completed',winner_id=?,completed_at=? "
                "WHERE id=? AND status='active'",
                (query.from_user.id if is_correct else None, now, quiz_id),
            )
            if changed.rowcount != 1:
                await db.rollback()
                await query.answer("سبق أن حُسم هذا السؤال.", show_alert=True)
                return
            if is_correct:
                await apply_points_in_transaction(
                    db,
                    chat_id,
                    query.from_user.id,
                    REWARD_POINTS,
                    "الإجابة الصحيحة في سؤال الذكاء",
                    f"ai_quiz:{quiz_id}:{query.from_user.id}",
                )
                outcome = "correct"
            else:
                outcome = "wrong"
            await db.commit()

    if status == "expired":
        try:
            await query.message.edit_text(
                _timeout_text(_correct_answer_text(options_json, correct_option_id)), reply_markup=None
            )
        except TelegramAPIError:
            logger.info("Could not mark expired AI quiz %s", quiz_id)
        await query.answer("انتهى وقت السؤال.", show_alert=True)
        return
    if outcome == "wrong":
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except TelegramAPIError:
            logger.info("Could not remove resolved AI quiz buttons %s", quiz_id)
        try:
            options = json.loads(options_json)
            correct_answer = options[correct_option_id]
        except (IndexError, TypeError, ValueError, json.JSONDecodeError):
            correct_answer = "تعذر تحديدها"
        result_text = (
            f"{WRONG_ANSWER_TEXT}\n"
            f"الإجابة الصحيحة هي: <b>{html.escape(str(correct_answer))}</b>"
        )
        await query.answer("تم تسجيل إجابتك.")
        await query.message.answer(result_text)
        return
    if outcome == "correct":
        try:
            await query.message.edit_text(CORRECT_RESULT_TEXT, reply_markup=None)
        except TelegramAPIError:
            logger.exception("Could not edit resolved AI quiz message %s", quiz_id)
        await query.answer("✅ صحيح! أضيفت 5 نقاط إلى بنكك.")
