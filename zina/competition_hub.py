"""Inline competition hub, durable voting contests, and giveaway wizard.

The legacy question contest, Telegram Poll/Quiz, and giveaway tables remain in
place. This module adds an entry hub and independent campaign tables around them.
"""
import asyncio
import html
import json
import logging
import re
import time

import aiosqlite
from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageReactionCountUpdated,
)

from zina import roulette_refs, vote_refs
from zina.config import DB_PATH
from zina.db import all_rows, execute, one
from zina.emoji import custom_emoji
from zina.roles import ROLE_POWER, power

router = Router(name="competition_hub")
log = logging.getLogger(__name__)

# كلمات الموافقة/التأييد: تُقبل في أي مكان داخل التعليق (ككلمة كاملة).
VOTE_PHRASES = (
    "يستحق", "تستحق", "استحق", "مستحق", "مستحقه", "مستحقة",
    "يستحقها", "تستحقها", "يستحقه", "تستحقه", "تستحقين", "تستاهلين", "تستاهلي",
    "يستاهل", "تستاهل", "يستاهلون", "تستاهلون", "يستاهلها", "تستاهلها", "مستاهل", "مستاهله",
    "ايوه", "ايوة", "ايوا", "ايوى", "ايه والله", "اي والله", "ايوه والله",
    "نعم", "اكيد", "بالتاكيد", "اكيييد", "طبعا", "طبعاً", "اكيد طبعا",
    "موافق", "موافقه", "موافقة", "اوافق", "اؤيد", "مؤيد", "مويد", "اويد", "معه", "معها", "معاه", "معاها",
    "اصوت له", "اصوت لها", "صوتي له", "صوتي لها", "صوتي", "يفوز", "تفوز", "الفوز له", "الفوز لها",
    "فايز", "فايزه", "فائز", "فائزة", "كفو", "كفوو", "يستحق الفوز", "تستحق الفوز",
)
# ردود قصيرة تُقبل فقط إذا كانت هي التعليق كله (حتى ما تنحسب «اي» داخل جملة عادية).
VOTE_WHOLE_REPLIES = (
    "اي", "ايه", "ايي", "ايوه", "يب", "يس", "yes", "yep", "ok", "اوك", "تم", "تمام", "صح", "اكيد",
    "👍", "👍🏻", "👍🏼", "👍🏽", "👍🏾", "👍🏿", "✅", "✔", "✔️", "💯", "❤", "❤️", "🔥", "👌", "🏆", "🥇",
)
START_VOTE_PAYLOAD = "vote"
START_NOTICE_SECONDS = 120
_background_tasks: set = set()
MAX_HOURS = 24 * 30
MAX_TARGET_VOTES = 1_000_000


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _owner_callback(owner_id: int, action: str) -> str:
    return f"comp:owner:{int(owner_id)}:{action}"


def main_keyboard(owner_id: int):
    return _kb([
        [InlineKeyboardButton(text="🗳 تصويت", callback_data=_owner_callback(owner_id, "section:votes"))],
        [InlineKeyboardButton(text="❓ أسئلة", callback_data=_owner_callback(owner_id, "section:questions"))],
        [InlineKeyboardButton(text="🎁 سحب (روليت)", callback_data=_owner_callback(owner_id, "section:draw"))],
    ])


def _question_keyboard(bot_username: str, chat_id: int, owner_id: int):
    return _kb([
        [InlineKeyboardButton(text="📝 وضع أسئلة", url=f"https://t.me/{bot_username}?start=contest_manual_{chat_id}_{owner_id}")],
        [InlineKeyboardButton(text="🤖 أسئلة بالذكاء الاصطناعي", url=f"https://t.me/{bot_username}?start=contest_ai_{chat_id}_{owner_id}")],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=_owner_callback(owner_id, "home"))],
    ])


def _vote_type_keyboard(owner_id: int):
    return _kb([
        [InlineKeyboardButton(text="❤️ تصويت باللايكي", callback_data=_owner_callback(owner_id, "new:like"))],
        [InlineKeyboardButton(text="🗣 تصويت بعبارة يستحق", callback_data=_owner_callback(owner_id, "new:deserves"))],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=_owner_callback(owner_id, "home"))],
    ])


def _like_home_keyboard(campaign_id: int, owner_id: int):
    return _kb([
        [InlineKeyboardButton(text="⚙️ إعدادات المسابقة", callback_data=f"comp:settings:{campaign_id}")],
        [InlineKeyboardButton(text="🚀 بدء المسابقة", callback_data=f"comp:start:{campaign_id}")],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=_owner_callback(owner_id, "section:votes"))],
    ])


def _settings_keyboard(campaign_id: int):
    return _kb([
        [InlineKeyboardButton(text="📣 إعلان المسابقة", callback_data=f"comp:ad:{campaign_id}")],
        [InlineKeyboardButton(text="📍 مكان النشر", callback_data=f"comp:target:{campaign_id}")],
        [InlineKeyboardButton(text="⚙️ نوع المسابقة", callback_data=f"comp:type:{campaign_id}")],
        [InlineKeyboardButton(text="⏱ مدة المسابقة", callback_data=f"comp:duration:{campaign_id}")],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=f"comp:home_campaign:{campaign_id}")],
    ])


def _type_keyboard(campaign_id: int, stars_enabled: bool | None):
    stars_label = "✅ احتساب نجوم المنشور مفعّل" if stars_enabled else "⭐ احتساب نجوم المنشور"
    no_stars_label = "✅ عدم احتساب النجوم" if stars_enabled is False else "🚫 عدم احتساب النجوم"
    rows = [
        [InlineKeyboardButton(text=stars_label, callback_data=f"comp:stars:on:{campaign_id}")],
        [InlineKeyboardButton(text=no_stars_label, callback_data=f"comp:stars:off:{campaign_id}")],
        [InlineKeyboardButton(text="✨ أصوات الحسابات المميزة", callback_data=f"comp:premium:{campaign_id}")],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=f"comp:settings:{campaign_id}")],
    ]
    return _kb(rows)


def _premium_keyboard(campaign_id: int, enabled: bool | None):
    return _kb([
        [InlineKeyboardButton(text="نعم — صوتان للحساب المميز", callback_data=f"comp:premium_set:1:{campaign_id}")],
        [InlineKeyboardButton(text="لا — صوت واحد للجميع", callback_data=f"comp:premium_set:0:{campaign_id}")],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=f"comp:type:{campaign_id}")],
    ])


def _duration_keyboard(campaign_id: int):
    return _kb([
        [InlineKeyboardButton(text="⏱ بالوقت", callback_data=f"comp:duration_set:time:{campaign_id}")],
        [InlineKeyboardButton(text="🎯 بعدد الأصوات لكل متسابق", callback_data=f"comp:duration_set:target:{campaign_id}")],
        [InlineKeyboardButton(text="⏱🎯 بالوقت وعدد الأصوات", callback_data=f"comp:duration_set:both:{campaign_id}")],
        [InlineKeyboardButton(text="♾️ إنهاء اختياري", callback_data=f"comp:duration_set:manual:{campaign_id}")],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=f"comp:settings:{campaign_id}")],
    ])


PUBLISH_TARGETS = {"group": "👥 المجموعة", "channel": "📢 القناة", "both": "📢+👥 القناة والمجموعة"}


def _target_keyboard(campaign_id: int, current: str | None):
    rows = [
        [InlineKeyboardButton(text=("✅ " if current == key else "") + label, callback_data=f"comp:target_set:{key}:{campaign_id}")]
        for key, label in PUBLISH_TARGETS.items()
    ]
    rows.append([InlineKeyboardButton(text="↩️ رجوع", callback_data=f"comp:settings:{campaign_id}")])
    return _kb(rows)


def _channel_link_keyboard(bot_username: str | None, campaign_id: int, linked_channel=None):
    rows = []
    if linked_channel:
        rows.append([InlineKeyboardButton(text="🔗 استخدام القناة المرتبطة بالمجموعة", callback_data=f"comp:target_linked:{campaign_id}")])
    if bot_username:
        rows.append([InlineKeyboardButton(text="✏️ أرسل رابط القناة في الخاص", url=f"https://t.me/{bot_username}?start=camptarget_{campaign_id}")])
    rows.append([InlineKeyboardButton(text="↩️ رجوع", callback_data=f"comp:target:{campaign_id}")])
    return _kb(rows)


def _post_chats(campaign) -> list[int]:
    """Where the announcement and candidates are published, primary first."""
    target = campaign.get("publish_target")
    if target == "group":
        return [campaign["control_chat_id"]]
    if target == "both" and campaign["channel_id"] and campaign["channel_id"] != campaign["control_chat_id"]:
        return [campaign["channel_id"], campaign["control_chat_id"]]
    return [campaign["channel_id"] or campaign["control_chat_id"]]


def parse_channel_reference(message) -> int | str | None:
    """Channel id from a forwarded post, an @username, a t.me link or a -100 id."""
    origin = getattr(message, "forward_origin", None)
    origin_chat = getattr(origin, "chat", None) if origin else None
    if origin_chat is None:
        origin_chat = getattr(message, "forward_from_chat", None)
    if origin_chat is not None and getattr(origin_chat, "type", None) == "channel":
        return origin_chat.id
    text = (getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
    if not text:
        return None
    match = re.search(r"t(?:elegram)?\.me/c/(\d+)", text)
    if match:
        return int(f"-100{match.group(1)}")
    match = re.search(r"t(?:elegram)?\.me/([A-Za-z][A-Za-z0-9_]{3,})", text)
    if match and not text.split("t.me/")[-1].startswith(("+", "joinchat")):
        return f"@{match.group(1)}"
    match = re.fullmatch(r"@?([A-Za-z][A-Za-z0-9_]{3,})", text)
    if match:
        return f"@{match.group(1)}"
    match = re.fullmatch(r"-100\d{5,}", text)
    if match:
        return int(text)
    return None


async def _bot_admin_problem(bot, chat_id: int, *, channel: bool) -> str:
    """Empty string when the bot is an admin that can publish in ``chat_id``."""
    place = "القناة" if channel else "المجموعة"
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id, me.id)
    except TelegramAPIError:
        return f"البوت مو موجود في {place} أو ما يقدر يوصل لها."
    if member.status != "administrator":
        return f"ارفع البوت مشرف في {place} أولاً."
    if channel and getattr(member, "can_post_messages", True) is False:
        return "فعّل للبوت صلاحية «نشر الرسائل» في القناة."
    return ""


async def verify_channel_for_campaign(bot, ref, user_id: int):
    """Return (chat, error). The bot must be a publishing admin and the user an admin too."""
    try:
        chat = await bot.get_chat(ref)
    except TelegramAPIError:
        return None, "ما قدرت أوصل للقناة. تأكد من المعرف أو حوّل منشور منها، وأن البوت مضاف فيها."
    if getattr(chat, "type", None) != "channel":
        return None, "هذا مو رابط قناة."
    problem = await _bot_admin_problem(bot, chat.id, channel=True)
    if problem:
        return None, problem
    try:
        member = await bot.get_chat_member(chat.id, user_id)
    except TelegramAPIError:
        return None, "ما قدرت أتحقق إنك مشرف في القناة."
    if member.status not in {"creator", "administrator"}:
        return None, "لازم تكون مالك أو مشرف في القناة عشان تربطها بالمسابقة."
    return chat, ""


async def _linked_channel(bot, chat_id: int):
    try:
        chat = await bot.get_chat(chat_id)
    except TelegramAPIError:
        return None
    return getattr(chat, "linked_chat_id", None)


async def _save_campaign_channel(campaign, chat) -> None:
    linked = getattr(chat, "linked_chat_id", None)
    mode = campaign.get("publish_target") or "channel"
    if mode == "both" and chat.id and linked == campaign["control_chat_id"]:
        # The group is the channel's discussion: channel posts reach it automatically.
        mode = "channel"
    await execute(
        "UPDATE vote_campaigns SET channel_id=?,discussion_chat_id=?,publish_target=? WHERE id=? AND status='draft'",
        (chat.id, linked, mode, campaign["id"]),
    )


def _vote_button_label(campaign, ordinary: int, premium: int) -> str:
    button_votes = ordinary + premium * (2 if campaign["premium_choice"] else 1)
    return f"❤️ {button_votes}"


def _split_report(text: str, limit: int = 3800) -> list[str]:
    paragraphs = text.split("\n\n")
    chunks = []
    current = ""
    for paragraph in paragraphs:
        if current and len(current) + len(paragraph) + 2 > limit:
            chunks.append(current)
            current = ""
        if len(paragraph) > limit:
            for start in range(0, len(paragraph), limit):
                piece = paragraph[start:start + limit]
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(piece)
            continue
        current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        chunks.append(current)
    return chunks


def _candidate_control_keyboard(campaign_id: int):
    return _kb([
        [InlineKeyboardButton(text="➕ إضافة متسابق", callback_data=f"comp:add_candidate:{campaign_id}")],
        [InlineKeyboardButton(text="⏸ إيقاف مؤقت", callback_data=f"comp:pause:{campaign_id}")],
        [InlineKeyboardButton(text="📊 الإحصائيات", callback_data=f"comp:report:{campaign_id}")],
        [
            InlineKeyboardButton(text="🎡 روابط الروليت", callback_data=f"comp:rlinks:{campaign_id}"),
            InlineKeyboardButton(text="🎡 إحصائيات الروليت", callback_data=f"comp:rstats:{campaign_id}"),
        ],
        [InlineKeyboardButton(text="🏁 إنهاء المسابقة", callback_data=f"comp:finish:{campaign_id}")],
    ])


