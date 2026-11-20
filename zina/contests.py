import asyncio
import html
import json
import logging
import os
import random
import re
import time

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, BaseFilter
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramAPIError
from groq import AsyncGroq

from zina.db import one, all_rows, execute
from zina.roles import power, ROLE_POWER, is_group_creator

router = Router(name="contests")
log = logging.getLogger(__name__)
_question_tasks: dict[tuple[int, int], asyncio.Task] = {}
_session_locks: dict[int, asyncio.Lock] = {}


def _session_lock(session_id: int) -> asyncio.Lock:
    return _session_locks.setdefault(session_id, asyncio.Lock())
_ai_key = os.getenv("GROQ_API_KEY", "").strip()
_ai = AsyncGroq(api_key=_ai_key) if _ai_key else None
_ai_model = os.getenv("AI_MODEL", "openai/gpt-oss-20b")
CONTEST_START_PATTERN = r"^/start\s+contest_"
LETTERS = ("أ", "ب", "ج", "د")
DURATIONS = (0, 5, 10, 15, 20, 30, 45, 60)
CATEGORIES = ("دينية", "ثقافية", "رياضيات", "علوم", "تاريخ", "جغرافيا", "ألغاز وذكاء", "رياضة", "تقنية", "معلومات عامة", "منوعات")
LEVELS = ("سهل", "متوسط", "صعب")


class PrivateWizardFilter(BaseFilter):
    async def __call__(self, message: Message):
        if message.chat.type != "private" or not message.from_user:
            return False
        # Do not swallow bot commands or non-text updates while a wizard is waiting.
        if not message.text or message.text.strip().startswith(("/", ".")):
            return False
        row = await _private_draft(message.from_user.id)
        return bool(row and row[5] in ("question", "options", "delete_number"))


class NumericContestFilter(BaseFilter):
    async def __call__(self, message: Message):
        if message.chat.type == "private" or not message.from_user or message.from_user.is_bot:
            return False
        row = await one("SELECT d.answer_mode FROM contest_sessions s JOIN contest_drafts d ON d.id=s.draft_id WHERE s.chat_id=? AND s.status='active' ORDER BY s.id DESC LIMIT 1", (message.chat.id,))
        return bool(row and row[0] == "number")


class ContestNoiseFilter(BaseFilter):
    async def __call__(self, message: Message):
        if message.chat.type == "private" or not message.from_user or message.from_user.is_bot:
            return False

        text = message.text or ""
        # Never delete bot commands or the explicit delegation command.
        if text.strip().startswith(("/", ".")) or text.strip() == "توكيل":
            return False

        row = await one(
            "SELECT s.draft_id,d.mute_noise,d.answer_mode,s.current_no "
            "FROM contest_sessions s JOIN contest_drafts d ON d.id=s.draft_id "
            "WHERE s.chat_id=? AND s.status='active' ORDER BY s.id DESC LIMIT 1",
            (message.chat.id,)
        )
        if not row or not row[1]:
            return False
        if row[2] == "number" and re.fullmatch(r"\s*[1-4]\s*", text):
            return False
        return True


