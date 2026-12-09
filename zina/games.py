import asyncio
import html
import json
import logging
import random
import re
import time

import aiosqlite
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from zina.bank import apply_points_in_transaction
from zina.config import DB_PATH
from zina.db import execute, one
from zina.general_questions import as_button_options, as_game_pack
from zina.group_controls import is_feature_enabled

router = Router()
logger = logging.getLogger(__name__)
REWARD_POINTS = 5
GAME_DURATION_SECONDS = 180
GAME_DURATIONS = {"الأسرع": 30}

# First playable pack. Every game awards into the same group-scoped ZEENA bank.
GAME_PACK = {
    "لغز": [
        ("ما الشيء الذي كلما أخذت منه كبر؟", "الحفرة"),
        ("له أوراق وليس نباتاً، وله جلد وليس حيواناً؟", "الكتاب"),
        ("ما الذي يمشي بلا أرجل؟", "الوقت"),
    ],
    "رياضيات": [
        ("كم يساوي 12 × 8؟", "96"),
        ("ما ناتج 144 ÷ 12؟", "12"),
        ("كم يساوي 25 + 37؟", "62"),
    ],
    "عواصم": [
        ("ما عاصمة اليمن؟", "صنعاء"),
        ("ما عاصمة مصر؟", "القاهرة"),
        ("ما عاصمة السعودية؟", "الرياض"),
    ],
    "أعلام": [
        ("أي دولة علمها أحمر وأبيض وفي وسطه ورقة قيقب؟", "كندا"),
        ("أي دولة علمها أبيض وفي وسطه دائرة حمراء؟", "اليابان"),
        ("أي دولة علمها أخضر وأبيض وبرتقالي؟", "الهند"),
    ],
    "إنجليزي": [
        ("ما معنى كلمة Apple بالعربية؟", "تفاح"),
        ("ترجم كلمة Book إلى العربية.", "كتاب"),
        ("ما جمع كلمة Child؟", "Children"),
    ],
    "إيموجي": [
        ("خمن الشيء: 🌧️☂️", "مطر"),
        ("خمن الحيوان: 👑🦁", "أسد"),
        ("خمن الفاكهة: 🍌", "موز"),
    ],
    "دين": [
        ("كم عدد أركان الإسلام؟", "خمسة"),
        ("ما اسم الشهر الذي يصوم فيه المسلمون؟", "رمضان"),
        ("ما قبلة المسلمين؟", "الكعبة"),
    ],
    # لعبة «سؤال/عامة»: بنك كبير بأربعة أزرار (zina/general_questions.py)
    "عامة": as_game_pack(),
    "كلمات": [
        ("اذكر عكس كلمة طويل.", "قصير"),
        ("ما مفرد كلمة كتب؟", "كتاب"),
        ("ما جمع كلمة قلم؟", "أقلام"),
    ],
    "حروف": [
        ("اذكر دولة تبدأ بحرف م.", "مصر"),
        ("اذكر حيواناً يبدأ بحرف ف.", "فيل"),
        ("اذكر فاكهة تبدأ بحرف ت.", "تفاح"),
    ],
    "المختلف": [
        ("ما المختلف بين: تفاح، موز، جزر، عنب؟", "جزر"),
        ("ما المختلف بين: قط، كلب، حصان، كرسي؟", "كرسي"),
        ("ما المختلف بين: أحمر، أزرق، أخضر، تفاحة؟", "تفاحة"),
    ],
    "العكس": [
        ("ما عكس كلمة ثقيل؟", "خفيف"),
        ("ما عكس كلمة قريب؟", "بعيد"),
        ("ما عكس كلمة شجاع؟", "جبان"),
    ],
    "أمثلة": [
        ("اذكر كوكباً من المجموعة الشمسية غير الأرض.", "عطارد|الزهرة|المريخ|المشتري|زحل|أورانوس|نبتون"),
        ("اذكر حيواناً من الثدييات.", "أسد|فيل|قط|كلب|حصان|جمل|دلفين"),
        ("اذكر فاكهة حمضية.", "برتقال|ليمون|يوسفي|جريب فروت"),
    ],
    "الأسرع": [
        ("سؤال السرعة: كم يساوي 9 × 9؟", "81"),
        ("سؤال السرعة: كم عدد أيام الأسبوع؟", "سبعة"),
        ("سؤال السرعة: كم دقيقة في الساعة؟", "60"),
    ],
    "ترتيب": [
        ("رتب الحروف لتكوين كلمة: ب، ا، ت، ك", "كتاب"),
        ("رتب الحروف لتكوين كلمة: ة، س، ر، د، م", "مدرسة"),
        ("رتب الحروف لتكوين كلمة: ة، ر، ج، ش", "شجرة"),
    ],
    "تفكيك": [
        ("كوّن كلمة من الحروف: م د ر س ة", "مدرسة"),
        ("كوّن كلمة من الحروف: س ي ا ر ة", "سيارة"),
        ("كوّن كلمة من الحروف: ح ا س و ب", "حاسوب"),
    ],
    "كتابة": [
        ("اكتب العدد 15 بالحروف.", "خمسة عشر"),
        ("اكتب العدد 20 بالحروف.", "عشرون"),
        ("اكتب كلمة (مسؤول) بشكل صحيح.", "مسؤول"),
    ],
}