def _star_amount_keyboard(campaign_id: int, candidate_id: int):
    amounts = (1, 5, 10, 25, 50, 100)
    rows = [
        [InlineKeyboardButton(text=f"⭐ {amount}", callback_data=f"comp:stars_amount:{campaign_id}:{candidate_id}:{amount}")]
        for amount in amounts
    ]
    rows.append([InlineKeyboardButton(text="كتابة مبلغ آخر", callback_data=f"comp:stars_custom:{campaign_id}:{candidate_id}")])
    return _kb(rows)


def _paused_keyboard(campaign_id: int):
    return _kb([
        [InlineKeyboardButton(text="▶️ استئناف المسابقة", callback_data=f"comp:resume:{campaign_id}")],
        [InlineKeyboardButton(text="📊 الإحصائيات", callback_data=f"comp:report:{campaign_id}")],
        [InlineKeyboardButton(text="🏁 إنهاء المسابقة", callback_data=f"comp:finish:{campaign_id}")],
    ])


def normalize_vote_text(text: str) -> str:
    value = (text or "").casefold()
    value = re.sub(r"[\u064b-\u065f\u0670ـ]", "", value)
    value = re.sub(r"[أإآ]", "ا", value).replace("ة", "ه").replace("ى", "ي").replace("ؤ", "ؤ")
    value = re.sub(r"(.)\1+", r"\1", value)  # «ايوووه» = «ايوه»، «اكيييد» = «اكيد»
    return " ".join(value.split())


_VOTE_PATTERNS = tuple(
    re.compile(rf"(?<!\w){re.escape(normalize_vote_text(phrase))}(?!\w)") for phrase in VOTE_PHRASES
)
_WHOLE_REPLIES = {normalize_vote_text(word) for word in VOTE_WHOLE_REPLIES}
def contains_deserving_phrase(text: str) -> bool:
    """تعليق فيه موافقة أو تأييد: يستحق، ايوه، نعم، اكيد، طبعاً، 👍 ..."""
    normalized = normalize_vote_text(text)
    if not normalized:
        return False
    if any(pattern.search(normalized) for pattern in _VOTE_PATTERNS):
        return True
    bare = re.sub(r"[\s.!؟?,،:;~\-ـ]+", " ", normalized).strip()
    return bare in _WHOLE_REPLIES or (bool(bare) and all(part in _WHOLE_REPLIES for part in bare.split()))


def is_member_status(status: str, is_member: bool | None = None) -> bool:
    if status in {"creator", "administrator", "member"}:
        return True
    return status == "restricted" and bool(is_member)


def calculate_candidate_total(ordinary: int, premium: int, stars: int, premium_weight: bool, stars_enabled: bool, votes_per_star: int) -> int:
    return ordinary + premium * (2 if premium_weight else 1) + (stars * votes_per_star if stars_enabled else 0)


async def init_competition_db():
    await execute("""CREATE TABLE IF NOT EXISTS vote_campaigns(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        control_chat_id INTEGER NOT NULL,
        channel_id INTEGER,
        discussion_chat_id INTEGER,
        creator_id INTEGER NOT NULL,
        vote_mode TEXT NOT NULL CHECK(vote_mode IN ('like','deserves')),
        status TEXT NOT NULL DEFAULT 'draft',
        announcement_chat_id INTEGER,
        announcement_message_id INTEGER,
        stars_choice INTEGER,
        votes_per_star INTEGER NOT NULL DEFAULT 1,
        premium_choice INTEGER,
        duration_mode TEXT,
        duration_hours INTEGER,
        target_votes INTEGER,
        started_at REAL,
        ends_at REAL,
        paused_at REAL,
        control_message_id INTEGER,
        created_at REAL NOT NULL,
        ended_at REAL
    )""")
    await execute("""CREATE TABLE IF NOT EXISTS vote_candidates(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        campaign_id INTEGER NOT NULL,
        display_name TEXT NOT NULL,
        channel_message_id INTEGER,
        discussion_message_id INTEGER,
        status TEXT NOT NULL DEFAULT 'active',
        created_at REAL NOT NULL,
        UNIQUE(campaign_id,id)
    )""")
    await execute("""CREATE TABLE IF NOT EXISTS vote_campaign_votes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        campaign_id INTEGER NOT NULL,
        candidate_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        vote_mode TEXT NOT NULL,
        is_premium INTEGER NOT NULL DEFAULT 0,
        weight INTEGER NOT NULL DEFAULT 1,
        created_at REAL NOT NULL,
        UNIQUE(campaign_id,candidate_id,user_id)
    )""")
    await execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_like_one_candidate_per_voter ON vote_campaign_votes(campaign_id,user_id) WHERE vote_mode='like'")
    await execute("""CREATE TABLE IF NOT EXISTS vote_candidate_stars(
        candidate_id INTEGER PRIMARY KEY,
        stars_count INTEGER NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL,
        final_count INTEGER,
        finalized_at REAL
    )""")
    star_columns = {row[1] for row in await all_rows("PRAGMA table_info(vote_candidate_stars)")}
    if "final_count" not in star_columns:
        await execute("ALTER TABLE vote_candidate_stars ADD COLUMN final_count INTEGER")
    if "finalized_at" not in star_columns:
        await execute("ALTER TABLE vote_candidate_stars ADD COLUMN finalized_at REAL")
    await execute("""CREATE TABLE IF NOT EXISTS vote_campaign_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        campaign_id INTEGER NOT NULL,
        candidate_id INTEGER,
        user_id INTEGER,
        event_type TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT '',
        weight INTEGER NOT NULL DEFAULT 0,
        details TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    )""")
    await execute("CREATE INDEX IF NOT EXISTS idx_campaign_votes ON vote_campaign_votes(campaign_id,candidate_id)")
    await execute("CREATE INDEX IF NOT EXISTS idx_campaign_events ON vote_campaign_events(campaign_id,event_type)")
    # Recover draft transitions interrupted by a process restart before delivery completed.
    await execute("UPDATE vote_campaigns SET status='draft' WHERE status='starting'")
    await execute("UPDATE vote_candidates SET status='pending' WHERE status='publishing'")
    campaign_columns = {row[1] for row in await all_rows("PRAGMA table_info(vote_campaigns)")}
    if "publish_target" not in campaign_columns:
        await execute("ALTER TABLE vote_campaigns ADD COLUMN publish_target TEXT")
    candidate_columns = {row[1] for row in await all_rows("PRAGMA table_info(vote_candidates)")}
    if "group_message_id" not in candidate_columns:
        await execute("ALTER TABLE vote_candidates ADD COLUMN group_message_id INTEGER")
    await execute("""CREATE TABLE IF NOT EXISTS vote_pending_starts(
        campaign_id INTEGER NOT NULL,
        candidate_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        is_premium INTEGER NOT NULL DEFAULT 0,
        chat_id INTEGER,
        notice_message_id INTEGER,
        created_at REAL NOT NULL,
        PRIMARY KEY(campaign_id,candidate_id,user_id)
    )""")
    await execute("CREATE INDEX IF NOT EXISTS idx_vote_pending_user ON vote_pending_starts(user_id)")
    await execute("CREATE TABLE IF NOT EXISTS bot_starters(user_id INTEGER PRIMARY KEY, started_at REAL NOT NULL)")
    await roulette_refs.init_roulette_db()
    await vote_refs.init_vote_refs_db()
    from zina import contest_join

    await contest_join.init_contest_join_db()
    await execute("""CREATE TABLE IF NOT EXISTS competition_ui_states(
        user_id INTEGER NOT NULL,
        chat_id INTEGER NOT NULL,
        state TEXT NOT NULL,
        payload_json TEXT NOT NULL DEFAULT '{}',
        expires_at REAL NOT NULL,
        PRIMARY KEY(user_id,chat_id)
    )""")


async def _get_state(user_id: int, chat_id: int):
    row = await one(
        "SELECT state,payload_json,expires_at FROM competition_ui_states WHERE user_id=? AND chat_id=?",
        (user_id, chat_id),
    )
    if not row:
        return None
    if row[2] <= time.time():
        await _clear_state(user_id, chat_id)
        return None
    try:
        payload = json.loads(row[1] or "{}")
    except (TypeError, ValueError):
        payload = {}
    return row[0], payload


async def _set_state(user_id: int, chat_id: int, state: str, payload=None):
    await execute(
        "INSERT INTO competition_ui_states(user_id,chat_id,state,payload_json,expires_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(user_id,chat_id) DO UPDATE SET state=excluded.state,payload_json=excluded.payload_json,expires_at=excluded.expires_at",
        (user_id, chat_id, state, json.dumps(payload or {}, ensure_ascii=False), time.time() + 1800),
    )


async def _clear_state(user_id: int, chat_id: int):
    await execute("DELETE FROM competition_ui_states WHERE user_id=? AND chat_id=?", (user_id, chat_id))


class CompetitionInputFilter(BaseFilter):
    async def __call__(self, message: Message):
        if not message.from_user or message.from_user.is_bot:
            return False
        text = message.text or message.caption or ""
        if text.strip().startswith(("/", ".")):
            return False
        # Numeric answers belong to the question contest only while one of its
        # questions is actually open (sent=1). A session that is merely marked
        # active (between questions or stuck) must not swallow the number the
        # wizard just asked for, e.g. the votes-per-star multiplier.
        if (
            message.chat.type != "private"
            and re.fullmatch(r"\s*[1-4١٢٣٤]\s*", text)
            and await one(
                "SELECT 1 FROM contest_sessions s JOIN contest_questions q "
                "ON q.draft_id=s.draft_id AND q.question_no=s.current_no "
                "WHERE s.chat_id=? AND s.status='active' AND q.sent=1 LIMIT 1",
                (message.chat.id,),
            )
        ):
            return False
        state = await _get_state(message.from_user.id, message.chat.id)
        return {"competition_input_state": state} if state else False


async def _authorized(bot, campaign, user_id: int) -> bool:
    """Management callbacks belong only to the user who created the campaign."""
    return bool(campaign and campaign["creator_id"] == user_id)


async def _campaign(campaign_id: int):
    row = await one(
        "SELECT id,control_chat_id,channel_id,discussion_chat_id,creator_id,vote_mode,status,"
        "announcement_chat_id,announcement_message_id,stars_choice,votes_per_star,premium_choice,"
        "duration_mode,duration_hours,target_votes,started_at,ends_at,paused_at,control_message_id,publish_target "
        "FROM vote_campaigns WHERE id=?", (campaign_id,),
    )
    if not row:
        return None
    names = (
        "id", "control_chat_id", "channel_id", "discussion_chat_id", "creator_id", "vote_mode", "status",
        "announcement_chat_id", "announcement_message_id", "stars_choice", "votes_per_star", "premium_choice",
        "duration_mode", "duration_hours", "target_votes", "started_at", "ends_at", "paused_at", "control_message_id",
        "publish_target",
    )
    return dict(zip(names, row))


async def _edit_or_reply(target: Message | CallbackQuery, text: str, reply_markup=None):
    message = target.message if isinstance(target, CallbackQuery) else target
    if isinstance(target, CallbackQuery):
        try:
            await message.edit_text(text, reply_markup=reply_markup)
            return
        except TelegramAPIError:
            pass
    await message.answer(text, reply_markup=reply_markup)


async def _manage_menu(bot, campaign_id: int, user_id: int, *, paused=False):
    campaign = await _campaign(campaign_id)
    if not await _authorized(bot, campaign, user_id):
        return None
    return campaign


async def _refresh_control_keyboard(bot, campaign, *, paused=False, closed=False):
    if not campaign or not campaign["control_message_id"]:
        return
    markup = None if closed else (_paused_keyboard(campaign["id"]) if paused else _candidate_control_keyboard(campaign["id"]))
    try:
        await bot.edit_message_reply_markup(
            chat_id=campaign["control_chat_id"],
            message_id=campaign["control_message_id"],
            reply_markup=markup,
        )
    except TelegramAPIError:
        log.info("Could not refresh control keyboard for vote campaign %s", campaign["id"])


async def _can_open_here(message: Message, min_power: int = ROLE_POWER["مالك اساسي"]) -> bool:
    if not message.from_user or message.from_user.is_bot or message.chat.type == "private":
        await message.answer("افتح المسابقات من مجموعة تملكها أو لديك صلاحية إدارتها.")
        return False
    try:
        if await power(message.bot, message.chat.id, message.from_user.id) >= min_power:
            return True
    except TelegramAPIError:
        log.debug("Could not resolve competition role in chat %s", message.chat.id, exc_info=True)
    if min_power <= ROLE_POWER["مدير"]:
        try:
            member = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
            if member.status in {"creator", "administrator"}:
                return True
        except TelegramAPIError:
            pass
    await message.answer("إدارة المسابقات متاحة لمالك المجموعة أو المدير أو من يملك صلاحية ZEENA المناسبة.")
    return False


def _draw_keyboard(owner_id: int):
    return _kb([
        [InlineKeyboardButton(text="➕ إنشاء سحب", callback_data=_owner_callback(owner_id, "draw:new"))],
        [InlineKeyboardButton(text="📋 السحوبات النشطة", callback_data=_owner_callback(owner_id, "draw:list"))],
        [InlineKeyboardButton(text="🎡 روليت خارجي (رابط لكل متسابق)", callback_data=_owner_callback(owner_id, "draw:roulette"))],
        [InlineKeyboardButton(text="↩️ رجوع", callback_data=_owner_callback(owner_id, "home"))],
    ])


