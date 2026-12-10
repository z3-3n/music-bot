import asyncio
import functools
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


GAME_MAX_ACTIVE_PER_CHAT = 15     # أسئلة شغالة بنفس الوقت بالقروب
GAME_MAX_ACTIVE_PER_USER = 3      # لكل عضو
_game_timers: dict[int, asyncio.Task] = {}
_replay_locks: dict[tuple[int, int], asyncio.Lock] = {}


def _mention(user_id: int, name: str | None) -> str:
    return f'<a href="tg://user?id={user_id}">{html.escape(name or "لاعب")}</a>'


def game_replay_keyboard(session_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔁 العب مرة ثانية", callback_data=f"gamere:{session_id}")]])


def _game_header(game_name: str, question: str) -> str:
    return f"🎮 <b>لعبة {html.escape(game_name)}</b>\n{html.escape(question)}"


class ActiveGameFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.text or message.chat.type == "private" or not message.from_user:
            return False
        if not await is_feature_enabled(message.chat.id, "games_enabled"):
            return False
        if message.from_user.is_bot or message.text.strip().startswith((".", "/", "!")):
            return False
        return bool(await _active_text_games(message.chat.id))


async def _active_text_games(chat_id: int):
    """الأسئلة الكتابية الشغالة (بدون أزرار) — ممكن أكثر من وحدة بنفس الوقت."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id FROM game_sessions WHERE chat_id=? AND status='active' AND expires_at>? "
            "AND options_json='[]' ORDER BY id LIMIT 1",
            (chat_id, time.time()),
        )
        return await cur.fetchall()


async def _create_session(chat_id: int, user_id: int, canonical: str):
    """سؤال جديد ← (رقم الجلسة، النص، الأزرار، المدة) أو نص الرفض لو فيه أسئلة كثيرة شغالة."""
    questions = GAME_PACK[canonical]
    question, answer = pick_question(questions, await _recent_questions(chat_id, canonical))
    options = GENERAL_BUTTON_OPTIONS.get(question)
    if options:
        options = list(options)
        random.shuffle(options)
    options_json = json.dumps(options, ensure_ascii=False) if options else "[]"
    duration = GAME_DURATIONS.get(canonical, GAME_DURATION_SECONDS)
    duration_label = f"{duration} ثانية" if duration < 60 else f"{duration // 60} دقائق"
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "UPDATE game_sessions SET status='expired' WHERE chat_id=? "
            "AND status='active' AND expires_at<=?",
            (chat_id, now),
        )
        mine = await (await db.execute(
            "SELECT COUNT(*) FROM game_sessions WHERE chat_id=? AND created_by=? AND status='active'",
            (chat_id, user_id))).fetchone()
        if mine[0] >= GAME_MAX_ACTIVE_PER_USER:
            await db.commit()
            return f"⏳ عندك {mine[0]} أسئلة شغالة، جاوب عليها أو انتظر وقتها يخلص."
        total = await (await db.execute(
            "SELECT COUNT(*) FROM game_sessions WHERE chat_id=? AND status='active'", (chat_id,))).fetchone()
        if total[0] >= GAME_MAX_ACTIVE_PER_CHAT:
            await db.commit()
            return "⏳ فيه أسئلة كثيرة شغالة الحين بالقروب، جاوبوا عليها أول."
        cursor = await db.execute(
            "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at,options_json) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (chat_id, canonical, question, answer, user_id, REWARD_POINTS, now + duration, options_json),
        )
        session_id = cursor.lastrowid
        await db.commit()
    text = format_game_prompt(canonical, question, REWARD_POINTS, duration_label, use_buttons=bool(options))
    markup = general_game_keyboard(session_id, options) if options else None
    return session_id, text, markup, duration


async def _bind_message(session_id: int, message_id) -> None:
    if not isinstance(message_id, int) or not message_id:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE game_sessions SET message_id=? WHERE id=? AND status='active'", (message_id, session_id))
        await db.commit()


async def _cancel_session(session_id: int) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE game_sessions SET status='cancelled' WHERE id=? AND status='active'", (session_id,))
        await db.commit()


def _schedule_timeout(bot, session_id: int, duration: float) -> None:
    if bot is None:
        return
    old = _game_timers.pop(session_id, None)
    if old and not old.done():
        old.cancel()
    try:
        _game_timers[session_id] = asyncio.get_running_loop().create_task(
            _game_timeout(bot, session_id, duration))
    except RuntimeError:
        pass


async def _game_timeout(bot, session_id: int, duration: float) -> None:
    """خلص الوقت وما أحد جاوب صح ← الإجابة تنكشف وزر «العب مرة ثانية»."""
    try:
        await asyncio.sleep(duration + 1)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("BEGIN IMMEDIATE")
            row = await (await db.execute(
                "SELECT chat_id,message_id,game_name,question,answer FROM game_sessions WHERE id=? AND status='active'",
                (session_id,))).fetchone()
            if not row:
                await db.rollback()
                return
            await db.execute("UPDATE game_sessions SET status='expired' WHERE id=? AND status='active'", (session_id,))
            await db.commit()
        chat_id, message_id, game_name, question, answer = row
        if message_id:
            await bot.edit_message_text(
                f"{_game_header(game_name, question)}\n\n⌛ انتهى الوقت وما أحد جاوب صح.\n"
                f"✅ الإجابة الصحيحة: <b>{html.escape(answer.split('|')[0])}</b>",
                chat_id=chat_id, message_id=message_id, reply_markup=game_replay_keyboard(session_id))
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        logger.info("Could not close expired game %s", session_id, exc_info=True)
    finally:
        if _game_timers.get(session_id) is asyncio.current_task():
            _game_timers.pop(session_id, None)


async def start_game(m: Message, game_name: str):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("الألعاب تعمل داخل المجموعات.")
        return
    if not await is_feature_enabled(m.chat.id, "games_enabled"):
        await m.answer("الألعاب متوقفة في هذه المجموعة.")
        return
    canonical = GAME_ALIASES.get(game_name, game_name)
    if not GAME_PACK.get(canonical):
        await m.answer("هذه اللعبة لم تُفعّل في حزمة الألعاب الحالية.")
        return
    created = await _create_session(m.chat.id, m.from_user.id, canonical)
    if isinstance(created, str):
        await m.answer(created)
        return
    session_id, text, markup, duration = created
    try:
        sent = await m.answer(text, reply_markup=markup)
    except TelegramAPIError:
        # Do not leave a hidden active session if Telegram rejected the prompt.
        await _cancel_session(session_id)
        logger.exception("Telegram rejected game prompt for session %s", session_id)
        return
    await _bind_message(session_id, getattr(sent, "message_id", None))
    _schedule_timeout(getattr(m, "bot", None), session_id, duration)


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
    await m.answer(f"🎮 <b>ألعاب زينا</b>\n{html.escape(names)}\n<b>اختصارات:</b> {html.escape(aliases)}\nالجائزة: {REWARD_POINTS} نقاط لكل فائز.\nلعبة <b>عامة/سؤال/س</b> تستخدم أربعة أزرار — لكل عضو محاولة وحدة وأول إجابة صحيحة تفوز، وكل واحد يقدر يطلب سؤاله بنفس الوقت. <b>اكس او</b>: لوحات 3×3 و5×6 و6×8. لعبة مستقلة: <b>سؤال ذكاء</b> — سؤال مولد بأزرار، وأول إجابة تحسمه.")


@router.message(F.text.regexp(
    r"^\.(لغز|حزورة|رياضيات|عواصم|أعلام|إنجليزي|ايموجي|إيموجي|دين|عامة|أسئلة|سؤال|خمن|معاني|كلمات|حروف|المختلف|العكس|أمثلة|الأسرع|ترتيب|تفكيك|كتابة|اسألني|بات)$"
))
async def game_start_command(m: Message):
    name = m.text.strip()[1:]
    if name == "ايموجي":
        name = "إيموجي"
    await start_game(m, name)


@router.message(F.text.regexp(r"^\.?س$"))
async def short_question_command(m: Message):
    """«س» لحالها = لعبة سؤال (عامة)."""
    await start_game(m, "سؤال")


@router.message(ActiveGameFilter())
async def game_answer_handler(m: Message):
    now = time.time()
    reply = getattr(m, "reply_to_message", None)
    replied_id = getattr(reply, "message_id", None) if reply else None
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        cur = await db.execute(
            "SELECT * FROM game_sessions WHERE chat_id=? AND status='active' AND expires_at>? "
            "AND options_json='[]' ORDER BY id",
            (m.chat.id, now),
        )
        matching = [row for row in await cur.fetchall() if is_correct_answer(m.text, row["answer"])]
        if not matching:
            await db.rollback()
            return
        # لو رد على سؤال معيّن نحسبه له، وإلا أقدم سؤال جوابه هذا
        session = next((row for row in matching if replied_id and row["message_id"] == replied_id), matching[0])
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
    timer = _game_timers.pop(session["id"], None)
    if timer and not timer.done():
        timer.cancel()
    await m.reply(
        f"🎉 إجابة صحيحة! الفائز: {_mention(m.from_user.id, m.from_user.full_name)}\n"
        f"أضيف إلى رصيدك {int(session['reward'])} نقاط في بنك زينا.",
        reply_markup=game_replay_keyboard(session["id"]),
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
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "SELECT chat_id,message_id,game_name,question,answer,options_json,status,reward,expires_at "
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
            outcome = "expired"
        else:
            try:
                options = json.loads(session["options_json"] or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                options = []
            if not isinstance(options, list) or not 0 <= option_id < len(options):
                await db.rollback()
                await query.answer("الخيار المحدد غير صالح.", show_alert=True)
                return
            # مثل مسابقة الأسئلة: لكل عضو محاولة وحدة، وأول إجابة صحيحة تفوز
            attempt = await db.execute(
                "INSERT OR IGNORE INTO game_attempts(session_id,user_id,answered_at) VALUES(?,?,?)",
                (session_id, query.from_user.id, now),
            )
            if attempt.rowcount != 1:
                await db.rollback()
                await query.answer("جاوبت على هذا السؤال قبل — لكل عضو محاولة وحدة 🙂", show_alert=True)
                return
            correct = is_correct_answer(str(options[option_id]), session["answer"])
            if correct:
                cursor = await db.execute(
                    "UPDATE game_sessions SET status='completed',winner_id=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE id=? AND status='active'",
                    (query.from_user.id, session_id),
                )
                if cursor.rowcount != 1:
                    await db.rollback()
                    await query.answer("سبق أن حُسمت هذه اللعبة.", show_alert=True)
                    return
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

    header = _game_header(session["game_name"], session["question"])
    answer = html.escape(str(session["answer"]).split("|")[0])
    if outcome == "expired":
        try:
            await query.message.edit_text(
                f"{header}\n\n⌛ انتهى الوقت.\n✅ الإجابة الصحيحة: <b>{answer}</b>",
                reply_markup=game_replay_keyboard(session_id))
        except TelegramAPIError:
            logger.info("Could not mark expired button game %s", session_id)
        await query.answer("انتهى وقت اللعبة.", show_alert=True)
        return
    if outcome == "wrong":
        await query.answer(f"❌ {WRONG_GENERAL_GAME_TEXT}", show_alert=True)
        return
    if outcome == "correct":
        timer = _game_timers.pop(session_id, None)
        if timer and not timer.done():
            timer.cancel()
        try:
            await query.message.edit_text(
                f"{header}\n\n✅ الإجابة: <b>{answer}</b>\n"
                f"🏆 الفائز: {_mention(query.from_user.id, query.from_user.full_name)} "
                f"(+{int(session['reward'])} نقاط)",
                reply_markup=game_replay_keyboard(session_id),
            )
        except TelegramAPIError:
            logger.exception("Could not edit resolved button game %s", session_id)
        await query.answer("✅ إجابة صحيحة!")


@router.callback_query(F.data.startswith("gamere:"))
async def game_replay_button(query: CallbackQuery):
    """«🔁 العب مرة ثانية»: سؤال جديد من نفس اللعبة بنفس الرسالة."""
    try:
        old_id = int((query.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await query.answer("زر غير صالح.", show_alert=True)
        return
    message = query.message
    if not message or message.chat.type == "private" or not query.from_user or query.from_user.is_bot:
        await query.answer()
        return
    if not await is_feature_enabled(message.chat.id, "games_enabled"):
        await query.answer("الألعاب متوقفة في هذه المجموعة.", show_alert=True)
        return
    old = await one("SELECT chat_id,game_name FROM game_sessions WHERE id=?", (old_id,))
    if not old or old[0] != message.chat.id or old[1] not in GAME_PACK:
        await query.answer("هذه اللعبة غير موجودة.", show_alert=True)
        return
    lock = _replay_locks.setdefault((message.chat.id, message.message_id), asyncio.Lock())
    async with lock:
        busy = await one(
            "SELECT 1 FROM game_sessions WHERE chat_id=? AND message_id=? AND status='active' AND expires_at>?",
            (message.chat.id, message.message_id, time.time()))
        if busy:
            await query.answer("فيه سؤال شغال بهذي الرسالة 🙂", show_alert=True)
            return
        created = await _create_session(message.chat.id, query.from_user.id, old[1])
        if isinstance(created, str):
            await query.answer(created, show_alert=True)
            return
        session_id, text, markup, duration = created
        await _bind_message(session_id, message.message_id)
    try:
        await message.edit_text(text, reply_markup=markup)
    except TelegramAPIError:
        await _cancel_session(session_id)
        logger.info("Could not replay game in message %s", message.message_id, exc_info=True)
        await query.answer("ما قدرت أبدأ سؤال جديد، اكتب اسم اللعبة.", show_alert=True)
        return
    _schedule_timeout(getattr(query, "bot", None) or getattr(message, "bot", None), session_id, duration)
    await query.answer("🔁 سؤال جديد")


# Interactive two-player XO. No wagering or point stakes.
# ثلاث لوحات: 3×3 (تصف 3) و5×6 و6×8 (تصف 4). أكثر من لعبة بنفس القروب بنفس الوقت.
XO_WIN_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)
_xo_locks = {}
XO_SIZES = {"3": (3, 3), "5": (5, 6), "6": (6, 8)}     # زر ← (صفوف، أعمدة)
XO_MAX_OPEN = 12                                        # ألعاب مفتوحة بنفس القروب بالكثير


def xo_need(rows: int = 3, cols: int = 3) -> int:
    """كم علامة ورا بعض عشان يفوز: 3 باللوحة الصغيرة و4 بالكبيرة."""
    return 3 if rows * cols <= 9 else 4


@functools.lru_cache(maxsize=8)
def xo_lines(rows: int = 3, cols: int = 3) -> tuple[tuple[int, ...], ...]:
    if (rows, cols) == (3, 3):
        return XO_WIN_LINES
    need = xo_need(rows, cols)
    lines = []
    for r in range(rows):
        for c in range(cols):
            for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                end_r, end_c = r + dr * (need - 1), c + dc * (need - 1)
                if 0 <= end_r < rows and 0 <= end_c < cols:
                    lines.append(tuple((r + dr * k) * cols + (c + dc * k) for k in range(need)))
    return tuple(lines)


@functools.lru_cache(maxsize=8)
def _xo_cell_lines(rows: int, cols: int) -> tuple[tuple[tuple[int, ...], ...], ...]:
    cells: list[list[tuple[int, ...]]] = [[] for _ in range(rows * cols)]
    for line in xo_lines(rows, cols):
        for index in line:
            cells[index].append(line)
    return tuple(tuple(c) for c in cells)


def xo_winner(board: str, rows: int = 3, cols: int = 3):
    for line in xo_lines(rows, cols):
        first = board[line[0]]
        if first != "-" and all(board[i] == first for i in line):
            return first
    return None


def _xo_wins_at(board: str, index: int, symbol: str, rows: int, cols: int) -> bool:
    """لو حط symbol بالخانة index يفوز؟ (يفحص الخطوط اللي تمر فيها بس — أسرع)."""
    return any(all(i == index or board[i] == symbol for i in line) for line in _xo_cell_lines(rows, cols)[index])


def _xo_size(rows, cols) -> tuple[int, int]:
    rows, cols = int(rows or 0), int(cols or 0)
    return (rows, cols) if rows > 0 and cols > 0 else (3, 3)


# ── ضد الذكاء: اللاعب ❌ والبوت ⭕ ──
XO_AI = -1                 # قيمة player_o لما يكون الخصم البوت
XO_AI_MISTAKE = 0.3        # أحياناً يلعب حركة عادية بدل الأفضل عشان يقدر الإنسان يفوز
XO_AI_MISTAKE_BIG = 0.2    # باللوحات الكبيرة: أحياناً يختار من أحسن 3 بدل الأحسن
XO_STALE_SECONDS = 15 * 60  # لعبة ما بدأت أقدم من كذا تنلغى لما أحد يطلب لعبة جديدة
XO_STALE_ACTIVE_SECONDS = 60 * 60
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


_XO_ATTACK = (1, 12, 150, 2000, 30000)
_XO_DEFENSE = (1, 10, 120, 1600, 25000)


def _xo_scores(board: str, me: str, rows: int, cols: int) -> list[tuple[float, int]]:
    """تقييم كل خانة فاضية باللوحات الكبيرة: تبني خطوطك وتسد خطوط خصمك، والوسط أفضل شوي."""
    other = "X" if me == "O" else "O"
    center_r, center_c = (rows - 1) / 2, (cols - 1) / 2
    scored = []
    cell_lines = _xo_cell_lines(rows, cols)
    for i, cell in enumerate(board):
        if cell != "-":
            continue
        score = 0.0
        for line in cell_lines[i]:
            mine = sum(board[j] == me for j in line)
            theirs = sum(board[j] == other for j in line)
            if theirs == 0:
                score += _XO_ATTACK[mine]
            if mine == 0:
                score += _XO_DEFENSE[theirs]
        r, c = divmod(i, cols)
        score -= (abs(r - center_r) + abs(c - center_c)) * 0.5
        scored.append((score, i))
    return scored


def _xo_forced(board: str, me: str, rows: int, cols: int) -> tuple[int, str] | None:
    """فوز مباشر، وبعده سد على الخصم."""
    other = "X" if me == "O" else "O"
    free = [i for i, cell in enumerate(board) if cell == "-"]
    for symbol, reason in ((me, "win"), (other, "block")):
        for i in free:
            if _xo_wins_at(board, i, symbol, rows, cols):
                return i, reason
    return None


def xo_ai_move(board: str, me: str = "O", rng=None, rows: int = 3, cols: int = 3) -> int:
    """حركة البوت: يكسب لو يقدر، يسد لو الخصم بيكسب، وإلا الأفضل (مع غلطات أحياناً)."""
    rng = rng or _xo_rng
    other = "X" if me == "O" else "O"
    free = [i for i, cell in enumerate(board) if cell == "-"]
    forced = _xo_forced(board, me, rows, cols)
    if forced:
        return forced[0]
    if (rows, cols) == (3, 3):
        if rng.random() < XO_AI_MISTAKE:
            return rng.choice(free)
        scored = [(_xo_minimax(board[:i] + me + board[i + 1:], me, other), i) for i in free]
        best = max(score for score, _ in scored)
        return rng.choice([i for score, i in scored if score == best])
    scored = sorted(_xo_scores(board, me, rows, cols), reverse=True)
    if rng.random() < XO_AI_MISTAKE_BIG:
        return rng.choice(scored[:3])[1]
    best = scored[0][0]
    return rng.choice([i for score, i in scored if score >= best - 0.01])


def xo_hint(board: str, rows: int = 3, cols: int = 3, me: str = "X") -> tuple[int, str] | None:
    """أفضل خانة للاعب (للتلميح): (الخانة، السبب) — win / block / best."""
    free = [i for i, cell in enumerate(board) if cell == "-"]
    if not free:
        return None
    forced = _xo_forced(board, me, rows, cols)
    if forced:
        return forced
    if (rows, cols) == (3, 3):
        other = "O" if me == "X" else "X"
        scored = [(_xo_minimax(board[:i] + me + board[i + 1:], me, other), -abs(i - 4) if i != 4 else 1, i)
                  for i in free]
        return max(scored)[2], "best"
    return max(_xo_scores(board, me, rows, cols))[1], "best"


XO_HINT_REASONS = {
    "win": "💡 العب بالخانة المعلّمة 💡 وتفوز! 🏆",
    "block": "💡 العب بالخانة المعلّمة 💡 عشان تسد على زينا — لو ما سدّيت بتفوز عليك!",
    "best": "💡 الخانة المعلّمة 💡 هي أفضل حركة لك الحين.",
}


def xo_help_text(rows: int = 3, cols: int = 3) -> str:
    """شرح للمبتدئين (يطلع بنافذة — أقل من 200 حرف)."""
    if (rows, cols) == (3, 3):
        return ("❌⭕ كل لاعب يحط علامته بدوره بخانة فاضية. أول واحد يصف 3 علامات ورا بعض "
                "(أفقي أو عمودي أو مائل) يفوز. نصيحة: ابدأ بالوسط وسدّ على خصمك.")
    return ("❌⭕ نفس فكرة XO بس اللوحة أكبر: أول واحد يصف 4 علامات ورا بعض (أفقي أو عمودي أو مائل) يفوز. "
            "نصيحة: لو خصمك صف 3 سدّ عليه، وابنِ خطين مع بعض.")


def _xo_help_button(game_id: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(text="❓ طريقة اللعب", callback_data=f"xo:h:{game_id}")


def xo_keyboard(game_id: int, board: str, status: str, player_x, player_o, rows: int = 3, cols: int = 3,
                hint: int | None = None):
    if status == "waiting":
        if not rows:
            return InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=f"{r}×{c}", callback_data=f"xo:s:{game_id}:{key}")
                 for key, (r, c) in XO_SIZES.items()],
                [_xo_help_button(game_id)],
            ])
        if player_x is None:
            return InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="👥 ضد عضو من القروب", callback_data=f"xo:j:{game_id}")],
                [InlineKeyboardButton(text="🤖 ضد الذكاء", callback_data=f"xo:ai:{game_id}")],
                [_xo_help_button(game_id)],
            ])
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="انضمام كلاعب O", callback_data=f"xo:j:{game_id}")
        ]])
    if status not in ("active", "finished"):
        return None
    rows, cols = _xo_size(rows, cols)
    symbols = {"X": "❌", "O": "⭕", "-": "▫️"}
    keyboard = []
    for row in range(rows):
        buttons = []
        for col in range(cols):
            index = row * cols + col
            playable = status == "active" and board[index] == "-"
            text = "💡" if playable and index == hint else symbols.get(board[index], "▫️")
            buttons.append(InlineKeyboardButton(
                text=text,
                callback_data=f"xo:m:{game_id}:{index}" if playable else f"xo:n:{game_id}",
            ))
        keyboard.append(buttons)
    if status == "active":
        extra = [_xo_help_button(game_id)]
        if player_o == XO_AI:
            extra.append(InlineKeyboardButton(text="💡 تلميح", callback_data=f"xo:t:{game_id}"))
        keyboard.append(extra)
    else:
        keyboard.append([InlineKeyboardButton(text="🔁 العب مرة ثانية", callback_data=f"xo:r:{game_id}")])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def _xo_mention(uid, name, fallback):
    if uid == XO_AI:
        return "🤖 زينا"
    if not uid:
        return fallback
    return f'<a href="tg://user?id={uid}">{html.escape(name or "لاعب")}</a>'


def xo_message_text(game_id: int, board: str, status: str, player_x, player_o, turn_user_id=None,
                    rows: int = 3, cols: int = 3, name_x=None, name_o=None):
    size = f" ({rows}×{cols})" if rows else ""
    header = (
        f"🎮 <b>لعبة XO — زينا</b>{size}\n"
        f"❌ اللاعب X: {_xo_mention(player_x, name_x, 'بانتظار لاعب')}\n"
        f"⭕ اللاعب O: {_xo_mention(player_o, name_o, 'بانتظار لاعب')}\n"
    )
    if status == "waiting":
        if not rows:
            return header + "اختر حجم اللوحة:"
        rule = f"🎯 أول واحد يصف {xo_need(rows, cols)} علامات ورا بعض (أفقي أو عمودي أو مائل) يفوز.\n"
        return header + rule + ("اختر: ضد عضو من القروب أو ضد الذكاء." if player_x is None
                                else "بانتظار لاعب ثانٍ للانضمام.")
    rows, cols = _xo_size(rows, cols)
    winner = xo_winner(board, rows, cols)
    if winner:
        winner_id, winner_name = (player_x, name_x) if winner == "X" else (player_o, name_o)
        return header + f"🏆 انتهت اللعبة! الفائز: {_xo_mention(winner_id, winner_name, winner)}"
    if "-" not in board:
        return header + "🤝 تعادل! انتهت اللعبة."
    if status != "active":
        return header + "انتهت اللعبة."
    rule = f"🎯 صف {xo_need(rows, cols)} علامات ورا بعض (أفقي/عمودي/مائل) وتفوز.\n"
    if turn_user_id == player_x:
        turn = f"❌ {_xo_mention(player_x, name_x, 'X')}"
    else:
        turn = f"⭕ {_xo_mention(player_o, name_o, 'O')}"
    return header + rule + f"الدور الآن على: {turn}"


XO_COMMAND_PATTERN = re.compile(r"^\.?اكس\s+او$", re.IGNORECASE)
_XO_COLUMNS = "message_id,board,status,player_x,player_o,turn_user_id,rows,cols,name_x,name_o,created_by"


def _full_name(user) -> str:
    return (getattr(user, "full_name", None) or getattr(user, "first_name", None) or "لاعب")[:64]


@router.message(F.text.regexp(XO_COMMAND_PATTERN))
async def start_xo_game(message: Message):
    if message.chat.type == "private":
        await message.reply("لعبة XO متاحة داخل المجموعات.")
        return
    uid = message.from_user.id if getattr(message, "from_user", None) else None
    lock = _xo_locks.setdefault(message.chat.id, asyncio.Lock())
    async with lock:
        # المتروكة: ما بدأت من 15 دقيقة، أو شغالة من ساعة بدون ما تخلص
        await execute(
            "UPDATE xo_games SET status='cancelled' WHERE chat_id=? AND ("
            "(status='waiting' AND created_at <= datetime('now', ?)) OR "
            "(status='active' AND created_at <= datetime('now', ?)))",
            (message.chat.id, f"-{XO_STALE_SECONDS} seconds", f"-{XO_STALE_ACTIVE_SECONDS} seconds"),
        )
        if uid is not None:                 # لعبته اللي ما بدأت تنلغى وتبدأ وحدة جديدة
            old = await one(
                "SELECT id,message_id FROM xo_games WHERE chat_id=? AND created_by=? AND status='waiting' "
                "ORDER BY id DESC LIMIT 1", (message.chat.id, uid))
            if old:
                await execute("UPDATE xo_games SET status='cancelled' WHERE id=?", (old[0],))
                bot = getattr(message, "bot", None)
                if bot is not None and old[1]:
                    try:
                        await bot.edit_message_text("🎮 انلغت هذي اللعبة — بدأت لعبة جديدة.",
                                                    chat_id=message.chat.id, message_id=old[1])
                    except Exception:  # noqa: BLE001
                        pass
        count = await one("SELECT COUNT(*) FROM xo_games WHERE chat_id=? AND status IN ('waiting','active')",
                          (message.chat.id,))
        if count and count[0] >= XO_MAX_OPEN:
            await message.reply(f"فيه {count[0]} ألعاب XO شغالة الحين. انتظروا وحدة تخلص وجربوا.")
            return
        cur = await execute(
            "INSERT INTO xo_games(chat_id,message_id,board,status,rows,cols,created_by) "
            "VALUES(?,0,'','waiting',0,0,?)",
            (message.chat.id, uid),
        )
        game_id = cur.lastrowid
    sent = await message.answer(
        xo_message_text(game_id, "", "waiting", None, None, rows=0, cols=0),
        reply_markup=xo_keyboard(game_id, "", "waiting", None, None, rows=0, cols=0),
    )
    await execute("UPDATE xo_games SET message_id=? WHERE id=?", (sent.message_id, game_id))


async def _xo_edit(query, game_id, board, status, player_x, player_o, turn, rows, cols, name_x, name_o, hint=None):
    try:
        await query.message.edit_text(
            xo_message_text(game_id, board, status, player_x, player_o, turn, rows, cols, name_x, name_o),
            reply_markup=xo_keyboard(game_id, board, status, player_x, player_o, rows, cols, hint),
        )
    except TelegramAPIError as exc:
        if "not modified" not in str(exc).lower():
            raise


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
        row = await one(f"SELECT chat_id,{_XO_COLUMNS} FROM xo_games WHERE id=?", (game_id,))
        if not row or row[0] != query.message.chat.id or row[1] != query.message.message_id:
            await query.answer("هذه اللعبة غير موجودة أو انتهت.", show_alert=True)
            return
        (_chat_id, _message_id, board, status, player_x, player_o, turn_user_id,
         rows, cols, name_x, name_o, created_by) = row
        uid = query.from_user.id
        action = parts[1]
        if action == "n":
            await query.answer()
            return
        if action == "h":
            await query.answer(xo_help_text(*_xo_size(rows, cols)), show_alert=True)
            return
        if action in ("ai", "j") and status == "waiting" and not rows:
            await query.answer("اختر حجم اللوحة أول.", show_alert=True)
            return
        if action in ("s", "ai") or (action == "j" and player_x is None):
            if created_by is not None and uid != created_by:   # صاحب اللعبة يختار الحجم والنوع
                await query.answer("هذي لعبة غيرك 🙂 اكتب «اكس او» وابدأ لعبتك.", show_alert=True)
                return
        if action == "s":
            size = XO_SIZES.get(parts[3] if len(parts) > 3 else "")
            if status != "waiting" or rows or not size:
                await query.answer("اللعبة بدأت بالفعل أو انتهت.", show_alert=True)
                return
            rows, cols = size
            board = "-" * (rows * cols)
            await execute("UPDATE xo_games SET rows=?,cols=?,board=? WHERE id=? AND status='waiting'",
                          (rows, cols, board, game_id))
            await _xo_edit(query, game_id, board, status, player_x, player_o, turn_user_id, rows, cols, name_x, name_o)
            await query.answer(f"اللوحة {rows}×{cols}")
            return
        rows, cols = _xo_size(rows, cols)
        if len(board) != rows * cols:
            board = "-" * (rows * cols)
        if action == "ai":
            if status != "waiting" or player_x is not None:
                await query.answer("اللعبة بدأت بالفعل أو انتهت.", show_alert=True)
                return
            player_x, player_o, status, turn_user_id = uid, XO_AI, "active", uid
            name_x = _full_name(query.from_user)
            await execute(
                "UPDATE xo_games SET player_x=?,player_o=?,status=?,turn_user_id=?,name_x=?,board=? "
                "WHERE id=? AND status='waiting'",
                (player_x, player_o, status, turn_user_id, name_x, board, game_id),
            )
            await _xo_edit(query, game_id, board, status, player_x, player_o, turn_user_id, rows, cols, name_x, name_o)
            await query.answer("أنت ❌ والذكاء ⭕ — دورك. تقدر تضغط «💡 تلميح» لو احترت.")
            return
        if action == "j":
            if status != "waiting":
                await query.answer("اللعبة بدأت بالفعل أو انتهت.", show_alert=True)
                return
            if player_x is None:
                player_x, name_x = uid, _full_name(query.from_user)
            elif uid == player_x:
                await query.answer("انتظر لاعباً آخر لينضم كلاعب O.", show_alert=True)
                return
            elif player_o is None:
                player_o, name_o = uid, _full_name(query.from_user)
                status = "active"
                turn_user_id = player_x
            else:
                await query.answer("اكتمل عدد اللاعبين.", show_alert=True)
                return
            await execute(
                "UPDATE xo_games SET player_x=?,player_o=?,status=?,turn_user_id=?,name_x=?,name_o=?,board=? "
                "WHERE id=?",
                (player_x, player_o, status, turn_user_id, name_x, name_o, board, game_id),
            )
            await _xo_edit(query, game_id, board, status, player_x, player_o, turn_user_id, rows, cols, name_x, name_o)
            await query.answer("تم الانضمام كلاعب X." if uid == player_x else "تم الانضمام كلاعب O.")
            return
        if action == "t":
            if status != "active" or player_o != XO_AI or uid != player_x:
                await query.answer("التلميح للاعب ضد الذكاء بس.", show_alert=True)
                return
            if uid != turn_user_id:
                await query.answer("انتظر دورك.", show_alert=True)
                return
            hint = xo_hint(board, rows, cols, "X")
            if hint is None:
                await query.answer()
                return
            await _xo_edit(query, game_id, board, status, player_x, player_o, turn_user_id, rows, cols,
                           name_x, name_o, hint=hint[0])
            await query.answer(XO_HINT_REASONS[hint[1]], show_alert=True)
            return
        if action == "r":
            if status != "finished":
                await query.answer("اللعبة ما خلصت.", show_alert=True)
                return
            if uid not in (player_x, player_o):
                await query.answer("الإعادة للاعبين نفسهم 🙂 اكتب «اكس او» وابدأ لعبتك.", show_alert=True)
                return
            if player_o != XO_AI:                 # ضد عضو: يتبادلون عشان الثاني يبدأ
                player_x, player_o, name_x, name_o = player_o, player_x, name_o, name_x
            board, status, turn_user_id = "-" * (rows * cols), "active", player_x
            await execute(
                "UPDATE xo_games SET board=?,status=?,player_x=?,player_o=?,name_x=?,name_o=?,turn_user_id=?,"
                "created_at=CURRENT_TIMESTAMP WHERE id=? AND status='finished'",
                (board, status, player_x, player_o, name_x, name_o, turn_user_id, game_id),
            )
            await _xo_edit(query, game_id, board, status, player_x, player_o, turn_user_id, rows, cols, name_x, name_o)
            await query.answer("🔁 بدأت جولة جديدة")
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
            if not 0 <= index < rows * cols or board[index] != "-":
                await query.answer("هذه الخانة محجوزة.", show_alert=True)
                return
            symbol = "X" if uid == player_x else "O"
            board = board[:index] + symbol + board[index + 1:]
            winner = xo_winner(board, rows, cols)
            if winner or "-" not in board:
                status = "finished"
                turn_user_id = None
            else:
                turn_user_id = player_o if uid == player_x else player_x
            if status == "active" and player_o == XO_AI:  # دور الذكاء على طول
                ai_index = xo_ai_move(board, "O", rows=rows, cols=cols)
                board = board[:ai_index] + "O" + board[ai_index + 1:]
                winner = xo_winner(board, rows, cols)
                if winner or "-" not in board:
                    status = "finished"
                    turn_user_id = None
                else:
                    turn_user_id = player_x
            await execute(
                "UPDATE xo_games SET board=?,status=?,turn_user_id=? WHERE id=? AND status='active' AND turn_user_id=?",
                (board, status, turn_user_id, game_id, uid),
            )
            await _xo_edit(query, game_id, board, status, player_x, player_o, turn_user_id, rows, cols, name_x, name_o)
            if winner == "O" and player_o == XO_AI:
                await query.answer("🤖 فاز الذكاء!")
            elif winner:
                await query.answer("فوز! 🏆")
            elif status == "finished":
                await query.answer("🤝 تعادل!")
            else:
                await query.answer("تم تسجيل حركتك.")
            return
        await query.answer()