GENERAL_BUTTON_OPTIONS = as_button_options()
# السؤال ما يتكرر في نفس المجموعة قبل ما ينطرح 30 سؤال غيره (أو كل البنك لو أصغر).
NO_REPEAT_WINDOW = 30


def pick_question(questions, recent):
    """اختيار عشوائي يتجنب آخر الأسئلة المطروحة في المجموعة.

    recent: الأسئلة الأخيرة من الأحدث للأقدم. النافذة = min(30, حجم البنك - 1)
    عشان البنوك الصغيرة ما تعلق ويبقى فيه دائماً سؤال متاح.
    """
    window = max(0, min(NO_REPEAT_WINDOW, len(questions) - 1))
    blocked = set(list(recent)[:window])
    candidates = [item for item in questions if item[0] not in blocked]
    return random.choice(candidates or list(questions))


async def _recent_questions(chat_id: int, game_name: str) -> list[str]:
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                "SELECT question FROM game_sessions WHERE chat_id=? AND game_name=? "
                "ORDER BY id DESC LIMIT ?",
                (chat_id, game_name, NO_REPEAT_WINDOW),
            )
            return [row[0] for row in await cur.fetchall()]
    except aiosqlite.Error:
        logger.debug("Could not read recent game questions", exc_info=True)
        return []
WRONG_GENERAL_GAME_TEXT = "خطأ ياتنح روح قوي معلوماتك اكثر وارجع تعال عندي اسأل😏😜"

GAME_ALIASES = {
    "حزورة": "لغز",
    "أسئلة": "عامة",
    "سؤال": "عامة",
    "خمن": "إيموجي",
    "معاني": "إنجليزي",
    "اسألني": "عامة",
    "بات": "الأسرع",
}


def format_game_prompt(
    game_name: str,
    question: str,
    reward: int,
    duration_label: str,
    *,
    use_buttons: bool = False,
) -> str:
    answer_hint = "اختر الإجابة من الأزرار — لكل عضو محاولة واحدة." if use_buttons else "أرسل الإجابة برسالة عادية."
    return (
        f"🎮 <b>لعبة {html.escape(game_name)}</b>\n{html.escape(question)}\n"
        f"🏆 الجائزة: {reward} نقاط\n⏳ الوقت: {duration_label}\n{answer_hint}"
    )


def general_game_keyboard(game_id: int, options: list[str]) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text=option, callback_data=f"gameanswer:{game_id}:{index}")
        for index, option in enumerate(options)
    ]
    return InlineKeyboardMarkup(inline_keyboard=[buttons[:2], buttons[2:]])