@router.message(F.text.in_({"المسابقات", ".المسابقات", "اسئلة", ".اسئلة", "أسئلة", ".أسئلة"}))
@router.message(Command("contests"))
async def competition_entry(message: Message):
    if not await _can_open_here(message):
        return
    text = "❓ <b>قسم الأسئلة</b>\nاختر طريقة إعداد الأسئلة الموجودة في ZEENA:"
    if (message.text or "").strip().lstrip(".") in {"المسابقات"}:
        text = f"{custom_emoji('🏆', 0)} <b>المسابقات</b>\nاختر القسم:"
        keyboard = main_keyboard(message.from_user.id)
    else:
        me = await message.bot.get_me()
        text = f"{custom_emoji('❓', 1)} {text}"
        keyboard = _question_keyboard(me.username, message.chat.id, message.from_user.id)
    await message.answer(text, reply_markup=keyboard)


@router.message(F.text.in_({".تصويت", "تصويت"}))
async def vote_entry(message: Message):
    if not await _can_open_here(message, ROLE_POWER["مدير"]):
        return
    await message.answer("🗳 <b>التصويت</b>\nاختر طريقة التصويت:", reply_markup=_vote_type_keyboard(message.from_user.id))


ROULETTE_LINKS_TEXTS = {"روابط الروليت", "روابط المتسابقين", "روابط روليت المتسابقين"}
ROULETTE_STATS_TEXTS = {"احصائيات الروليت", "إحصائيات الروليت", "عداد روليت المتسابقين", "نتائج روليت المتسابقين"}


@router.message(
    F.chat.type.in_({"group", "supergroup", "channel"}),
    F.text.func(lambda t: (t or "").strip().lstrip(".") in ROULETTE_LINKS_TEXTS | ROULETTE_STATS_TEXTS),
)
async def contestant_roulette_command(message: Message):
    if not message.from_user:
        return
    row = await one(
        "SELECT id FROM vote_campaigns WHERE control_chat_id=? AND status IN ('active','paused','ended') "
        "ORDER BY CASE WHEN status='ended' THEN 1 ELSE 0 END, id DESC LIMIT 1",
        (message.chat.id,),
    )
    if not row:
        await message.reply("ما فيه مسابقة تصويت في هذي المجموعة.")
        return
    campaign = await _campaign(row[0])
    if not await _authorized(message.bot, campaign, message.from_user.id):
        await message.reply("هذا الأمر لصاحب المسابقة أو المخولين فقط.")
        return
    text = (message.text or "").strip().lstrip(".")
    if text in ROULETTE_STATS_TEXTS:
        for chunk in _split_report(vote_refs.stats_text(campaign["id"], await vote_refs.stats(campaign["id"]))):
            await message.reply(chunk)
        return
    if campaign["status"] == "ended":
        await message.reply("آخر مسابقة منتهية؛ الروابط للمسابقات الجارية فقط.")
        return
    username = (await message.bot.get_me()).username
    for chunk in _split_report(vote_refs.links_text(campaign["id"], username, await vote_refs.candidate_links(campaign["id"]))):
        await message.reply(chunk, disable_web_page_preview=True)


@router.callback_query(F.data.startswith("comp:"))
async def competition_callbacks(query: CallbackQuery):
    parts = (query.data or "").split(":")
    user_id = query.from_user.id
    owner_bound = False
    if len(parts) >= 4 and parts[1] == "owner":
        try:
            menu_owner = int(parts[2])
        except ValueError:
            await query.answer("زر القائمة غير صالح.", show_alert=True)
            return
        if menu_owner != user_id:
            await query.answer("هذه الأزرار تخص صاحب الأمر الذي فتح القائمة.", show_alert=True)
            return
        owner_bound = True
        parts = [parts[0], *parts[3:]]
    action = parts[1] if len(parts) > 1 else ""
    if action in {"home", "section", "new", "draw"} and not owner_bound:
        await query.answer("انتهت صلاحية هذه القائمة. ابدأ الأمر من جديد.", show_alert=True)
        return
    if action == "home":
        await query.answer()
        await _edit_or_reply(query, "🏆 <b>المسابقات</b>\nاختر القسم:", main_keyboard(user_id))
        return
    if action == "like_vote":
        try:
            campaign_id, candidate_id = int(parts[2]), int(parts[3])
        except (ValueError, IndexError):
            await query.answer("زر التصويت غير صالح.", show_alert=True)
            return
        await _record_like_vote(query, campaign_id, candidate_id)
        return
    if action == "section":
        if not query.message or query.message.chat.type == "private":
            await query.answer("استخدم القائمة داخل مجموعة.", show_alert=True)
            return
        section = parts[2]
        required_power = ROLE_POWER["مالك اساسي"] if section == "questions" else ROLE_POWER["مدير"]
        if not await _authorized_context(query.bot, query.message.chat.id, user_id, required_power):
            await query.answer("هذا القسم للمخولين فقط.", show_alert=True)
            return
        await query.answer()
        if section == "questions":
            me = await query.bot.get_me()
            await _edit_or_reply(query, "❓ <b>قسم الأسئلة</b>\nاختر طريقة الإعداد:", _question_keyboard(me.username, query.message.chat.id, user_id))
        elif section == "votes":
            await _edit_or_reply(query, "🗳 <b>التصويت</b>\nاختر النوع:", _vote_type_keyboard(user_id))
        elif section == "draw":
            await _edit_or_reply(query, "🎁 <b>السحوبات والروليت</b>\nالسحب المجاني يختار فائزاً عشوائياً عند انتهاء الوقت.", _draw_keyboard(user_id))
        else:
            await query.answer("القسم غير معروف.", show_alert=True)
        return
    if action in {"new", "draw"}:
        if action == "new":
            await _new_campaign(query, parts[2] if len(parts) > 2 else "")
        elif len(parts) > 2 and parts[2] == "new":
            await _begin_giveaway_wizard(query)
        elif len(parts) > 2 and parts[2] == "list":
            await _show_giveaway_list(query)
        elif len(parts) > 2 and parts[2] == "roulette":
            chat_id = query.message.chat.id
            if not await roulette_refs.can_manage(query.bot, chat_id, user_id):
                await query.answer("إنشاء الروليت للمدير فما فوق.", show_alert=True)
                return
            created = await roulette_refs.create_roulette(query.bot, chat_id, user_id)
            await query.answer("تم نشر الروليت." if created else "تعذر نشر الروليت.", show_alert=not created)
        elif len(parts) > 2 and parts[2] == "cancel":
            await _clear_state(user_id, query.message.chat.id)
            await query.answer("تم إلغاء الإدخال.")
        else:
            await query.answer("الإجراء غير معروف.", show_alert=True)
        return
    if action.startswith("settings") or action in {
        "settings", "type", "stars", "premium", "premium_set", "duration", "duration_set",
        "home_campaign", "ad", "start", "add_candidate", "publish_candidate", "pause", "resume",
        "target", "target_set", "target_linked",
        "finish", "report", "candidate_report", "draw", "rlinks", "rstats",
    }:
        await _campaign_action(query, parts)
        return
    await query.answer("الإجراء غير معروف.", show_alert=True)


async def _authorized_context(bot, chat_id: int, user_id: int, min_power: int = ROLE_POWER["مدير"]) -> bool:
    try:
        if await power(bot, chat_id, user_id) >= min_power:
            return True
    except TelegramAPIError:
        log.debug("Could not resolve competition role in chat %s", chat_id, exc_info=True)
    if min_power <= ROLE_POWER["مدير"]:
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            return member.status in {"creator", "administrator"}
        except TelegramAPIError:
            pass
    return False


async def _new_campaign(query: CallbackQuery, mode: str):
    if mode not in {"like", "deserves"} or not query.message or not await _authorized_context(
        query.bot, query.message.chat.id, query.from_user.id
    ):
        await query.answer("لا تملك صلاحية إنشاء هذه المسابقة.", show_alert=True)
        return
    chat_id = query.message.chat.id
    discussion_chat_id = chat_id if str(chat_id).startswith("-100") else None
    result = await execute(
        "INSERT INTO vote_campaigns(control_chat_id,channel_id,discussion_chat_id,creator_id,vote_mode,created_at) "
        "VALUES(?,NULL,?,?,?,?)",
        (chat_id, discussion_chat_id, query.from_user.id, mode, time.time()),
    )
    campaign_id = result.lastrowid
    await query.answer("تم إنشاء مسودة التصويت.")
    await _edit_or_reply(
        query,
        f"🗳 <b>مسودة التصويت #{campaign_id}</b>\n"
        f"النوع: {'لايكي ❤️' if mode == 'like' else 'يستحق'}\n"
        "مكان النشر: لم يُحدد بعد — من «⚙️ إعدادات المسابقة» ثم «📍 مكان النشر».\n"
        "اضبط الإعدادات قبل البدء.",
        _like_home_keyboard(campaign_id, query.from_user.id),
    )


