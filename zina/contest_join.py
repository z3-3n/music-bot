"""مسابقات التصويت: اشتراك المتسابق بنفسه + كود المتسابق + روليت المتسابق.

1) إعلان المسابقة (المنسوخ من الإعدادات) ينزل وتحته زر «🙋 الاشتراك بالمسابقة»
   يفتح خاص البوت (``/start cj_<campaign>``).
2) البوت يتحقق من اشتراكه بالقناة/المجموعة، وبعدين يسأله بأزرار:
   «انشر بروفايلي» (صورته + النبذة + الاسم تحت) أو «أرسل اسم بداله».
   المنشور مثل منشور المتسابق اللي يضيفه المدير: زر ❤️ في وضع «لايكي»، وبدون زر في «يستحق».
3) بعد النشر يوصله كوده (``cv_xxxxxxxx``) مع أزرار نسخ: الكود، رابط التصويت، وأمر الروليت.
4) «روليت متسابق <الكود> [عدد الفائزين]» في قناته أو قروبه (البوت مشرف) ينشر روليت؛
   الدخول (``/start vr_<id>``) بشرط التصويت لذاك المتسابق، واللي ما صوّت يوديه البوت لمنشوره.
5) الروليت ما ينسحب إلا لما تنتهي المسابقة، ويدخل السحب بس اللي صوته لسا قائم.
"""

from __future__ import annotations

import html
import logging
import random
import re
import sqlite3
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina import vote_refs
from zina.db import all_rows, execute, one

router = Router(name="contest_join")
log = logging.getLogger(__name__)

JOIN_PREFIX = "cj_"
ROULETTE_PREFIX = "vr_"
NAME_STATE = "contest_join_name"
MAX_WINNERS = 20
ROULETTE_RE = re.compile(
    r"^\.?روليت(?:\s+(?:ال)?متسابق)?\s+(?:cv_)?([0-9a-f]{8})(?:\s+(\d{1,2}))?\s*$", re.IGNORECASE
)
_rng = random.SystemRandom()


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _hub():
    from zina import competition_hub  # متأخر: competition_hub يستدعي هذا الملف

    return competition_hub


async def init_contest_join_db():
    columns = {row[1] for row in await all_rows("PRAGMA table_info(vote_candidates)")}
    if "user_id" not in columns:
        await execute("ALTER TABLE vote_candidates ADD COLUMN user_id INTEGER")
    # متسابق واحد لكل عضو بكل مسابقة (المتسابقين اللي يضيفهم المدير user_id عندهم فاضي).
    await execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_vote_candidates_self "
        "ON vote_candidates(campaign_id,user_id) WHERE user_id IS NOT NULL"
    )
    await execute("""CREATE TABLE IF NOT EXISTS vote_roulettes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        campaign_id INTEGER NOT NULL,
        candidate_id INTEGER NOT NULL,
        chat_id INTEGER NOT NULL,
        message_id INTEGER,
        creator_id INTEGER,
        winners INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'active',
        created_at REAL NOT NULL,
        ended_at REAL
    )""")
    await execute("CREATE INDEX IF NOT EXISTS idx_vote_roulettes_campaign ON vote_roulettes(campaign_id,status)")
    await execute("""CREATE TABLE IF NOT EXISTS vote_roulette_entries(
        roulette_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        joined_at REAL NOT NULL,
        PRIMARY KEY(roulette_id,user_id)
    )""")


async def _bot_username(bot) -> str | None:
    try:
        return (await bot.get_me()).username
    except TelegramAPIError:
        return None


