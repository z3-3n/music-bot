import asyncio
import html
import json
import logging
import os
import random
import re
import time
from collections import OrderedDict

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from zina import ai_pool

from zina.db import all_rows, execute, one
from zina.emoji import custom_emoji
from zina.roles import ROLE_POWER, has_bot_role, is_exempt, is_group_creator, power

router = Router(name="contests")
log = logging.getLogger(__name__)
_question_tasks: dict[tuple[int, int], asyncio.Task] = {}
_ai_generation_tasks: set[asyncio.Task] = set()
_session_locks: dict[int, asyncio.Lock] = {}
_bot_username_cache: str | None = None


def _session_lock(session_id: int) -> asyncio.Lock:
    return _session_locks.setdefault(session_id, asyncio.Lock())


async def _get_bot_username(bot) -> str:
    global _bot_username_cache
    if _bot_username_cache:
        return _bot_username_cache
    bot_user = await bot.get_me()
    if not bot_user.username:
        raise RuntimeError("The bot has no public username")
    _bot_username_cache = bot_user.username
    return _bot_username_cache


_ai = ai_pool.client(timeout=45.0)
_ai_model = os.getenv("AI_MODEL", "openai/gpt-oss-20b")
CONTEST_START_PATTERN = r"^/start\s+contest_(?:manual|ai)_-?\d+_\d+$|^/start\s+contest_more_\d+$"
LETTERS = ("أ", "ب", "ج", "د")
DURATIONS = (0, 5, 10, 15, 20, 30, 45, 60)
MAX_AI_QUESTIONS = 250
AI_BATCH_SIZE = 15
AI_PARALLEL_BATCHES = 4   # دفعات الذكاء تشتغل مع بعض عشان 250 سؤال تجهز بسرعة
CATEGORIES = ("دينية", "ثقافية", "رياضيات", "علوم", "تاريخ", "جغرافيا", "ألغاز وذكاء", "رياضة", "تقنية", "معلومات عامة", "منوعات")
LEVELS = ("سهل", "متوسط", "صعب")


WIZARD_WAIT_STATES = ("question", "options", "delete_number", "ai_count_input")
WIZARD_IDLE_SECONDS = 30 * 60
# draft_id → (الخطوة, آخر حركة). ينحسب من جديد كل ما تتغير الخطوة — بدون تعديل بالقاعدة.
_WIZARD_SEEN: dict[int, tuple[str, float]] = {}
CANCEL_HINT = "\nلو تبغى توقف إضافة السؤال اكتب: الغاء"


def _touch_wizard(draft_id: int, state: str) -> None:
    _WIZARD_SEEN[draft_id] = (state, time.monotonic())


async def _release_wizard(draft_id: int, state: str) -> None:
    """يوقف انتظار الكتابة بالخاص: الأسئلة المحفوظة تبقى (مسودة جاهزة)، وبدون أسئلة تنلغي."""
    _WIZARD_SEEN.pop(draft_id, None)
    await execute(
        "UPDATE contest_drafts SET pending_json=NULL, state=CASE WHEN EXISTS("
        "SELECT 1 FROM contest_questions WHERE draft_id=contest_drafts.id) THEN 'ready' ELSE 'cancelled' END "
        "WHERE id=? AND state=?",
        (draft_id, state),
    )


async def cancel_private_wizard(user_id: int, bot=None) -> bool:
    """«الغاء» بالخاص ← يوقف إدخال المسابقة اللي ينتظر كتابة."""
    row = await _private_draft(user_id, bot)
    if not row or row[5] not in WIZARD_WAIT_STATES:
        return False
    await _release_wizard(row[0], row[5])
    return True


async def _wizard_is_waiting(row) -> bool:
    if not row or row[5] not in WIZARD_WAIT_STATES:
        return False
    seen = _WIZARD_SEEN.get(row[0])
    now = time.monotonic()
    if not seen or seen[0] != row[5]:
        _touch_wizard(row[0], row[5])
        return True
    if now - seen[1] > WIZARD_IDLE_SECONDS:            # تركها معلقة ← الخاص يرجع طبيعي
        await _release_wizard(row[0], row[5])
        return False
    return True


class PrivateWizardFilter(BaseFilter):
    async def __call__(self, message: Message):
        if message.chat.type != "private" or not message.from_user:
            return False
        # Do not swallow bot commands or non-text updates while a wizard is waiting.
        if not message.text or message.text.strip().startswith(("/", ".")):
            return False
        # Whisper input has its own durable per-user conversation session. Do not
        # consume its text as a contest question/options, even if the contest
        # draft was created earlier or this router is evaluated first.
        whisper_input = await one(
            "SELECT 1 FROM whisper_input_sessions s JOIN whispers w ON w.id=s.whisper_id "
            "WHERE s.user_id=? AND w.state IN ('awaiting_text','awaiting_media','editing_text','editing_media') "
            "AND (w.expires_at IS NULL OR w.expires_at>?) LIMIT 1",
            (message.from_user.id, time.time()),
        )
        if whisper_input:
            return False
        row = await _private_draft(message.from_user.id, message.bot)
        return await _wizard_is_waiting(row)


class NumericContestFilter(BaseFilter):
    async def __call__(self, message: Message):
        if message.chat.type == "private" or not message.from_user or message.from_user.is_bot:
            return False
        row = await one(
            "SELECT 1 FROM contest_sessions WHERE chat_id=? AND status='active' LIMIT 1",
            (message.chat.id,),
        )
        return bool(row)