async def _campaign_action(query: CallbackQuery, parts: list[str]):
    action = parts[1]
    try:
        campaign_id = int(parts[2] if action == "publish_candidate" else parts[-1])
    except (ValueError, IndexError):
        await query.answer("المسابقة غير صالحة.", show_alert=True)
        return
    campaign = await _campaign(campaign_id)
    if not campaign or not await _authorized(query.bot, campaign, query.from_user.id):
        await query.answer("لا تملك صلاحية إدارة هذه المسابقة.", show_alert=True)
        return
    chat_id = campaign["control_chat_id"]
    if action == "settings":
        if campaign["status"] != "draft":
            await query.answer("لا يمكن تغيير إعدادات مسابقة بدأت.", show_alert=True)
            return
        await query.answer()
        await _edit_or_reply(query, "⚙️ <b>إعدادات المسابقة</b>", _settings_keyboard(campaign_id))
    elif action == "home_campaign":
        await query.answer()
        await _edit_or_reply(query, f"🗳 مسودة التصويت #{campaign_id}", _like_home_keyboard(campaign_id, campaign["creator_id"]))
    elif action == "ad":
        if campaign["status"] != "draft":
            await query.answer("لا يمكن تغيير الإعلان بعد البدء.", show_alert=True)
            return
        await _set_state(query.from_user.id, chat_id, "campaign_ad", {"campaign_id": campaign_id})
        await query.answer()
        await query.message.answer("أرسل الآن رسالة الإعلان؛ سيحفظها البوت بالنسخ المباشر كي تبقى تنسيقاتها وإيموجياتها.")
    elif action in {"target", "target_set", "target_linked"}:
        if campaign["status"] != "draft":
            await query.answer("لا يمكن تغيير مكان النشر بعد البدء.", show_alert=True)
            return
        await _target_action(query, campaign, action, parts)
    elif action == "type":
        if campaign["status"] != "draft":
            await query.answer("المسابقة بدأت بالفعل.", show_alert=True)
            return
        await query.answer()
        await _edit_or_reply(query, "⚙️ اختر احتساب نجوم المنشور ومعامل كل نجمة، ووزن الحسابات المميزة:", _type_keyboard(campaign_id, bool(campaign["stars_choice"]) if campaign["stars_choice"] is not None else None))
    elif action == "stars":
        if campaign["status"] != "draft":
            await query.answer("المسابقة بدأت بالفعل.", show_alert=True)
            return
        choice = parts[2] if len(parts) > 2 else ""
        if choice == "off":
            await execute("UPDATE vote_campaigns SET stars_choice=0,votes_per_star=1 WHERE id=?", (campaign_id,))
            await query.answer("تم حفظ عدم احتساب النجوم.")
            await _edit_or_reply(query, "تم إيقاف احتساب نجوم المنشور.", _type_keyboard(campaign_id, False))
        elif choice == "on":
            await _set_state(query.from_user.id, chat_id, "campaign_star_weight", {"campaign_id": campaign_id})
            await query.answer()
            await query.message.answer("أرسل معامل الأصوات لكل نجمة على منشور المتسابق (1 إلى 100). سيُحفظ آخر عداد نجوم يرسله Telegram ويُضرب بالمعامل عند الإنهاء.")
        else:
            await query.answer("اختيار غير صالح.", show_alert=True)
    elif action == "premium":
        await query.answer()
        await _edit_or_reply(query, "هل تريد احتساب صوت الحساب المميز بصوتين؟", _premium_keyboard(campaign_id, campaign["premium_choice"]))
    elif action == "premium_set":
        if campaign["status"] != "draft":
            await query.answer("المسابقة بدأت بالفعل.", show_alert=True)
            return
        choice = int(parts[2])
        await execute("UPDATE vote_campaigns SET premium_choice=? WHERE id=?", (choice, campaign_id))
        await query.answer("تم حفظ الإعداد.")
        await _edit_or_reply(query, "تم الحفظ. أزرار التصويت تحتسب Premium بصوتين." if choice else "تم الحفظ. جميع أصوات الأزرار بصوت واحد.", _type_keyboard(campaign_id, bool(campaign["stars_choice"])))
    elif action == "duration":
        if campaign["status"] != "draft":
            await query.answer("المسابقة بدأت بالفعل.", show_alert=True)
            return
        await query.answer()
        await _edit_or_reply(query, "⏱ اختر طريقة انتهاء المسابقة:", _duration_keyboard(campaign_id))
    elif action == "duration_set":
        if campaign["status"] != "draft":
            await query.answer("المسابقة بدأت بالفعل.", show_alert=True)
            return
        mode = parts[2]
        if mode == "manual":
            await execute("UPDATE vote_campaigns SET duration_mode='manual',duration_hours=NULL,target_votes=NULL WHERE id=?", (campaign_id,))
            await query.answer("تم ضبط الإنهاء الاختياري.")
            await _edit_or_reply(query, "يمكن إنهاء المسابقة يدوياً من زر الإدارة.", _duration_keyboard(campaign_id))
        elif mode in {"time", "target", "both"}:
            state = "campaign_hours" if mode in {"time", "both"} else "campaign_target"
            await _set_state(query.from_user.id, chat_id, state, {"campaign_id": campaign_id, "duration_mode": mode})
            await query.answer()
            prompt = "أرسل عدد الساعات (1 إلى 720)." if state == "campaign_hours" else f"أرسل عدد الأصوات المطلوب لكل متسابق (1 إلى {MAX_TARGET_VOTES})."
            await query.message.answer(prompt)
        else:
            await query.answer("نوع المدة غير صالح.", show_alert=True)
    elif action == "start":
        if campaign["status"] != "draft":
            await query.answer("المسابقة بدأت أو انتهت بالفعل.", show_alert=True)
            return
        missing = []
        if campaign["announcement_message_id"] is None:
            missing.append("الإعلان")
        if not campaign["publish_target"]:
            missing.append("مكان النشر")
        elif campaign["publish_target"] in {"channel", "both"} and not campaign["channel_id"]:
            missing.append("ربط القناة")
        if campaign["stars_choice"] is None:
            missing.append("اختيار قبول/رفض النجوم")
        if campaign["premium_choice"] is None:
            missing.append("إعداد الحسابات المميزة")
        if campaign["duration_mode"] is None:
            missing.append("المدة")
        if missing:
            await query.answer("اضبط إعدادات المسابقة أولاً. الناقص: " + "، ".join(missing), show_alert=True)
            return
        await _start_campaign(query, campaign)
    elif action == "add_candidate":
        if campaign["status"] != "active" or campaign["paused_at"] is not None:
            await query.answer("المسابقة ليست نشطة لإضافة متسابق.", show_alert=True)
            return
        await _set_state(query.from_user.id, chat_id, "candidate_name", {"campaign_id": campaign_id})
        await query.answer()
        await query.bot.send_message(chat_id, "أرسل اسم المتسابق.")
    elif action == "publish_candidate":
        await _publish_candidate(query, campaign, parts)
    elif action == "pause":
        if campaign["status"] != "active" or campaign["paused_at"] is not None:
            await query.answer("المسابقة غير نشطة.", show_alert=True)
            return
        await execute("UPDATE vote_campaigns SET paused_at=? WHERE id=? AND paused_at IS NULL", (time.time(), campaign_id))
        await _refresh_control_keyboard(query.bot, campaign, paused=True)
        await query.answer("أوقفت المسابقة مؤقتاً.")
        await _edit_or_reply(query, f"⏸ أوقفت المسابقة #{campaign_id} مؤقتاً.", _paused_keyboard(campaign_id))
    elif action == "resume":
        if campaign["status"] != "active" or campaign["paused_at"] is None:
            await query.answer("المسابقة ليست متوقفة.", show_alert=True)
            return
        now = time.time()
        if campaign["ends_at"] is not None:
            await execute("UPDATE vote_campaigns SET ends_at=ends_at+?,paused_at=NULL WHERE id=?", (now - campaign["paused_at"], campaign_id))
        else:
            await execute("UPDATE vote_campaigns SET paused_at=NULL WHERE id=?", (campaign_id,))
        await _refresh_control_keyboard(query.bot, campaign, paused=False)
        await query.answer("استؤنفت المسابقة.")
        await _edit_or_reply(query, f"▶️ استؤنفت المسابقة #{campaign_id}.", _candidate_control_keyboard(campaign_id))
    elif action == "report":
        await query.answer()
        for chunk in _split_report(await _format_report(campaign_id)):
            await query.message.answer(chunk)
    elif action == "rlinks":
        await _send_roulette_links(query, campaign)
    elif action == "rstats":
        await query.answer()
        text = vote_refs.stats_text(campaign_id, await vote_refs.stats(campaign_id))
        for chunk in _split_report(text):
            await query.message.answer(chunk)
    elif action == "finish":
        if campaign["status"] not in {"active", "paused"}:
            await query.answer("المسابقة غير نشطة.", show_alert=True)
            return
        await _finish_campaign(query.bot, campaign_id, "manual")
        await query.answer("انتهت المسابقة وأُرسلت النتيجة.")
    else:
        await query.answer("الإجراء غير معروف.", show_alert=True)


async def _target_action(query: CallbackQuery, campaign, action: str, parts: list[str]):
    campaign_id = campaign["id"]
    if action == "target":
        await query.answer()
        await _edit_or_reply(
            query,
            "📍 <b>مكان نشر المسابقة</b>\nوين تبي يُنشر الإعلان والمتسابقين؟\n"
            "• القناة أو الاثنين: بعدها ترسل رابط القناة في خاص البوت، ولازم البوت يكون مشرف فيها.",
            _target_keyboard(campaign_id, campaign["publish_target"]),
        )
        return
    if action == "target_linked":
        linked = await _linked_channel(query.bot, campaign["control_chat_id"])
        if not linked:
            await query.answer("المجموعة ما لها قناة مرتبطة؛ أرسل رابط القناة في الخاص.", show_alert=True)
            return
        chat, error = await verify_channel_for_campaign(query.bot, linked, query.from_user.id)
        if not chat:
            await query.answer(error, show_alert=True)
            return
        await _save_campaign_channel(campaign, chat)
        await query.answer("تم ربط القناة.")
        await _edit_or_reply(query, f"✅ تم ربط القناة <b>{html.escape(chat.title or str(chat.id))}</b>.", _settings_keyboard(campaign_id))
        return
    mode = parts[2] if len(parts) > 3 else ""
    if mode not in PUBLISH_TARGETS:
        await query.answer("اختيار غير صالح.", show_alert=True)
        return
    if mode == "group":
        problem = await _bot_admin_problem(query.bot, campaign["control_chat_id"], channel=False)
        if problem:
            await query.answer(problem, show_alert=True)
            return
        chat_id = campaign["control_chat_id"]
        await execute(
            "UPDATE vote_campaigns SET publish_target='group',channel_id=NULL,discussion_chat_id=? WHERE id=? AND status='draft'",
            (chat_id if str(chat_id).startswith("-100") else None, campaign_id),
        )
        await query.answer("تم: النشر في المجموعة.")
        await _edit_or_reply(query, "✅ مكان النشر: 👥 المجموعة.", _settings_keyboard(campaign_id))
        return
    if mode == "both":
        problem = await _bot_admin_problem(query.bot, campaign["control_chat_id"], channel=False)
        if problem:
            await query.answer(problem, show_alert=True)
            return
    await execute(
        "UPDATE vote_campaigns SET publish_target=?,channel_id=NULL WHERE id=? AND status='draft'", (mode, campaign_id)
    )
    try:
        username = (await query.bot.get_me()).username
    except TelegramAPIError:
        username = None
    linked = await _linked_channel(query.bot, campaign["control_chat_id"])
    await query.answer()
    await _edit_or_reply(
        query,
        f"✅ مكان النشر: {PUBLISH_TARGETS[mode]}.\n"
        "الحين اربط القناة: اضغط «✏️ أرسل رابط القناة في الخاص» وأرسل معرفها (@) أو رابطها أو حوّل منشور منها.\n"
        "⚠️ لازم البوت يكون مشرف في القناة بصلاحية النشر.",
        _channel_link_keyboard(username, campaign_id, linked),
    )


async def _start_campaign(query: CallbackQuery, campaign):
    bot = query.bot
    campaign_id = campaign["id"]
    post_chats = _post_chats(campaign)
    for chat_id in post_chats:
        is_channel = bool(campaign["channel_id"]) and chat_id == campaign["channel_id"]
        problem = await _bot_admin_problem(bot, chat_id, channel=is_channel)
        if problem:
            await query.answer(f"تعذر البدء: {problem}", show_alert=True)
            return
    claim = await execute("UPDATE vote_campaigns SET status='starting' WHERE id=? AND status='draft'", (campaign_id,))
    if claim.rowcount != 1:
        await query.answer("المسابقة قيد البدء أو تغيرت حالتها؛ أعد فتح اللوحة.", show_alert=True)
        return
    copies = []
    start_message = None
    from zina import contest_join

    join_markup = await contest_join.join_markup(bot, campaign_id)  # زر «الاشتراك بالمسابقة» تحت الإعلان
    for chat_id in post_chats:
        place = "القناة" if chat_id == campaign["channel_id"] else "المجموعة"
        try:
            sent = await bot.send_message(
                chat_id,
                f"{custom_emoji('🏆', 0)} <b>بدأ التصويت #{campaign_id}</b>\n"
                "يمكنكم التصويت للمتسابقين أدناه.",
            )
            start_message = start_message or sent
        except TelegramAPIError:
            log.exception("Unable to start vote campaign %s in %s", campaign_id, chat_id)
            await execute("UPDATE vote_campaigns SET status='draft' WHERE id=? AND status='starting'", (campaign_id,))
            await query.answer(f"تعذر النشر في {place}. تأكد إن البوت مشرف وعنده صلاحية النشر.", show_alert=True)
            return
        try:
            try:
                copied = await bot.copy_message(
                    chat_id=chat_id,
                    from_chat_id=campaign["announcement_chat_id"],
                    message_id=campaign["announcement_message_id"],
                    reply_markup=join_markup,
                )
            except TelegramAPIError:
                if join_markup is None:
                    raise
                log.info("Announcement copy with join button failed; retrying without it")
                copied = await bot.copy_message(
                    chat_id=chat_id,
                    from_chat_id=campaign["announcement_chat_id"],
                    message_id=campaign["announcement_message_id"],
                )
        except TelegramAPIError:
            log.exception("Unable to copy vote campaign %s announcement", campaign_id)
            await execute("UPDATE vote_campaigns SET status='draft' WHERE id=? AND status='starting'", (campaign_id,))
            await query.answer("تعذر نسخ الإعلان؛ يمكن انحذفت رسالته الأصلية. أعد ضبط «📣 إعلان المسابقة».", show_alert=True)
            return
        copies.append((chat_id, copied.message_id))
    post_chat, announcement_id = copies[0]
    end_time = None
    if campaign["duration_mode"] in {"time", "both"}:
        end_time = time.time() + int(campaign["duration_hours"] or 1) * 3600
    await execute(
        "UPDATE vote_campaigns SET status='active',started_at=?,ends_at=?,announcement_chat_id=?,announcement_message_id=? WHERE id=? AND status='starting'",
        (time.time(), end_time, post_chat, announcement_id, campaign_id),
    )
    try:
        control = await bot.send_message(
            campaign["control_chat_id"],
            f"⚙️ إدارة مسابقة #{campaign_id}\nأضفوا المتسابقين من هذه اللوحة."
            f"\n(الإعلان العام: {start_message.message_id})",
            reply_markup=_candidate_control_keyboard(campaign_id),
        )
        await execute("UPDATE vote_campaigns SET control_message_id=? WHERE id=?", (control.message_id, campaign_id))
    except TelegramAPIError:
        log.exception("Could not publish control keyboard for vote campaign %s", campaign_id)
    await query.answer("بدأت المسابقة ونُسخ الإعلان بتنسيقه.")
    await _edit_or_reply(query, f"✅ بدأت المسابقة #{campaign_id}.", _candidate_control_keyboard(campaign_id))


async def _publish_candidate(query: CallbackQuery, campaign, parts):
    try:
        campaign_id, candidate_id = int(parts[2]), int(parts[3])
    except (ValueError, IndexError):
        await query.answer("المتسابق غير صالح.", show_alert=True)
        return
    candidate = await one("SELECT display_name,status FROM vote_candidates WHERE id=? AND campaign_id=?", (candidate_id, campaign_id))
    if not candidate or candidate[1] != "pending" or campaign["status"] != "active":
        await query.answer("المتسابق غير موجود أو نُشر مسبقاً.", show_alert=True)
        return
    candidate_name = candidate[0]
    claim = await execute("UPDATE vote_candidates SET status='publishing' WHERE id=? AND status='pending'", (candidate_id,))
    if claim.rowcount != 1:
        await query.answer("المتسابق قيد النشر بالفعل.", show_alert=True)
        return
    post_chats = _post_chats(campaign)
    post_chat = post_chats[0]
    button_rows = []
    if campaign["vote_mode"] == "like":
        button_rows.append([InlineKeyboardButton(text="❤️ 0", callback_data=f"comp:like_vote:{campaign_id}:{candidate_id}")])
    button = _kb(button_rows) if button_rows else None
    try:
        message = await query.bot.send_message(post_chat, f"هل يستحق {html.escape(candidate_name)} الفوز؟", reply_markup=button)
    except TelegramAPIError:
        await execute("UPDATE vote_candidates SET status='pending' WHERE id=? AND status='publishing'", (candidate_id,))
        await query.answer("تعذر نشر المتسابق. تحقق من صلاحيات البوت في مكان النشر.", show_alert=True)
        return
    group_message_id = None
    for extra_chat in post_chats[1:]:
        try:
            extra = await query.bot.send_message(extra_chat, f"هل يستحق {html.escape(candidate_name)} الفوز؟", reply_markup=button)
            group_message_id = extra.message_id
        except TelegramAPIError:
            log.info("Could not mirror candidate %s into %s", candidate_id, extra_chat)
    await execute(
        "UPDATE vote_candidates SET channel_message_id=?,discussion_message_id=?,group_message_id=?,status='active' WHERE id=? AND status='publishing'",
        (message.message_id, message.message_id if post_chat == campaign["discussion_chat_id"] else None, group_message_id, candidate_id),
    )
    await _log_event(campaign_id, candidate_id, query.from_user.id, "candidate_added", "manager", 0, candidate_name)
    await query.answer("تم نشر المتسابق.")
    await query.message.answer("تم النشر. يمكنك إضافة متسابق آخر أو إدارة المسابقة.", reply_markup=_candidate_control_keyboard(campaign_id))