def _mention(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={user_id}">{html.escape(name or str(user_id))}</a>'


# ═══════════════════════ 1) زر الاشتراك تحت الإعلان ═══════════════════════
async def join_markup(bot, campaign_id: int):
    username = await _bot_username(bot)
    if not username:
        return None
    return _kb([[InlineKeyboardButton(
        text="🙋 الاشتراك بالمسابقة", url=f"https://t.me/{username}?start={JOIN_PREFIX}{campaign_id}",
    )]])


# ═══════════════════════ 2) التسجيل في الخاص ═══════════════════════
async def _registered(campaign_id: int, user_id: int):
    return await one(
        "SELECT id,display_name,status FROM vote_candidates WHERE campaign_id=? AND user_id=?",
        (campaign_id, user_id),
    )


async def _open_campaign(campaign_id: int):
    """(campaign, error) — التسجيل للمسابقات الجارية فقط."""
    campaign = await _hub()._campaign(campaign_id)
    if not campaign or campaign["status"] in {"draft", "starting"}:
        return None, "المسابقة غير موجودة أو ما بدأت للحين."
    if campaign["status"] == "ended":
        return None, f"مسابقة #{campaign_id} انتهت 🏁"
    if campaign["paused_at"] is not None or campaign["status"] != "active":
        return None, f"مسابقة #{campaign_id} متوقفة مؤقتاً، جرّب بعدين."
    return campaign, ""


async def _chat_url(bot, chat_id: int) -> str | None:
    try:
        chat = await bot.get_chat(chat_id)
    except TelegramAPIError:
        return None
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}"
    return getattr(chat, "invite_link", None)


async def _membership_gate(bot, campaign, user_id: int):
    """(True, None, None) أو (False, نص، أزرار الاشتراك)."""
    hub = _hub()
    allowed, reason = await hub._member_allowed(bot, campaign["channel_id"], campaign["discussion_chat_id"], user_id)
    if allowed:
        return True, None, None
    rows = []
    for chat_id, label in ((campaign["channel_id"], "📢 القناة"), (campaign["discussion_chat_id"], "👥 المجموعة")):
        if chat_id:
            url = await _chat_url(bot, chat_id)
            if url:
                rows.append([InlineKeyboardButton(text=label, url=url)])
    rows.append([InlineKeyboardButton(text="✅ اشتركت، تحقق", callback_data=f"cj:check:{campaign['id']}")])
    text = reason.replace("قبل التصويت", "قبل الاشتراك بالمسابقة")
    return False, f"⚠️ {html.escape(text)}", _kb(rows)


def _consent_keyboard(campaign_id: int):
    return _kb([
        [InlineKeyboardButton(text="✅ انشر بروفايلي", callback_data=f"cj:profile:{campaign_id}")],
        [InlineKeyboardButton(text="✍️ أرسل اسم بداله", callback_data=f"cj:name:{campaign_id}")],
        [InlineKeyboardButton(text="❌ إلغاء", callback_data=f"cj:cancel:{campaign_id}")],
    ])


CONSENT_TEXT = (
    "🏆 <b>الاشتراك بمسابقة #{id}</b>\n"
    "تسمح ننشر بروفايلك (صورتك + النبذة + اسمك) بمكان المسابقة عشان يصوتون لك؟\n"
    "أو أرسل الاسم اللي تبيه يظهر بداله."
)