def normalize_answer(value: str) -> str:
    value = (value or "").strip().casefold()
    value = re.sub(r"[\u064b-\u065f\u0670ـ]", "", value)
    for char in ("أ", "إ", "آ"):
        value = value.replace(char, "ا")
    value = value.replace("ى", "ي")
    return " ".join(value.split())


def is_correct_answer(user_answer: str, stored_answer: str) -> bool:
    accepted = str(stored_answer).split("|")
    return any(normalize_answer(user_answer) == normalize_answer(answer) for answer in accepted)


class ActiveGameFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.text or message.chat.type == "private" or not message.from_user:
            return False
        if not await is_feature_enabled(message.chat.id, "games_enabled"):
            return False
        if message.from_user.is_bot or message.text.strip().startswith((".", "/", "!")):
            return False
        row = await _active_game(message.chat.id)
        return row is not None and row[1] == "[]"


async def _active_game(chat_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id,options_json FROM game_sessions WHERE chat_id=? AND status='active' "
            "AND expires_at>? ORDER BY id DESC LIMIT 1",
            (chat_id, time.time()),
        )
        return await cur.fetchone()


async def start_game(m: Message, game_name: str):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("الألعاب تعمل داخل المجموعات.")
        return
    if not await is_feature_enabled(m.chat.id, "games_enabled"):
        await m.answer("الألعاب متوقفة في هذه المجموعة.")
        return
    canonical = GAME_ALIASES.get(game_name, game_name)
    questions = GAME_PACK.get(canonical)
    if not questions:
        await m.answer("هذه اللعبة لم تُفعّل في حزمة الألعاب الحالية.")
        return
    question, answer = pick_question(questions, await _recent_questions(m.chat.id, canonical))
    options = GENERAL_BUTTON_OPTIONS.get(question)
    if options:
        options = list(options)
        random.shuffle(options)
    options_json = json.dumps(options, ensure_ascii=False) if options else "[]"
    duration = GAME_DURATIONS.get(canonical, GAME_DURATION_SECONDS)
    duration_label = f"{duration} ثانية" if duration < 60 else f"{duration // 60} دقائق"
    now = time.time()
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                "UPDATE game_sessions SET status='expired' WHERE chat_id=? "
                "AND status='active' AND expires_at<=?",
                (m.chat.id, now),
            )
            cursor = await db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at,options_json) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (m.chat.id, canonical, question, answer, m.from_user.id,
                 REWARD_POINTS, now + duration, options_json),
            )
            session_id = cursor.lastrowid
            await db.commit()
    except aiosqlite.IntegrityError:
        await m.answer("هناك لعبة نشطة حالياً في هذه المجموعة. أكملوا السؤال الحالي أولاً.")
        return
    try:
        sent = await m.answer(
            format_game_prompt(
                canonical, question, REWARD_POINTS, duration_label,
                use_buttons=bool(options),
            ),
            reply_markup=general_game_keyboard(session_id, options) if options else None,
        )
        if options and getattr(sent, "message_id", None):
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "UPDATE game_sessions SET message_id=? WHERE id=? AND status='active'",
                    (sent.message_id, session_id),
                )
                await db.commit()
    except TelegramAPIError:
        # Do not leave a hidden active session if Telegram rejected the prompt.
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "UPDATE game_sessions SET status='cancelled' WHERE id=? AND status='active'",
                (session_id,),
            )
            await db.commit()
        logger.exception("Telegram rejected game prompt for session %s", session_id)