class ContestNoiseFilter(BaseFilter):
    async def __call__(self, message: Message):
        if message.chat.type == "private" or not message.from_user or message.from_user.is_bot:
            return False

        text = message.text or ""
        # Never delete bot commands or the explicit delegation command.
        if text.strip().startswith(("/", ".")) or text.strip() == "توكيل":
            return False

        rows = await all_rows(
            "SELECT s.draft_id,d.mute_noise,d.answer_mode,s.current_no "
            "FROM contest_sessions s JOIN contest_drafts d ON d.id=s.draft_id "
            "WHERE s.chat_id=? AND s.status='active' ORDER BY s.id DESC",
            (message.chat.id,)
        )
        if not any(row[1] for row in rows):
            return False
        if any(row[2] in ("number", "number_en") for row in rows) and re.fullmatch(r"\s*[1-4١٢٣٤]\s*", text):
            return False
        if await has_bot_role(message.chat.id, message.from_user.id):
            return False
        return not await is_exempt(message.chat.id, message.from_user.id)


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
        rank_label TEXT NOT NULL DEFAULT 'عضو', points INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(session_id,user_id))""")
    await execute("""CREATE TABLE IF NOT EXISTS contest_attempts(
        session_id INTEGER NOT NULL, question_no INTEGER NOT NULL, user_id INTEGER NOT NULL,
        selected_index INTEGER NOT NULL, created_at REAL NOT NULL,
        PRIMARY KEY(session_id,question_no,user_id))""")
    await execute("""CREATE TABLE IF NOT EXISTS contest_winners(
        session_id INTEGER NOT NULL, question_no INTEGER NOT NULL, user_id INTEGER NOT NULL,
        display_name TEXT, answered_at REAL NOT NULL, PRIMARY KEY(session_id,question_no))""")
    score_columns = {row[1] for row in await all_rows("PRAGMA table_info(contest_scores)")}
    if "rank_label" not in score_columns:
        await execute("ALTER TABLE contest_scores ADD COLUMN rank_label TEXT NOT NULL DEFAULT 'عضو'")
    await execute("CREATE INDEX IF NOT EXISTS idx_contest_questions_draft ON contest_questions(draft_id,question_no)")
    await execute("CREATE TABLE IF NOT EXISTS contest_question_orders(session_id INTEGER NOT NULL, question_no INTEGER NOT NULL, order_json TEXT NOT NULL, PRIMARY KEY(session_id,question_no))")
    await execute("""CREATE TABLE IF NOT EXISTS contest_delegations(
        session_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        granted_by INTEGER NOT NULL,
        granted_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(session_id,user_id)
    )""")


def _parse_option_lines(text: str) -> list[str]:
    raw = text.split("|") if "|" in text else (text or "").splitlines()
    return [re.sub(r"^\s*[0-9٠-٩]+\s*[.)،:\-]\s*", "", line).strip() for line in raw if line.strip()]


def normalize_question(text: str) -> str:
    """Normalize spelling/spacing for manual question duplicate checks."""
    value = (text or "").casefold()
    value = re.sub(r"[\u064b-\u065f\u0670ـ]", "", value)
    value = value.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي"}))
    value = re.sub(r"[^\w\s]", " ", value)
    return " ".join(value.split())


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


def _draft_keyboard(draft_id, count, mute_noise=False):
    return _kb([
        [InlineKeyboardButton(text="➕ إضافة سؤال", callback_data=f"ct:add:{draft_id}")],
        [InlineKeyboardButton(text="🗑 حذف سؤال برقم", callback_data=f"ct:del:{draft_id}")],
        [InlineKeyboardButton(text="⚙️ مدة الإجابة", callback_data=f"ct:duration:{draft_id}")],
        [InlineKeyboardButton(text=("🔇 تنظيف الرسائل أثناء السؤال ✅" if mute_noise else "🔇 كتم/تنظيف الرسائل أثناء السؤال"), callback_data=f"ct:mute:1:{draft_id}")],
        [InlineKeyboardButton(text=("💬 عدم التنظيف ✅" if not mute_noise else "💬 إرسال الأسئلة دون تنظيف"), callback_data=f"ct:mute:0:{draft_id}")],
        [InlineKeyboardButton(text=f"🚀 بدء المسابقة ({count} سؤال)", callback_data=f"ct:launch:{draft_id}")]
    ])


async def _draft(draft_id):
    return await one("SELECT id,chat_id,creator_id,mode,answer_mode,state,pending_json,duration,mute_noise FROM contest_drafts WHERE id=?", (draft_id,))


async def _can_control(bot, chat_id, user_id):
    """Legacy settings guard: Basic Owner or higher."""
    return can_start_contest_power(await power(bot, chat_id, user_id))


async def _can_create_contest(bot, chat_id: int, user_id: int, mode: str) -> bool:
    return can_create_contest_power(await power(bot, chat_id, user_id), mode)


def can_create_contest_power(actor_power: int, mode: str) -> bool:
    # Both manual and AI contests are available to Basic Owner and above.
    return actor_power >= ROLE_POWER["مالك اساسي"]


def can_start_contest_power(actor_power: int) -> bool:
    return actor_power >= ROLE_POWER["مالك اساسي"]


def can_stop_contest(is_group_owner: bool, is_contest_starter: bool, is_delegated: bool) -> bool:
    """Stop control is identity-based, never granted by a general rank threshold."""
    return bool(is_group_owner or is_contest_starter or is_delegated)


async def _is_contest_starter(session_id: int, user_id: int) -> bool:
    row = await one("SELECT creator_id FROM contest_sessions WHERE id=?", (session_id,))
    return bool(row and int(row[0]) == user_id)


async def _can_control_contest(bot, session_id: int, user_id: int) -> bool:
    """بادئ المسابقة أو مالك المجموعة أو من وكّله أحدهما بأمر «توكيل»."""
    row = await one("SELECT chat_id,creator_id FROM contest_sessions WHERE id=?", (session_id,))
    if not row:
        return False
    chat_id, creator_id = row
    if int(creator_id) == user_id:
        return True
    if await one(
        "SELECT 1 FROM contest_delegations WHERE session_id=? AND user_id=?", (session_id, user_id)
    ):
        return True
    try:
        return await is_group_creator(bot, chat_id, user_id)
    except TelegramAPIError:
        return False


PURGE_DRAFTS_TEXTS = {"مسح المسودات", "مسح مسودات المسابقات", "مسح مسودات المسابقه", "مسح مسودات المسابقة"}


def purge_drafts_keyboard(chat_id: int):
    return _kb([[InlineKeyboardButton(text="🗑 مسح مسودات المسابقات", callback_data=f"ct:purge:{int(chat_id)}")]])


async def can_purge_drafts(bot, chat_id: int, user_id: int) -> bool:
    """Group owner level (مالك اساسي+) or whoever started a contest in this chat."""
    try:
        if await power(bot, chat_id, user_id) >= ROLE_POWER["مالك اساسي"]:
            return True
    except TelegramAPIError:
        pass
    row = await one("SELECT 1 FROM contest_sessions WHERE chat_id=? AND creator_id=? LIMIT 1", (chat_id, user_id))
    if row:
        return True
    try:
        row = await one(
            "SELECT 1 FROM vote_campaigns WHERE control_chat_id=? AND creator_id=? LIMIT 1", (chat_id, user_id)
        )
    except Exception:  # vote tables are created by competition_hub
        row = None
    return bool(row)


async def purge_contest_drafts(chat_id: int) -> dict:
    """Delete everything left over from previous contests in ``chat_id``.

    Live contests (active / paused / awaiting more questions) are never touched;
    final scores and winners of finished contests are kept for the records.
    """
    live = {row[0] for row in await all_rows(
        "SELECT draft_id FROM contest_sessions WHERE chat_id=? AND status IN ('active','paused','awaiting_more')",
        (chat_id,),
    )}
    unlaunched = [row[0] for row in await all_rows(
        "SELECT id FROM contest_drafts WHERE chat_id=? AND state<>'launched'", (chat_id,)
    ) if row[0] not in live]
    finished = await all_rows(
        "SELECT id,draft_id FROM contest_sessions WHERE chat_id=? AND status='finished'", (chat_id,)
    )
    questions = 0
    for draft_id in unlaunched:
        cur = await execute("DELETE FROM contest_questions WHERE draft_id=?", (draft_id,))
        questions += max(cur.rowcount, 0)
        await execute("DELETE FROM contest_drafts WHERE id=?", (draft_id,))
    for session_id, draft_id in finished:
        if draft_id in live:
            continue
        cur = await execute("DELETE FROM contest_questions WHERE draft_id=?", (draft_id,))
        questions += max(cur.rowcount, 0)
        await execute("DELETE FROM contest_question_orders WHERE session_id=?", (session_id,))
        await execute("DELETE FROM contest_attempts WHERE session_id=?", (session_id,))
        await execute("DELETE FROM contest_delegations WHERE session_id=?", (session_id,))
    votes = 0
    try:
        stale = [row[0] for row in await all_rows(
            "SELECT id FROM vote_campaigns WHERE control_chat_id=? AND status='draft'", (chat_id,)
        )]
        for campaign_id in stale:
            await execute("DELETE FROM vote_candidates WHERE campaign_id=?", (campaign_id,))
            await execute("DELETE FROM vote_campaigns WHERE id=? AND status='draft'", (campaign_id,))
        votes = len(stale)
        if stale:
            await execute(
                "DELETE FROM competition_ui_states WHERE chat_id=? AND state LIKE 'campaign_%'", (chat_id,)
            )
    except Exception:
        log.debug("Vote campaign tables unavailable while purging drafts", exc_info=True)
    return {"drafts": len(unlaunched), "finished": len(finished), "questions": questions, "votes": votes}


def purge_report(result: dict) -> str:
    if not any(result.values()):
        return "✅ لا توجد مسودات قديمة؛ كل شيء نظيف."
    return (
        "🗑 <b>تم مسح مسودات المسابقات</b>\n"
        f"مسودات أسئلة غير منشورة: {result['drafts']}\n"
        f"أسئلة محذوفة: {result['questions']}\n"
        f"مسابقات منتهية نُظفت: {result['finished']}\n"
        f"مسودات تصويت: {result['votes']}\n"
        "النتائج النهائية محفوظة، والمسابقات الجارية لم تُلمس."
    )


async def _can_stop(bot, session_id: int, user_id: int) -> bool:
    """Only the group creator, question author, or a delegate controls a live session."""
    session = await one(
        "SELECT chat_id,creator_id FROM contest_sessions "
        "WHERE id=? AND status IN ('active','paused','awaiting_more')",
        (session_id,)
    )
    if not session:
        return False
    chat_id, creator_id = session
    if user_id == creator_id:
        return True
    delegated = await one(
        "SELECT 1 FROM contest_delegations WHERE session_id=? AND user_id=?",
        (session_id, user_id)
    )
    if delegated:
        return True
    return await is_group_creator(bot, chat_id, user_id)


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


async def _private_draft(user_id, bot=None):
    own = await one(
        "SELECT id,chat_id,creator_id,mode,answer_mode,state,pending_json,duration,mute_noise "
        "FROM contest_drafts WHERE creator_id=? AND state NOT IN ('launched','cancelled') "
        "ORDER BY id DESC LIMIT 1", (user_id,)
    )
    if own and own[5] in ("question", "options", "delete_number", "ai_count_input"):
        return own
    if bot is None:
        return own
    rows = await all_rows(
        "SELECT d.id,d.chat_id,d.creator_id,d.mode,d.answer_mode,d.state,d.pending_json,d.duration,d.mute_noise "
        "FROM contest_drafts d JOIN contest_sessions s ON s.draft_id=d.id "
        "WHERE s.status='awaiting_more' AND d.state NOT IN ('launched','cancelled') "
        "ORDER BY s.id DESC"
    )
    for row in rows:
        session = await one("SELECT id FROM contest_sessions WHERE draft_id=? AND status='awaiting_more'", (row[0],))
        if session and await _can_stop(bot, session[0], user_id):
            return row
    return None


async def _can_edit_draft(bot, draft, user_id: int) -> bool:
    if not draft:
        return False
    if int(draft[2]) == user_id:
        return True
    # بعد الإطلاق: الموكَّل ومالك المجموعة يقدرون يضيفون أسئلة للمسابقة الجارية.
    session = await one(
        "SELECT id FROM contest_sessions WHERE draft_id=? AND status IN ('active','paused','awaiting_more')",
        (draft[0],),
    )
    return bool(session and await _can_control_contest(bot, session[0], user_id))


async def _ask_question(message, draft_id):
    await execute("UPDATE contest_drafts SET state='question',pending_json=NULL WHERE id=?", (draft_id,))
    await message.answer(f"{custom_emoji('✍️', 1)} أرسل نص السؤال التالي الآن.")


@router.message(Command("contests"))
@router.message(F.text == "المسابقات")
@router.message(F.text == ".المسابقات")
async def contests_entry(message: Message):
    if message.chat.type == "private":
        await message.answer("افتح قسم المسابقات من داخل المجموعة أولاً.")
        return
    username = await _get_bot_username(message.bot)
    await message.answer(
        f"{custom_emoji('🏆', 0)} <b>المسابقات</b>\nاختر طريقة إعداد المسابقة:",
        reply_markup=_group_setup_keyboard(username, message.chat.id)
    )


@router.message(CommandStart(deep_link=True), F.text.regexp(CONTEST_START_PATTERN))
async def contest_deep_start(message: Message, command: CommandStart):
    payload = (command.args or "").strip()
    match = re.fullmatch(r"contest_(manual|ai)_(-?\d+)_(\d+)", payload)
    more = re.fullmatch(r"contest_more_(\d+)", payload)
    if not match and not more:
        return
    if message.chat.type != "private" or not message.from_user:
        return
    if more:
        session_id = int(more.group(1))
        session = await one("SELECT draft_id,chat_id,current_no FROM contest_sessions WHERE id=? AND status='awaiting_more'", (session_id,))
        if not session or not await _can_control_contest(message.bot, session_id, message.from_user.id):
            await message.answer("إضافة الأسئلة متاحة لمن أعدّ المسابقة أو مالك المجموعة أو من وُكّل.")
            return
        await execute("UPDATE contest_drafts SET state='ready' WHERE id=?", (session[0],))
        await message.answer("📝 أرسل أسئلة إضافية لهذه المسابقة، ثم اضغط «العودة للمسابقة».",
            reply_markup=_append_keyboard(session[0]))
        return
    mode, chat_raw, owner_raw = match.groups()
    chat_id, expected_owner = int(chat_raw), int(owner_raw)
    if message.from_user.id != expected_owner and not await _channel_admin_link(message.bot, chat_id, message.from_user.id):
        await message.answer("رابط إعداد المسابقة يخص صاحب الأمر الذي فتحه في المجموعة.")
        return
    if not await _can_create_contest(message.bot, chat_id, message.from_user.id, mode):
        required = "مالك أساسي وما فوق"
        await message.answer(f"⛔ إعداد هذه المسابقة متاح لرتبة {required} في المجموعة.")
        return
    # يقدر يسوي أكثر من مسابقة بنفس القروب (حتى لو وحدة قديمة انحذفت رسالتها وما انتهت).
    draft_insert = await execute(
        "INSERT INTO contest_drafts(chat_id,creator_id,mode,state) VALUES(?,?,?,'answer_mode')",
        (chat_id, message.from_user.id, mode),
    )
    draft_id = draft_insert.lastrowid
    if mode == "manual":
        await message.answer(
            f"{custom_emoji('📝', 1)} <b>إعداد مسابقة جديدة</b>\nاختر طريقة استقبال الإجابات:",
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


async def _channel_admin_link(bot, chat_id: int, user_id: int) -> bool:
    """بالقناة الأمر ينحسب لمالكها؛ فأي مشرف بالقناة يقدر يكمل رابط الإعداد بنفسه."""
    from zina.channel_bridge import _is_channel_admin
    from zina.roles import is_channel

    return await is_channel(bot, chat_id) and await _is_channel_admin(bot, chat_id, user_id)


_answered_callbacks: OrderedDict[str, float] = OrderedDict()


async def _safe_callback_answer(q: CallbackQuery, text=None, show_alert=False):
    now = time.monotonic()
    while _answered_callbacks:
        _callback_id, created_at = next(iter(_answered_callbacks.items()))
        if now - created_at <= 300:
            break
        _answered_callbacks.popitem(last=False)
    if q.id in _answered_callbacks:
        if show_alert and text and q.message:
            try:
                await q.message.answer(text)
            except TelegramAPIError:
                pass
        return
    _answered_callbacks[q.id] = now
    try:
        await q.answer(text, show_alert=show_alert)
    except TelegramAPIError:
        # Keep action processing independent from a failed/expired callback response.
        if show_alert and text and q.message:
            try:
                await q.message.answer(text)
            except TelegramAPIError:
                pass


@router.callback_query(F.data.startswith("ct:"))
async def contest_callbacks(q: CallbackQuery):
    parts = q.data.split(":")
    action = parts[1]
    # Answer buttons need result-specific callback feedback; acknowledge all
    # configuration/control actions immediately to keep their UI responsive.
    if action != "answer":
        await _safe_callback_answer(q)
    user_id = q.from_user.id

    if action == "correct":
        index = int(parts[2])
        draft_id = int(parts[3])
        d = await _draft(draft_id)
        if not d or not await _can_edit_draft(q.bot, d, user_id) or d[5]!="correct":
            await _safe_callback_answer(q, "انتهت خطوة اختيار الإجابة.", show_alert=True)
            return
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
            await q.message.answer("إدارة المسابقة:",reply_markup=_draft_keyboard(draft_id,number,bool(d[8])))
        await _safe_callback_answer(q, "تم حفظ الإجابة الصحيحة.")
        return

    if action == "purge":
        try:
            chat_id = int(parts[2])
        except (IndexError, ValueError):
            return
        if not await can_purge_drafts(q.bot, chat_id, user_id):
            await _safe_callback_answer(q, "مسح المسودات لمالك المجموعة أو من بدأ المسابقة.", show_alert=True)
            return
        result = await purge_contest_drafts(chat_id)
        try:
            await q.message.edit_reply_markup(reply_markup=None)
        except (TelegramAPIError, AttributeError):
            pass
        try:
            await q.message.answer(purge_report(result))
        except (TelegramAPIError, AttributeError):
            pass
        await _safe_callback_answer(q, "تم مسح المسودات.")
        return

    if action == "finish":
        session_id=int(parts[2])
        s=await one("SELECT status FROM contest_sessions WHERE id=?",(session_id,))
        if not s or not await _can_control_contest(q.bot, session_id, user_id):
            await _safe_callback_answer(
                q,
                "إنهاء المسابقة متاح لمالك المجموعة أو بادئ المسابقة أو من وكّله.",
                show_alert=True,
            )
            return
        if not can_transition_contest(s[0], "finish"):
            await _safe_callback_answer(q, "هذه المسابقة منتهية بالفعل.", show_alert=True)
            return
        finished=await _finish_contest(
            q.bot,session_id,getattr(q.message, "message_id", None) if q.message else None
        )
        await _safe_callback_answer(q, "تم إنهاء المسابقة." if finished else "المسابقة منتهية بالفعل.",show_alert=not finished)
        return

    if action == "appendquestion":
        draft_id = int(parts[2])
        d = await _draft(draft_id)
        if not d or not await _can_edit_draft(q.bot, d, user_id):
            await _safe_callback_answer(
                q, "هذه المسابقة ليست لك أو لا تملك صلاحية تعديلها.", show_alert=True
            )
            return
        await _ask_question(q.message, draft_id)
        await _safe_callback_answer(q)
        return

    if action == "appenddone":
        draft_id = int(parts[2])
        d = await _draft(draft_id)
        if not d or not await _can_edit_draft(q.bot, d, user_id):
            await _safe_callback_answer(
                q, "هذه المسابقة ليست لك أو لا تملك صلاحية تعديلها.", show_alert=True
            )
            return
        session=await one("SELECT id,chat_id,question_message_id,current_no FROM contest_sessions WHERE draft_id=? AND status='awaiting_more'",(draft_id,))
        if not session or not await _can_control_contest(q.bot, session[0], user_id):
            await _safe_callback_answer(
                q, "لا توجد مسابقة تنتظر استكمال الأسئلة.", show_alert=True
            )
            return
        total=await one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?",(draft_id,))
        if total[0] <= session[3]:
            await _safe_callback_answer(
                q, "أضف سؤالاً واحداً على الأقل قبل العودة للمسابقة.", show_alert=True
            )
            return
        await execute("UPDATE contest_drafts SET state='launched' WHERE id=?",(draft_id,))
        await execute("UPDATE contest_sessions SET status='active' WHERE id=?",(session[0],))
        try:
            await q.bot.edit_message_reply_markup(
                session[1], session[2], reply_markup=_session_keyboard(session[0], "active")
            )
        except TelegramAPIError:
            log.exception("Could not restore next-question control for session %s", session[0])
            await q.answer("تعذر تحديث رسالة نتيجة السؤال؛ أعد المحاولة من الرسالة نفسها.", show_alert=True)
            return
        await q.message.answer("✅ تمت إضافة الأسئلة. زر «إرسال السؤال التالي» موجود في رسالة نتيجة السؤال الأخير.")
        return

    if action == "answer":
        try:
            session_id, qno, option = map(int, parts[2:5])
        except (TypeError, ValueError):
            await _safe_callback_answer(q, "زر الإجابة غير صالح.", show_alert=True)
            return
        # Acknowledge immediately so Telegram never leaves the button spinning
        # while the answer is being checked and recorded.
        await _safe_callback_answer(q)
        try:
            await _record_answer(q, session_id, qno, option)
        except Exception:
            log.exception(
                "Could not process answer callback for session %s question %s",
                session_id,
                qno,
            )
            if q.message:
                try:
                    await q.message.answer("تعذر تسجيل إجابتك الآن. أعد المحاولة قبل انتهاء الوقت.")
                except TelegramAPIError:
                    log.info("Could not report contest answer failure to chat")
        return

    if action in ("mode", "numberstyle", "cat", "level", "count", "aimode", "aidigit"):
        draft_id = int(parts[-1])
        d = await _draft(draft_id)
        if not d or d[2] != user_id:
            await _safe_callback_answer(q, "هذه المسودة ليست لك.", show_alert=True)
            return
        expected_states = {
            "mode": "answer_mode", "numberstyle": "answer_mode", "cat": "answer_mode",
            "level": "ai_level", "count": "ai_count", "aimode": "ai_answer_mode",
            "aidigit": "ai_digit_mode",
        }
        manual_actions = {"mode", "numberstyle"}
        if (d[5] != expected_states[action]
                or (action in manual_actions and d[3] != "manual")
                or (action not in manual_actions and d[3] != "ai")):
            await _safe_callback_answer(
                q, "انتهت هذه الخطوة أو تم اختيارها بالفعل.", show_alert=True
            )
            return
        if action == "mode":
            mode = parts[2]
            if mode == "number":
                await q.message.edit_text(
                    "اختر الأرقام التي تقبلها المسابقة:",
                    reply_markup=_number_style_keyboard(draft_id, "numberstyle"),
                )
            elif mode == "buttons":
                await execute("UPDATE contest_drafts SET answer_mode='buttons',state='question' WHERE id=?", (draft_id,))
                await q.message.edit_text(f"{custom_emoji('✍️', 1)} أرسل نص السؤال الأول.")
            else:
                await _safe_callback_answer(q, "نوع الإجابة غير صالح.", show_alert=True)
        elif action == "numberstyle":
            style = "number" if parts[2] == "both" else "number_en"
            await execute("UPDATE contest_drafts SET answer_mode=?,state='question' WHERE id=?", (style,draft_id))
            await q.message.edit_text(f"{custom_emoji('✍️', 1)} أرسل نص السؤال الأول.")
        elif action == "cat":
            category = CATEGORIES[int(parts[2])]
            await execute("UPDATE contest_drafts SET pending_json=?,state='ai_level' WHERE id=?", (json.dumps({"category":category},ensure_ascii=False),draft_id))
            await q.message.edit_text("اختر مستوى الأسئلة:", reply_markup=_kb([
                [InlineKeyboardButton(text=level,callback_data=f"ct:level:{i}:{draft_id}")] for i,level in enumerate(LEVELS)
            ]))
        elif action == "level":
            pending = json.loads(d[6] or "{}")
            pending["level"] = LEVELS[int(parts[2])]
            await execute("UPDATE contest_drafts SET pending_json=?,state='ai_count' WHERE id=?", (json.dumps(pending,ensure_ascii=False),draft_id))
            await q.message.edit_text("كم سؤالاً تريد؟", reply_markup=_kb([
                [InlineKeyboardButton(text=str(n),callback_data=f"ct:count:{n}:{draft_id}")] for n in (5,10,15,20,30)
            ] + [[InlineKeyboardButton(text=str(n),callback_data=f"ct:count:{n}:{draft_id}") for n in (50,100,250)]
            ] + [[InlineKeyboardButton(text="✏️ اختيار عدد الأسئلة",callback_data=f"ct:count:custom:{draft_id}")]]))
        elif action == "count" and parts[2] == "custom":
            await execute("UPDATE contest_drafts SET state='ai_count_input' WHERE id=?", (draft_id,))
            await q.message.edit_text(f"✏️ أرسل عدد الأسئلة اللي تبيها (من 1 إلى {MAX_AI_QUESTIONS}).")
        elif action == "count":
            pending = json.loads(d[6] or "{}")
            pending["count"] = int(parts[2])
            await execute("UPDATE contest_drafts SET pending_json=?,state='ai_answer_mode' WHERE id=?", (json.dumps(pending,ensure_ascii=False),draft_id))
            await q.message.edit_text("كيف تريد استقبال الإجابات؟", reply_markup=_answer_mode_keyboard(draft_id))
        elif action == "aimode":
            selected_mode = parts[2]
            if selected_mode == "buttons":
                await execute("UPDATE contest_drafts SET state='ai_generate',answer_mode='buttons' WHERE id=?", (draft_id,))
                _start_ai_question_generation(q.message, draft_id, json.loads(d[6] or "{}"))
            elif selected_mode == "number":
                await execute("UPDATE contest_drafts SET state='ai_digit_mode' WHERE id=?", (draft_id,))
                await q.message.edit_text(
                    "اختر طريقة الأرقام التي يسمح بها القروب:",
                    reply_markup=_number_style_keyboard(draft_id, "aidigit"),
                )
            else:
                await _safe_callback_answer(q, "نوع الإجابة غير صالح.", show_alert=True)
        elif action == "aidigit":
            style = "number" if parts[2] == "both" else "number_en"
            pending = json.loads(d[6] or "{}")
            await execute("UPDATE contest_drafts SET state='ai_generate',answer_mode=? WHERE id=?", (style,draft_id))
            _start_ai_question_generation(q.message, draft_id, pending)
        return

    if action in ("add","del","duration","mute","launch"):
        draft_id=int(parts[3]) if action == "mute" and len(parts) > 3 else int(parts[2])
        d=await _draft(draft_id)
        if not d or d[2] != user_id:
            await _safe_callback_answer(q, "هذه المسودة ليست لك.", show_alert=True)
            return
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
            enabled = int(parts[2]) if len(parts) > 3 else (0 if d[8] else 1)
            await execute("UPDATE contest_drafts SET mute_noise=? WHERE id=?",(enabled,draft_id))
            count=await one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?",(draft_id,))
            await q.message.answer(
                "🧹 تنظيف الرسائل أثناء السؤال: "+("مفعّل" if enabled else "متوقف")+
                "\nتُطبّق على كل الأعضاء والمشرفين ورتب زينا، ما عدا من مُنح استثناء. "
                "قد تمنع قيود Telegram حذف رسائل بعض المشرفين.",
                reply_markup=_draft_keyboard(draft_id,count[0],bool(enabled))
            )
        elif action == "launch":
            count=await one("SELECT COUNT(*) FROM contest_questions WHERE draft_id=?",(draft_id,))
            if not count or count[0] < 1:
                await _safe_callback_answer(q, "أضف سؤالاً واحداً على الأقل.", show_alert=True)
                return
            if not await _can_create_contest(q.bot,d[1],user_id,d[3]):
                await _safe_callback_answer(
                    q, "رتبتك لا تسمح ببدء هذا النوع من المسابقات.", show_alert=True
                )
                return
            await execute("UPDATE contest_drafts SET state='launched' WHERE id=?",(draft_id,))
            session_insert = await execute(
                "INSERT INTO contest_sessions(draft_id,chat_id,creator_id,started_at) VALUES(?,?,?,?)",
                (draft_id, d[1], user_id, time.time()),
            )
            session_id = session_insert.lastrowid
            kb=_kb([[InlineKeyboardButton(text="🚀 إرسال السؤال الأول",callback_data=f"ct:next:{session_id}")],
                    [InlineKeyboardButton(text="⏸ إيقاف مؤقت",callback_data=f"ct:pause:{session_id}")],
                    [InlineKeyboardButton(text="🛑 إنهاء المسابقة",callback_data=f"ct:finish:{session_id}")]])
            try:
                intro=await q.bot.send_message(d[1],
                    f"{custom_emoji('🏆', 5)} <b>انطلقت مسابقة زينا!</b>\n\n"
                    "استعدوا للتحدي! الأسئلة ستظهر واحداً تلو الآخر، وأول إجابة صحيحة تحصد نقطة السؤال.\n"
                    "اضغطوا زر الإجابة أو أرسلوا رقم الخيار حسب طريقة المسابقة.\n\n"
                    "📌 اضغط زر «إرسال السؤال الأول» عندما تكون المجموعة مستعدة.",
                    reply_markup=kb)
            except TelegramAPIError:
                await execute("UPDATE contest_sessions SET status='failed',ended_at=? WHERE id=?",
                    (time.time(),session_id))
                await execute("UPDATE contest_drafts SET state='ready' WHERE id=?",(draft_id,))
                log.exception("Could not publish contest announcement for session %s",session_id)
                await _safe_callback_answer(q, "تعذر نشر إعلان المسابقة. تحقق من صلاحيات البوت ثم حاول مجدداً.",show_alert=True)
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
        return

    if action == "setduration":
        duration = int(parts[2])
        draft_id = int(parts[3])
        d = await _draft(draft_id)
        if not d or d[2] != user_id:
            await _safe_callback_answer(q, "ليست مسودتك.", show_alert=True)
            return
        await execute("UPDATE contest_drafts SET duration=? WHERE id=?",(duration,draft_id))
        await q.message.edit_text("✅ تم حفظ مدة الإجابة: "+("بدون مؤقت" if duration==0 else f"{duration} ثانية"))
        return

    if action == "skip":
        session_id=int(parts[2])
        s=await one("SELECT status,current_no FROM contest_sessions WHERE id=?",(session_id,))
        if not s:
            await _safe_callback_answer(q, "المسابقة غير موجودة.", show_alert=True)
            return
        if not await _can_control_contest(q.bot, session_id, user_id):
            await _safe_callback_answer(
                q, "تخطي السؤال متاح لمن أعدّ المسابقة أو مالك المجموعة أو من وُكّل.", show_alert=True,
            )
            return
        if s[0] != "active":
            await _safe_callback_answer(q, "المسابقة متوقفة أو منتهية.", show_alert=True)
            return
        skipped = await _skip_question(q.bot, session_id, s[1])
        await _safe_callback_answer(
            q, "⏭ تم تخطي السؤال." if skipped else "السؤال انحسم بالفعل.", show_alert=not skipped,
        )
        return

    if action in ("next","pause","resume"):
        session_id=int(parts[2])
        s=await one("SELECT id,draft_id,chat_id,creator_id,status,current_no,intro_message_id,question_message_id FROM contest_sessions WHERE id=?",(session_id,))
        if not s:
            await _safe_callback_answer(q, "المسابقة غير موجودة.", show_alert=True)
            return
        if action in ("pause", "resume"):
            if not await _can_control_contest(q.bot, session_id, user_id):
                await _safe_callback_answer(
                    q,
                    "التحكم بإيقاف واستكمال المسابقة متاح لمالك المجموعة أو بادئها أو من وكّله.",
                    show_alert=True,
                )
                return
        elif not await _can_control_contest(q.bot, session_id, user_id):
            await _safe_callback_answer(
                q,
                "إرسال الأسئلة متاح لمن أعدّها أو مالك المجموعة أو من وُكّل.",
                show_alert=True,
            )
            return
        if action in ("pause", "resume"):
            async with _session_lock(session_id):
                fresh=await one("SELECT status,current_no,draft_id FROM contest_sessions WHERE id=?",(session_id,))
                if not fresh or not can_transition_contest(fresh[0],action):
                    await _safe_callback_answer(q, "لا يمكن تنفيذ هذا الإجراء؛ حالة المسابقة تغيرت.",show_alert=True)
                    return
                if action=="pause":
                    await execute("UPDATE contest_sessions SET status='paused' WHERE id=? AND status='active'",(session_id,))
                    task=_question_tasks.pop((session_id,fresh[1]),None)
                    if task and not task.done():
                        task.cancel()
                    await q.message.edit_reply_markup(reply_markup=_session_keyboard(session_id,"paused"))
                    await _safe_callback_answer(q, "تم إيقاف المسابقة مؤقتاً.")
                    return
                await execute("UPDATE contest_sessions SET status='active' WHERE id=? AND status='paused'",(session_id,))
                pending=await one("SELECT sent FROM contest_questions WHERE draft_id=? AND question_no=?",(fresh[2],fresh[1]))
                if pending and pending[0] == 1:
                    await q.message.edit_reply_markup(
                        reply_markup=await _active_question_keyboard(session_id,fresh[2],fresh[1])
                    )
                    draft=await one("SELECT duration FROM contest_drafts WHERE id=?",(fresh[2],))
                    if draft and draft[0]:
                        _schedule_question_timeout(q.bot,session_id,fresh[1],draft[0])
                    await q.bot.send_message(s[2],"▶️ استؤنفت المسابقة. السؤال الحالي ما زال مفتوحاً لاستقبال الإجابات.")
                else:
                    await q.message.edit_reply_markup(reply_markup=_session_keyboard(session_id,"active"))
                await _safe_callback_answer(q, "استؤنفت المسابقة.")
                return
        if s[4] != "active":
            await _safe_callback_answer(q, "المسابقة متوقفة أو منتهية.", show_alert=True)
            return
        sent=await _publish_next(q.bot,session_id)
        await _safe_callback_answer(q, "تم إرسال السؤال التالي." if sent else "لم يُرسل سؤال جديد؛ احسم السؤال الحالي أولاً أو أضف أسئلة.",show_alert=not sent)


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


def _question_keyboard(session_id: int, answer_rows=None):
    rows = list(answer_rows or [])
    rows.append([InlineKeyboardButton(text="⏭ تخطي السؤال", callback_data=f"ct:skip:{session_id}")])
    rows.append([
        InlineKeyboardButton(text="⏸ إيقاف مؤقت", callback_data=f"ct:pause:{session_id}"),
        InlineKeyboardButton(text="🛑 إنهاء المسابقة", callback_data=f"ct:finish:{session_id}"),
    ])
    return _kb(rows)


async def _active_question_keyboard(session_id: int, draft_id: int, qno: int):
    draft = await one("SELECT answer_mode FROM contest_drafts WHERE id=?", (draft_id,))
    if not draft or draft[0] != "buttons":
        return _question_keyboard(session_id)
    question = await one(
        "SELECT options_json FROM contest_questions WHERE draft_id=? AND question_no=?",
        (draft_id, qno),
    )
    order_row = await one(
        "SELECT order_json FROM contest_question_orders WHERE session_id=? AND question_no=?",
        (session_id, qno),
    )
    if not question or not order_row:
        return _question_keyboard(session_id)
    options, order = json.loads(question[0]), json.loads(order_row[0])
    answer_rows = [[InlineKeyboardButton(
        text=f"{LETTERS[pos]} ) {options[order[pos]]}",
        callback_data=f"ct:answer:{session_id}:{qno}:{order[pos]}",
    )] for pos in range(4)]
    return _question_keyboard(session_id, answer_rows)


def _answer_mode_keyboard(draft_id: int):
    return _kb([
        [InlineKeyboardButton(text="🔢 إرسال رقم الإجابة", callback_data=f"ct:aimode:number:{draft_id}")],
        [InlineKeyboardButton(text="🔘 الضغط على أزرار الإجابة", callback_data=f"ct:aimode:buttons:{draft_id}")],
    ])


def _number_style_keyboard(draft_id: int, action: str):
    return _kb([
        [InlineKeyboardButton(text="١ ٢ ٣ ٤ أو 1 2 3 4", callback_data=f"ct:{action}:both:{draft_id}")],
        [InlineKeyboardButton(text="1 2 3 4 فقط", callback_data=f"ct:{action}:english:{draft_id}")],
    ])


def answer_option_labels(answer_mode: str) -> tuple[str, str, str, str]:
    if answer_mode == "buttons":
        return LETTERS
    if answer_mode == "number":
        return ("١", "٢", "٣", "٤")
    return ("1", "2", "3", "4")


def randomized_option_order(correct_index: int, previous_correct_position: int | None) -> list[int]:
    order = list(range(4))
    random.shuffle(order)
    if previous_correct_position is not None and order.index(correct_index) == previous_correct_position:
        alternatives = [index for index in range(4) if index != previous_correct_position]
        target = random.choice(alternatives)
        old_position = order.index(correct_index)
        order[old_position], order[target] = order[target], order[old_position]
    return order


def _start_ai_question_generation(message, draft_id, pending):
    task = asyncio.create_task(_run_ai_question_generation(message, draft_id, pending))
    _ai_generation_tasks.add(task)
    task.add_done_callback(_ai_generation_tasks.discard)


async def _run_ai_question_generation(message, draft_id, pending):
    try:
        await message.edit_text("⏳ جارٍ إعداد الأسئلة بالذكاء الاصطناعي...")
    except TelegramAPIError:
        pass
    await _generate_ai_questions(message, draft_id, pending)


async def _generate_ai_questions(message,draft_id,pending):
    if not _ai:
        await message.answer("لم يتم ربط الذكاء الاصطناعي. أضف GROQ_API_KEY إلى أسرار الاستضافة ثم أعد إعداد المسابقة.")
        await execute("UPDATE contest_drafts SET state='ai_error' WHERE id=?", (draft_id,))
        return
    count=max(1, min(int(pending["count"]), MAX_AI_QUESTIONS))

    async def ask_batch(batch, avoid, part):
        prompt=("أنشئ أسئلة اختيار من متعدد باللغة العربية بصيغة JSON فقط، مصفوفة عناصرها "
            "question ونص السؤال، options أربعة نصوص، correct_index رقم من 0 إلى 3. "
            f"المجال: {pending['category']}، المستوى: {pending['level']}، العدد: {batch}. "
            "اجعل الأسئلة دقيقة ومتنوعة وغير مكررة، ولا تضع أي نص خارج JSON."
            + (f" هذه الدفعة رقم {part}: خذ مواضيع فرعية مختلفة عن الدفعات الثانية." if part > 1 else "")
            + (f" لا تكرر هذه الأسئلة: {avoid}" if avoid else ""))
        result=await _ai.chat.completions.create(model=_ai_model,messages=[
            {"role":"system","content":"أنت مولّد أسئلة مسابقات. أخرج JSON صحيحاً فقط، ولا تخمّن إجابات مشكوكاً فيها."},
            {"role":"user","content":prompt}],temperature=0.35,max_tokens=7000)
        raw=result.choices[0].message.content or ""
        raw=re.sub(r"^\s*```(?:json)?|\`\`\`\s*$","",raw.strip(),flags=re.IGNORECASE)
        data=json.loads(raw)
        if not isinstance(data, list):
            raise TypeError("expected list")
        return data

    try:
        clean = []
        seen = set()
        attempts = 0
        last_progress = 0
        # الأعداد الكبيرة تنقسم دفعات (كل رد يظل قصير وما ينقطع)، وكل جولة فيها لين 4 دفعات مع بعض.
        while len(clean) < count and attempts < (count // AI_BATCH_SIZE) + 3:
            missing = count - len(clean)
            sizes = []
            while missing > 0 and len(sizes) < AI_PARALLEL_BATCHES:
                sizes.append(min(AI_BATCH_SIZE, missing))
                missing -= sizes[-1]
            attempts += len(sizes)
            avoid = "؛ ".join(q for q, _o, _c in clean[-30:])
            results = await asyncio.gather(
                *(ask_batch(size, avoid, attempts - len(sizes) + i + 1) for i, size in enumerate(sizes)),
                return_exceptions=True,
            )
            if not clean and all(isinstance(r, Exception) for r in results):
                raise results[0]
            for data in results:
                if isinstance(data, Exception):
                    log.info("AI contest batch failed: %s", data)
                    continue
                for item in data:
                    try:
                        question=str(item["question"]).strip()
                        options=[str(x).strip() for x in item["options"]]
                        correct=int(item["correct_index"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    key=normalize_question(question) or question.casefold()
                    if (question and len(question) <= 500 and len(options) == 4
                            and all(option and len(option) <= 55 for option in options)
                            and len({option.casefold() for option in options}) == 4
                            and 0 <= correct < 4 and key not in seen):
                        seen.add(key)
                        clean.append((question, options, correct))
                    if len(clean) >= count:
                        break
                if len(clean) >= count:
                    break
            if count > AI_BATCH_SIZE * AI_PARALLEL_BATCHES and len(clean) < count and len(clean) != last_progress:
                last_progress = len(clean)
                try:  # عداد تقدم للأعداد الكبيرة
                    await message.edit_text(f"⏳ جارٍ إعداد الأسئلة بالذكاء الاصطناعي... {len(clean)}/{count}")
                except Exception:
                    pass
        if not clean:
            raise ValueError("empty question set")
        for n,(question,options,correct) in enumerate(clean,1):
            await execute("INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) VALUES(?,?,?,?,?)",
                (draft_id,n,question,json.dumps(options,ensure_ascii=False),correct))
        await execute("UPDATE contest_drafts SET state='ready' WHERE id=?",(draft_id,))
        await message.answer(f"✅ تم إنشاء وحفظ {len(clean)} سؤالاً. يمكنك تجهيز المدة ثم بدء المسابقة.",
            reply_markup=_draft_keyboard(draft_id,len(clean),bool((await _draft(draft_id))[8])))
    except Exception:
        log.exception("AI contest generation failed")
        await execute("UPDATE contest_drafts SET state='ai_error' WHERE id=?",(draft_id,))
        await message.answer("تعذر إنشاء الأسئلة أو التحقق من تنسيقها. أعد المحاولة أو استخدم وضع أسئلة.")


async def _publish_next(bot,session_id):
    async with _session_lock(session_id):
        return await _publish_next_locked(bot,session_id)


async def _publish_next_locked(bot,session_id):
    s=await one("SELECT draft_id,chat_id,status,current_no,question_message_id FROM contest_sessions WHERE id=?",(session_id,))
    if not s or s[2] != "active":
        return False
    draft_id,chat_id,_,current_no,previous_message_id=s
    if current_no:
        previous=await one("SELECT sent FROM contest_questions WHERE draft_id=? AND question_no=?",(draft_id,current_no))
        if previous and previous[0] == 1:
            return False
    question=await one("SELECT question_no,question,options_json,correct_index,sent FROM contest_questions WHERE draft_id=? AND question_no>? ORDER BY question_no LIMIT 1",(draft_id,current_no))
    if not question:
        await execute("UPDATE contest_sessions SET status='awaiting_more' WHERE id=?",(session_id,))
        try:
            username = await _get_bot_username(bot)
            link = f"https://t.me/{username}?start=contest_more_{session_id}"
            await bot.send_message(chat_id, "🏁 انتهت الأسئلة المحفوظة حالياً. ماذا تريد أن تفعل؟",
                reply_markup=_kb([[InlineKeyboardButton(text="➕ إضافة أسئلة",url=link)],
                                  [InlineKeyboardButton(text="🏆 إنهاء وعرض النتيجة النهائية",callback_data=f"ct:finish:{session_id}")]]))
        except TelegramAPIError:
            await execute("UPDATE contest_sessions SET status='active' WHERE id=? AND status='awaiting_more'", (session_id,))
            log.exception("Could not publish contest continuation prompt for session %s", session_id)
        return False
    qno,text,options_json,correct,_sent=question
    options=json.loads(options_json)
    previous_position = None
    if current_no:
        previous = await one(
            "SELECT q.correct_index,o.order_json FROM contest_questions q "
            "JOIN contest_question_orders o ON o.session_id=? AND o.question_no=q.question_no "
            "WHERE q.draft_id=? AND q.question_no=?",
            (session_id,draft_id,current_no),
        )
        if previous:
            previous_order = json.loads(previous[1])
            if previous[0] in previous_order:
                previous_position = previous_order.index(previous[0])
    order = randomized_option_order(correct, previous_position)
    display=[options[i] for i in order]
    await execute("UPDATE contest_sessions SET current_no=? WHERE id=?",(qno,session_id))
    await execute("UPDATE contest_questions SET sent=1 WHERE draft_id=? AND question_no=?",(draft_id,qno))
    await execute("INSERT OR REPLACE INTO contest_question_orders(session_id,question_no,order_json) VALUES(?,?,?)",
        (session_id,qno,json.dumps(order)))
    draft=await one("SELECT answer_mode,duration FROM contest_drafts WHERE id=?",(draft_id,))
    answer_mode = draft[0]
    answer_rows = []
    labels = answer_option_labels(answer_mode)
    if answer_mode == "buttons":
        answer_rows = [[InlineKeyboardButton(
            text=f"{labels[pos]} ) {display[pos]}",
            callback_data=f"ct:answer:{session_id}:{qno}:{order[pos]}"
        )] for pos in range(4)]
        answer_instruction = "🔘 اضغط على زر الإجابة الصحيحة."
    elif answer_mode == "number":
        answer_instruction = "🔢 أرسل رقم الخيار الظاهر؛ نقبل الأرقام العربية أو الإنجليزية."
    else:
        answer_instruction = "🔢 أرسل رقم الخيار الظاهر بالأرقام الإنجليزية فقط."
    keyboard = _question_keyboard(session_id, answer_rows)
    try:
        if draft[1]:
            answer_instruction += f"\n⏱ الوقت المتاح: {draft[1]} ثانية."

        sent_message=await bot.send_message(
            chat_id,
            f"{custom_emoji('🏆', 4)} <b>المسابقة — السؤال {qno}</b>\n\n{html.escape(text)}\n\n"+
            "\n".join(f"{labels[i]} ) {html.escape(display[i])}" for i in range(4))+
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
    if current_no and previous_message_id:
        try:
            await bot.delete_message(chat_id, previous_message_id)
        except TelegramAPIError:
            log.info("Could not delete previous contest question message %s in %s", previous_message_id, chat_id)
    if current_no == 0:
        intro = await one("SELECT intro_message_id FROM contest_sessions WHERE id=?", (session_id,))
        if intro and intro[0]:
            try:
                await bot.delete_message(chat_id, intro[0])
            except TelegramAPIError:
                try:
                    await bot.unpin_chat_message(chat_id, intro[0])
                    await bot.delete_message(chat_id, intro[0])
                except TelegramAPIError:
                    log.info("Could not remove the initial contest announcement in %s", chat_id)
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


async def _close_question(bot, session_id, qno, winner_id, display_name, answer_event=None, skipped=False):
    async with _session_lock(session_id):
        return await _close_question_locked(
            bot, session_id, qno, winner_id, display_name, answer_event, skipped
        )


async def _skip_question(bot, session_id, qno) -> bool:
    """«⏭ تخطي السؤال»: reveal the correct answer, then send the next question."""
    if not qno or not await _close_question(bot, session_id, qno, None, None, skipped=True):
        return False
    # Keep the reveal message on screen: the next question must not delete it.
    await execute("UPDATE contest_sessions SET question_message_id=NULL WHERE id=?", (session_id,))
    await _publish_next(bot, session_id)
    return True


async def _close_question_locked(bot, session_id, qno, winner_id, display_name, answer_event=None, skipped=False):
    session = await one(
        "SELECT chat_id,question_message_id,draft_id,status,current_no "
        "FROM contest_sessions WHERE id=?", (session_id,)
    )
    if not session or session[3] != "active" or session[4] != qno:
        return False
    question = await one(
        "SELECT question,options_json,correct_index,sent FROM contest_questions "
        "WHERE draft_id=? AND question_no=?", (session[2], qno)
    )
    if not question or question[3] != 1:
        return False
    closed = await execute(
        "UPDATE contest_questions SET sent=2 WHERE draft_id=? AND question_no=? AND sent=1 "
        "AND EXISTS (SELECT 1 FROM contest_sessions "
        "WHERE id=? AND status='active' AND current_no=?)",
        (session[2], qno, session_id, qno),
    )
    if closed.rowcount != 1:
        return False
    task = _question_tasks.pop((session_id, qno), None)
    if task and task is not asyncio.current_task() and not task.done():
        task.cancel()

    options = json.loads(question[1])
    correct_text = html.escape(options[question[2]])
    if winner_id:
        winner_insert = await execute(
            "INSERT OR IGNORE INTO contest_winners "
            "(session_id,question_no,user_id,display_name,answered_at) VALUES(?,?,?,?,?)",
            (session_id, qno, winner_id, display_name, time.time()),
        )
        if winner_insert.rowcount != 1:
            return False
        rank = await one(
            "SELECT role FROM roles WHERE chat_id=? AND user_id=?",
            (session[0], winner_id),
        )
        rank_label = rank[0] if rank else "عضو"
        await execute(
            "INSERT INTO contest_scores(session_id,user_id,display_name,rank_label,points) "
            "VALUES(?,?,?,?,1) ON CONFLICT(session_id,user_id) DO UPDATE SET "
            "display_name=excluded.display_name,rank_label=excluded.rank_label,points=points+1",
            (session_id, winner_id, display_name, rank_label),
        )
        result_text = (
            f"{custom_emoji('✅', 6)} <b>انتهى السؤال {qno}</b>\n"
            f"الإجابة الصحيحة: <b>{correct_text}</b>\n"
            f"🏆 أول إجابة صحيحة: <b>{html.escape(display_name)}</b> — حصل على نقطة."
        )
        if answer_event:
            await _safe_callback_answer(answer_event, "✅ إجابة صحيحة! سُجلت لك نقطة.")
    elif skipped:
        result_text = (
            f"⏭ <b>تم تخطي السؤال {qno}</b>\n"
            f"الإجابة الصحيحة: <b>{correct_text}</b>"
        )
    else:
        result_text = (
            f"{custom_emoji('⏳', 7)} <b>انتهى وقت السؤال {qno}</b> ولا أحد جاوب صح.\n"
            f"✅ الإجابة الصحيحة: <b>{correct_text}</b>\nلم تُسجل نقطة لهذا السؤال."
        )
    markup = None if skipped else _session_keyboard(session_id, "active")
    try:
        if session[1]:
            await bot.edit_message_text(
                chat_id=session[0], message_id=session[1], text=result_text,
                reply_markup=markup,
            )
        else:
            await bot.send_message(session[0], result_text, reply_markup=markup)
    except TelegramAPIError:
        log.exception("Could not update result on question message for session %s", session_id)
        try:
            await bot.send_message(session[0], result_text, reply_markup=markup)
        except TelegramAPIError:
            log.exception("Could not send result message for contest session %s", session_id)
    return True


async def _submit_answer_feedback(event, text):
    if isinstance(event, CallbackQuery):
        # The answer-button handler acknowledges callbacks before database work;
        # show result feedback in-chat if the callback was already acknowledged.
        await _safe_callback_answer(event, text, show_alert=True)
    elif isinstance(event, Message):
        await event.reply(text)


async def _cleanup_numeric_message(event, mute_noise: bool):
    if not mute_noise or not isinstance(event, Message) or not event.from_user:
        return
    if await has_bot_role(event.chat.id, event.from_user.id) or await is_exempt(event.chat.id, event.from_user.id):
        return
    try:
        await event.delete()
    except TelegramAPIError:
        pass


async def _record_answer(event, session_id, qno, option):
    session = await one(
        "SELECT contest_sessions.chat_id,contest_sessions.current_no,contest_sessions.status,"
        "contest_sessions.draft_id,contest_drafts.answer_mode,contest_drafts.mute_noise "
        "FROM contest_sessions JOIN contest_drafts "
        "ON contest_sessions.draft_id=contest_drafts.id "
        "WHERE contest_sessions.id=?",
        (session_id,),
    )
    if not session or session[2] != "active" or session[1] != qno:
        await _submit_answer_feedback(event, "انتهى هذا السؤال.")
        return False
    question = await one(
        "SELECT correct_index,sent FROM contest_questions WHERE draft_id=? AND question_no=?",
        (session[3], qno),
    )
    if not question or question[1] != 1:
        await _submit_answer_feedback(event, "انتهى وقت السؤال أو تم حسمه بالفعل.")
        return False
    user = event.from_user
    if not user or user.is_bot:
        return False

    attempt = await execute(
        "INSERT OR IGNORE INTO contest_attempts "
        "(session_id,question_no,user_id,selected_index,created_at) "
        "SELECT ?,?,?,?,? WHERE EXISTS ("
        "SELECT 1 FROM contest_sessions s JOIN contest_questions q ON q.draft_id=s.draft_id "
        "WHERE s.id=? AND s.status='active' AND s.current_no=? "
        "AND q.question_no=? AND q.sent=1)",
        (session_id, qno, user.id, option, time.time(), session_id, qno, qno),
    )
    if attempt.rowcount != 1:
        previous = await one(
            "SELECT 1 FROM contest_attempts WHERE session_id=? AND question_no=? AND user_id=?",
            (session_id, qno, user.id),
        )
        await _submit_answer_feedback(
            event,
            "لايمكنك الاجابة اكثر من مرة" if previous
            else "انتهى السؤال قبل تسجيل إجابتك.",
        )
        await _cleanup_numeric_message(event, bool(session[5]))
        return False

    if option != question[0]:
        await _submit_answer_feedback(event, "إجابة خاطئة.")
        await _cleanup_numeric_message(event, bool(session[5]))
        return False

    name = user.full_name or "عضو"
    won = await _close_question(
        event.bot, session_id, qno, user.id, name,
        answer_event=event if isinstance(event, CallbackQuery) else None,
    )
    if not won:
        await _submit_answer_feedback(event, "حُسم السؤال بإجابة متسابق آخر.")
        await _cleanup_numeric_message(event, bool(session[5]))
        return False
    if isinstance(event, Message):
        await _submit_answer_feedback(event, "✅ إجابة صحيحة! سُجلت لك نقطة.")
    await _cleanup_numeric_message(event, bool(session[5]))
    return True


@router.message(F.text.in_({"توكيل", ".توكيل"}))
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

    session_id, _contest_creator_id = session
    if not await _can_delegate_contest(message.bot, session_id, message.from_user.id):
        await message.reply("التوكيل متاح لمالك المجموعة أو الشخص الذي بدأ المسابقة فقط.")
        return

    await execute(
        "INSERT OR IGNORE INTO contest_delegations(session_id,user_id,granted_by) VALUES(?,?,?)",
        (session_id, target.id, message.from_user.id)
    )
    await message.reply(
        f"✅ تم توكيل {html.escape(target.full_name or 'عضو')} "
        "للتحكم بالمسابقة: إرسال الأسئلة، التخطي، الإيقاف المؤقت، الاستكمال، الإنهاء، وإضافة أسئلة."
    )


async def _numeric_target_session(message: Message):
    """لو فيه أكثر من مسابقة شغالة: اللي رديت على سؤالها، وإلا أحدث وحدة سؤالها مفتوح."""
    rows = await all_rows(
        "SELECT s.id,s.current_no,s.draft_id,s.status,s.question_message_id,d.answer_mode,"
        "EXISTS(SELECT 1 FROM contest_questions q WHERE q.draft_id=s.draft_id "
        "AND q.question_no=s.current_no AND q.sent=1) "
        "FROM contest_sessions s JOIN contest_drafts d ON d.id=s.draft_id "
        "WHERE s.chat_id=? AND s.status='active' ORDER BY s.id DESC",
        (message.chat.id,),
    )
    if not rows:
        return None
    replied = getattr(getattr(message, "reply_to_message", None), "message_id", None)
    if replied:
        for row in rows:
            if row[4] == replied:
                return row[:4]
    numeric = [row for row in rows if row[5] in ("number", "number_en")] or rows
    open_now = [row for row in numeric if row[6]]
    return (open_now or numeric)[0][:4]


@router.message(NumericContestFilter(), F.text.regexp(r"^\s*[1-4١٢٣٤]\s*$"))
async def numeric_contest_answer(message:Message):
    if message.chat.type == "private" or not message.from_user or message.from_user.is_bot:
        return
    s = await _numeric_target_session(message)
    if not s:
        return
    d=await one("SELECT answer_mode,mute_noise FROM contest_drafts WHERE id=?",(s[2],))
    raw = message.text.strip()
    if d[0] == "number_en" and any(character in raw for character in "٠١٢٣٤"):
        await message.reply("اكتب رقم الإجابة بالأرقام الإنجليزية فقط: 1 أو 2 أو 3 أو 4.")
        await _cleanup_numeric_message(message, bool(d[1]))
        return
    raw_number = raw.translate(str.maketrans("٠١٢٣٤", "01234"))
    order_row=await one("SELECT order_json FROM contest_question_orders WHERE session_id=? AND question_no=?",(s[0],s[1]))
    if not order_row:
        await message.reply("تعذر تحديد ترتيب الخيارات؛ أرسل الإجابة مرة أخرى بعد ظهور السؤال.")
        await _cleanup_numeric_message(message, bool(d[1]))
        return
    order=json.loads(order_row[0])
    original_index=map_numeric_answer(int(raw_number),order)
    if original_index is None:
        await message.reply("أرسل رقماً من 1 إلى 4.")
        await _cleanup_numeric_message(message, bool(d[1]))
        return
    await _record_answer(message,s[0],s[1],original_index)


@router.message(F.text.regexp(r"^(?:كتم الكل|\.كتم الكل)$"))
async def toggle_contest_cleanup(message:Message):
    if message.chat.type == "private" or not message.from_user:
        return
    if not await _can_control(message.bot,message.chat.id,message.from_user.id):
        await message.reply("هذا الأمر للمالك الأساسي والرتب الأعلى.")
        return
    rows=await all_rows("SELECT id,draft_id FROM contest_sessions WHERE chat_id=? AND status IN ('active','paused')",(message.chat.id,))
    if not rows:
        await message.reply("لا توجد مسابقة قائمة.")
        return
    for _session_id, draft_id in rows:
        await execute("UPDATE contest_drafts SET mute_noise=1 WHERE id=?",(draft_id,))
    await message.reply("🧹 تم تفعيل تنظيف المحادثة أثناء الأسئلة.")


@router.message(F.text.regexp(r"^(?:إلغاء كتم الكل|الغاء كتم الكل|\.الغاء كتم الكل)$"))
async def disable_contest_cleanup(message:Message):
    if message.chat.type == "private" or not message.from_user:
        return
    if not await _can_control(message.bot,message.chat.id,message.from_user.id):
        await message.reply("هذا الأمر للمالك الأساسي والرتب الأعلى.")
        return
    rows=await all_rows("SELECT draft_id FROM contest_sessions WHERE chat_id=? AND status IN ('active','paused')",(message.chat.id,))
    for (draft_id,) in rows:
        await execute("UPDATE contest_drafts SET mute_noise=0 WHERE id=?", (draft_id,))
    await message.reply("تم إيقاف تنظيف المحادثة.")


END_CONTEST_TEXTS = {"انهاء المسابقة", "إنهاء المسابقة", "انهاء المسابقات", "إنهاء المسابقات"}


@router.message(F.chat.type.in_({"group", "supergroup", "channel"}), F.text.func(lambda t: (t or "").strip().lstrip(".") in END_CONTEST_TEXTS))
async def end_contest_command(message: Message):
    """«انهاء المسابقة»: لو رسالة المسابقة انحذفت. بالرد على سؤالها ← هي بس، وإلا كل اللي تقدر تنهيها."""
    if not message.from_user:
        return
    rows = await all_rows(
        "SELECT id,question_message_id,intro_message_id FROM contest_sessions "
        "WHERE chat_id=? AND status IN ('active','paused','awaiting_more') ORDER BY id",
        (message.chat.id,),
    )
    if not rows:
        await message.reply("لا توجد مسابقة قائمة في هذه المجموعة.")
        return
    replied = getattr(message.reply_to_message, "message_id", None)
    chosen = [row for row in rows if replied and replied in (row[1], row[2])] or rows
    allowed = [row[0] for row in chosen if await _can_stop(message.bot, row[0], message.from_user.id)]
    if not allowed:
        await message.reply("إنهاء المسابقة متاح لمالك المجموعة أو بادئ المسابقة أو من وكّله.")
        return
    ended = 0
    for session_id in allowed:
        ended += bool(await _finish_contest(message.bot, session_id))
    await message.reply(f"🛑 تم إنهاء {ended} مسابقة." if ended != 1 else "🛑 تم إنهاء المسابقة.")


@router.message(F.chat.type.in_({"group", "supergroup", "channel"}), F.text.func(lambda t: (t or "").strip().lstrip(".") in PURGE_DRAFTS_TEXTS))
async def purge_drafts_command(message: Message):
    if not message.from_user or not await can_purge_drafts(message.bot, message.chat.id, message.from_user.id):
        await message.reply("مسح مسودات المسابقات لمالك المجموعة أو من بدأ المسابقة.")
        return
    await message.reply(purge_report(await purge_contest_drafts(message.chat.id)))


@router.message(ContestNoiseFilter())
async def contest_noise_cleanup(message:Message):
    try:
        await message.delete()
    except TelegramAPIError:
        pass


async def _finish_contest(bot,session_id,trigger_message_id=None):
    async with _session_lock(session_id):
        return await _finish_contest_locked(bot,session_id,trigger_message_id)


async def _contest_answer_counts(session_id: int, draft_id: int) -> tuple[int, int]:
    row = await one(
        "SELECT COALESCE(SUM(CASE WHEN a.selected_index=q.correct_index THEN 1 ELSE 0 END),0),"
        "COALESCE(SUM(CASE WHEN a.selected_index<>q.correct_index THEN 1 ELSE 0 END),0) "
        "FROM contest_attempts a JOIN contest_questions q "
        "ON q.draft_id=? AND q.question_no=a.question_no WHERE a.session_id=?",
        (draft_id, session_id),
    )
    return (int(row[0]), int(row[1])) if row else (0, 0)


async def _contest_results_text(session_id: int, draft_id: int) -> str:
    rows=await all_rows(
        "SELECT user_id,display_name,rank_label,points FROM contest_scores "
        "WHERE session_id=? AND points>0 ORDER BY points DESC,user_id LIMIT 20",
        (session_id,),
    )
    lines=["🏁 <b>انتهت المسابقة!</b>",""]
    if rows:
        def linked(user_id, name):
            return f'<a href="tg://user?id={user_id}">{html.escape(name or "لاعب")}</a>'
        top_points = rows[0][3]
        leaders = [row for row in rows if row[3] == top_points]
        if len(leaders) > 1:                          # نفس النقاط: تعادل، ما نختار واحد منهم
            names = " و ".join(linked(row[0], row[1]) for row in leaders)
            lines.append(f"🤝 <b>تعادل على المركز الأول:</b> {names} — {top_points} نقطة لكل واحد")
        else:
            lines.append(f"🏆 <b>الفائز:</b> {linked(rows[0][0], rows[0][1])} — {top_points} نقطة")
        lines += ["", "<b>ترتيب النقاط:</b>"]
        medals=("🥇","🥈","🥉")
        place, previous = 0, None
        for i,(user_id,name,rank_label,points) in enumerate(rows,1):
            if points != previous:                    # المتعادلين ياخذون نفس المركز
                place, previous = i, points
            medal = medals[place-1] if place<=3 else f"{place}."
            linked_name = f'<a href="tg://user?id={user_id}">{html.escape(name or "لاعب")}</a>'
            lines.append(
                f"{medal} {linked_name} — {points} نقطة "
                f"<i>({html.escape(rank_label or 'عضو')})</i>"
            )
    else:
        lines.append("لم تُسجل إجابات صحيحة أو نقاط في هذه المسابقة.")
    correct, wrong = await _contest_answer_counts(session_id, draft_id)
    asked = await one(
        "SELECT COUNT(*) FROM contest_questions WHERE draft_id=? AND sent>0", (draft_id,)
    )
    lines += [
        "",
        "📊 <b>إحصائيات الإجابات:</b>",
        f"❓ الأسئلة المطروحة: {asked[0] if asked else 0}",
        f"✅ إجابات صحيحة: {correct}",
        f"❌ إجابات خاطئة: {wrong}",
        "",
        "يمكن إعداد مسابقة جديدة من أمر «المسابقات».",
    ]
    return "\n".join(lines)


async def _finish_contest_locked(bot,session_id,trigger_message_id=None):
    s=await one("SELECT chat_id,draft_id,intro_message_id,current_no,status,question_message_id FROM contest_sessions WHERE id=?",(session_id,))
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
    result_text = await _contest_results_text(session_id, s[1])
    try:
        await bot.send_message(s[0], result_text, reply_markup=purge_drafts_keyboard(s[0]))
    except TelegramAPIError:
        await execute("UPDATE contest_sessions SET status=?,ended_at=NULL WHERE id=? AND status='finished'", (s[4], session_id))
        if s[4] == "active" and s[3]:
            draft = await one("SELECT duration FROM contest_drafts WHERE id=?", (s[1],))
            pending = await one("SELECT sent FROM contest_questions WHERE draft_id=? AND question_no=?", (s[1], s[3]))
            if draft and draft[0] and pending and pending[0] == 1:
                _schedule_question_timeout(bot, session_id, s[3], draft[0])
        log.exception("Could not publish final contest results for session %s", session_id)
        return False
    # The last question/result message carries «🚀 إرسال السؤال التالي»: never
    # leave it usable after the contest ends.
    if s[5]:
        open_question = None
        if s[3]:
            open_question = await one(
                "SELECT options_json,correct_index FROM contest_questions "
                "WHERE draft_id=? AND question_no=? AND sent=1", (s[1], s[3]),
            )
        try:
            if open_question:
                options = json.loads(open_question[0])
                await bot.edit_message_text(
                    text=(f"🛑 <b>انتهت المسابقة قبل حسم السؤال {s[3]}</b>\n"
                          f"الإجابة الصحيحة: <b>{html.escape(options[open_question[1]])}</b>"),
                    chat_id=s[0], message_id=s[5], reply_markup=None,
                )
            else:
                await bot.edit_message_reply_markup(chat_id=s[0], message_id=s[5], reply_markup=None)
        except (TelegramAPIError, IndexError, ValueError, TypeError):
            try:
                await bot.delete_message(s[0], s[5])
            except TelegramAPIError:
                log.info("Could not clear the last contest message %s", s[5])
    # «انتهت الأسئلة المحفوظة… ➕ إضافة / 🏆 إنهاء» prompt that triggered the finish.
    if trigger_message_id and trigger_message_id != s[5]:
        try:
            await bot.delete_message(s[0], trigger_message_id)
        except TelegramAPIError:
            log.info("Could not delete contest prompt %s", trigger_message_id)
    return True


@router.message(PrivateWizardFilter())
async def private_contest_wizard(message:Message):
    if message.chat.type != "private" or not message.from_user or not message.text:
        return
    d=await _private_draft(message.from_user.id, message.bot)
    if not d:
        return
    draft_id,chat_id,_creator,_mode,_answer_mode,state,pending_json,_duration,mute=d
    _touch_wizard(draft_id, state)
    if state=="ai_count_input":
        raw = message.text.strip().translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
        if not raw.isdigit() or not 1 <= int(raw) <= MAX_AI_QUESTIONS:
            await message.answer(f"أرسل رقم فقط من 1 إلى {MAX_AI_QUESTIONS}." + CANCEL_HINT)
            return
        pending = json.loads(pending_json or "{}")
        pending["count"] = int(raw)
        await execute(
            "UPDATE contest_drafts SET pending_json=?,state='ai_answer_mode' WHERE id=?",
            (json.dumps(pending, ensure_ascii=False), draft_id),
        )
        await message.answer(
            f"✅ العدد: {int(raw)} سؤال.\nكيف تريد استقبال الإجابات؟",
            reply_markup=_answer_mode_keyboard(draft_id),
        )
        return
    if state=="question":
        question=message.text.strip()
        if len(question) < 3:
            await message.answer("السؤال قصير جداً، أعد إرساله.")
            return
        if len(question) > 500:
            await message.answer("السؤال طويل. الحد الأقصى 500 حرف، أعد إرساله.")
            return
        existing=await all_rows("SELECT question FROM contest_questions WHERE draft_id=?",(draft_id,))
        if any(normalize_question(row[0]) == normalize_question(question) for row in existing):
            await message.answer("هذا السؤال موجود مسبقاً في مسودتك. أرسل سؤالاً مختلفاً.")
            return
        recent_questions = await all_rows(
            "SELECT q.question FROM contest_questions q "
            "JOIN contest_drafts d ON d.id=q.draft_id "
            "WHERE d.chat_id=? AND d.mode='manual' ORDER BY q.id DESC LIMIT 1500",
            (chat_id,),
        )
        if any(normalize_question(row[0]) == normalize_question(question) for row in recent_questions):
            await message.answer("هذا السؤال استُخدم ضمن آخر 1500 سؤال يدوي في المجموعة. أرسل سؤالاً جديداً.")
            return
        await execute("UPDATE contest_drafts SET pending_json=?,state='options' WHERE id=?",(json.dumps({"question":question},ensure_ascii=False),draft_id))
        await message.answer(f"{custom_emoji('💡', 2)} أرسل كل إجابة في سطر مستقل، واكتب 1 ثم 2 ثم 3 ثم 4. مثال:\n1. الخيار الأول\n2. الخيار الثاني\n3. الخيار الثالث\n4. الخيار الرابع")
    elif state=="options":
        options = _parse_option_lines(message.text)
        if len(options) != 4 or any(not x for x in options) or len({x.casefold() for x in options}) != 4:
            await message.answer("أحتاج أربع إجابات مختلفة، كل إجابة في سطر مستقل ومرقمة من 1 إلى 4." + CANCEL_HINT)
            return
        if any(len(option) > 55 for option in options):
            await message.answer("كل إجابة يجب ألا تتجاوز 55 حرفاً حتى تظهر كاملة في أزرار تيليجرام.")
            return
        pending = json.loads(pending_json or "{}")
        pending["options"] = options
        await execute("UPDATE contest_drafts SET pending_json=?,state='correct' WHERE id=?",(json.dumps(pending,ensure_ascii=False),draft_id))
        await message.answer("اختر الإجابة الصحيحة:",reply_markup=_kb([
            [InlineKeyboardButton(text=f"{LETTERS[i]} ) {html.escape(option)}",callback_data=f"ct:correct:{i}:{draft_id}")]
            for i,option in enumerate(options)
        ]))
    elif state=="delete_number":
        if not message.text.strip().isdigit():
            await message.answer("أرسل رقم السؤال فقط." + CANCEL_HINT)
            return
        n=int(message.text.strip())
        await execute("DELETE FROM contest_questions WHERE draft_id=? AND question_no=?",(draft_id,n))
        rows=await all_rows("SELECT question_no,question,options_json,correct_index FROM contest_questions WHERE draft_id=? ORDER BY question_no",(draft_id,))
        # Renumber remaining questions to keep the sequence contiguous.
        for i,row in enumerate(rows,1):
            await execute("UPDATE contest_questions SET question_no=? WHERE draft_id=? AND question_no=?",(100000+i,draft_id,row[0]))
        rows=await all_rows("SELECT question_no FROM contest_questions WHERE draft_id=? ORDER BY question_no",(draft_id,))
        for i,row in enumerate(rows,1):
            await execute("UPDATE contest_questions SET question_no=? WHERE draft_id=? AND question_no=?",(i,draft_id,row[0]))
        await execute("UPDATE contest_drafts SET state='ready' WHERE id=?",(draft_id,))
        count=len(rows)
        await message.answer(f"تم حذف السؤال رقم {n} إن كان موجوداً. عدد الأسئلة الآن: {count}.",reply_markup=_draft_keyboard(draft_id,count,bool(mute)))