async def _join_step(bot, campaign_id: int, user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    campaign, error = await _open_campaign(campaign_id)
    if not campaign:
        return error, None
    mine = await _registered(campaign_id, user_id)
    if mine and mine[2] != "publishing":
        return "", None  # مسجل: نرسل بطاقته
    ok, text, markup = await _membership_gate(bot, campaign, user_id)
    if not ok:
        return text, markup
    return CONSENT_TEXT.format(id=campaign_id), _consent_keyboard(campaign_id)


async def handle_join_start(message: Message, payload: str) -> None:
    """``/start cj_<campaign>`` — ضغط «الاشتراك بالمسابقة»."""
    try:
        campaign_id = int(payload[len(JOIN_PREFIX):])
    except ValueError:
        await message.answer("رابط الاشتراك غير صالح.")
        return
    user = message.from_user
    text, markup = await _join_step(message.bot, campaign_id, user.id)
    if not text:
        mine = await _registered(campaign_id, user.id)
        await send_contestant_card(message.bot, user.id, campaign_id, mine[0], mine[1], again=True)
        return
    await message.answer(text, reply_markup=markup)


async def _profile_post(bot, user) -> tuple[str | None, str]:
    """(file_id للصورة أو None، النبذة)."""
    photo = None
    try:
        photos = await bot.get_user_profile_photos(user.id, limit=1)
        if photos.photos:
            photo = photos.photos[0][-1].file_id
    except TelegramAPIError:
        pass
    bio = ""
    try:
        bio = getattr(await bot.get_chat(user.id), "bio", None) or ""
    except TelegramAPIError:
        pass
    return photo, bio


def _post_caption(campaign_id: int, name: str, user_id: int | None, bio: str | None) -> str:
    """مثل «ردي»: النبذة ثم الاسم تحت. سطر «هل يستحق…» نفس منشورات المدير."""
    if bio is None:  # بالاسم فقط
        return f"هل يستحق {html.escape(name)} الفوز؟"
    lines = [f"🏆 متسابق بمسابقة #{campaign_id}"]
    lines.append(f"📝 النبذة: {html.escape(bio[:450]) if bio else 'نبذة غير متوفرة'}")
    lines.append(f"👤 {_mention(user_id, name) if user_id else html.escape(name)}")
    lines.append("")
    lines.append(f"هل يستحق {html.escape(name)} الفوز؟")
    return "\n".join(lines)[:1024]


async def _send_post(bot, chat_id: int, caption: str, photo: str | None, markup):
    if photo:
        try:
            return await bot.send_photo(chat_id, photo, caption=caption, reply_markup=markup)
        except TelegramAPIError:
            log.info("Candidate photo post failed in %s; falling back to text", chat_id)
    return await bot.send_message(chat_id, caption, reply_markup=markup)


async def publish_self(bot, campaign, user, name: str, *, profile: bool):
    """ينشر العضو كمتسابق. يرجع (candidate_id أو None، رسالة خطأ)."""
    hub = _hub()
    campaign_id = campaign["id"]
    name = " ".join((name or "").split())[:64] or str(user.id)
    try:
        result = await execute(
            "INSERT INTO vote_candidates(campaign_id,display_name,created_at,status,user_id) VALUES(?,?,?,'publishing',?)",
            (campaign_id, name, time.time(), user.id),
        )
    except sqlite3.IntegrityError:
        return None, "أنت مسجل بهالمسابقة من قبل."
    candidate_id = result.lastrowid
    photo, bio = (await _profile_post(bot, user)) if profile else (None, None)
    caption = _post_caption(campaign_id, name, user.id, bio)
    markup = None
    if campaign["vote_mode"] == "like":
        markup = _kb([[InlineKeyboardButton(text="❤️ 0", callback_data=f"comp:like_vote:{campaign_id}:{candidate_id}")]])
    chats = hub._post_chats(campaign)
    try:
        primary = await _send_post(bot, chats[0], caption, photo, markup)
    except TelegramAPIError:
        await execute("DELETE FROM vote_candidates WHERE id=?", (candidate_id,))
        log.exception("Could not publish self candidate for campaign %s", campaign_id)
        return None, "تعذر النشر بمكان المسابقة، بلّغ مشرفين المسابقة."
    group_message_id = None
    for extra_chat in chats[1:]:
        try:
            group_message_id = (await _send_post(bot, extra_chat, caption, photo, markup)).message_id
        except TelegramAPIError:
            log.info("Could not mirror self candidate %s into %s", candidate_id, extra_chat)
    await execute(
        "UPDATE vote_candidates SET channel_message_id=?,discussion_message_id=?,group_message_id=?,status='active' WHERE id=?",
        (primary.message_id, primary.message_id if chats[0] == campaign["discussion_chat_id"] else None,
         group_message_id, candidate_id),
    )
    await hub._log_event(campaign_id, candidate_id, user.id, "candidate_added", "self", 0, name)
    try:
        await bot.send_message(
            campaign["control_chat_id"],
            f"🙋 اشترك {_mention(user.id, name)} بمسابقة #{campaign_id} بنفسه وانتشر منشوره.",
        )
    except TelegramAPIError:
        log.info("Could not notify control chat about self candidate %s", candidate_id)
    return candidate_id, ""


async def send_contestant_card(bot, chat_id: int, campaign_id: int, candidate_id: int, name: str, *, again=False):
    """كود المتسابق + أزرار النسخ + طريقة روليت قناته."""
    campaign = await _hub()._campaign(campaign_id)
    code = await vote_refs.code_for(campaign_id, candidate_id)
    username = await _bot_username(bot)
    post_url = await _hub()._candidate_post_url(bot, campaign, candidate_id) if campaign else None
    vote_link = post_url or (vote_refs.link(username, code) if username else "")
    full_code = f"{vote_refs.PREFIX}{code}"
    roulette_cmd = f"روليت متسابق {full_code}"
    head = "أنت مسجل بالمسابقة من قبل ✅" if again else "✅ تم نشرك بالمسابقة"
    text = (
        f"{head} #{campaign_id} باسم <b>{html.escape(name)}</b>\n\n"
        f"🎟 كود المتسابق: <code>{full_code}</code>\n"
        + (f"🔗 رابط التصويت: {html.escape(vote_link)}\n" if vote_link else "")
        + "\n🎡 <b>روليت بقناتك:</b> ارفع البوت مشرف بقناتك أو قروبك وانشر فيها:\n"
        f"<code>{roulette_cmd}</code>\n"
        "(تقدر تضيف عدد الفائزين بالآخر، مثل: <code>"
        f"{roulette_cmd} 3</code>)\n"
        "اللي يبي يدخل الروليت لازم يصوّت لك أول، والسحب يصير تلقائياً لما تنتهي المسابقة."
    )
    rows = []
    if post_url:
        rows.append([InlineKeyboardButton(text="📢 منشوري", url=post_url)])
    rows.append([InlineKeyboardButton(text="📋 نسخ كود المتسابق", copy_text=CopyTextButton(text=full_code))])
    if vote_link:
        rows.append([InlineKeyboardButton(text="🔗 نسخ رابط التصويت", copy_text=CopyTextButton(text=vote_link[:256]))])
    rows.append([InlineKeyboardButton(text="🎡 نسخ أمر الروليت", copy_text=CopyTextButton(text=roulette_cmd))])
    try:
        await bot.send_message(chat_id, text, reply_markup=_kb(rows), disable_web_page_preview=True)
    except TelegramAPIError:
        log.info("Could not send contestant card to %s", chat_id)


async def name_input(message: Message, payload: dict) -> None:
    """الخطوة اللي بعد «أرسل اسم بداله»."""
    hub = _hub()
    name = " ".join((message.text or "").split())
    if not name or len(name) > 64:
        await message.reply("أرسل اسم نصي قصير (حتى 64 حرف).")
        return
    await hub._clear_state(message.from_user.id, message.chat.id)
    campaign, error = await _open_campaign(int(payload.get("campaign_id") or 0))
    if not campaign:
        await message.reply(error)
        return
    ok, text, markup = await _membership_gate(message.bot, campaign, message.from_user.id)
    if not ok:
        await message.reply(text, reply_markup=markup)
        return
    candidate_id, error = await publish_self(message.bot, campaign, message.from_user, name, profile=False)
    if not candidate_id:
        await message.reply(error)
        return
    await send_contestant_card(message.bot, message.chat.id, campaign["id"], candidate_id, name)


@router.callback_query(F.data.startswith("cj:"))
async def join_callbacks(query: CallbackQuery):
    hub = _hub()
    try:
        _prefix, action, raw_id = (query.data or "").split(":", 2)
        campaign_id = int(raw_id)
    except ValueError:
        await query.answer("زر غير صالح.", show_alert=True)
        return
    user = query.from_user
    chat_id = query.message.chat.id if query.message else user.id
    if action == "cancel":
        await hub._clear_state(user.id, chat_id)
        await query.answer("تم الإلغاء.")
        if query.message:
            try:
                await query.message.edit_text("❌ تم إلغاء الاشتراك.")
            except TelegramAPIError:
                pass
        return
    if action == "check":
        text, markup = await _join_step(query.bot, campaign_id, user.id)
        if not text:
            mine = await _registered(campaign_id, user.id)
            await query.answer()
            await send_contestant_card(query.bot, chat_id, campaign_id, mine[0], mine[1], again=True)
            return
        if markup and markup.inline_keyboard[-1][0].callback_data == f"cj:check:{campaign_id}":
            await query.answer("لسا ما اشتركت 👀", show_alert=True)
            return
        await query.answer()
        if query.message:
            await query.message.edit_text(text, reply_markup=markup)
        return
    if action not in {"profile", "name"}:
        await query.answer("إجراء غير معروف.", show_alert=True)
        return
    campaign, error = await _open_campaign(campaign_id)
    if not campaign:
        await query.answer(error, show_alert=True)
        return
    mine = await _registered(campaign_id, user.id)
    if mine:
        await query.answer("أنت مسجل من قبل.")
        if mine[2] != "publishing":
            await send_contestant_card(query.bot, chat_id, campaign_id, mine[0], mine[1], again=True)
        return
    ok, text, markup = await _membership_gate(query.bot, campaign, user.id)
    if not ok:
        await query.answer()
        if query.message:
            await query.message.edit_text(text, reply_markup=markup)
        return
    if action == "name":
        await hub._set_state(user.id, chat_id, NAME_STATE, {"campaign_id": campaign_id})
        await query.answer()
        if query.message:
            await query.message.edit_text("✍️ أرسل الاسم اللي تبيه يظهر بمنشورك:")
        return
    name = getattr(user, "full_name", None) or getattr(user, "first_name", None) or str(user.id)
    await query.answer("جاري النشر…")
    candidate_id, error = await publish_self(query.bot, campaign, user, name, profile=True)
    if not candidate_id:
        if query.message:
            await query.message.edit_text(f"⚠️ {error}")
        return
    if query.message:
        try:
            await query.message.edit_text("✅ تم نشر بروفايلك بالمسابقة.")
        except TelegramAPIError:
            pass
    await send_contestant_card(query.bot, chat_id, campaign_id, candidate_id, name[:64])


# ═══════════════════════ 4) روليت المتسابق ═══════════════════════
async def _roulette(roulette_id: int):
    row = await one(
        "SELECT r.id,r.campaign_id,r.candidate_id,r.chat_id,r.message_id,r.winners,r.status,"
        "c.display_name,c.status,c.user_id FROM vote_roulettes r JOIN vote_candidates c ON c.id=r.candidate_id "
        "WHERE r.id=?",
        (roulette_id,),
    )
    if not row:
        return None
    names = ("id", "campaign_id", "candidate_id", "chat_id", "message_id", "winners", "status",
             "name", "candidate_status", "candidate_user_id")
    return dict(zip(names, row))


async def _entry_count(roulette_id: int) -> int:
    row = await one("SELECT COUNT(*) FROM vote_roulette_entries WHERE roulette_id=?", (roulette_id,))
    return int(row[0]) if row else 0


def _roulette_text(r, entries: int, winners_line: str = "") -> str:
    name = html.escape(r["name"])
    head = f"🎡 <b>روليت المتسابق {name}</b>\n🏆 مسابقة #{r['campaign_id']}\n"
    if r["status"] != "active":
        return f"{head}🏁 انتهى الروليت مع نهاية المسابقة.\n👥 المشاركون: {entries}\n{winners_line}".rstrip()
    return (
        f"{head}🗳 شرط الدخول: تصوّت لـ{name} بالمسابقة.\n"
        f"🎁 عدد الفائزين: {r['winners']}\n"
        "⏳ السحب يصير تلقائياً لما تنتهي المسابقة (اللي يسحب صوته يطلع من السحب).\n\n"
        f"👥 المشاركون: {entries}"
    )


async def _roulette_keyboard(bot, r):
    if r["status"] != "active":
        return None
    rows = []
    username = await _bot_username(bot)
    if username:
        rows.append([InlineKeyboardButton(text="🎟 دخول الروليت", url=f"https://t.me/{username}?start={ROULETTE_PREFIX}{r['id']}")])
    campaign = await _hub()._campaign(r["campaign_id"])
    url = await _hub()._candidate_post_url(bot, campaign, r["candidate_id"]) if campaign else None
    if url:
        rows.append([InlineKeyboardButton(text=f"📢 صوّت لـ{r['name']}"[:60], url=url)])
    return _kb(rows) if rows else None


async def _refresh_roulette_post(bot, roulette_id: int, winners_line: str = ""):
    r = await _roulette(roulette_id)
    if not r or not r["message_id"]:
        return
    try:
        await bot.edit_message_text(
            text=_roulette_text(r, await _entry_count(roulette_id), winners_line),
            chat_id=r["chat_id"], message_id=r["message_id"],
            reply_markup=await _roulette_keyboard(bot, r),
        )
    except TelegramAPIError:
        log.info("Could not refresh vote roulette %s", roulette_id)


async def create_roulette(bot, chat_id: int, code: str, creator_id: int | None, winners: int = 1):
    """(roulette_id أو None، رسالة)."""
    found = await vote_refs.resolve(f"{vote_refs.PREFIX}{code}")
    if not found:
        return None, "⚠️ كود المتسابق غلط."
    campaign_id, candidate_id, name, candidate_status = found
    campaign = await _hub()._campaign(campaign_id)
    if not campaign or campaign["status"] not in {"active", "paused"}:
        return None, "⚠️ المسابقة انتهت أو ما بدأت."
    if candidate_status != "active":
        return None, "⚠️ هذا المتسابق ما يستقبل أصوات حالياً."
    existing = await one(
        "SELECT id FROM vote_roulettes WHERE chat_id=? AND candidate_id=? AND status='active'", (chat_id, candidate_id)
    )
    if existing:
        return None, f"⚠️ فيه روليت شغال لـ{html.escape(name)} هنا من قبل (#{existing[0]})."
    winners = max(1, min(MAX_WINNERS, int(winners or 1)))
    result = await execute(
        "INSERT INTO vote_roulettes(campaign_id,candidate_id,chat_id,creator_id,winners,created_at) VALUES(?,?,?,?,?,?)",
        (campaign_id, candidate_id, chat_id, creator_id, winners, time.time()),
    )
    roulette_id = result.lastrowid
    r = await _roulette(roulette_id)
    try:
        sent = await bot.send_message(chat_id, _roulette_text(r, 0), reply_markup=await _roulette_keyboard(bot, r))
    except TelegramAPIError:
        await execute("DELETE FROM vote_roulettes WHERE id=?", (roulette_id,))
        return None, "⚠️ ما قدرت أنشر الروليت؛ ارفع البوت مشرف بصلاحية النشر."
    await execute("UPDATE vote_roulettes SET message_id=? WHERE id=?", (sent.message_id, roulette_id))
    return roulette_id, ""


async def _roulette_command(message: Message, *, channel: bool):
    match = ROULETTE_RE.match((message.text or "").strip())
    if not match:
        return
    code, winners = match.group(1).lower(), int(match.group(2) or 1)
    creator = message.from_user.id if message.from_user else None
    if not channel:
        found = await vote_refs.resolve(f"{vote_refs.PREFIX}{code}")
        owner = await one("SELECT user_id FROM vote_candidates WHERE id=?", (found[1],)) if found else None
        from zina import roulette_refs

        is_owner = bool(owner and owner[0] and owner[0] == creator)
        if not is_owner and not (creator and await roulette_refs.can_manage(message.bot, message.chat.id, creator)):
            await message.reply("⚠️ روليت المتسابق لصاحب الكود أو المدير فما فوق.")
            return
    roulette_id, error = await create_roulette(message.bot, message.chat.id, code, creator, winners)
    if not roulette_id:
        if channel:
            try:
                await message.bot.send_message(message.chat.id, error)
            except TelegramAPIError:
                pass
        else:
            await message.reply(error)
        return
    try:
        await message.delete()  # الأمر نفسه ما له داعي يظل بالقناة
    except TelegramAPIError:
        pass


@router.message(F.chat.type.in_({"group", "supergroup"}), F.text.regexp(ROULETTE_RE))
async def roulette_group_command(message: Message):
    await _roulette_command(message, channel=False)


@router.channel_post(F.text.regexp(ROULETTE_RE))
async def roulette_channel_command(message: Message):
    await _roulette_command(message, channel=True)


async def _has_vote(campaign_id: int, candidate_id: int, user_id: int) -> bool:
    return bool(await one(
        "SELECT 1 FROM vote_campaign_votes WHERE campaign_id=? AND candidate_id=? AND user_id=?",
        (campaign_id, candidate_id, user_id),
    ))


async def _try_enter(bot, roulette_id: int, user, *, is_new: bool = False):
    """(نص، أزرار، دخل؟)."""
    hub = _hub()
    r = await _roulette(roulette_id)
    if not r:
        return "الروليت غير موجود.", None, False
    if r["status"] != "active":
        return f"روليت {html.escape(r['name'])} انتهى 🏁", None, False
    if r["candidate_user_id"] == user.id:
        return "هذا روليتك أنت، ما تقدر تدخله 🙂", None, False
    if await one("SELECT 1 FROM vote_roulette_entries WHERE roulette_id=? AND user_id=?", (roulette_id, user.id)):
        return (f"أنت داخل روليت <b>{html.escape(r['name'])}</b> من قبل ✅\n"
                "خلك على صوتك لين السحب؛ لو سحبته تطلع من السحب."), None, True
    campaign = await hub._campaign(r["campaign_id"])
    if await _has_vote(r["campaign_id"], r["candidate_id"], user.id):
        name = getattr(user, "full_name", None) or getattr(user, "first_name", None) or str(user.id)
        await execute(
            "INSERT OR IGNORE INTO vote_roulette_entries(roulette_id,user_id,display_name,joined_at) VALUES(?,?,?,?)",
            (roulette_id, user.id, name[:64], time.time()),
        )
        await _refresh_roulette_post(bot, roulette_id)
        return (f"✅ دخلت روليت <b>{html.escape(r['name'])}</b>.\n"
                "السحب لما تنتهي المسابقة — خلك على صوتك، لو سحبته تطلع من السحب."), None, True
    # ما صوّت: ينحسب دخوله من الروليت للمتسابق، ونوديه لمنشوره
    if campaign and await vote_refs.record_visit(r["campaign_id"], r["candidate_id"], user, is_new):
        await hub._log_event(r["campaign_id"], r["candidate_id"], user.id, "roulette_visit", "vote_roulette", 0)
    rows = []
    if campaign and campaign["vote_mode"] == "like" and r["candidate_status"] == "active":
        rows.append([InlineKeyboardButton(
            text=f"❤️ صوّت لـ{r['name']}"[:60], callback_data=f"comp:like_vote:{r['campaign_id']}:{r['candidate_id']}",
        )])
    url = await hub._candidate_post_url(bot, campaign, r["candidate_id"]) if campaign else None
    if url:
        rows.append([InlineKeyboardButton(text="📢 افتح منشور المتسابق", url=url)])
    rows.append([InlineKeyboardButton(text="✅ صوّت، دخلني", callback_data=f"vr:join:{roulette_id}")])
    if campaign and campaign["vote_mode"] == "like":
        how = "اضغط ❤️ تحت أو على منشوره، وبعدها «صوّت، دخلني»."
    else:
        how = "افتح منشوره وعلّق بكلمة موافقة (يستحق، ايوه، نعم…)، وبعدها «صوّت، دخلني»."
    return (f"🗳 شرط دخول الروليت تصوّت لـ<b>{html.escape(r['name'])}</b> أول.\n"
            f"لازم تكون مشترك بالقناة/المجموعة. {how}"), _kb(rows), False


async def handle_roulette_start(message: Message, payload: str, is_new: bool) -> None:
    try:
        roulette_id = int(payload[len(ROULETTE_PREFIX):])
    except ValueError:
        await message.answer("رابط الروليت غير صالح.")
        return
    text, markup, _ok = await _try_enter(message.bot, roulette_id, message.from_user, is_new=is_new)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("vr:join:"))