SAFE_ENTERTAINMENT = {
    ".روليت": [
        "اكتب جملة إيجابية من خمس كلمات.",
        "اذكر ثلاثة أشياء تسعدك.",
        "قل معلومة عامة تعرفها.",
        "اكتب اسم مدينة تبدأ بحرف الميم.",
        "اذكر كلمة إنجليزية ومعناها.",
        "اختر عضواً ووجّه له كلمة شكر محترمة.",
    ],
    ".أحكام": [
        "ما الصفة التي تقدرها أكثر في الصديق؟",
        "ما مهارة تتمنى تعلمها؟",
        "ما كتاب أو معلومة أثرت في طريقة تفكيرك؟",
        "ما هدف صغير تريد إنجازه هذا الأسبوع؟",
    ],
    ".عقاب": [
        "اكتب بيتاً أو عبارة من تأليفك.",
        "اكتب ثلاثة أسماء حيوانات خلال 10 ثوانٍ.",
        "اكتب جملة من دون استخدام حرف الألف.",
        "اذكر خمس فواكه بسرعة.",
        "اكتب مجاملة محترمة للمجموعة.",
    ],
    ".كت تويت": [
        "أكمل التغريدة: أكثر شيء تعلمته من الحياة هو...",
        "اكتب تغريدة مضحكة عن التأجيل.",
        "اكتب تغريدة قصيرة عن يوم جميل.",
        "أكمل: لو عاد بي الزمن فسأ...",
    ],
    ".زووم": [
        "زووم 🔎: شيء له أسنان ولا يعض، ما هو؟",
        "زووم 🔎: شيء نراه في السماء ليلاً ويضيء، ما هو؟",
        "زووم 🔎: شيء له عقارب ولا يلدغ، ما هو؟",
        "زووم 🔎: شيء نستخدمه للكتابة وله سن، ما هو؟",
    ],
}


@router.message(F.text.in_(set(SAFE_ENTERTAINMENT)))
async def safe_entertainment_command(m: Message):
    if m.chat.type != "private" and not await is_feature_enabled(m.chat.id, "games_enabled"):
        await m.reply("الألعاب متوقفة في هذه المجموعة.")
        return
    command = m.text.strip()
    prompt = random.choice(SAFE_ENTERTAINMENT[command])
    labels = {
        ".روليت": "🎡 نتيجة الروليت الترفيهي",
        ".أحكام": "⚖️ سؤال أحكام",
        ".عقاب": "🎯 عقاب خفيف وآمن",
        ".كت تويت": "🐦 تحدي كت تويت",
        ".زووم": "🔎 تحدي زووم",
    }
    await m.answer(f"<b>{labels[command]}</b>\n{html.escape(prompt)}")


@router.message(F.text.in_({".الألعاب", ".العاب", ".قائمة الألعاب"}))
async def games_list_command(m: Message):
    if m.chat.type != "private" and not await is_feature_enabled(m.chat.id, "games_enabled"):
        await m.reply("الألعاب متوقفة في هذه المجموعة.")
        return
    names = "، ".join(GAME_PACK.keys())
    aliases = "، ".join(f"{alias} ← {target}" for alias, target in GAME_ALIASES.items())
    await m.answer(f"🎮 <b>ألعاب زينا</b>\n{html.escape(names)}\n<b>اختصارات:</b> {html.escape(aliases)}\nالجائزة: {REWARD_POINTS} نقاط لكل فائز.\nلعبة <b>عامة/سؤال</b> تستخدم أربعة أزرار، والإجابة الخاطئة تكشف الصحيح. لعبة مستقلة: <b>سؤال ذكاء</b> — سؤال مولد بأزرار، وأول إجابة تحسمه.")


@router.message(F.text.regexp(
    r"^\.(لغز|حزورة|رياضيات|عواصم|أعلام|إنجليزي|ايموجي|إيموجي|دين|عامة|أسئلة|سؤال|خمن|معاني|كلمات|حروف|المختلف|العكس|أمثلة|الأسرع|ترتيب|تفكيك|كتابة|اسألني|بات)$"
))
async def game_start_command(m: Message):
    name = m.text.strip()[1:]
    if name == "ايموجي":
        name = "إيموجي"
    await start_game(m, name)


