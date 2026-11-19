import html
import random
import re
import time
import aiosqlite
from aiogram import Router, F
from aiogram.filters import BaseFilter
from aiogram.types import Message
from zina.config import DB_PATH
from zina.bank import apply_points_in_transaction

router = Router()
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
    "عامة": [
        ("ما أكبر كوكب في المجموعة الشمسية؟", "المشتري"),
        ("كم عدد قارات العالم؟", "سبع"),
        ("ما الغاز الذي تحتاجه النباتات في البناء الضوئي؟", "ثاني أكسيد الكربون"),
    ],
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

GAME_ALIASES = {
    "حزورة": "لغز",
    "أسئلة": "عامة",
    "سؤال": "عامة",
    "خمن": "إيموجي",
    "معاني": "إنجليزي",
    "اسألني": "عامة",
    "بات": "الأسرع",
}


def format_game_prompt(game_name: str, question: str, reward: int, duration_label: str) -> str:
    return (f"🎮 <b>لعبة {html.escape(game_name)}</b>\n{html.escape(question)}\n"
            f"🏆 الجائزة: {reward} نقاط\n⏳ الوقت: {duration_label}\nأرسل الإجابة برسالة عادية.")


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
        if message.from_user.is_bot or message.text.strip().startswith((".", "/", "!")):
            return False
        row = await _active_game(message.chat.id)
        return row is not None


async def _active_game(chat_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id FROM game_sessions WHERE chat_id=? AND status='active' "
            "AND expires_at>? ORDER BY id DESC LIMIT 1",
            (chat_id, time.time()),
        )
        return await cur.fetchone()


async def start_game(m: Message, game_name: str):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("الألعاب تعمل داخل المجموعات.")
        return
    canonical = GAME_ALIASES.get(game_name, game_name)
    questions = GAME_PACK.get(canonical)
    if not questions:
        await m.answer("هذه اللعبة لم تُفعّل في حزمة الألعاب الحالية.")
        return
    question, answer = random.choice(questions)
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
            await db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (m.chat.id, canonical, question, answer, m.from_user.id,
                 REWARD_POINTS, now + duration),
            )
            await db.commit()
    except aiosqlite.IntegrityError:
        await m.answer("هناك لعبة نشطة حالياً في هذه المجموعة. أكملوا السؤال الحالي أولاً.")
        return
    await m.answer(format_game_prompt(canonical, question, REWARD_POINTS, duration_label))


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
    command = m.text.strip()
    prompt = random.choice(SAFE_ENTERTAINMENT[command])
    labels = {
        ".روليت": "🎡 نتيجة الروليت الترفيهي",
        ".أحكام": "⚖️ سؤال أحكام",
        ".عقاب": "🎯 عقاب خفيف وآمن",
        ".كت تويت": "🐦 تحدي كت تويت",
        ".زووم": "🔎 تحدي زووم",
    }
    await m.answer(f"<b>{labels[command]}</b>\\n{html.escape(prompt)}")


@router.message(F.text.in_({".الألعاب", ".العاب", ".قائمة الألعاب"}))
async def games_list_command(m: Message):
    names = "، ".join(GAME_PACK.keys())
    aliases = "، ".join(f"{alias} ← {target}" for alias, target in GAME_ALIASES.items())
    await m.answer(f"🎮 <b>ألعاب زينا</b>\n{html.escape(names)}\n<b>اختصارات:</b> {html.escape(aliases)}\nالجائزة: {REWARD_POINTS} نقاط لكل فائز.")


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