async def roulette_join_callback(query: CallbackQuery):
    try:
        roulette_id = int((query.data or "").rsplit(":", 1)[1])
    except ValueError:
        await query.answer("زر غير صالح.", show_alert=True)
        return
    text, markup, ok = await _try_enter(query.bot, roulette_id, query.from_user)
    if not ok and markup:
        await query.answer("لسا ما انحسب لك صوت لهالمتسابق 👀", show_alert=True)
        return
    await query.answer()
    if query.message:
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except TelegramAPIError:
            pass


# ═══════════════════════ 5) السحب مع نهاية المسابقة ═══════════════════════
async def finish_for_campaign(bot, campaign_id: int) -> int:
    """يسحب كل روليتات المتسابقين حق المسابقة. يرجع عدد الروليتات اللي انسحبت."""
    done = 0
    for (roulette_id,) in await all_rows(
        "SELECT id FROM vote_roulettes WHERE campaign_id=? AND status='active'", (campaign_id,)
    ):
        claim = await execute(
            "UPDATE vote_roulettes SET status='ended',ended_at=? WHERE id=? AND status='active'", (time.time(), roulette_id)
        )
        if claim.rowcount != 1:
            continue
        r = await _roulette(roulette_id)
        eligible = await all_rows(
            "SELECT e.user_id,e.display_name FROM vote_roulette_entries e JOIN vote_campaign_votes v "
            "ON v.campaign_id=? AND v.candidate_id=? AND v.user_id=e.user_id WHERE e.roulette_id=?",
            (r["campaign_id"], r["candidate_id"], roulette_id),
        )
        winners = _rng.sample(list(eligible), min(r["winners"], len(eligible)))
        if winners:
            names = "، ".join(_mention(uid, name) for uid, name in winners)
            line = f"🎉 الفائز{'ين' if len(winners) > 1 else ''}: {names}"
        else:
            line = "ما فيه مشاركين صوتهم قائم، ما فيه فائز."
        await _refresh_roulette_post(bot, roulette_id, line)
        result = (f"🏁 <b>سحب روليت المتسابق {html.escape(r['name'])}</b> (مسابقة #{r['campaign_id']})\n"
                  f"👥 المؤهلين للسحب: {len(eligible)}\n{line}")
        for target in dict.fromkeys(t for t in (r["chat_id"], r["candidate_user_id"]) if t):
            try:
                await bot.send_message(target, result)
            except TelegramAPIError:
                log.info("Could not post vote roulette %s result to %s", roulette_id, target)
        done += 1
    return done