@router.message(ActiveGameFilter())
async def game_answer_handler(m: Message):
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        cur = await db.execute(
            "SELECT * FROM game_sessions WHERE chat_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (m.chat.id,),
        )
        session = await cur.fetchone()
        if not session:
            await db.rollback()
            return
        if now >= session["expires_at"]:
            await db.execute(
                "UPDATE game_sessions SET status='expired' WHERE id=? AND status='active'",
                (session["id"],),
            )
            await db.commit()
            await m.reply("انتهى وقت اللعبة. ابدأ لعبة جديدة.")
            return
        if not is_correct_answer(m.text, session["answer"]):
            await db.rollback()
            return
        changed = await db.execute(
            "UPDATE game_sessions SET status='completed',winner_id=?,completed_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND status='active'",
            (m.from_user.id, session["id"]),
        )
        if changed.rowcount != 1:
            await db.rollback()
            return
        await apply_points_in_transaction(
            db, m.chat.id, m.from_user.id, int(session["reward"]),
            f"الفوز بلعبة {session['game_name']}", f"game:{session['id']}:{m.from_user.id}",
        )
        await db.commit()
    await m.reply(
        f"🎉 إجابة صحيحة! الفائز: <a href=\"tg://user?id={m.from_user.id}\">{html.escape(m.from_user.full_name)}</a>\n"
        f"أضيف إلى رصيدك {int(session['reward'])} نقاط في بنك زينا."
    )


@router.callback_query(F.data.startswith("gameanswer:"))
async def game_answer_button(query: CallbackQuery):
    try:
        _, session_text, option_text = (query.data or "").split(":", 2)
        session_id, option_id = int(session_text), int(option_text)
    except (ValueError, AttributeError):
        await query.answer("زر الإجابة غير صالح.", show_alert=True)
        return
    if not query.message or query.message.chat.type == "private" or not query.from_user or query.from_user.is_bot:
        await query.answer("هذه الإجابة متاحة داخل المجموعة فقط.", show_alert=True)
        return
    if not await is_feature_enabled(query.message.chat.id, "games_enabled"):
        await query.answer("الألعاب متوقفة في هذه المجموعة.", show_alert=True)
        return

    outcome = None
    expired = False
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "SELECT chat_id,message_id,answer,options_json,status,reward,expires_at "
            "FROM game_sessions WHERE id=?",
            (session_id,),
        )
        session = await cursor.fetchone()
        if (
            not session
            or session["chat_id"] != query.message.chat.id
            or (session["message_id"] and session["message_id"] != query.message.message_id)
        ):
            await db.rollback()
            await query.answer("هذا الزر لا يخص هذه اللعبة.", show_alert=True)
            return
        if session["status"] != "active":
            await db.rollback()
            await query.answer("انتهت هذه اللعبة بالفعل.", show_alert=True)
            return
        if session["expires_at"] <= now:
            await db.execute(
                "UPDATE game_sessions SET status='expired' WHERE id=? AND status='active'",
                (session_id,),
            )
            await db.commit()
            expired = True
        else:
            try:
                options = json.loads(session["options_json"] or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                options = []
            if not isinstance(options, list) or not 0 <= option_id < len(options):
                await db.rollback()
                await query.answer("الخيار المحدد غير صالح.", show_alert=True)
                return
            correct = is_correct_answer(str(options[option_id]), session["answer"])
            cursor = await db.execute(
                "UPDATE game_sessions SET status='completed',winner_id=?,completed_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='active'",
                (query.from_user.id if correct else None, session_id),
            )
            if cursor.rowcount != 1:
                await db.rollback()
                await query.answer("سبق أن حُسمت هذه اللعبة.", show_alert=True)
                return
            if correct:
                await apply_points_in_transaction(
                    db,
                    session["chat_id"],
                    query.from_user.id,
                    int(session["reward"]),
                    f"الفوز بلعبة {session_id}",
                    f"game:{session_id}:{query.from_user.id}",
                )
                outcome = "correct"
            else:
                outcome = "wrong"
            await db.commit()

    if expired:
        try:
            await query.message.edit_text("⌛ انتهى وقت اللعبة. ابدأ لعبة جديدة.", reply_markup=None)
        except TelegramAPIError:
            logger.info("Could not mark expired button game %s", session_id)
        await query.answer("انتهى وقت اللعبة.", show_alert=True)
        return
    if outcome == "wrong":
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except TelegramAPIError:
            logger.info("Could not remove resolved game buttons %s", session_id)
        await query.answer("تم تسجيل إجابتك.")
        await query.message.answer(
            f"{WRONG_GENERAL_GAME_TEXT}\n"
            f"الإجابة الصحيحة هي: <b>{html.escape(session['answer'])}</b>"
        )
        return
    if outcome == "correct":
        try:
            await query.message.edit_text(
                f"✅ صحيح! أضيفت {int(session['reward'])} نقاط إلى بنكك.",
                reply_markup=None,
            )
        except TelegramAPIError:
            logger.exception("Could not edit resolved button game %s", session_id)
        await query.answer("✅ إجابة صحيحة!")


# Interactive two-player XO. No wagering or point stakes.
XO_WIN_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)
_xo_locks = {}