async def init_contests_db():
    await execute("""CREATE TABLE IF NOT EXISTS contest_drafts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, creator_id INTEGER NOT NULL,
        mode TEXT NOT NULL, answer_mode TEXT, state TEXT NOT NULL DEFAULT 'answer_mode',
        pending_json TEXT, duration INTEGER NOT NULL DEFAULT 0, mute_noise INTEGER NOT NULL DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")
    await execute("""CREATE TABLE IF NOT EXISTS contest_questions(
        id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id INTEGER NOT NULL, question_no INTEGER NOT NULL,
        question TEXT NOT NULL, options_json TEXT NOT NULL, correct_index INTEGER NOT NULL,
        sent INTEGER NOT NULL DEFAULT 0, UNIQUE(draft_id,question_no))""")
    await execute("""CREATE TABLE IF NOT EXISTS contest_sessions(
        id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id INTEGER NOT NULL UNIQUE, chat_id INTEGER NOT NULL,
        creator_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'active', current_no INTEGER NOT NULL DEFAULT 0,
        intro_message_id INTEGER, question_message_id INTEGER, started_at REAL, ended_at REAL)""")
    await execute("""CREATE TABLE IF NOT EXISTS contest_scores(
        session_id INTEGER NOT NULL, user_id INTEGER NOT NULL, username TEXT, display_name TEXT,
        points INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(session_id,user_id))""")
    await execute("""CREATE TABLE IF NOT EXISTS contest_winners(
        session_id INTEGER NOT NULL, question_no INTEGER NOT NULL, user_id INTEGER NOT NULL,
        display_name TEXT, answered_at REAL NOT NULL, PRIMARY KEY(session_id,question_no))""")
    await execute("CREATE INDEX IF NOT EXISTS idx_contest_questions_draft ON contest_questions(draft_id,question_no)")
    await execute("CREATE TABLE IF NOT EXISTS contest_question_orders(session_id INTEGER NOT NULL, question_no INTEGER NOT NULL, order_json TEXT NOT NULL, PRIMARY KEY(session_id,question_no))")
    await execute("""CREATE TABLE IF NOT EXISTS contest_delegations(
        session_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        granted_by INTEGER NOT NULL,
        granted_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(session_id,user_id)
    )""")


def normalize_question(text: str) -> str:
    return " ".join((text or "").casefold().split())


def map_numeric_answer(number: int, order: list[int]) -> int | None:
    """Translate the displayed 1–4 choice into the original stored option index."""
    if not 1 <= number <= 4 or len(order) != 4 or set(order) != set(range(4)):
        return None
    index = order[number - 1]
    return index if index in range(4) else None


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _group_setup_keyboard(bot_username, chat_id):
    return _kb([
        [InlineKeyboardButton(text="📝 وضع أسئلة", url=f"https://t.me/{bot_username}?start=contest_manual_{chat_id}")],
        [InlineKeyboardButton(text="🤖 أسئلة بالذكاء الاصطناعي", url=f"https://t.me/{bot_username}?start=contest_ai_{chat_id}")]
    ])


def _append_keyboard(draft_id):
    return _kb([
        [InlineKeyboardButton(text="➕ إضافة سؤال",callback_data=f"ct:appendquestion:{draft_id}")],
        [InlineKeyboardButton(text="↩️ العودة للمسابقة",callback_data=f"ct:appenddone:{draft_id}")]
    ])


def _draft_keyboard(draft_id, count):
    return _kb([
        [InlineKeyboardButton(text="➕ إضافة سؤال", callback_data=f"ct:add:{draft_id}")],
        [InlineKeyboardButton(text="🗑 حذف سؤال برقم", callback_data=f"ct:del:{draft_id}")],
        [InlineKeyboardButton(text="⚙️ مدة الإجابة", callback_data=f"ct:duration:{draft_id}")],
        [InlineKeyboardButton(text="🧹 كتم الكل (تنظيف الرسائل)", callback_data=f"ct:mute:{draft_id}")],
        [InlineKeyboardButton(text=f"🚀 بدء المسابقة ({count} سؤال)", callback_data=f"ct:launch:{draft_id}")]
    ])


async def _draft(draft_id):
    return await one("SELECT id,chat_id,creator_id,mode,answer_mode,state,pending_json,duration,mute_noise FROM contest_drafts WHERE id=?", (draft_id,))


async def _can_control(bot, chat_id, user_id):
    """Starting and advancing a contest requires Basic Owner or higher."""
    return can_start_contest_power(await power(bot, chat_id, user_id))


def can_start_contest_power(actor_power: int) -> bool:
    return actor_power >= ROLE_POWER["مالك اساسي"]


def can_stop_contest(is_group_owner: bool, is_contest_starter: bool, is_delegated: bool) -> bool:
    """Stop control is identity-based, never granted by a general rank threshold."""
    return bool(is_group_owner or is_contest_starter or is_delegated)


async def _can_stop(bot, session_id: int, user_id: int) -> bool:
    """Only the group creator, contest starter, or a delegated member can stop it."""
    session = await one(
        "SELECT chat_id,creator_id FROM contest_sessions "
        "WHERE id=? AND status IN ('active','paused','awaiting_more')",
        (session_id,)
    )
    if not session:
        return False
    chat_id, creator_id = session
    group_owner = await is_group_creator(bot, chat_id, user_id)
    delegated = await one(
        "SELECT 1 FROM contest_delegations WHERE session_id=? AND user_id=?",
        (session_id, user_id)
    )
    return can_stop_contest(group_owner, user_id == creator_id, bool(delegated))


async def _can_delegate_contest(bot, session_id: int, user_id: int) -> bool:
    """Only the group creator or the person who started this contest may delegate."""
    session = await one(
        "SELECT chat_id,creator_id FROM contest_sessions "
        "WHERE id=? AND status IN ('active','paused','awaiting_more')",
        (session_id,)
    )
    if not session:
        return False
    chat_id, creator_id = session
    return user_id == creator_id or await is_group_creator(bot, chat_id, user_id)


async def _private_draft(user_id):
    return await one("SELECT id,chat_id,creator_id,mode,answer_mode,state,pending_json,duration,mute_noise FROM contest_drafts WHERE creator_id=? AND state NOT IN ('launched','cancelled') ORDER BY id DESC LIMIT 1", (user_id,))


async def _ask_question(message, draft_id):
    await execute("UPDATE contest_drafts SET state='question',pending_json=NULL WHERE id=?", (draft_id,))
    await message.answer("✍️ أرسل نص السؤال التالي الآن.")


@router.message(Command("contests"))
@router.message(F.text == "المسابقات")
@router.message(F.text == ".المسابقات")
async def contests_entry(message: Message):
    if message.chat.type == "private":
        await message.answer("افتح قسم المسابقات من داخل المجموعة أولاً.")
        return
    me = await message.bot.get_me()
    await message.answer(
        "🏆 <b>المسابقات</b>\nاختر طريقة إعداد المسابقة:",
        reply_markup=_group_setup_keyboard(me.username, message.chat.id)
    )


@router.message(CommandStart(deep_link=True), F.text.regexp(CONTEST_START_PATTERN))
async def contest_deep_start(message: Message, command: CommandStart):
    payload = (command.args or "").strip()
    match = re.fullmatch(r"contest_(manual|ai)_(-?\d+)", payload)
    more = re.fullmatch(r"contest_more_(\d+)", payload)
    if not match and not more:
        return
    if message.chat.type != "private" or not message.from_user:
        return
    if more:
        session_id = int(more.group(1))
        session = await one("SELECT draft_id,chat_id,current_no FROM contest_sessions WHERE id=? AND status='awaiting_more'", (session_id,))
        if not session or not await _can_control(message.bot, session[1], message.from_user.id):
            await message.answer("لا يمكن تعديل هذه المسابقة أو أنها لم تعد تنتظر أسئلة إضافية.")
            return
        await execute("UPDATE contest_drafts SET state='ready' WHERE id=?", (session[0],))
        await message.answer("📝 أرسل أسئلة إضافية لهذه المسابقة، ثم اضغط «العودة للمسابقة».",
            reply_markup=_append_keyboard(session[0]))
        return
    mode, chat_raw = match.groups()
    chat_id = int(chat_raw)
    if not await _can_control(message.bot, chat_id, message.from_user.id):
        await message.answer("⛔ إعداد المسابقات متاح للمالك الأساسي والرتب الأعلى في المجموعة.")
        return
    active = await one("SELECT id FROM contest_sessions WHERE chat_id=? AND status IN ('active','paused','awaiting_more')", (chat_id,))
    if active:
        await message.answer("هناك مسابقة قائمة في هذه المجموعة. أنهِها أولاً قبل إعداد مسابقة جديدة.")
        return
    await execute(
        "INSERT INTO contest_drafts(chat_id,creator_id,mode,state) VALUES(?,?,?,'answer_mode')",
        (chat_id, message.from_user.id, mode)
    )
    row = await one("SELECT last_insert_rowid()")
    draft_id = row[0]
    if mode == "manual":
        await message.answer(
            "📝 <b>إعداد مسابقة جديدة</b>\nاختر طريقة استقبال الإجابات:",
            reply_markup=_kb([
                [InlineKeyboardButton(text="🔢 إرسال رقم الإجابة", callback_data=f"ct:mode:number:{draft_id}")],
                [InlineKeyboardButton(text="🔘 الضغط على الأزرار", callback_data=f"ct:mode:buttons:{draft_id}")]
            ])
        )
    else:
        await message.answer("🤖 اختر مجال الأسئلة:", reply_markup=_kb([
            [InlineKeyboardButton(text=name, callback_data=f"ct:cat:{i}:{draft_id}")]
            for i, name in enumerate(CATEGORIES)
        ]))


@router.callback_query(F.data.startswith("ct:"))
async def contest_callbacks(q: CallbackQuery):
    parts = q.data.split(":")
    action = parts[1]
    user_id = q.from_user.id

    if action == "correct":
        index=int(parts[2]); draft_id=int(parts[3]); d=await _draft(draft_id)
        if not d or d[2]!=user_id or d[5]!="correct":
            await q.answer("انتهت خطوة اختيار الإجابة.",show_alert=True); return
        pending=json.loads(d[6] or "{}")
        count=await one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?",(draft_id,))
        number=count[0]+1
        await execute("INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) VALUES(?,?,?,?,?)",
            (draft_id,number,pending["question"],json.dumps(pending["options"],ensure_ascii=False),index))
        await execute("UPDATE contest_drafts SET state='ready',pending_json=NULL WHERE id=?",(draft_id,))
        await q.message.edit_text(f"✅ تم حفظ السؤال رقم {number}.\nيمكنك إضافة أسئلة أخرى أو حذف سؤال أو ضبط مدة الإجابة.")
        session=await one("SELECT id FROM contest_sessions WHERE draft_id=? AND status='awaiting_more'",(draft_id,))
        if session:
            await q.message.answer("تم حفظ السؤال الإضافي.",reply_markup=_append_keyboard(draft_id))
        else:
            await q.message.answer("إدارة المسابقة:",reply_markup=_draft_keyboard(draft_id,number))
        await q.answer("تم حفظ الإجابة الصحيحة."); return

    if action == "finish":
        session_id=int(parts[2])
        s=await one("SELECT status FROM contest_sessions WHERE id=?",(session_id,))
        if not s or not await _can_stop(q.bot,session_id,user_id):
            await q.answer("إنهاء المسابقة متاح لمالك المجموعة أو بادئ المسابقة أو من وكّله.",show_alert=True); return
        if not can_transition_contest(s[0], "finish"):
            await q.answer("هذه المسابقة منتهية بالفعل.",show_alert=True); return
        finished=await _finish_contest(q.bot,session_id)
        await q.answer("تم إنهاء المسابقة." if finished else "المسابقة منتهية بالفعل.",show_alert=not finished)
        return

    if action == "appendquestion":
        draft_id=int(parts[2]); d=await _draft(draft_id)
        if not d or d[2]!=user_id:
            await q.answer("هذه المسودة ليست لك.",show_alert=True); return
        await _ask_question(q.message,draft_id); await q.answer(); return

    if action == "appenddone":
        draft_id=int(parts[2]); d=await _draft(draft_id)
        if not d or d[2]!=user_id:
            await q.answer("هذه المسودة ليست لك.",show_alert=True); return
        session=await one("SELECT id,chat_id,intro_message_id,current_no FROM contest_sessions WHERE draft_id=? AND status='awaiting_more'",(draft_id,))
        if not session or not await _can_control(q.bot,session[1],user_id):
            await q.answer("لا توجد مسابقة تنتظر استكمال الأسئلة.",show_alert=True); return
        total=await one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?",(draft_id,))
        if total[0] <= session[3]:
            await q.answer("أضف سؤالاً واحداً على الأقل قبل العودة للمسابقة.",show_alert=True); return
        await execute("UPDATE contest_drafts SET state='launched' WHERE id=?",(draft_id,))
        await execute("UPDATE contest_sessions SET status='active' WHERE id=?",(session[0],))
        await q.bot.edit_message_reply_markup(session[1],session[2],reply_markup=_session_keyboard(session[0],"active"))
        await q.message.answer("✅ تمت إضافة الأسئلة. عد إلى رسالة المسابقة المثبتة واضغط إرسال السؤال التالي.")
        await q.answer(); return

    if action == "answer":
        session_id=int(parts[2]); qno=int(parts[3]); option=int(parts[4])
        await _record_answer(q,session_id,qno,option)
        return

    if action in ("mode", "cat", "level", "count"):
        draft_id = int(parts[-1])
        d = await _draft(draft_id)
        if not d or d[2] != user_id:
            await q.answer("هذه المسودة ليست لك.", show_alert=True); return
        if action == "mode":
            mode = parts[2]
            await execute("UPDATE contest_drafts SET answer_mode=?,state='question' WHERE id=?", (mode,draft_id))
            await q.message.edit_text("✍️ أرسل نص السؤال الأول.")
        elif action == "cat":
            category = CATEGORIES[int(parts[2])]
            await execute("UPDATE contest_drafts SET pending_json=?,state='ai_level' WHERE id=?", (json.dumps({"category":category},ensure_ascii=False),draft_id))
            await q.message.edit_text("اختر مستوى الأسئلة:", reply_markup=_kb([
                [InlineKeyboardButton(text=level,callback_data=f"ct:level:{i}:{draft_id}")] for i,level in enumerate(LEVELS)
            ]))
        elif action == "level":
            pending=json.loads(d[6] or "{}"); pending["level"]=LEVELS[int(parts[2])]
            await execute("UPDATE contest_drafts SET pending_json=?,state='ai_count' WHERE id=?", (json.dumps(pending,ensure_ascii=False),draft_id))
            await q.message.edit_text("كم سؤالاً تريد؟", reply_markup=_kb([
                [InlineKeyboardButton(text=str(n),callback_data=f"ct:count:{n}:{draft_id}")] for n in (5,10,15,20,30)
            ]))
        elif action == "count":
            pending=json.loads(d[6] or "{}"); pending["count"]=int(parts[2])
            await execute("UPDATE contest_drafts SET pending_json=?,state='ai_generate',answer_mode='buttons' WHERE id=?", (json.dumps(pending,ensure_ascii=False),draft_id))
            await q.message.edit_text("⏳ جارٍ إعداد الأسئلة بالذكاء الاصطناعي...")
            await _generate_ai_questions(q.message, draft_id, pending)
        await q.answer(); return

    if action in ("add","del","duration","mute","launch"):
        draft_id=int(parts[2]); d=await _draft(draft_id)
        if not d or d[2] != user_id:
            await q.answer("هذه المسودة ليست لك.",show_alert=True); return
        if action == "add":
            await _ask_question(q.message,draft_id)
        elif action == "del":
            await execute("UPDATE contest_drafts SET state='delete_number' WHERE id=?",(draft_id,))
            await q.message.answer("أرسل رقم السؤال الذي تريد حذفه.")
        elif action == "duration":
            await q.message.answer("اختر مدة استقبال الإجابة لكل سؤال:",reply_markup=_kb([
                [InlineKeyboardButton(text=("بدون مؤقت" if n==0 else f"{n} ثانية" if n<60 else "دقيقة"),callback_data=f"ct:setduration:{n}:{draft_id}")]
                for n in DURATIONS
            ]))
        elif action == "mute":
            enabled=0 if d[8] else 1
            await execute("UPDATE contest_drafts SET mute_noise=? WHERE id=?",(enabled,draft_id))
            await q.message.answer("🧹 تنظيف الرسائل أثناء السؤال: "+("مفعّل" if enabled else "متوقف")+
                "\nملاحظة: هذه الخاصية تحذف الرسائل غير الرقمية أثناء السؤال، ولا تستطيع تيليجرام منع المشرفين من الكتابة بالطريقة نفسها.")
            count=await one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?",(draft_id,))
            await q.message.answer("إدارة المسودة:",reply_markup=_draft_keyboard(draft_id,count[0]))
        elif action == "launch":
            count=await one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?",(draft_id,))
            if not count or count[0] < 1:
                await q.answer("أضف سؤالاً واحداً على الأقل.",show_alert=True); return
            if not await _can_control(q.bot,d[1],user_id):
                await q.answer("بدء المسابقة للمالك الأساسي والرتب الأعلى.",show_alert=True); return
            await execute("UPDATE contest_drafts SET state='launched' WHERE id=?",(draft_id,))
            await execute("INSERT INTO contest_sessions(draft_id,chat_id,creator_id,started_at) VALUES(?,?,?,?)",
                (draft_id,d[1],user_id,time.time()))
            session=await one("SELECT last_insert_rowid()")
            session_id=session[0]
            kb=_kb([[InlineKeyboardButton(text="🚀 إرسال السؤال الأول",callback_data=f"ct:next:{session_id}")],
                    [InlineKeyboardButton(text="⏸ إيقاف مؤقت",callback_data=f"ct:pause:{session_id}")],
                    [InlineKeyboardButton(text="🛑 إنهاء المسابقة",callback_data=f"ct:finish:{session_id}")]])
            try:
                intro=await q.bot.send_message(d[1],
                    "🏆 <b>انطلقت مسابقة زينا!</b>\n\n"
                    "استعدوا للتحدي! الأسئلة ستظهر واحداً تلو الآخر، وأول إجابة صحيحة تحصد نقطة السؤال.\n"
                    "اضغطوا زر الإجابة أو أرسلوا رقم الخيار حسب طريقة المسابقة.\n\n"
                    "📌 اضغط زر «إرسال السؤال الأول» عندما تكون المجموعة مستعدة.",
                    reply_markup=kb)
            except TelegramAPIError:
                await execute("UPDATE contest_sessions SET status='failed',ended_at=? WHERE id=?",
                    (time.time(),session_id))
                await execute("UPDATE contest_drafts SET state='ready' WHERE id=?",(draft_id,))
                log.exception("Could not publish contest announcement for session %s",session_id)
                await q.answer("تعذر نشر إعلان المسابقة. تحقق من صلاحيات البوت ثم حاول مجدداً.",show_alert=True)
                return
            pinned = True
            try:
                await q.bot.pin_chat_message(d[1], intro.message_id, disable_notification=True)
            except TelegramAPIError:
                pinned = False
                log.exception("Could not pin contest announcement in %s", d[1])
            await execute("UPDATE contest_sessions SET intro_message_id=? WHERE id=?",(intro.message_id,session_id))
            pin_note = "وتثبيتها" if pinned else "لكن تعذر تثبيتها؛ تحقق من صلاحية تثبيت الرسائل"
            await q.message.answer(f"✅ تم تجهيز المسابقة ونشر رسالة البداية {pin_note}. لن يظهر السؤال حتى تضغط زر الإرسال في الرسالة.")
        await q.answer(); return

    if action == "setduration":
        duration=int(parts[2]); draft_id=int(parts[3]); d=await _draft(draft_id)
        if not d or d[2]!=user_id: await q.answer("ليست مسودتك.",show_alert=True); return
        await execute("UPDATE contest_drafts SET duration=? WHERE id=?",(duration,draft_id))
        await q.message.edit_text("✅ تم حفظ مدة الإجابة: "+("بدون مؤقت" if duration==0 else f"{duration} ثانية"))
        await q.answer(); return

    if action in ("next","pause","resume"):
        session_id=int(parts[2])
        s=await one("SELECT id,draft_id,chat_id,creator_id,status,current_no,intro_message_id,question_message_id FROM contest_sessions WHERE id=?",(session_id,))
        if not s: await q.answer("المسابقة غير موجودة.",show_alert=True); return
        if action in ("pause", "resume"):
            if not await _can_stop(q.bot,session_id,user_id):
                await q.answer("التحكم بإيقاف واستكمال المسابقة متاح لمالك المجموعة أو بادئها أو من وكّله.",show_alert=True); return
        elif not await _can_control(q.bot,s[2],user_id):
            await q.answer("إرسال الأسئلة متاح للمالك الأساسي والرتب الأعلى.",show_alert=True); return
        if action in ("pause", "resume"):
            async with _session_lock(session_id):
                fresh=await one("SELECT status,current_no,draft_id FROM contest_sessions WHERE id=?",(session_id,))
                if not fresh or not can_transition_contest(fresh[0],action):
                    await q.answer("لا يمكن تنفيذ هذا الإجراء؛ حالة المسابقة تغيرت.",show_alert=True)
                    return
                if action=="pause":
                    await execute("UPDATE contest_sessions SET status='paused' WHERE id=? AND status='active'",(session_id,))
                    task=_question_tasks.pop((session_id,fresh[1]),None)
                    if task and not task.done():
                        task.cancel()
                    await q.message.edit_reply_markup(reply_markup=_session_keyboard(session_id,"paused"))
                    await q.answer("تم إيقاف المسابقة مؤقتاً.")
                    return
                await execute("UPDATE contest_sessions SET status='active' WHERE id=? AND status='paused'",(session_id,))
                pending=await one("SELECT sent FROM contest_questions WHERE draft_id=? AND question_no=?",(fresh[2],fresh[1]))
                await q.message.edit_reply_markup(reply_markup=_session_keyboard(session_id,"active"))
                if pending and pending[0] == 1:
                    draft=await one("SELECT duration FROM contest_drafts WHERE id=?",(fresh[2],))
                    if draft and draft[0]:
                        _schedule_question_timeout(q.bot,session_id,fresh[1],draft[0])
                    await q.bot.send_message(s[2],"▶️ استؤنفت المسابقة. السؤال الحالي ما زال مفتوحاً لاستقبال الإجابات.")
                await q.answer("استؤنفت المسابقة.")
                return
        if s[4] != "active":
            await q.answer("المسابقة متوقفة أو منتهية.",show_alert=True); return
        sent=await _publish_next(q.bot,session_id)
        await q.answer("تم إرسال السؤال التالي." if sent else "لم يُرسل سؤال جديد؛ احسم السؤال الحالي أولاً أو أضف أسئلة.",show_alert=not sent)


def can_transition_contest(status: str, action: str) -> bool:
    if action == "pause":
        return status == "active"
    if action == "resume":
        return status == "paused"
    if action == "finish":
        return status in {"active", "paused", "awaiting_more"}
    return False


def _session_keyboard(session_id,status):
    if status=="paused":
        return _kb([[InlineKeyboardButton(text="▶️ استكمال المسابقة",callback_data=f"ct:resume:{session_id}")],
                    [InlineKeyboardButton(text="🛑 إنهاء المسابقة",callback_data=f"ct:finish:{session_id}")]])
    return _kb([[InlineKeyboardButton(text="🚀 إرسال السؤال التالي",callback_data=f"ct:next:{session_id}")],
                [InlineKeyboardButton(text="⏸ إيقاف مؤقت",callback_data=f"ct:pause:{session_id}")],
                [InlineKeyboardButton(text="🛑 إنهاء المسابقة",callback_data=f"ct:finish:{session_id}")]])


async def _generate_ai_questions(message,draft_id,pending):
    if not _ai:
        await message.answer("لم يتم ربط الذكاء الاصطناعي. أضف GROQ_API_KEY إلى أسرار الاستضافة ثم أعد إعداد المسابقة.")
        await execute("UPDATE contest_drafts SET state='ai_error' WHERE id=?",(draft_id,)); return
    count=int(pending["count"])
    prompt=("أنشئ أسئلة اختيار من متعدد باللغة العربية بصيغة JSON فقط، مصفوفة عناصرها "
        "question ونص السؤال، options أربعة نصوص، correct_index رقم من 0 إلى 3. "
        f"المجال: {pending['category']}، المستوى: {pending['level']}، العدد: {count}. "
        "اجعل الأسئلة دقيقة ومتنوعة وغير مكررة، ولا تضع أي نص خارج JSON.")
    try:
        result=await _ai.chat.completions.create(model=_ai_model,messages=[
            {"role":"system","content":"أنت مولّد أسئلة مسابقات. أخرج JSON صحيحاً فقط، ولا تخمّن إجابات مشكوكاً فيها."},
            {"role":"user","content":prompt}],temperature=0.35,max_tokens=7000)
        raw=result.choices[0].message.content or ""
        raw=re.sub(r"^\s*```(?:json)?|\`\`\`\s*$","",raw.strip(),flags=re.I)
        data=json.loads(raw)
        if not isinstance(data,list): raise ValueError("expected list")
        clean=[]; seen=set()
        for item in data:
            question=str(item["question"]).strip()
            options=[str(x).strip() for x in item["options"]]
            correct=int(item["correct_index"])
            key=question.casefold()
            if (question and len(question) <= 500 and len(options) == 4
                    and all(option and len(option) <= 55 for option in options)
                    and len({option.casefold() for option in options}) == 4
                    and 0 <= correct < 4 and key not in seen):
                seen.add(key); clean.append((question,options,correct))
            if len(clean)>=count: break
        if not clean: raise ValueError("empty question set")
        for n,(question,options,correct) in enumerate(clean,1):
            await execute("INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) VALUES(?,?,?,?,?)",
                (draft_id,n,question,json.dumps(options,ensure_ascii=False),correct))
        await execute("UPDATE contest_drafts SET state='ready' WHERE id=?",(draft_id,))
        await message.answer(f"✅ تم إنشاء وحفظ {len(clean)} سؤالاً. يمكنك تجهيز المدة ثم بدء المسابقة.",
            reply_markup=_draft_keyboard(draft_id,len(clean)))
    except Exception:
        log.exception("AI contest generation failed")
        await execute("UPDATE contest_drafts SET state='ai_error' WHERE id=?",(draft_id,))
        await message.answer("تعذر إنشاء الأسئلة أو التحقق من تنسيقها. أعد المحاولة أو استخدم وضع أسئلة.")


async def _publish_next(bot,session_id):
    async with _session_lock(session_id):
        return await _publish_next_locked(bot,session_id)


async def _publish_next_locked(bot,session_id):
    s=await one("SELECT draft_id,chat_id,status,current_no FROM contest_sessions WHERE id=?",(session_id,))
    if not s or s[2]!="active": return False
    draft_id,chat_id,_,current_no=s
    if current_no:
        previous=await one("SELECT sent FROM contest_questions WHERE draft_id=? AND question_no=?",(draft_id,current_no))
        if previous and previous[0] == 1:
            return False
    question=await one("SELECT question_no,question,options_json,correct_index,sent FROM contest_questions WHERE draft_id=? AND question_no>? ORDER BY question_no LIMIT 1",(draft_id,current_no))
    if not question:
        await execute("UPDATE contest_sessions SET status='awaiting_more' WHERE id=?",(session_id,))
        try:
            me = await bot.get_me()
            link = f"https://t.me/{me.username}?start=contest_more_{session_id}"
            await bot.send_message(chat_id, "🏁 انتهت الأسئلة المحفوظة حالياً. ماذا تريد أن تفعل؟",
                reply_markup=_kb([[InlineKeyboardButton(text="➕ إضافة أسئلة",url=link)],
                                  [InlineKeyboardButton(text="🏆 إنهاء وعرض النتيجة النهائية",callback_data=f"ct:finish:{session_id}")]]))
        except TelegramAPIError:
            await execute("UPDATE contest_sessions SET status='active' WHERE id=? AND status='awaiting_more'", (session_id,))
            log.exception("Could not publish contest continuation prompt for session %s", session_id)
        return False
    qno,text,options_json,correct,sent=question
    options=json.loads(options_json)
    order=list(range(4)); random.shuffle(order)
    display=[options[i] for i in order]
    await execute("UPDATE contest_sessions SET current_no=? WHERE id=?",(qno,session_id))
    await execute("UPDATE contest_questions SET sent=1 WHERE draft_id=? AND question_no=?",(draft_id,qno))
    await execute("INSERT OR REPLACE INTO contest_question_orders(session_id,question_no,order_json) VALUES(?,?,?)",
        (session_id,qno,json.dumps(order)))
    draft=await one("SELECT answer_mode,duration FROM contest_drafts WHERE id=?",(draft_id,))
    if draft[0]=="buttons":
        rows=[[InlineKeyboardButton(text=f"{LETTERS[pos]} ) {display[pos]}",callback_data=f"ct:answer:{session_id}:{qno}:{order[pos]}")] for pos in range(4)]
        keyboard=_kb(rows)
    else:
        keyboard=None
    try:
        if draft[0] == "buttons":
            answer_instruction = "🔘 اضغط على زر الإجابة الصحيحة."
        else:
            answer_instruction = "🔢 أرسل رقم الإجابة الصحيحة (1–4)."
        if draft[1]:
            answer_instruction += f"\n⏱ الوقت المتاح: {draft[1]} ثانية."

        sent_message=await bot.send_message(
            chat_id,
            f"🏆 <b>المسابقة — السؤال {qno}</b>\n\n{html.escape(text)}\n\n"+
            "\n".join(f"{LETTERS[i]} ) {html.escape(display[i])}" for i in range(4))+
            f"\n\n{answer_instruction}",
            reply_markup=keyboard
        )
    except TelegramAPIError:
        # Roll back the reservation so the controller can retry this same question.
        await execute("UPDATE contest_questions SET sent=0 WHERE draft_id=? AND question_no=? AND sent=1",
            (draft_id,qno))
        await execute("UPDATE contest_sessions SET current_no=? WHERE id=? AND current_no=?",
            (current_no,session_id,qno))
        await execute("DELETE FROM contest_question_orders WHERE session_id=? AND question_no=?",
            (session_id,qno))
        log.exception("Could not publish contest question %s for session %s",qno,session_id)
        return False
    await execute("UPDATE contest_sessions SET question_message_id=? WHERE id=?",(sent_message.message_id,session_id))
    if draft[1]:
        _schedule_question_timeout(bot,session_id,qno,draft[1])
    return True


def _schedule_question_timeout(bot,session_id,qno,duration):
    key=(session_id,qno)
    old=_question_tasks.pop(key,None)
    if old and not old.done():
        old.cancel()
    _question_tasks[key]=asyncio.create_task(_question_timeout(bot,session_id,qno,duration))


async def restore_contest_timers(bot):
    """Restore unanswered timed questions after a bot process restart."""
    rows=await all_rows(
        "SELECT s.id,s.draft_id,s.current_no,d.duration "
        "FROM contest_sessions s JOIN contest_drafts d ON d.id=s.draft_id "
        "WHERE s.status='active' AND s.current_no>0"
    )
    for session_id,draft_id,qno,duration in rows:
        question=await one(
            "SELECT sent FROM contest_questions WHERE draft_id=? AND question_no=?",
            (draft_id,qno)
        )
        if question and question[0] == 1 and duration:
            _schedule_question_timeout(bot,session_id,qno,duration)


async def _question_timeout(bot,session_id,qno,duration):
    key=(session_id,qno)
    try:
        await asyncio.sleep(duration)
    except asyncio.CancelledError:
        return
    finally:
        if _question_tasks.get(key) is asyncio.current_task():
            _question_tasks.pop(key,None)
    row=await one("SELECT status,current_no,question_message_id,chat_id FROM contest_sessions WHERE id=?",(session_id,))
    if row and row[0]=="active" and row[1]==qno:
        await _close_question(bot,session_id,qno,None,None)


async def _close_question(bot,session_id,qno,winner_id,display_name):
    async with _session_lock(session_id):
        return await _close_question_locked(bot,session_id,qno,winner_id,display_name)


async def _close_question_locked(bot,session_id,qno,winner_id,display_name):
    s=await one("SELECT chat_id,question_message_id,draft_id,status,current_no FROM contest_sessions WHERE id=?",(session_id,))
    if not s or s[3] != "active" or s[4] != qno:
        return False
    closed=await execute(
        "UPDATE contest_questions SET sent=2 WHERE draft_id=? AND question_no=? AND sent=1 "
        "AND EXISTS (SELECT 1 FROM contest_sessions WHERE id=? AND status='active' AND current_no=?)",
        (s[2],qno,session_id,qno)
    )
    if closed.rowcount != 1:
        return False
    task=_question_tasks.pop((session_id,qno),None)
    if task and task is not asyncio.current_task() and not task.done():
        task.cancel()
    if winner_id:
        await execute("INSERT OR IGNORE INTO contest_winners(session_id,question_no,user_id,display_name,answered_at) VALUES(?,?,?,?,?)",
            (session_id,qno,winner_id,display_name,time.time()))
        await execute("INSERT INTO contest_scores(session_id,user_id,points) VALUES(?,?,1) ON CONFLICT(session_id,user_id) DO UPDATE SET points=points+1",
            (session_id,winner_id,1))
        notice=f"🥇 <b>أول إجابة صحيحة!</b>\nالفائز بالسؤال: {html.escape(display_name)}\n⭐ حصل على نقطة."
    else:
        notice="⌛ انتهى وقت السؤال دون إجابة صحيحة."
    try:
        await bot.send_message(s[0],notice)
    except TelegramAPIError: pass
    await _update_intro(bot,session_id)
    return True


async def _update_intro(bot,session_id):
    s=await one("SELECT chat_id,intro_message_id,status FROM contest_sessions WHERE id=?",(session_id,))
    if not s:return
    try:
        await bot.edit_message_reply_markup(s[0],s[1],reply_markup=_session_keyboard(session_id,s[2]))
    except TelegramAPIError: pass


async def _record_answer(event,session_id,qno,option):
    s=await one("SELECT chat_id,current_no,status,draft_id FROM contest_sessions WHERE id=?",(session_id,))
    if not s or s[2]!="active" or s[1]!=qno:
        if isinstance(event,CallbackQuery): await event.answer("انتهى هذا السؤال.",show_alert=True)
        return
    question=await one("SELECT correct_index,sent FROM contest_questions WHERE draft_id=? AND question_no=?",(s[3],qno))
    if not question or question[1] != 1:
        if isinstance(event,CallbackQuery): await event.answer("انتهى وقت السؤال أو تم حسمه بالفعل.")
        return
    user=event.from_user
    if not user or user.is_bot:return
    if option!=question[0]:
        if isinstance(event,CallbackQuery): await event.answer("إجابة غير صحيحة.",show_alert=False)
        return
    already=await one("SELECT user_id FROM contest_winners WHERE session_id=? AND question_no=?",(session_id,qno))
    if already:
        if isinstance(event,CallbackQuery): await event.answer("تم تسجيل الفائز بالفعل.")
        return
    name=user.full_name or str(user.id)
    await _close_question(event.bot,session_id,qno,user.id,name)
    if isinstance(event,CallbackQuery): await event.answer("إجابة صحيحة! تم تسجيلك فائزاً.")
    elif isinstance(event,Message):
        try: await event.delete()
        except TelegramAPIError: pass


@router.message(F.text == "توكيل")
async def delegate_contest_control(message: Message):
    if message.chat.type == "private" or not message.from_user:
        return
    target_message = message.reply_to_message
    target = target_message.from_user if target_message else None
    if not target:
        await message.reply("استخدم أمر «توكيل» بالرد على رسالة الشخص المراد توكيله.")
        return
    if target.is_bot or target.id == message.from_user.id:
        await message.reply("لا يمكن توكيل بوت أو توكيل نفسك.")
        return

    session = await one(
        "SELECT id,creator_id FROM contest_sessions "
        "WHERE chat_id=? AND status IN ('active','paused','awaiting_more') "
        "ORDER BY id DESC LIMIT 1",
        (message.chat.id,)
    )
    if not session:
        await message.reply("لا توجد مسابقة قائمة يمكن توكيل شخص للتحكم بها.")
        return

    session_id, contest_creator_id = session
    if not await _can_delegate_contest(message.bot, session_id, message.from_user.id):
        await message.reply("التوكيل متاح لمالك المجموعة أو الشخص الذي بدأ المسابقة فقط.")
        return

    await execute(
        "INSERT OR IGNORE INTO contest_delegations(session_id,user_id,granted_by) VALUES(?,?,?)",
        (session_id, target.id, message.from_user.id)
    )
    await message.reply(
        f"✅ تم توكيل {html.escape(target.full_name or str(target.id))} "
        "للتحكم بإيقاف المسابقة واستكمالها وإنهائها."
    )


@router.message(NumericContestFilter(), F.text.regexp(r"^\s*[1-4]\s*$"))
async def numeric_contest_answer(message:Message):
    if message.chat.type=="private" or not message.from_user or message.from_user.is_bot:return
    s=await one("SELECT id,current_no,draft_id,status FROM contest_sessions WHERE chat_id=? AND status='active' ORDER BY id DESC LIMIT 1",(message.chat.id,))
    if not s:return
    d=await one("SELECT answer_mode,mute_noise FROM contest_drafts WHERE id=?",(s[2],))
    if d[0]!="number":return
    order_row=await one("SELECT order_json FROM contest_question_orders WHERE session_id=? AND question_no=?",(s[0],s[1]))
    if not order_row:return
    order=json.loads(order_row[0])
    original_index=map_numeric_answer(int(message.text.strip()),order)
    if original_index is None:return
    await _record_answer(message,s[0],s[1],original_index)
    if d[1]:
        try: await message.delete()
        except TelegramAPIError: pass


@router.message(F.text.regexp(r"^(?:كتم الكل|\.كتم الكل)$"))
async def toggle_contest_cleanup(message:Message):
    if message.chat.type=="private" or not message.from_user:return
    if not await _can_control(message.bot,message.chat.id,message.from_user.id):
        await message.reply("هذا الأمر للمالك الأساسي والرتب الأعلى.");return
    row=await one("SELECT id,draft_id FROM contest_sessions WHERE chat_id=? AND status IN ('active','paused') ORDER BY id DESC LIMIT 1",(message.chat.id,))
    if not row: await message.reply("لا توجد مسابقة قائمة.");return
    await execute("UPDATE contest_drafts SET mute_noise=1 WHERE id=?",(row[1],))
    await message.reply("🧹 تم تفعيل تنظيف المحادثة أثناء الأسئلة: سيحاول زينا حذف الرسائل غير الرقمية، مع استمرار التقاط إجابات الأرقام. قد يتعذر حذف رسائل بعض المشرفين وفق صلاحيات تيليجرام.")


@router.message(F.text.regexp(r"^(?:إلغاء كتم الكل|الغاء كتم الكل|\.الغاء كتم الكل)$"))
async def disable_contest_cleanup(message:Message):
    if message.chat.type=="private" or not message.from_user:return
    if not await _can_control(message.bot,message.chat.id,message.from_user.id):
        await message.reply("هذا الأمر للمالك الأساسي والرتب الأعلى.");return
    row=await one("SELECT draft_id FROM contest_sessions WHERE chat_id=? AND status IN ('active','paused') ORDER BY id DESC LIMIT 1",(message.chat.id,))
    if row: await execute("UPDATE contest_drafts SET mute_noise=0 WHERE id=?",(row[0],))
    await message.reply("تم إيقاف تنظيف المحادثة.")


@router.message(ContestNoiseFilter())
async def contest_noise_cleanup(message:Message):
    try: await message.delete()
    except TelegramAPIError: pass


async def _finish_contest(bot,session_id):
    async with _session_lock(session_id):
        return await _finish_contest_locked(bot,session_id)


async def _finish_contest_locked(bot,session_id):
    s=await one("SELECT chat_id,draft_id,intro_message_id,current_no,status FROM contest_sessions WHERE id=?",(session_id,))
    if not s or not can_transition_contest(s[4], "finish"):
        return False
    updated=await execute(
        "UPDATE contest_sessions SET status='finished',ended_at=? "
        "WHERE id=? AND status IN ('active','paused','awaiting_more')",
        (time.time(),session_id)
    )
    if updated.rowcount != 1:
        return False
    task=_question_tasks.pop((session_id,s[3]),None)
    if task and not task.done():
        task.cancel()
    rows=await all_rows("SELECT user_id,display_name,points FROM contest_scores WHERE session_id=? ORDER BY points DESC, user_id LIMIT 20",(session_id,))
    lines=["🏁 <b>انتهت المسابقة!</b>","", "<b>النتيجة النهائية:</b>"]
    if rows:
        medals=("🥇","🥈","🥉")
        for i,(_,name,points) in enumerate(rows,1):
            lines.append(f"{medals[i-1] if i<=3 else str(i)+'.'} {html.escape(name or 'لاعب')} — {points} نقطة")
    else: lines.append("لم تُسجل نقاط في هذه المسابقة.")
    lines.append("\nيمكن إعداد مسابقة جديدة من أمر «المسابقات».")
    try:
        await bot.send_message(s[0], "\n".join(lines))
    except TelegramAPIError:
        await execute("UPDATE contest_sessions SET status=?,ended_at=NULL WHERE id=? AND status='finished'", (s[4], session_id))
        if s[4] == "active" and s[3]:
            draft = await one("SELECT duration FROM contest_drafts WHERE id=?", (s[1],))
            pending = await one("SELECT sent FROM contest_questions WHERE draft_id=? AND question_no=?", (s[1], s[3]))
            if draft and draft[0] and pending and pending[0] == 1:
                _schedule_question_timeout(bot, session_id, s[3], draft[0])
        log.exception("Could not publish final contest results for session %s", session_id)
        return False
    try: await bot.edit_message_reply_markup(s[0],s[2],reply_markup=None)
    except TelegramAPIError: pass
    return True


@router.message(PrivateWizardFilter())
async def private_contest_wizard(message:Message):
    if message.chat.type!="private" or not message.from_user or not message.text:return
    d=await _private_draft(message.from_user.id)
    if not d:return
    draft_id,chat_id,creator,mode,answer_mode,state,pending_json,duration,mute=d
    if state=="question":
        question=message.text.strip()
        if len(question) < 3:
            await message.answer("السؤال قصير جداً، أعد إرساله."); return
        if len(question) > 500:
            await message.answer("السؤال طويل. الحد الأقصى 500 حرف، أعد إرساله."); return
        existing=await all_rows("SELECT question FROM contest_questions WHERE draft_id=?",(draft_id,))
        if any(normalize_question(row[0]) == normalize_question(question) for row in existing):
            await message.answer("هذا السؤال محفوظ مسبقاً في المسابقة. أرسل سؤالاً مختلفاً.")
            return
        await execute("UPDATE contest_drafts SET pending_json=?,state='options' WHERE id=?",(json.dumps({"question":question},ensure_ascii=False),draft_id))
        await message.answer("أرسل الإجابات الأربع في رسالة واحدة، وافصل بينها بعلامة |\nمثال: الخيار الأول | الخيار الثاني | الخيار الثالث | الخيار الرابع")
    elif state=="options":
        options=[x.strip() for x in message.text.split("|")]
        if len(options) != 4 or any(not x for x in options) or len(set(x.casefold() for x in options)) != 4:
            await message.answer("أحتاج أربع إجابات مختلفة تماماً، افصل بينها بعلامة |."); return
        if any(len(option) > 55 for option in options):
            await message.answer("كل إجابة يجب ألا تتجاوز 55 حرفاً حتى تظهر كاملة في أزرار تيليجرام."); return
        pending=json.loads(pending_json or "{}");pending["options"]=options
        await execute("UPDATE contest_drafts SET pending_json=?,state='correct' WHERE id=?",(json.dumps(pending,ensure_ascii=False),draft_id))
        await message.answer("اختر الإجابة الصحيحة:",reply_markup=_kb([
            [InlineKeyboardButton(text=f"{LETTERS[i]} ) {html.escape(option)}",callback_data=f"ct:correct:{i}:{draft_id}")]
            for i,option in enumerate(options)
        ]))
    elif state=="delete_number":
        if not message.text.strip().isdigit(): await message.answer("أرسل رقم السؤال فقط.");return
        n=int(message.text.strip())
        cur=await execute("DELETE FROM contest_questions WHERE draft_id=? AND question_no=?",(draft_id,n))
        rows=await all_rows("SELECT question_no,question,options_json,correct_index FROM contest_questions WHERE draft_id=? ORDER BY question_no",(draft_id,))
        # Renumber remaining questions to keep the sequence contiguous.
        for i,row in enumerate(rows,1):
            await execute("UPDATE contest_questions SET question_no=? WHERE draft_id=? AND question_no=?",(100000+i,draft_id,row[0]))
        rows=await all_rows("SELECT question_no FROM contest_questions WHERE draft_id=? ORDER BY question_no",(draft_id,))
        for i,row in enumerate(rows,1):
            await execute("UPDATE contest_questions SET question_no=? WHERE draft_id=? AND question_no=?",(i,draft_id,row[0]))
        await execute("UPDATE contest_drafts SET state='ready' WHERE id=?",(draft_id,))
        count=len(rows)
        await message.answer(f"تم حذف السؤال رقم {n} إن كان موجوداً. عدد الأسئلة الآن: {count}.",reply_markup=_draft_keyboard(draft_id,count))