async def _begin_giveaway_wizard(query: CallbackQuery):
    if not query.message or not await _authorized_context(query.bot, query.message.chat.id, query.from_user.id):
        await query.answer("إنشاء السحب متاح للمخولين فقط.", show_alert=True)
        return
    await _set_state(query.from_user.id, query.message.chat.id, "draw_prize", {})
    await query.answer()
    await query.message.answer("أرسل اسم/وصف الجائزة للسحب.", reply_markup=_kb([[InlineKeyboardButton(text="إلغاء", callback_data=_owner_callback(query.from_user.id, "draw:cancel"))]]))


async def _show_giveaway_list(query: CallbackQuery):
    rows = await all_rows(
        "SELECT g.id,g.prize,g.winners_count,g.ends_at,COUNT(e.user_id) "
        "FROM giveaways g LEFT JOIN giveaway_entries e ON e.giveaway_id=g.id "
        "WHERE g.chat_id=? AND g.status='active' GROUP BY g.id ORDER BY g.ends_at ASC LIMIT 15",
        (query.message.chat.id,),
    )
    if not rows:
        text = "لا توجد سحوبات نشطة في هذه المجموعة."
    else:
        now = time.time()
        lines = ["🎁 <b>السحوبات النشطة</b>"]
        for giveaway_id, prize, winners, ends_at, entries in rows:
            left = max(0, int((ends_at - now + 59) // 60))
            lines.append(f"#{giveaway_id} {html.escape(prize)} — فائزون {winners} — مشاركون {entries} — {left} د")
        text = "\n".join(lines)
    await query.answer()
    await _edit_or_reply(query, text, _draw_keyboard(query.from_user.id))


@router.message(CompetitionInputFilter())
async def competition_wizard_input(message: Message, competition_input_state):
    if not message.from_user:
        return
    state, payload = competition_input_state
    text = (message.text or message.caption or "").strip()
    if state == "contest_join_name":  # اسم المتسابق اللي اشترك بنفسه
        from zina import contest_join

        await contest_join.name_input(message, payload)
        return
    if state.startswith("campaign_"):
        campaign = await _campaign(int(payload.get("campaign_id", 0)))
        if not campaign or not await _authorized(message.bot, campaign, message.from_user.id) or campaign["status"] != "draft":
            await _clear_state(message.from_user.id, message.chat.id)
            await message.reply("انتهت خطوة إعداد المسابقة أو لم تعد تملك صلاحيتها.")
            return
        campaign_id = campaign["id"]
        if state == "campaign_channel_link":
            ref = parse_channel_reference(message)
            if ref is None:
                await message.reply("ما فهمت الرابط. أرسل @معرف القناة أو رابطها، أو حوّل منشور منها.")
                return
            chat, error = await verify_channel_for_campaign(message.bot, ref, message.from_user.id)
            if not chat:
                await message.reply(f"❌ {error}\nصلّح المشكلة وأرسل الرابط مرة ثانية.")
                return
            await _save_campaign_channel(campaign, chat)
            await _clear_state(message.from_user.id, message.chat.id)
            title = html.escape(chat.title or str(chat.id))
            note = ""
            if campaign["vote_mode"] == "deserves" and not getattr(chat, "linked_chat_id", None) and campaign["publish_target"] != "both":
                note = "\n⚠️ القناة ما لها مجموعة مناقشة، وتصويت «يستحق» يحتاج تعليقات؛ فعّل المناقشة أو اختر «القناة والمجموعة»."
            await message.reply(f"✅ تم ربط القناة <b>{title}</b> بمسابقة #{campaign_id}.\nارجع للمجموعة واضغط «🚀 بدء المسابقة».{note}")
            try:
                await message.bot.send_message(
                    campaign["control_chat_id"],
                    f"✅ تم ربط القناة <b>{title}</b> بمسابقة التصويت #{campaign_id}.",
                    reply_markup=_like_home_keyboard(campaign_id, campaign["creator_id"]),
                )
            except TelegramAPIError:
                log.info("Could not confirm channel link in control chat for campaign %s", campaign_id)
            return
        if state == "campaign_ad":
            if not (message.text or message.caption or message.photo or message.video or message.document or message.animation):
                await message.reply("أرسل نصاً أو صورة/فيديو مع الإعلان.")
                return
            await execute(
                "UPDATE vote_campaigns SET announcement_chat_id=?,announcement_message_id=? WHERE id=?",
                (message.chat.id, message.message_id, campaign_id),
            )
            await _clear_state(message.from_user.id, message.chat.id)
            await message.reply("✅ حُفظ مرجع الإعلان الأصلي بتنسيقه وكياناته.", reply_markup=_settings_keyboard(campaign_id))
        elif state == "campaign_star_weight":
            try:
                multiplier = int(text)
                if not 1 <= multiplier <= 100:
                    raise ValueError
            except ValueError:
                await message.reply("أرسل عدداً صحيحاً من 1 إلى 100.")
                return
            await execute("UPDATE vote_campaigns SET stars_choice=1,votes_per_star=? WHERE id=?", (multiplier, campaign_id))
            await _clear_state(message.from_user.id, message.chat.id)
            await message.reply(f"✅ سيُضرب عداد النجوم المبلغ عنه من Telegram ({multiplier} صوت لكل نجمة) عند إنهاء المسابقة.", reply_markup=_type_keyboard(campaign_id, True))
        elif state == "campaign_hours":
            try:
                hours = int(text)
                if not 1 <= hours <= MAX_HOURS:
                    raise ValueError
            except ValueError:
                await message.reply(f"أرسل عدداً صحيحاً من 1 إلى {MAX_HOURS} ساعة.")
                return
            duration_mode = payload.get("duration_mode", "time")
            if duration_mode == "both":
                payload["duration_hours"] = hours
                await _set_state(message.from_user.id, message.chat.id, "campaign_target", payload)
                await message.reply(f"حُفظ الوقت {hours} ساعة. أرسل الآن عدد الأصوات لكل متسابق (1 إلى {MAX_TARGET_VOTES}).")
            else:
                await execute("UPDATE vote_campaigns SET duration_mode='time',duration_hours=? WHERE id=?", (hours, campaign_id))
                await _clear_state(message.from_user.id, message.chat.id)
                await message.reply(f"✅ حُفظت مدة {hours} ساعة.", reply_markup=_duration_keyboard(campaign_id))
        elif state == "campaign_target":
            try:
                target = int(text)
                if not 1 <= target <= MAX_TARGET_VOTES:
                    raise ValueError
            except ValueError:
                await message.reply(f"أرسل عدداً صحيحاً من 1 إلى {MAX_TARGET_VOTES}.")
                return
            duration_mode = payload.get("duration_mode", "target")
            if duration_mode == "both":
                await execute("UPDATE vote_campaigns SET duration_mode='both',duration_hours=?,target_votes=? WHERE id=?", (payload["duration_hours"], target, campaign_id))
            else:
                await execute("UPDATE vote_campaigns SET duration_mode='target',duration_hours=NULL,target_votes=? WHERE id=?", (target, campaign_id))
            await _clear_state(message.from_user.id, message.chat.id)
            await message.reply(f"✅ حُفظ حد {target} صوتاً لكل متسابق.", reply_markup=_duration_keyboard(campaign_id))
        elif state == "candidate_name":
            if not text or len(text) > 100:
                await message.reply("أرسل اسماً من 1 إلى 100 حرف.")
                return
            result = await execute(
                "INSERT INTO vote_candidates(campaign_id,display_name,created_at,status) VALUES(?,?,?,'pending')",
                (campaign_id, text, time.time()),
            )
            await _clear_state(message.from_user.id, message.chat.id)
            await message.reply(
                f"المتسابق: <b>{html.escape(text)}</b>\nاختر الإجراء:",
                reply_markup=_kb([
                    [InlineKeyboardButton(text="📨 نشر المتسابق", callback_data=f"comp:publish_candidate:{campaign_id}:{result.lastrowid}")],
                    [InlineKeyboardButton(text="➕ إضافة متسابق جديد", callback_data=f"comp:add_candidate:{campaign_id}")],
                ]),
            )
        return
    if state == "draw_prize":
        if not text or len(text) > 200:
            await message.reply("اكتب جائزة بين حرف واحد و200 حرف.")
            return
        await _set_state(message.from_user.id, message.chat.id, "draw_duration", {"prize": text})
        await message.reply("أرسل مدة السحب بالدقائق (1 إلى 10080).")
    elif state == "draw_duration":
        try:
            duration = int(text)
            if not 1 <= duration <= 10080:
                raise ValueError
        except ValueError:
            await message.reply("أرسل عدداً صحيحاً من 1 إلى 10080 دقيقة.")
            return
        payload["duration"] = duration
        await _set_state(message.from_user.id, message.chat.id, "draw_winners", payload)
        await message.reply("أرسل عدد الفائزين (1 إلى 10).")
    elif state == "draw_winners":
        try:
            winners = int(text)
            if not 1 <= winners <= 10:
                raise ValueError
        except ValueError:
            await message.reply("أرسل عدداً صحيحاً من 1 إلى 10.")
            return
        if not await _authorized_context(message.bot, message.chat.id, message.from_user.id):
            await _clear_state(message.from_user.id, message.chat.id)
            await message.reply("لم تعد مخولاً لإنشاء السحب.")
            return
        prize = payload["prize"]
        ends_at = time.time() + payload["duration"] * 60
        result = await execute(
            "INSERT INTO giveaways(chat_id,created_by,prize,winners_count,ends_at) VALUES(?,?,?,?,?)",
            (message.chat.id, message.from_user.id, prize, winners, ends_at),
        )
        await _clear_state(message.from_user.id, message.chat.id)
        await message.answer(
            f"🎁 <b>سحب جديد #{result.lastrowid}</b>\nالجائزة: {html.escape(prize)}\n"
            f"الفائزون: {winners}\nينتهي خلال {payload['duration']} دقيقة.",
            reply_markup=_kb([[InlineKeyboardButton(text="🎁 شارك", callback_data=f"zn:join:{result.lastrowid}")]]),
        )


async def _log_event(campaign_id: int, candidate_id, user_id, event_type: str, source: str, weight: int, details: str = ""):
    await execute(
        "INSERT INTO vote_campaign_events(campaign_id,candidate_id,user_id,event_type,source,weight,details,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (campaign_id, candidate_id, user_id, event_type, source, weight, details[:500], time.time()),
    )


async def _member_allowed(bot, channel_id, discussion_chat_id, user_id: int):
    """Return (allowed, reason); Telegram membership API must be usable by the bot."""
    for chat_id, label in ((channel_id, "القناة"), (discussion_chat_id, "مجموعة المناقشة")):
        if not chat_id:
            continue
        try:
            member = await bot.get_chat_member(chat_id, user_id)
        except TelegramAPIError:
            return False, f"تعذر التحقق من عضويتك في {label}."
        is_member = getattr(member, "is_member", None)
        if not is_member_status(member.status, is_member):
            return False, f"يجب الاشتراك في {label} قبل التصويت."
    return True, ""


async def _candidate_tally(campaign, candidate_id: int):
    rows = await all_rows(
        "SELECT is_premium,COUNT(*) FROM vote_campaign_votes "
        "WHERE campaign_id=? AND candidate_id=? GROUP BY is_premium",
        (campaign["id"], candidate_id),
    )
    ordinary = premium = voters = 0
    for is_premium, count in rows:
        if is_premium:
            premium += count
        else:
            ordinary += count
        voters += count
    star_row = await one(
        "SELECT COALESCE(final_count,stars_count,0) FROM vote_candidate_stars WHERE candidate_id=?",
        (candidate_id,),
    )
    stars = star_row[0] if star_row else 0
    heart_total = ordinary + premium * (2 if campaign["premium_choice"] else 1)
    star_points = stars * campaign["votes_per_star"] if campaign["stars_choice"] and campaign["status"] == "ended" else 0
    total = heart_total + (star_points if campaign["status"] == "ended" else 0)
    return ordinary, premium, stars, voters, total


async def _refresh_candidate_button(bot, campaign, candidate_id: int):
    candidate = await one("SELECT channel_message_id,status,group_message_id FROM vote_candidates WHERE id=? AND campaign_id=?", (candidate_id, campaign["id"]))
    if not candidate or campaign["vote_mode"] != "like" or not candidate[0]:
        return
    ordinary, premium, _, _, _ = await _candidate_tally(campaign, candidate_id)
    markup = _kb([[InlineKeyboardButton(text=_vote_button_label(campaign, ordinary, premium), callback_data=f"comp:like_vote:{campaign['id']}:{candidate_id}")]])
    chats = _post_chats(campaign)
    targets = [(chats[0], candidate[0])]
    if candidate[2] and len(chats) > 1:
        targets.append((chats[1], candidate[2]))
    for chat_id, message_id in targets:
        try:
            await bot.edit_message_reply_markup(chat_id, message_id, reply_markup=markup if candidate[1] == "active" else None)
        except TelegramAPIError:
            log.info("Could not refresh vote button for candidate %s", candidate_id)


async def _record_like_vote(query: CallbackQuery, campaign_id: int, candidate_id: int):
    campaign = await _campaign(campaign_id)
    candidate = await one("SELECT status,channel_message_id FROM vote_candidates WHERE id=? AND campaign_id=?", (candidate_id, campaign_id))
    if not campaign or campaign["status"] != "active" or campaign["paused_at"] is not None or not candidate or candidate[0] != "active":
        await query.answer("التصويت متوقف أو انتهى.", show_alert=True)
        return
    allowed, reason = await _member_allowed(query.bot, campaign["channel_id"], campaign["discussion_chat_id"], query.from_user.id)
    if not allowed:
        await _log_event(campaign_id, candidate_id, query.from_user.id, "rejected_membership", "heart", 0, reason)
        await query.answer(reason, show_alert=True)
        return
    user_id = query.from_user.id
    is_premium = bool(getattr(query.from_user, "is_premium", False))
    weight = 2 if is_premium and campaign["premium_choice"] else 1
    message = "تم تسجيل صوتك."
    event = "vote_added"
    try:
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute("SELECT candidate_id FROM vote_campaign_votes WHERE campaign_id=? AND vote_mode='like' AND user_id=?", (campaign_id, user_id))
            existing = await cursor.fetchone()
            if existing and existing[0] == candidate_id:
                await conn.execute("DELETE FROM vote_campaign_votes WHERE campaign_id=? AND candidate_id=? AND user_id=?", (campaign_id, candidate_id, user_id))
                event = "vote_retracted"
                message = "سُحب صوتك. يمكنك التصويت لمتسابق آخر الآن."
            elif existing:
                await conn.execute("INSERT INTO vote_campaign_events(campaign_id,candidate_id,user_id,event_type,source,weight,details,created_at) VALUES(?,?,?,'duplicate','heart',0,'one_active_choice',?)", (campaign_id, candidate_id, user_id, time.time()))
                await conn.commit()
                await query.answer("لديك صوت لمتسابق آخر. اسحب صوتك منه أولاً.", show_alert=True)
                return
            else:
                await conn.execute("INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,is_premium,weight,created_at) VALUES(?,?,?,'like',?,?,?)", (campaign_id, candidate_id, user_id, int(is_premium), weight, time.time()))
            await conn.execute("INSERT INTO vote_campaign_events(campaign_id,candidate_id,user_id,event_type,source,weight,details,created_at) VALUES(?,?,?,?,?,?,?,?)", (campaign_id, candidate_id, user_id, event, "heart", weight if event == "vote_added" else 0, "", time.time()))
            await conn.commit()
    except aiosqlite.IntegrityError:
        await _log_event(campaign_id, candidate_id, user_id, "duplicate", "heart", 0, "concurrent_vote")
        await query.answer("تم تسجيل صوتك بالفعل؛ لم يحتسب ضغط آخر.", show_alert=True)
        return
    await query.answer(message)
    await _refresh_candidate_button(query.bot, campaign, candidate_id)
    await _refresh_all_like_buttons(query.bot, campaign, user_id)
    await _check_end_conditions(query.bot, campaign_id)


async def _refresh_all_like_buttons(bot, campaign, user_id):
    rows = await all_rows("SELECT candidate_id FROM vote_campaign_votes WHERE campaign_id=? AND vote_mode='like' AND user_id=?", (campaign["id"], user_id))
    for row in rows:
        await _refresh_candidate_button(bot, campaign, row[0])


def _spawn(coro):
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _delete_later(bot, chat_id: int, message_id: int, delay: float):
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id, message_id)
    except TelegramAPIError:
        pass


async def _temp_notice(bot, chat_id: int, text: str, *, reply_markup=None, ttl: float = 20):
    try:
        sent = await bot.send_message(chat_id, text, reply_markup=reply_markup)
    except TelegramAPIError:
        return None
    message_id = getattr(sent, "message_id", None)
    if message_id:
        _spawn(_delete_later(bot, chat_id, message_id, ttl))
    return message_id


def _mention(user) -> str:
    name = html.escape(getattr(user, "full_name", None) or getattr(user, "first_name", None) or "عضو")
    return f'<a href="tg://user?id={user.id}">{name}</a>'


async def remember_bot_starter(user_id: int):
    await execute("INSERT OR IGNORE INTO bot_starters(user_id,started_at) VALUES(?,?)", (user_id, time.time()))


async def _has_started_bot(bot, user_id: int) -> bool:
    """True when the bot can reach the user privately (they pressed Start before)."""
    if await one("SELECT 1 FROM bot_starters WHERE user_id=?", (user_id,)):
        return True
    try:
        await bot.send_chat_action(user_id, "typing")
    except TelegramAPIError:
        return False
    await remember_bot_starter(user_id)
    return True


async def _count_deserving_vote(bot, campaign, candidate_id: int, user_id: int, is_premium: bool) -> bool:
    """Insert one «يستحق» vote. Returns False when it was already counted."""
    campaign_id = campaign["id"]
    weight = 2 if is_premium and campaign["premium_choice"] else 1
    try:
        await execute(
            "INSERT INTO vote_campaign_votes(campaign_id,candidate_id,user_id,vote_mode,is_premium,weight,created_at) "
            "VALUES(?,?,?,'deserves',?,?,?)",
            (campaign_id, candidate_id, user_id, int(is_premium), weight, time.time()),
        )
    except aiosqlite.IntegrityError:
        await _log_event(campaign_id, candidate_id, user_id, "duplicate", "deserves", 0, "same_candidate")
        return False
    await _log_event(campaign_id, candidate_id, user_id, "vote_added", "deserves", weight)
    await _check_candidate_target(bot, campaign_id, candidate_id)
    return True


async def _record_deserving_vote(message: Message, campaign_id: int, candidate_id: int):
    campaign = await _campaign(campaign_id)
    candidate = await one("SELECT status,display_name FROM vote_candidates WHERE id=? AND campaign_id=?", (candidate_id, campaign_id))
    if not campaign or campaign["status"] != "active" or campaign["paused_at"] is not None or not candidate or candidate[0] != "active":
        await message.reply("التصويت متوقف أو انتهى؛ لم تُحتسب رسالتك.")
        return
    allowed, reason = await _member_allowed(message.bot, campaign["channel_id"], campaign["discussion_chat_id"], message.from_user.id)
    if not allowed:
        await _log_event(campaign_id, candidate_id, message.from_user.id, "rejected_membership", "deserves", 0, reason)
        await message.reply(reason)
        return
    bot = message.bot
    user = message.from_user
    chat_id = message.chat.id
    name = html.escape(candidate[1])
    is_premium = bool(getattr(user, "is_premium", False))
    started = await _has_started_bot(bot, user.id)
    # The comment itself is removed so the discussion stays clean; the vote is
    # kept in the database (counted now, or as soon as the voter presses Start).
    try:
        await message.delete()
    except TelegramAPIError:
        log.info("Could not delete deserving vote message in %s", chat_id)
    if not started:
        if await one(
            "SELECT 1 FROM vote_campaign_votes WHERE campaign_id=? AND candidate_id=? AND user_id=?",
            (campaign_id, candidate_id, user.id),
        ):
            await _log_event(campaign_id, candidate_id, user.id, "duplicate", "deserves", 0, "same_candidate")
            await _temp_notice(bot, chat_id, f"{_mention(user)} صوتك لـ <b>{name}</b> مسجل من قبل.")
            return
        await execute(
            "INSERT OR REPLACE INTO vote_pending_starts(campaign_id,candidate_id,user_id,is_premium,chat_id,notice_message_id,created_at) "
            "VALUES(?,?,?,?,?,NULL,?)",
            (campaign_id, candidate_id, user.id, int(is_premium), chat_id, time.time()),
        )
        await _log_event(campaign_id, candidate_id, user.id, "pending_start", "deserves", 0)
        try:
            username = (await bot.get_me()).username
        except TelegramAPIError:
            username = None
        markup = _kb([[InlineKeyboardButton(text="▶️ ابدأ البوت لاحتساب صوتك", url=f"https://t.me/{username}?start={START_VOTE_PAYLOAD}")]]) if username else None
        notice_id = await _temp_notice(
            bot, chat_id,
            f"🗳 {_mention(user)}، استلمنا تصويتك لـ <b>{name}</b>.\n"
            "اضغط الزر وبعدها <b>Start</b> (ابدأ) في البوت، وبيُحتسب صوتك تلقائياً بدون ما تعيد الكتابة.",
            reply_markup=markup, ttl=START_NOTICE_SECONDS,
        )
        if notice_id:
            await execute(
                "UPDATE vote_pending_starts SET notice_message_id=? WHERE campaign_id=? AND candidate_id=? AND user_id=?",
                (notice_id, campaign_id, candidate_id, user.id),
            )
        return
    added = await _count_deserving_vote(bot, campaign, candidate_id, user.id, is_premium)
    text = (
        f"✅ تم احتساب صوتك لـ <b>{name}</b> في مسابقة #{campaign_id}."
        if added else f"صوتك لـ <b>{name}</b> مسجل من قبل؛ ما يُحتسب مرتين."
    )
    try:
        await bot.send_message(user.id, text)
    except TelegramAPIError:
        await _temp_notice(bot, chat_id, f"{_mention(user)} {text}")


async def count_pending_start_votes(bot, user) -> list[str]:
    """Count every «يستحق» vote this user left before starting the bot."""
    rows = await all_rows(
        "SELECT campaign_id,candidate_id,is_premium,chat_id,notice_message_id FROM vote_pending_starts WHERE user_id=?",
        (user.id,),
    )
    lines = []
    for campaign_id, candidate_id, is_premium, chat_id, notice_id in rows:
        await execute(
            "DELETE FROM vote_pending_starts WHERE campaign_id=? AND candidate_id=? AND user_id=?",
            (campaign_id, candidate_id, user.id),
        )
        if chat_id and notice_id:
            try:
                await bot.delete_message(chat_id, notice_id)
            except TelegramAPIError:
                pass
        campaign = await _campaign(campaign_id)
        candidate = await one("SELECT status,display_name FROM vote_candidates WHERE id=? AND campaign_id=?", (candidate_id, campaign_id))
        if not candidate:
            continue
        name = html.escape(candidate[1])
        if not campaign or campaign["status"] != "active" or campaign["paused_at"] is not None or candidate[0] != "active":
            lines.append(f"⌛ صوتك لـ <b>{name}</b> ما انحسب لأن التصويت توقف أو انتهى.")
            continue
        allowed, reason = await _member_allowed(bot, campaign["channel_id"], campaign["discussion_chat_id"], user.id)
        if not allowed:
            await _log_event(campaign_id, candidate_id, user.id, "rejected_membership", "deserves", 0, reason)
            lines.append(f"❌ صوتك لـ <b>{name}</b> ما انحسب: {html.escape(reason)}")
            continue
        if await _count_deserving_vote(bot, campaign, candidate_id, user.id, bool(is_premium)):
            lines.append(f"✅ تم احتساب صوتك لـ <b>{name}</b> في مسابقة #{campaign_id}.")
        else:
            lines.append(f"صوتك لـ <b>{name}</b> مسجل من قبل.")
    return lines


async def _begin_private_channel_link(message: Message, payload: str):
    try:
        campaign_id = int(payload.split("_", 1)[1])
    except (IndexError, ValueError):
        await message.answer("رابط ربط القناة غير صالح.")
        return
    campaign = await _campaign(campaign_id)
    if not campaign or not await _authorized(message.bot, campaign, message.from_user.id):
        await message.answer("هذا الرابط يخص صاحب المسابقة فقط.")
        return
    if campaign["status"] != "draft":
        await message.answer("المسابقة بدأت؛ ما يمكن تغيير مكان النشر.")
        return
    await _set_state(message.from_user.id, message.chat.id, "campaign_channel_link", {"campaign_id": campaign_id})
    await message.answer(
        f"📢 <b>ربط قناة مسابقة #{campaign_id}</b>\n"
        "أرسل الحين واحد من هذي:\n"
        "• معرف القناة مثل <code>@MyChannel</code>\n"
        "• رابطها مثل <code>https://t.me/MyChannel</code>\n"
        "• أو حوّل (Forward) أي منشور من القناة هنا.\n\n"
        "⚠️ قبلها ارفع البوت مشرف في القناة وفعّل له صلاحية النشر."
    )


def _start_payload(text: str) -> str:
    parts = (text or "").split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


class PrivateStartFilter(BaseFilter):
    async def __call__(self, message: Message):
        return bool(message.from_user and message.chat.type == "private")


@router.message(CommandStart(), PrivateStartFilter())
async def competition_private_start(message: Message):
    """Runs before every other /start handler: counts pending votes, then lets
    the normal /start (welcome, whispers, contests…) continue."""
    is_new = not await one("SELECT 1 FROM bot_starters WHERE user_id=?", (message.from_user.id,))
    await remember_bot_starter(message.from_user.id)
    lines = await count_pending_start_votes(message.bot, message.from_user)
    payload = _start_payload(message.text)
    from zina import contest_join

    if payload.startswith((contest_join.JOIN_PREFIX, contest_join.ROULETTE_PREFIX)):
        if payload.startswith(contest_join.JOIN_PREFIX):
            await contest_join.handle_join_start(message, payload)
        else:
            await contest_join.handle_roulette_start(message, payload, is_new)
        if lines:
            await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
        return
    if payload.startswith(vote_refs.PREFIX):
        await _contestant_roulette_start(message, payload, is_new)
        if lines:
            await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
        return
    if payload.startswith(roulette_refs.JOIN_PREFIX):
        await roulette_refs.handle_join_start(message, payload)
        return
    from zina import judgment_game

    from zina.web_games import rooms as web_rooms

    if payload.startswith(web_rooms.JOIN_PREFIX):              # R80: رابط اللعبة الأونلاين الشخصي
        from zina.web_games.router import handle_join_start as web_join

        await web_join(message, payload)
        if lines:
            await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
        return
    from zina.gamehub.play import links as play_links

    if payload.startswith(play_links.START_PREFIX):            # 🎮 ZEENA PLAY: رابط دعوة غرفة (zp_الكود)
        from zina.gamehub.play.router import handle_join_start as play_join

        await play_join(message, payload)
        if lines:
            await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
        return
    from zina.kingdom import router as kingdom_router

    from zina import online_hub

    if payload == online_hub.START_PAYLOAD:                   # 🌐 «العاب اونلاين» من القروب ← أزرار الألعاب بالخاص
        await online_hub.send_private(message)
        if lines:
            await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
        return
    if payload == kingdom_router.START_PAYLOAD:                # 🏰 ZEENA KINGDOM: من زر القروب
        await kingdom_router.send_entry(message)
        if lines:
            await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
        return
    if payload.startswith(judgment_game.JOIN_PREFIX):
        await judgment_game.handle_join_start(message, payload)
        if lines:
            await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
        return
    if payload.startswith(roulette_refs.REF_PREFIX) and await roulette_refs.handle_ref_start(message, payload, is_new):
        raise SkipHandler
    if lines:
        await message.answer("🗳 <b>أصواتك</b>\n" + "\n".join(lines))
    if payload.startswith("camptarget_"):
        await _begin_private_channel_link(message, payload)
        return
    if payload == START_VOTE_PAYLOAD:
        if not lines:
            await message.answer("ما عندك أصوات معلقة؛ إذا صوّتت من قبل فصوتك محسوب ✅")
        return
    raise SkipHandler


async def _post_url(bot, chat_id: int | None, message_id: int | None) -> str | None:
    """رابط منشور المتسابق (قناة/مجموعة عامة أو خاصة)."""
    if not chat_id or not message_id:
        return None
    try:
        chat = await bot.get_chat(chat_id)
        username = getattr(chat, "username", None)
        if username:
            return f"https://t.me/{username}/{message_id}"
    except TelegramAPIError:
        pass
    raw = str(chat_id)
    if raw.startswith("-100"):
        return f"https://t.me/c/{raw[4:]}/{message_id}"
    return None


async def _candidate_post_url(bot, campaign, candidate_id: int) -> str | None:
    row = await one("SELECT channel_message_id,group_message_id FROM vote_candidates WHERE id=?", (candidate_id,))
    if not row:
        return None
    chats = _post_chats(campaign)
    url = await _post_url(bot, chats[0], row[0])
    if not url and row[1] and len(chats) > 1:
        url = await _post_url(bot, chats[1], row[1])
    return url


async def _send_roulette_links(query: CallbackQuery, campaign):
    """يرسل رابط كل متسابق (للروليت الخارجي) لصاحب الأمر في الخاص، وإلا هنا."""
    if campaign["status"] not in {"active", "paused"}:
        await query.answer("الروابط للمسابقات الجارية فقط.", show_alert=True)
        return
    try:
        username = (await query.bot.get_me()).username
    except TelegramAPIError:
        username = None
    if not username:
        await query.answer("تعذر جلب معرف البوت، جرب بعد شوي.", show_alert=True)
        return
    text = vote_refs.links_text(campaign["id"], username, await vote_refs.candidate_links(campaign["id"]))
    try:
        for chunk in _split_report(text):
            await query.bot.send_message(query.from_user.id, chunk, disable_web_page_preview=True)
        await query.answer("أرسلت لك الروابط في الخاص ✅")
    except TelegramAPIError:
        await query.answer()
        for chunk in _split_report(text):
            await query.message.answer(chunk, disable_web_page_preview=True)


async def _contestant_roulette_start(message: Message, payload: str, is_new: bool):
    """``/start cv_<code>`` — شخص جاي من زر «صوّت لفلان» في بوت الروليت."""
    found = await vote_refs.resolve(payload)
    if not found:
        await message.answer("رابط المتسابق غير صالح.")
        return
    campaign_id, candidate_id, name, candidate_status = found
    campaign = await _campaign(campaign_id)
    if not campaign or campaign["status"] != "active":
        await message.answer(f"مسابقة <b>{html.escape(name)}</b> انتهت أو متوقفة، ما ينحسب الدخول الحين.")
        return
    counted = await vote_refs.record_visit(campaign_id, candidate_id, message.from_user, is_new)
    if counted:
        await _log_event(campaign_id, candidate_id, message.from_user.id, "roulette_visit", "roulette", 0)
    already = await one(
        "SELECT 1 FROM vote_campaign_votes WHERE campaign_id=? AND candidate_id=? AND user_id=?",
        (campaign_id, candidate_id, message.from_user.id),
    )
    rows = []
    if campaign["vote_mode"] == "like" and candidate_status == "active" and not already:
        rows.append([InlineKeyboardButton(
            text=f"❤️ صوّت لـ {name}"[:60], callback_data=f"comp:like_vote:{campaign_id}:{candidate_id}",
        )])
    url = await _candidate_post_url(message.bot, campaign, candidate_id)
    if url:
        rows.append([InlineKeyboardButton(text="📢 افتح منشور المتسابق", url=url)])
    head = f"🎡 أهلاً فيك! دخولك من الروليت {'انحسب' if counted else 'محسوب من قبل'} لـ <b>{html.escape(name)}</b> ✅"
    if already:
        how = "وصوتك له مسجل من قبل 🗳"
    elif candidate_status != "active":
        how = "المتسابق وصل للحد أو مقفول، ما يستقبل أصوات جديدة."
    elif campaign["vote_mode"] == "like":
        how = "للتصويت: اشترك بالقناة ومجموعة المناقشة، وبعدها اضغط ❤️ تحت أو على منشوره."
    else:
        how = "للتصويت: اشترك بالقناة ومجموعة المناقشة، وافتح منشوره وعلّق بأي كلمة موافقة (يستحق، ايوه، نعم، اكيد…)."
    await message.answer(f"{head}\n{how}", reply_markup=_kb(rows) if rows else None)


async def _format_report(campaign_id: int) -> str:
    campaign = await _campaign(campaign_id)
    if not campaign:
        return "المسابقة غير موجودة."
    candidates = await all_rows(
        "SELECT id,display_name,status FROM vote_candidates WHERE campaign_id=?",
        (campaign_id,),
    )
    ranked = []
    for candidate_id, name, status in candidates:
        ordinary, premium, stars, unique, total = await _candidate_tally(campaign, candidate_id)
        heart_points = ordinary + premium * (2 if campaign["premium_choice"] else 1)
        star_points = stars * campaign["votes_per_star"] if campaign["stars_choice"] else 0
        ranked.append((total, candidate_id, name, status, ordinary, premium, stars, unique, heart_points, star_points))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    lines = [f"📊 <b>الترتيب والإحصائيات — المسابقة #{campaign_id}</b>", f"الحالة: {html.escape(campaign['status'])}"]
    if campaign["stars_choice"]:
        lines.append("⭐ يُجمَّد عند الإنهاء آخر عدّاد Paid أرسله Telegram. الواجهة البرمجية لا تكشف هوية المتفاعل أو عدد وحدات Stars لكل تفاعل، ولا تتيح استعلاماً لاحقاً عن العدد؛ لذلك هذا هو عداد Telegram المستلَم وليس كشفاً مالياً.")
    if not ranked:
        lines.append("لم يضف متسابقون بعد.")
    elif campaign["status"] == "ended":
        lines.append(f"🏆 المتصدر: <b>{html.escape(ranked[0][2])}</b> — {ranked[0][0]} نقطة.")

    previous_score = None
    current_rank = 0
    for position, row in enumerate(ranked, 1):
        total, candidate_id, name, status, ordinary, premium, stars, unique, heart_points, star_points = row
        current_rank = current_rank if total == previous_score else position
        previous_score = total
        dup = await one("SELECT COUNT(*) FROM vote_campaign_events WHERE campaign_id=? AND candidate_id=? AND event_type='duplicate'", (campaign_id, candidate_id))
        rejected = await one("SELECT COUNT(*) FROM vote_campaign_events WHERE campaign_id=? AND candidate_id=? AND event_type LIKE 'rejected%'", (campaign_id, candidate_id))
        if campaign["stars_choice"] and campaign["status"] == "ended":
            star_line = f"عداد Telegram النهائي: {stars} × {campaign['votes_per_star']} = {star_points} صوتاً"
        elif campaign["stars_choice"]:
            star_line = f"عداد Telegram الحالي: {stars}؛ سيُضرب في {campaign['votes_per_star']} عند الإنهاء"
        else:
            star_line = "النجوم: مستبعدة من النتيجة"
        vote_label = "لايكي" if campaign["vote_mode"] == "like" else "عبارة يستحق"
        lines.append(
            f"الترتيب {current_rank}. <b>{html.escape(name)}</b> ({html.escape(status)})\n"
            f"أصوات {vote_label}: {ordinary + premium} (عادي {ordinary}، Premium {premium})\n"
            f"نقاط التصويت: {heart_points}\n"
            f"⭐ {star_line}\n"
            f"الإجمالي {'النهائي' if campaign['status'] == 'ended' else 'الحالي'}: {total}\n"
            f"أصحاب أصوات التصويت الفريدون: {unique}\n"
            f"مكرر: {dup[0] if dup else 0}\nمرفوض: {rejected[0] if rejected else 0}"
        )
    event_counts = await all_rows(
        "SELECT event_type,COUNT(*) FROM vote_campaign_events WHERE campaign_id=? GROUP BY event_type",
        (campaign_id,),
    )
    event_map = dict(event_counts)
    for event_name, label in (("channel_join", "دخول القناة"), ("channel_leave", "مغادرة القناة"), ("discussion_join", "دخول مجموعة المناقشة"), ("discussion_leave", "مغادرة مجموعة المناقشة")):
        lines.append(f"{label}: {event_map.get(event_name, 0)}")
    return "\n\n".join(lines)


async def _check_candidate_target(bot, campaign_id: int, candidate_id: int):
    campaign = await _campaign(campaign_id)
    if not campaign or campaign["duration_mode"] not in {"target", "both"}:
        return
    if not campaign["target_votes"]:
        return
    _, _, _, _, total = await _candidate_tally(campaign, candidate_id)
    if total >= campaign["target_votes"]:
        await execute("UPDATE vote_candidates SET status='target_reached' WHERE id=? AND status='active'", (candidate_id,))
        await _log_event(campaign_id, candidate_id, None, "target_reached", "system", 0, f"target={campaign['target_votes']}")
        await _refresh_candidate_button(bot, campaign, candidate_id)
        await _check_end_conditions(bot, campaign_id)


async def _check_end_conditions(bot, campaign_id: int):
    campaign = await _campaign(campaign_id)
    if not campaign or campaign["status"] != "active" or campaign["paused_at"] is not None:
        return
    if campaign["ends_at"] is not None and campaign["ends_at"] <= time.time():
        await _finish_campaign(bot, campaign_id, "time")
        return
    if campaign["duration_mode"] in {"target", "both"}:
        rows = await all_rows("SELECT SUM(CASE WHEN status IN ('active','target_reached','closed') THEN 1 ELSE 0 END),SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) FROM vote_candidates WHERE campaign_id=?", (campaign_id,))
        count, still_active = rows[0] if rows else (0, 0)
        if count > 0 and not still_active:
            await _finish_campaign(bot, campaign_id, "target")


FINISH_REASONS = {"manual": "إنهاء يدوي", "time": "انتهى الوقت", "target": "وصل الجميع للحد المطلوب"}


async def _final_summary(campaign_id: int) -> str:
    """Winner first, then every contestant by name with their votes, then vote counts."""
    campaign = await _campaign(campaign_id)
    if not campaign:
        return ""
    candidates = await all_rows(
        "SELECT id,display_name FROM vote_candidates WHERE campaign_id=? AND status<>'pending'",
        (campaign_id,),
    )
    ranked = []
    for candidate_id, name in candidates:
        *_, total = await _candidate_tally(campaign, candidate_id)
        ranked.append((total, candidate_id, name))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    if not ranked:
        return "لم يشارك أي متسابق."
    lines = []
    top = ranked[0][0]
    winners = [row for row in ranked if row[0] == top]
    if top <= 0:
        lines.append("🏆 لا يوجد فائز — لم يحصل أي متسابق على أصوات.")
    elif len(winners) > 1:
        names = "، ".join(f"<b>{html.escape(row[2])}</b>" for row in winners)
        lines.append(f"🏆 <b>تعادل على المركز الأول:</b> {names} — {top} صوت")
    else:
        lines.append(f"🏆 <b>الفائز:</b> <b>{html.escape(ranked[0][2])}</b> — {top} صوت")
    lines += ["", "<b>الترتيب بالأسماء:</b>"]
    medals = ("🥇", "🥈", "🥉")
    for index, (total, _cid, name) in enumerate(ranked, 1):
        badge = medals[index - 1] if index <= 3 else f"{index}."
        lines.append(f"{badge} {html.escape(name)} — {total} صوت")
    counts = dict(await all_rows(
        "SELECT CASE WHEN event_type='vote_added' THEN 'ok' "
        "WHEN event_type='duplicate' OR event_type LIKE 'rejected%' THEN 'bad' ELSE 'other' END k,COUNT(*) "
        "FROM vote_campaign_events WHERE campaign_id=? GROUP BY k",
        (campaign_id,),
    ))
    voters = await one("SELECT COUNT(DISTINCT user_id) FROM vote_campaign_votes WHERE campaign_id=?", (campaign_id,))
    lines += [
        "",
        "📊 <b>إحصائيات الأصوات:</b>",
        f"👥 المصوتون: {voters[0] if voters else 0}",
        f"✅ أصوات محتسبة: {counts.get('ok', 0)}",
        f"❌ أصوات مرفوضة أو مكررة: {counts.get('bad', 0)}",
    ]
    roulette = [row for row in await vote_refs.stats(campaign_id) if row["visits"]]
    if roulette:
        lines += ["", "🎡 <b>من الروليت:</b>"]
        for row in roulette:
            lines.append(f"• {html.escape(row['name'])}: دخل {row['visits']}، صوّت {row['voted']}")
    return "\n".join(lines)


async def _finish_campaign(bot, campaign_id: int, reason: str):
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        cur = await conn.execute("UPDATE vote_campaigns SET status='ended',ended_at=? WHERE id=? AND status IN ('active','paused')", (now, campaign_id))
        if cur.rowcount == 1:
            await conn.execute(
                "INSERT OR IGNORE INTO vote_candidate_stars(candidate_id,stars_count,updated_at,final_count,finalized_at) "
                "SELECT id,0,?,0,? FROM vote_candidates WHERE campaign_id=?",
                (now, now, campaign_id),
            )
            await conn.execute(
                "UPDATE vote_candidate_stars SET final_count=stars_count,finalized_at=? "
                "WHERE candidate_id IN (SELECT id FROM vote_candidates WHERE campaign_id=?)",
                (now, campaign_id),
            )
        await conn.commit()
    if cur.rowcount != 1:
        return False
    campaign = await _campaign(campaign_id)
    rows = await all_rows("SELECT id,status FROM vote_candidates WHERE campaign_id=?", (campaign_id,))
    for candidate_id, status in rows:
        await execute("UPDATE vote_candidates SET status='closed' WHERE id=? AND status='active'", (candidate_id,))
        await _refresh_candidate_button(bot, campaign, candidate_id)
    await _refresh_control_keyboard(bot, campaign, closed=True)
    report = await _format_report(campaign_id)
    summary = await _final_summary(campaign_id)
    final = f"🏁 <b>انتهت المسابقة #{campaign_id}</b> ({FINISH_REASONS.get(reason, html.escape(reason))}).\n\n{summary}\n\n{report}"
    targets = list(dict.fromkeys(chat_id for chat_id in (campaign["control_chat_id"], campaign["channel_id"]) if chat_id))
    try:
        for target in targets:
            chunks = _split_report(final)
            for index, chunk in enumerate(chunks):
                markup = None
                if index == len(chunks) - 1 and target == campaign["control_chat_id"]:
                    from zina.contests import purge_drafts_keyboard

                    markup = purge_drafts_keyboard(target)
                await bot.send_message(target, chunk, reply_markup=markup)
    except TelegramAPIError:
        log.exception("Could not publish final report for campaign %s", campaign_id)
    try:  # روليتات المتسابقين تنسحب مع نهاية المسابقة
        from zina import contest_join

        await contest_join.finish_for_campaign(bot, campaign_id)
    except Exception:
        log.exception("Could not draw contestant roulettes for campaign %s", campaign_id)
    return True


async def competition_worker(bot):
    while True:
        try:
            rows = await all_rows("SELECT id FROM vote_campaigns WHERE status='active' AND paused_at IS NULL AND ends_at IS NOT NULL AND ends_at<=?", (time.time(),))
            for (campaign_id,) in rows:
                await _finish_campaign(bot, campaign_id, "time")
        except Exception:
            log.exception("Competition vote worker iteration failed")
        import asyncio
        await asyncio.sleep(10)


def _comment_anchors(message: Message) -> list[int]:
    """رسائل المتسابق المحتملة لهذا التعليق: الرسالة المردود عليها، ثم أصل
    سلسلة المناقشة (تعليق داخل مناقشة المنشور حتى لو كان رداً على تعليق آخر)."""
    anchors = []
    reply = getattr(message, "reply_to_message", None)
    if reply is not None and getattr(reply, "message_id", None):
        anchors.append(reply.message_id)
    thread_id = getattr(message, "message_thread_id", None)
    if thread_id and thread_id not in anchors:
        anchors.append(thread_id)
    return anchors


async def find_comment_candidate(chat_id: int, anchors: list[int]):
    """(candidate_id, campaign_id) للمتسابق اللي التعليق في مناقشته."""
    for anchor in anchors:
        row = await one(
            "SELECT c.id,c.campaign_id FROM vote_candidates c "
            "JOIN vote_campaigns p ON p.id=c.campaign_id "
            "WHERE p.vote_mode='deserves' AND p.status='active' AND p.paused_at IS NULL AND c.status='active' "
            "AND ((p.discussion_chat_id=? AND c.discussion_message_id=?) OR (p.control_chat_id=? AND c.group_message_id=?)) "
            "ORDER BY c.id DESC LIMIT 1",
            (chat_id, anchor, chat_id, anchor),
        )
        if row:
            return row
    return None


class DeservingReplyFilter(BaseFilter):
    async def __call__(self, message: Message):
        if not message.from_user or message.from_user.is_bot or message.chat.type == "private":
            return False
        if getattr(message, "is_automatic_forward", None):
            return False
        anchors = _comment_anchors(message)
        if not anchors:
            return False
        if not contains_deserving_phrase(message.text or message.caption or ""):
            return False
        row = await find_comment_candidate(message.chat.id, anchors)
        return {"deserving_candidate": row} if row else False


@router.message(DeservingReplyFilter())
async def deserving_vote_message(message: Message, deserving_candidate):
    candidate_id, campaign_id = deserving_candidate
    await _record_deserving_vote(message, campaign_id, candidate_id)


@router.message(F.is_automatic_forward)
async def link_discussion_copy(message: Message):
    origin = getattr(message, "forward_origin", None)
    if not origin or getattr(origin, "type", None) != "channel":
        return
    original_chat = getattr(origin, "chat", None)
    original_message_id = getattr(origin, "message_id", None)
    if not original_chat or not original_message_id:
        return
    candidate = await one(
        "SELECT c.id,c.campaign_id FROM vote_candidates c JOIN vote_campaigns p ON p.id=c.campaign_id "
        "WHERE p.channel_id=? AND p.discussion_chat_id=? AND c.channel_message_id=? LIMIT 1",
        (original_chat.id, message.chat.id, original_message_id),
    )
    if candidate:
        await execute("UPDATE vote_candidates SET discussion_message_id=? WHERE id=?", (message.message_id, candidate[0]))
        return
    await _register_manual_candidate_post(message, original_chat.id, original_message_id)


_HASHTAG_RE = re.compile(r"#([^\s#]+)")
_DESERVES_IN_POST = re.compile(r"(?:هل\s+)?(?:ي|ت)?(?:ستحق|ستاهل)\S*\s*(.*)")


def candidate_name_from_post(text: str) -> str | None:
    """«هل يستحق #سارة_محمد الفوز؟» ← «سارة محمد». None إذا ما هو منشور متسابق."""
    text = (text or "").strip()
    if not text or not re.search(r"(?:يستحق|تستحق|يستاهل|تستاهل)", normalize_vote_text(text)):
        return None
    tags = [tag.replace("_", " ").strip(" ؟?!.،") for tag in _HASHTAG_RE.findall(text)]
    tags = [tag for tag in tags if tag]
    if tags:
        return " ".join(tags)[:100]
    first_line = text.splitlines()[0]
    match = _DESERVES_IN_POST.search(first_line)
    name = match.group(1) if match else ""
    name = re.sub(r"\s*(?:الفوز|اللقب|الجائزة|الجائزه)?\s*[؟?!.]*\s*$", "", name).strip()
    return name[:100] or None


async def _register_manual_candidate_post(message: Message, channel_id: int, channel_message_id: int):
    """منشور «هل يستحق #الاسم» نزّله مالك القناة بنفسه: يصير متسابق تلقائياً."""
    name = candidate_name_from_post(message.text or message.caption or "")
    if not name:
        return
    campaign_row = await one(
        "SELECT id FROM vote_campaigns WHERE channel_id=? AND discussion_chat_id=? AND vote_mode='deserves' "
        "AND status='active' ORDER BY id DESC LIMIT 1",
        (channel_id, message.chat.id),
    )
    if not campaign_row:
        return
    campaign_id = campaign_row[0]
    if await one(
        "SELECT 1 FROM vote_candidates WHERE campaign_id=? AND channel_message_id=?", (campaign_id, channel_message_id)
    ):
        return
    result = await execute(
        "INSERT INTO vote_candidates(campaign_id,display_name,channel_message_id,discussion_message_id,created_at,status) "
        "VALUES(?,?,?,?,?,'active')",
        (campaign_id, name, channel_message_id, message.message_id, time.time()),
    )
    await _log_event(campaign_id, result.lastrowid, None, "candidate_added", "channel_post", 0, name)
    campaign = await _campaign(campaign_id)
    try:
        await message.bot.send_message(
            campaign["control_chat_id"],
            f"➕ أُضيف المتسابق <b>{html.escape(name)}</b> تلقائياً من منشور القناة (مسابقة #{campaign_id}).\n"
            "أي تعليق موافقة في مناقشة منشوره (يستحق، ايوه، نعم، اكيد…) ينحسب له.",
        )
    except TelegramAPIError:
        log.info("Could not announce manual candidate for campaign %s", campaign_id)


@router.message_reaction_count()
async def record_paid_star_aggregate(update: MessageReactionCountUpdated):
    """Store Telegram's latest aggregate paid-reaction counter for the candidate post."""
    paid_count = 0
    for reaction in update.reactions or []:
        reaction_type = getattr(reaction, "type", None)
        if getattr(reaction_type, "type", None) == "paid" or getattr(reaction_type, "value", None) == "paid":
            paid_count = int(getattr(reaction, "total_count", 0) or 0)
            break
    candidate = await one(
        "SELECT c.id,c.campaign_id FROM vote_candidates c "
        "JOIN vote_campaigns p ON p.id=c.campaign_id "
        "WHERE COALESCE(p.channel_id,p.control_chat_id)=? AND c.channel_message_id=? LIMIT 1",
        (update.chat.id, update.message_id),
    )
    if not candidate:
        return
    candidate_id, campaign_id = candidate
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        current = await (await conn.execute(
            "SELECT p.status,p.stars_choice,c.status FROM vote_campaigns p "
            "JOIN vote_candidates c ON c.campaign_id=p.id WHERE p.id=? AND c.id=?",
            (campaign_id, candidate_id),
        )).fetchone()
        if not current or current[0] != "active" or not current[1] or current[2] not in {"active", "target_reached"}:
            await conn.commit()
            return
        await conn.execute(
            "INSERT INTO vote_candidate_stars(candidate_id,stars_count,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(candidate_id) DO UPDATE SET stars_count=excluded.stars_count,updated_at=excluded.updated_at "
            "WHERE vote_candidate_stars.finalized_at IS NULL",
            (candidate_id, paid_count, now),
        )
        await conn.execute(
            "INSERT INTO vote_campaign_events(campaign_id,candidate_id,event_type,source,details,created_at) "
            "VALUES(?,?,'paid_stars_aggregate','telegram_reaction_count',?,?)",
            (campaign_id, candidate_id, f"reported_paid_reaction_count={paid_count}", now),
        )
        await conn.commit()


@router.chat_member()
async def log_campaign_membership(update: ChatMemberUpdated):
    user = update.new_chat_member.user
    if not user or user.is_bot:
        return
    old_status = update.old_chat_member.status
    new_status = update.new_chat_member.status
    old_member = is_member_status(old_status, getattr(update.old_chat_member, "is_member", None))
    new_member = is_member_status(new_status, getattr(update.new_chat_member, "is_member", None))
    if old_member == new_member:
        return
    campaigns = await all_rows(
        "SELECT id,channel_id,discussion_chat_id FROM vote_campaigns "
        "WHERE channel_id=? OR discussion_chat_id=? OR control_chat_id=?",
        (update.chat.id, update.chat.id, update.chat.id),
    )
    for campaign_id, channel_id, discussion_chat_id in campaigns:
        location = "channel" if channel_id == update.chat.id else "discussion"
        event = f"{location}_{'join' if new_member else 'leave'}"
        await _log_event(campaign_id, None, user.id, event, "chat_member_update", 0, f"{old_status}->{new_status}")