def xo_winner(board: str):
    for a, b, c in XO_WIN_LINES:
        if board[a] != "-" and board[a] == board[b] == board[c]:
            return board[a]
    return None


# ── ضد الذكاء: اللاعب ❌ والبوت ⭕ ──
XO_AI = -1                 # قيمة player_o لما يكون الخصم البوت
XO_AI_MISTAKE = 0.3        # أحياناً يلعب حركة عادية بدل الأفضل عشان يقدر الإنسان يفوز
XO_STALE_SECONDS = 15 * 60  # لعبة متروكة أقدم من كذا تنلغى لما أحد يطلب لعبة جديدة
_xo_rng = random.SystemRandom()


def _xo_minimax(board: str, me: str, turn: str) -> int:
    winner = xo_winner(board)
    if winner:
        return 1 if winner == me else -1
    if "-" not in board:
        return 0
    other = "O" if turn == "X" else "X"
    scores = [
        _xo_minimax(board[:i] + turn + board[i + 1:], me, other)
        for i, cell in enumerate(board) if cell == "-"
    ]
    return max(scores) if turn == me else min(scores)


def xo_ai_move(board: str, me: str = "O", rng=None) -> int:
    """حركة البوت: يكسب لو يقدر، يسد لو الخصم بيكسب، وإلا الأفضل (مع غلطات أحياناً)."""
    rng = rng or _xo_rng
    other = "X" if me == "O" else "O"
    free = [i for i, cell in enumerate(board) if cell == "-"]
    for symbol in (me, other):  # فوز مباشر، وبعده سد
        for i in free:
            if xo_winner(board[:i] + symbol + board[i + 1:]) == symbol:
                return i
    if rng.random() < XO_AI_MISTAKE:
        return rng.choice(free)
    scored = [(_xo_minimax(board[:i] + me + board[i + 1:], me, other), i) for i in free]
    best = max(score for score, _ in scored)
    return rng.choice([i for score, i in scored if score == best])


def xo_keyboard(game_id: int, board: str, status: str, player_x, player_o):
    if status == "waiting":
        if player_x is None:
            return InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="👥 ضد عضو من القروب", callback_data=f"xo:j:{game_id}")],
                [InlineKeyboardButton(text="🤖 ضد الذكاء", callback_data=f"xo:ai:{game_id}")],
            ])
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="انضمام كلاعب O", callback_data=f"xo:j:{game_id}")
        ]])
    if status != "active":
        return None
    symbols = {"X": "❌", "O": "⭕", "-": "▫️"}
    rows = []
    for row in range(3):
        buttons = []
        for col in range(3):
            index = row * 3 + col
            buttons.append(InlineKeyboardButton(
                text=symbols[board[index]],
                callback_data=f"xo:m:{game_id}:{index}" if board[index] == "-" else f"xo:n:{game_id}",
            ))
        rows.append(buttons)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def xo_message_text(game_id: int, board: str, status: str, player_x, player_o, turn_user_id=None):
    def mention(uid, fallback):
        if uid == XO_AI:
            return "🤖 زينا"
        return f'<a href="tg://user?id={uid}">{uid}</a>' if uid else fallback
    header = (
        "🎮 <b>لعبة XO — زينا</b>\n"
        f"❌ اللاعب X: {mention(player_x, 'بانتظار لاعب')}\n"
        f"⭕ اللاعب O: {mention(player_o, 'بانتظار لاعب')}\n"
    )
    if status == "waiting":
        return header + ("اختر: ضد عضو من القروب أو ضد الذكاء." if player_x is None else "بانتظار لاعب ثانٍ للانضمام.")
    winner = xo_winner(board)
    if winner:
        winner_id = player_x if winner == "X" else player_o
        return header + f"🏆 انتهت اللعبة! الفائز: {mention(winner_id, winner)}"
    if "-" not in board:
        return header + "🤝 تعادل! انتهت اللعبة."
    turn = "X ❌" if turn_user_id == player_x else "O ⭕"
    return header + f"الدور الآن على: {turn}"


XO_COMMAND_PATTERN = re.compile(r"^\.?اكس\s+او$", re.IGNORECASE)

@router.message(F.text.regexp(XO_COMMAND_PATTERN))
async def start_xo_game(message: Message):
    if message.chat.type == "private":
        await message.reply("لعبة XO متاحة داخل المجموعات.")
        return
    lock = _xo_locks.setdefault(message.chat.id, asyncio.Lock())
    async with lock:
        current = await one(
            "SELECT id,message_id,board,status,player_x,player_o,turn_user_id FROM xo_games "
            "WHERE chat_id=? AND status IN ('waiting','active') ORDER BY id DESC LIMIT 1",
            (message.chat.id,),
        )
        if current and await one(
            "SELECT 1 FROM xo_games WHERE id=? AND created_at <= datetime('now', ?)",
            (current[0], f"-{XO_STALE_SECONDS} seconds"),
        ):
            await execute("UPDATE xo_games SET status='cancelled' WHERE id=?", (current[0],))  # متروكة
            current = None
        if current:
            await message.reply("هناك لعبة XO قائمة بالفعل. أكملوا اللعبة الحالية أولاً.")
            return
        cur = await execute(
            "INSERT INTO xo_games(chat_id,message_id,board,status) VALUES(?,0,'---------','waiting')",
            (message.chat.id,),
        )
        game_id = cur.lastrowid
        sent = await message.answer(
            xo_message_text(game_id, "---------", "waiting", None, None),
            reply_markup=xo_keyboard(game_id, "---------", "waiting", None, None),
        )
        await execute("UPDATE xo_games SET message_id=? WHERE id=?", (sent.message_id, game_id))


@router.callback_query(F.data.startswith("xo:"))
async def xo_callback(query):
    if not query.from_user or not query.message:
        await query.answer("تعذر تحديد اللعبة.", show_alert=True)
        return
    parts = query.data.split(":")
    if len(parts) < 3:
        await query.answer("زر غير صالح.", show_alert=True)
        return
    try:
        game_id = int(parts[2])
    except ValueError:
        await query.answer("لعبة غير صالحة.", show_alert=True)
        return
    lock = _xo_locks.setdefault(query.message.chat.id, asyncio.Lock())
    async with lock:
        row = await one(
            "SELECT chat_id,message_id,board,status,player_x,player_o,turn_user_id "
            "FROM xo_games WHERE id=?",
            (game_id,),
        )
        if not row or row[0] != query.message.chat.id or row[1] != query.message.message_id:
            await query.answer("هذه اللعبة غير موجودة أو انتهت.", show_alert=True)
            return
        _chat_id, _message_id, board, status, player_x, player_o, turn_user_id = row
        uid = query.from_user.id
        action = parts[1]
        if action == "ai":
            if status != "waiting" or player_x is not None:
                await query.answer("اللعبة بدأت بالفعل أو انتهت.", show_alert=True)
                return
            player_x, player_o, status, turn_user_id = uid, XO_AI, "active", uid
            await execute(
                "UPDATE xo_games SET player_x=?,player_o=?,status=?,turn_user_id=? WHERE id=? AND status='waiting'",
                (player_x, player_o, status, turn_user_id, game_id),
            )
            await query.message.edit_text(
                xo_message_text(game_id, board, status, player_x, player_o, turn_user_id),
                reply_markup=xo_keyboard(game_id, board, status, player_x, player_o),
            )
            await query.answer("أنت ❌ والذكاء ⭕ — دورك.")
            return
        if action == "j":
            if status != "waiting":
                await query.answer("اللعبة بدأت بالفعل أو انتهت.", show_alert=True)
                return
            if player_x is None:
                player_x = uid
            elif uid == player_x:
                await query.answer("انتظر لاعباً آخر لينضم كلاعب O.", show_alert=True)
                return
            elif player_o is None:
                player_o = uid
                status = "active"
                turn_user_id = player_x
            else:
                await query.answer("اكتمل عدد اللاعبين.", show_alert=True)
                return
            await execute(
                "UPDATE xo_games SET player_x=?,player_o=?,status=?,turn_user_id=? WHERE id=?",
                (player_x, player_o, status, turn_user_id, game_id),
            )
            await query.message.edit_text(
                xo_message_text(game_id, board, status, player_x, player_o, turn_user_id),
                reply_markup=xo_keyboard(game_id, board, status, player_x, player_o),
            )
            await query.answer("تم الانضمام كلاعب X." if uid == player_x else "تم الانضمام كلاعب O.")
            return
        if action == "m":
            if status != "active" or uid != turn_user_id:
                await query.answer("ليس دورك الآن.", show_alert=True)
                return
            try:
                index = int(parts[3])
            except (ValueError, IndexError):
                await query.answer("خانة غير صالحة.", show_alert=True)
                return
            if not 0 <= index < 9 or board[index] != "-":
                await query.answer("هذه الخانة محجوزة.", show_alert=True)
                return
            symbol = "X" if uid == player_x else "O"
            board = board[:index] + symbol + board[index + 1:]
            winner = xo_winner(board)
            if winner or "-" not in board:
                status = "finished"
                turn_user_id = None
            else:
                turn_user_id = player_o if uid == player_x else player_x
            if status == "active" and player_o == XO_AI:  # دور الذكاء على طول
                ai_index = xo_ai_move(board, "O")
                board = board[:ai_index] + "O" + board[ai_index + 1:]
                winner = xo_winner(board)
                if winner or "-" not in board:
                    status = "finished"
                    turn_user_id = None
                else:
                    turn_user_id = player_x
            await execute(
                "UPDATE xo_games SET board=?,status=?,turn_user_id=? WHERE id=? AND status='active' AND turn_user_id=?",
                (board, status, turn_user_id, game_id, uid),
            )
            await query.message.edit_text(
                xo_message_text(game_id, board, status, player_x, player_o, turn_user_id),
                reply_markup=xo_keyboard(game_id, board, status, player_x, player_o),
            )
            if winner == "O" and player_o == XO_AI:
                await query.answer("🤖 فاز الذكاء!")
            else:
                await query.answer("فوز!" if winner else "تم تسجيل حركتك.")
            return
        await query.answer()
