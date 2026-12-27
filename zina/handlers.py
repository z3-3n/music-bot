import asyncio
import html
import json
import logging
import random
import re
import time
import unicodedata
from collections import defaultdict, deque
from datetime import UTC, datetime

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from zina.bank import record_message_activity
from zina.command_locks import (
    BUILTIN_ALIASES,
    COMMAND_SOURCE_TEXT_KEY,
    CONTENT_LOCK_TYPES,
    content_lock_state,
    effective_content_locks,
    is_content_locked,
    KNOWN_COMMANDS,
    invalidate_command_lock_cache,
    invalidate_content_lock_cache,
    message_content_types,
    normalize_command,
)
from zina.config import OWNER_IDS
from zina.db import all_rows, ensure_group, execute, one
from zina.developer_alerts import notify_group_event
from zina.promote_admins import PROMOTE_ADMINS_PATTERN, promote_admins
from zina.developers import is_developer
from zina.group_controls import is_feature_enabled, set_feature_enabled
from zina.member_names import linked_member_names, member_label
from zina.member_targets import resolve_member_target, strip_target_reference
from zina.protection import apply_protection_punishment, protection_is_enabled
from zina.reply_templates import render_reply_template
from zina.roles import (
    ALL_ROLE_ROWS,
    add_member_role,
    member_roles,
    remove_member_role,
    remove_role_everywhere,
    BASIC_POWER,
    GROUP_DEVELOPER_ROLES,
    clear_developer_cache,
    developer_group_power,
    ROLE_NAMES,
    ROLE_POWER,
    can_change_group_role,
    can_manage_group,
    can_unlock_command,
    get_role,
    has_bot_role,
    can_manage_exemptions,
    EXEMPTION_NAME,
    is_group_creator,
    power,
)

router = Router()
welcome_router = Router(name="channel_welcome")
WELCOME_TOGGLES = {
    ".تفعيل الترحيب": 1, ".تشغيل الترحيب": 1, ".تفعيل ترحيب": 1,
    ".تعطيل الترحيب": 0, ".ايقاف الترحيب": 0, ".إيقاف الترحيب": 0, ".تعطيل ترحيب": 0,
}
logger = logging.getLogger(__name__)
flood = defaultdict(lambda: deque(maxlen=8))
_word_reaction_cache = {}
_WORD_REACTION_CACHE_TTL = 5.0
_available_reaction_cache = {}
_invalid_reaction_cache = {}
_REACTION_AVAILABILITY_TTL = 300.0
_INVALID_REACTION_TTL = 300.0
DEFAULT_WORD_REACTIONS = (
    ("بوت", "❤️"),
    ("زينا", "❤️"),
    ("اسود", "❤️‍🔥"),
    ("أسود", "❤️‍🔥"),
    ("المطور", "❤️‍🔥"),
    ("ههههه", "🤣"),
    ("وو", "🤣"),
    ("هه", "🤣"),
    ("متت", "🤣"),
)
BOT_CHANNEL_URL = "https://t.me/P3_3g"
BOT_CALL_PATTERN = re.compile(r"^[.!؟،\s]*(?:يا\s+)?بوت[.!؟،\s]*$", re.IGNORECASE)
ZEENA_PROFILE_PATTERN = re.compile(r"^[.!؟،\s]*زينا[.!؟،\s]*$", re.IGNORECASE)
FEATURE_PANEL_SETTINGS = (
    ("protection_master", "الحماية الرئيسية", True),
    ("id_enabled", "بطاقة الآيدي", True),
    ("responses_enabled", "الردود", True),
    ("group_replies", "الردود العامة", False),
    ("whispers", "الهمس", True),
    ("role_promotion", "رفع الرتب", True),
    ("kick_commands", "أوامر الطرد", True),
    ("who_added_me", "من أضافني", True),
    ("self_kick", "اطردني", False),
    ("games_enabled", "الألعاب", True),
    ("music_enabled", "الموسيقى (التشغيل بالمكالمات)", True),
    ("owner_mention_monitor", "المراقب", True),
    ("call_swear_monitor", "سب المكالمات", False),
    ("member_replies", "ردود الأعضاء", False),
    ("auto_blur", "التشويش التلقائي", False),
    ("fun_ranks", "رتب التسلية", True),
    ("id_with_photo", "صورة بطاقة الآيدي", False),
    ("naya_games", "ألعاب نايا", True),
)

def get_text(m: Message):
    return (m.text or m.caption or "").strip()

def after(text, prefix):
    return text[len(prefix):].strip()


async def _can_manage_word_reactions(bot, chat_id: int, user_id: int) -> bool:
    return (
        user_id in OWNER_IDS
        or await is_developer(user_id)
        or bool(await developer_group_power(user_id))
        or await is_group_creator(bot, chat_id, user_id)
    )


async def _word_reactions_for_chat(chat_id: int):
    loop = asyncio.get_running_loop()
    key = (id(loop), chat_id)
    cached = _word_reaction_cache.get(key)
    now = time.monotonic()
    if cached and now - cached[0] < _WORD_REACTION_CACHE_TTL:
        return cached[1]
    defaults = ",".join("(?,?,?,?)" for _ in DEFAULT_WORD_REACTIONS)
    values = tuple(
        value
        for keyword, emoji in DEFAULT_WORD_REACTIONS
        for value in (chat_id, keyword, emoji, 0)
    )
    await execute(
        "INSERT OR IGNORE INTO word_reactions(chat_id,keyword,emoji,created_by) VALUES " + defaults,
        values,
    )
    # R90: نفس الكلمة بأكثر من مكان ← اللي حطه أحد لهالقروب، بعده العام (chat_id=0)، وآخر شي الافتراضي.
    # (قبل كان الافتراضي «اسود ❤️‍🔥» يغطي على «ضع تفاعل عام #اسود»)
    rows = await all_rows(
        "SELECT keyword,emoji FROM word_reactions WHERE chat_id IN (?,0) "
        "ORDER BY CASE WHEN chat_id!=0 AND created_by!=0 THEN 0 WHEN chat_id=0 THEN 1 ELSE 2 END", (chat_id,)
    )
    if len(_word_reaction_cache) > 1024:
        _word_reaction_cache.clear()
    _word_reaction_cache[key] = (now, rows)
    return rows


def _normalize_word_reaction_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value or "").casefold()
    cleaned = []
    for char in normalized:
        if char == "ـ" or unicodedata.category(char).startswith("M"):
            continue
        cleaned.append(" " if unicodedata.category(char).startswith("P") else char)
    return " ".join("".join(cleaned).split()).lstrip("#").strip()


_REPEATS = re.compile(r"(.)\1+")
_HAS_LETTER = re.compile(r"\w")
_WORDS = re.compile(r"\w+")
_ONLY_HA = re.compile(r"^ه+$")


def _squash(word: str) -> str:
    return _REPEATS.sub(r"\1", word)                 # «ههههه» = «هه» ، «متتتت» = «متت»


_STRETCHY_LAUGHS = frozenset({"متت"})              # ضحك افتراضي: «متتتت» = «متت»


def _word_equal(wanted: str, word: str) -> bool:
    """R90: نفس الحروف بالضبط — «اسود» ✅ «اسودد» ❌ «الاسود» ❌.
    الاستثناء الوحيد الضحك: «هه/ههههه» = أي عدد هاءات من 2 وفوق، و«متت» = «متتتت» (R73)."""
    if _ONLY_HA.match(wanted):
        return bool(_ONLY_HA.match(word)) and len(word) >= 2
    if wanted in _STRETCHY_LAUGHS:
        return _squash(word) == _squash(wanted)
    return word == wanted


def _reaction_word_match(keyword: str, text: str) -> bool:
    """الكلمة لحالها بس: «وو ياشيخ» ✅ «ووووووياشيخ» ❌ «هههاي» ❌ «ههههه😂» ✅.
    إيموجي/رموز بدون حروف ← تنحسب حتى لو لاصقة بكلام."""
    if not _HAS_LETTER.search(keyword):
        return keyword in text
    wanted = keyword.split()
    words = _WORDS.findall(text)                      # الإيموجي اللاصق بالكلمة ما يخربها
    size = len(wanted)
    return any(all(_word_equal(w, t) for w, t in zip(wanted, words[i:i + size]))
               for i in range(len(words) - size + 1))


def _special_trigger_match(keyword: str, text: str) -> bool:
    """الرد المميز: كلمته لحالها بالرسالة (نفس قاعدة التفاعل) — «ووووووياشيخ» ما تشغّل رد «وو»."""
    wanted = _normalize_word_reaction_text(str(keyword or ""))
    return bool(wanted) and _reaction_word_match(wanted, _normalize_word_reaction_text(text))


def _select_word_reaction(text: str, reaction_rows) -> str | None:
    normalized_text = _normalize_word_reaction_text(text)
    matches = []
    for keyword, emoji in reaction_rows:
        if not emoji:                                  # «مسح تفاعل» لكلمة افتراضية
            continue
        normalized_keyword = _normalize_word_reaction_text(keyword)
        # Ignore legacy global rules: they made every group message react.
        if normalized_keyword in {"عام", "للجميع", "كل الرسائل"}:
            continue
        if normalized_keyword and _reaction_word_match(normalized_keyword, normalized_text):
            matches.append((len(normalized_keyword), emoji))
    if matches:
        return max(matches, key=lambda match: match[0])[1]
    return "❤️" if BOT_CALL_PATTERN.fullmatch(normalized_text) else None


# قائمة تيليجرام الرسمية لتفاعلات البوتات (بدون حرف التنسيق U+FE0F — الكيبورد يرسل «❤️» وتيليجرام يكتبها «❤»)
TELEGRAM_REACTIONS = frozenset((
    "❤", "👍", "👎", "🔥", "🥰", "👏", "😁", "🤔", "🤯", "😱", "🤬", "😢", "🎉", "🤩", "🤮", "💩", "🙏", "👌",
    "🕊", "🤡", "🥱", "🥴", "😍", "🐳", "❤‍🔥", "🌚", "🌭", "💯", "🤣", "⚡", "🍌", "🏆", "💔", "🤨", "😐",
    "🍓", "🍾", "💋", "🖕", "😈", "😴", "😭", "🤓", "👻", "👨‍💻", "👀", "🎃", "🙈", "😇", "😨", "🤝", "✍",
    "🤗", "🫡", "🎅", "🎄", "☃", "💅", "🤪", "🗿", "🆒", "💘", "🙉", "🦄", "😘", "💊", "🙊", "😎", "👾",
    "🤷‍♂", "🤷", "🤷‍♀", "😡",
))


def canonical_reaction(emoji: str) -> str:
    return (emoji or "").strip().replace("\ufe0f", "")


def _emoji_forms(emoji: str) -> list[str]:
    """«❤️» ← نجرب «❤️» وبعدها «❤» (لو تيليجرام رفض شكل يجرب الثاني)."""
    canon = canonical_reaction(emoji)
    return [emoji] if emoji == canon else [emoji, canon]


async def _available_reaction_emojis(bot, chat_id: int):
    """Return Telegram's allowed standard emoji reactions, cached per group."""
    now = time.monotonic()
    cached = _available_reaction_cache.get(chat_id)
    if cached and now < cached[0]:
        return cached[1]
    try:
        chat = await bot.get_chat(chat_id)
    except Exception:
        logger.debug("Could not read allowed reactions for chat %s", chat_id, exc_info=True)
        allowed = None
    else:
        raw_allowed = getattr(chat, "available_reactions", None)
        allowed = None if raw_allowed is None else tuple(
            item.emoji for item in raw_allowed if getattr(item, "emoji", None)
        )
    if len(_available_reaction_cache) > 2048:
        _available_reaction_cache.clear()
    _available_reaction_cache[chat_id] = (now + _REACTION_AVAILABILITY_TTL, allowed)
    return allowed


async def _apply_message_reaction(bot, chat_id: int, message_id: int, emoji: str):
    allowed = await _available_reaction_emojis(bot, chat_id)
    if allowed is not None and not allowed:
        return

    candidates = []
    if allowed is None:
        for form in _emoji_forms(emoji) + _emoji_forms("❤️"):
            if form not in candidates:
                candidates.append(form)
    else:
        by_canon = {canonical_reaction(item): item for item in allowed}   # القروب يرجعها بشكل تيليجرام
        if canonical_reaction(emoji) in by_canon:
            candidates.append(by_canon[canonical_reaction(emoji)])
        fallback = by_canon.get("❤", allowed[0])
        if fallback not in candidates:
            candidates.append(fallback)

    now = time.monotonic()
    for candidate in candidates:
        rejected_until = _invalid_reaction_cache.get((chat_id, candidate), 0)
        if rejected_until > now:
            continue
        try:
            await bot.set_message_reaction(
                chat_id=chat_id,
                message_id=message_id,
                reaction=[{"type": "emoji", "emoji": candidate}],
            )
            return
        except TelegramAPIError as exc:
            if "REACTION_INVALID" in str(exc).upper():
                _invalid_reaction_cache[(chat_id, candidate)] = now + _INVALID_REACTION_TTL
                if len(_invalid_reaction_cache) > 4096:
                    _invalid_reaction_cache.clear()
                logger.info(
                    "Reaction %s is not enabled in chat %s; suppressing it temporarily",
                    candidate,
                    chat_id,
                )
                continue
            logger.warning(
                "Telegram rejected reaction %s in chat %s (message %s): %s",
                candidate,
                chat_id,
                message_id,
                exc,
            )
            return
        except Exception:
            logger.exception("Could not set a reaction in chat %s", chat_id)
            return


_REACTED: dict[tuple[int, int], bool] = {}
_REACTION_SETUP = re.compile(r"^\.?(?:ضع تفاعل|مسح تفاعل|التفاعلات)(?:\s|$)")


async def _manage_word_reactions(m: Message, text: str) -> None:
    """«التفاعلات» = القائمة، «مسح تفاعل #كلمة» لهالقروب، «مسح تفاعل عام #كلمة» من كل القروبات."""
    chat_id, uid = m.chat.id, m.from_user.id
    if not await _can_manage_word_reactions(m.bot, chat_id, uid):
        await m.reply("إعداد تفاعلات الكلمات لصاحب المجموعة والمطورين فقط.")
        return
    private = m.chat.type == "private"
    if text == ".التفاعلات":
        rows = await all_rows(
            "SELECT chat_id,keyword,emoji FROM word_reactions WHERE chat_id IN (?,0) AND emoji!='' "
            "ORDER BY chat_id=0, keyword", (0 if private else chat_id,))
        here = [f"• {html.escape(k)} ← {e}" for c, k, e in rows if c != 0]
        everywhere = [f"• {html.escape(k)} ← {e}" for c, k, e in rows if c == 0]
        lines = ["✨ <b>تفاعلات الكلمات</b>"]
        if not private:
            lines += ["", "<b>هالقروب:</b>", *(here[:60] or ["لا يوجد"])]
        lines += ["", "<b>🌐 العامة (كل القروبات):</b>", *(everywhere[:60] or ["لا يوجد"]),
                  "", "للحذف: مسح تفاعل #الكلمة — أو مسح تفاعل عام #الكلمة"]
        await m.reply("\n".join(lines))
        return
    keyword = after(text, ".مسح تفاعل").strip()
    parts = keyword.split(maxsplit=1)
    general = private or bool(parts and parts[0] == "عام")
    if parts and parts[0] == "عام":
        keyword = parts[1] if len(parts) > 1 else ""
    keyword = keyword.lstrip("#").strip()
    if not keyword:
        await m.reply("الصيغة: مسح تفاعل #الكلمة أو مسح تفاعل عام #الكلمة")
        return
    if general:
        if not (uid in OWNER_IDS or await is_developer(uid) or await developer_group_power(uid)):
            await m.reply("التفاعلات العامة للمطورين بس.")
            return
        found = await one("SELECT 1 FROM word_reactions WHERE chat_id=0 AND keyword=?", (keyword,))
        await execute("DELETE FROM word_reactions WHERE chat_id=0 AND keyword=?", (keyword,))
        _word_reaction_cache.clear()
    else:
        found = await one("SELECT 1 FROM word_reactions WHERE chat_id=? AND keyword=? AND emoji!=''", (chat_id, keyword))
        # إيموجي فاضي بدل الحذف — عشان الكلمات الافتراضية ما ترجع تنضاف لحالها
        await execute("UPDATE word_reactions SET emoji='',created_by=? WHERE chat_id=? AND keyword=?",
                      (uid, chat_id, keyword))
        _word_reaction_cache.pop((id(asyncio.get_running_loop()), chat_id), None)
    if not found:
        await m.reply(f"ما فيه تفاعل{' عام' if general else ''} للكلمة «{html.escape(keyword)}».")
        return
    await m.reply(f"🗑 تم مسح تفاعل «{html.escape(keyword)}»{' من كل القروبات' if general else ''}.")


async def react_to_keywords(message, text: str, *, from_middleware: bool = False) -> None:
    """تفاعل الكلمات — مرة وحدة لكل رسالة: الميدلوير أول شي ويعلّم الرسالة، وtext_handler
    يتفاعل بس لو الرسالة ما مرّت على الميدلوير (مثلاً لو أحد ناداه مباشرة)."""
    key = (message.chat.id, message.message_id)
    if from_middleware:
        if len(_REACTED) > 4096:
            _REACTED.clear()
        _REACTED[key] = True
    elif _REACTED.pop(key, None):
        return
    if not text or _REACTION_SETUP.match(text.strip()):
        return
    if message.from_user and (message.chat.id, message.from_user.id) in pending_word_reaction:
        return                                         # هذي رسالة الإيموجي نفسها
    selected = _select_word_reaction(text, await _word_reactions_for_chat(message.chat.id))
    if selected:
        await _apply_message_reaction(message.bot, message.chat.id, message.message_id, selected)


class WordReactionMiddleware(BaseMiddleware):
    """R90: التفاعل قبل أي معالج — قبل كانت الكلمة لحالها تمسكها ميزة ثانية (رد محفوظ، ردي، أمر…)
    وتوقف قبل ما توصل لـ text_handler، فما يصير تفاعل. داخل جملة كانت توصل فتشتغل."""

    async def __call__(self, handler, event, data):
        if (
            isinstance(event, Message)
            and event.chat.type != "private"
            and event.from_user and not event.from_user.is_bot
            and (event.text or event.caption)
        ):
            source = data.get(COMMAND_SOURCE_TEXT_KEY) if isinstance(data, dict) else None
            try:
                await react_to_keywords(event, source or event.text or event.caption or "", from_middleware=True)
            except Exception:  # noqa: BLE001 — التفاعل ما يوقف الرسالة
                logger.exception("word reaction failed in chat %s", event.chat.id)
        return await handler(event, data)


def contains_link(text: str, entities=None) -> bool:
    if re.search(r"(https?://|(?:t|telegram)\.me/|www\.)", text or "", re.IGNORECASE):
        return True
    for entity in entities or ():
        entity_type = getattr(entity.type, "value", entity.type)
        if entity_type in ("url", "text_link"):
            return True
    return False

async def _remember_ban(chat_id, target, actor_id):
    """يسجل المحظور بقائمة «المحظورين» (الحظر الفعلي عند تيليجرام نفسه)."""
    name = " ".join(filter(None, [getattr(target, "first_name", None), getattr(target, "last_name", None)]))
    await execute(
        "INSERT INTO group_bans(chat_id,user_id,name,username,actor) VALUES(?,?,?,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET name=excluded.name,username=excluded.username,"
        "actor=excluded.actor,created_at=CURRENT_TIMESTAMP",
        (chat_id, target.id, name or None, getattr(target, "username", None), actor_id),
    )


async def target_reply(m):
    return await resolve_member_target(m)


async def _is_saved_reply_trigger(chat_id: int, message_text: str) -> bool:
    """Protect valid reply triggers from anti-flood deletion without changing dispatch matching."""
    value = (message_text or "").strip()
    if not value:
        return False
    if await one(
        "SELECT 1 FROM markdown_replies WHERE chat_id=? AND keyword=?",
        (chat_id, value.casefold()),
    ):
        return True
    if await one(
        "SELECT 1 FROM filters WHERE chat_id IN (?,0) AND keyword=?",
        (chat_id, value.lower()),
    ):
        return True
    rows = await all_rows(
        "SELECT keyword FROM special_replies WHERE chat_id IN (?,0)",
        (chat_id,),
    )
    return any(keyword and _special_trigger_match(keyword, value) for (keyword,) in rows)


def _default_member_permissions(group_permissions=None):
    return group_permissions or ChatPermissions(
        can_send_messages=True,
        can_send_audios=True,
        can_send_documents=True,
        can_send_photos=True,
        can_send_videos=True,
        can_send_video_notes=True,
        can_send_voice_notes=True,
        can_send_polls=True,
        can_send_other_messages=True,
        can_add_web_page_previews=True,
    )


def _permission_expiry_timestamp(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.timestamp()
    return float(value)


async def save_mute_permission_snapshot(bot, chat_id: int, user_id: int) -> bool:
    """Persist pre-mute permissions once, preserving older member restrictions."""
    if await one(
        "SELECT 1 FROM mute_permission_snapshots WHERE chat_id=? AND user_id=?",
        (chat_id, user_id),
    ):
        return False
    member = await bot.get_chat_member(chat_id, user_id)
    status = getattr(member.status, "value", member.status)
    until_date = None
    if status == "restricted" and getattr(member, "permissions", None):
        permissions = member.permissions
        until_date = getattr(member, "until_date", None)
    else:
        chat = await bot.get_chat(chat_id)
        permissions = _default_member_permissions(chat.permissions)
    payload = json.dumps(
        permissions.model_dump(exclude_none=True, mode="json"),
        ensure_ascii=False,
    )
    cursor = await execute(
        "INSERT OR IGNORE INTO mute_permission_snapshots(chat_id,user_id,permissions_json,until_date) "
        "VALUES(?,?,?,?)",
        (chat_id, user_id, payload, _permission_expiry_timestamp(until_date)),
    )
    return cursor.rowcount == 1


async def restore_mute_permissions(bot, chat_id: int, user_id: int):
    """Restore saved member restrictions, or group defaults when no snapshot exists."""
    snapshot = await one(
        "SELECT permissions_json,until_date FROM mute_permission_snapshots "
        "WHERE chat_id=? AND user_id=?",
        (chat_id, user_id),
    )
    chat = await bot.get_chat(chat_id)
    permissions = _default_member_permissions(chat.permissions)
    restore_until = None
    if snapshot:
        until_timestamp = snapshot[1]
        if until_timestamp is None or until_timestamp > time.time():
            try:
                permissions = ChatPermissions(**json.loads(snapshot[0]))
                if until_timestamp is not None:
                    restore_until = datetime.fromtimestamp(until_timestamp, UTC)
            except (TypeError, ValueError, json.JSONDecodeError):
                logger.exception("Invalid saved mute permission snapshot for %s in %s", user_id, chat_id)
    kwargs = {"chat_id": chat_id, "user_id": user_id, "permissions": permissions}
    if restore_until is not None:
        kwargs["until_date"] = restore_until
    await bot.restrict_chat_member(**kwargs)
    if snapshot:
        await execute(
            "DELETE FROM mute_permission_snapshots WHERE chat_id=? AND user_id=?",
            (chat_id, user_id),
        )


async def require_admin(m):
    if not m.from_user or not await can_manage_group(m.bot, m.chat.id, m.from_user.id):
        await m.reply("هذا الأمر للمدير أو الرتب الأعلى فقط.")
        return False
    return True

async def require_moderator(m):
    if not m.from_user or await power(m.bot, m.chat.id, m.from_user.id) < ROLE_POWER["ادمن"]:
        await m.reply("هذا الأمر لرتبة ادمن وما فوق فقط.")
        return False
    return True


# أوامر العقوبات (حظر/طرد/كتم/تقييد…) افتراضياً للمالك وما فوق.
# القروب يقدر يغيّرها بـ «قفل امر <الأمر>» ← الرتبة اللي يختارها هي اللي تمشي.
MODERATION_DEFAULT_ROLE = "مالك"
MODERATION_ROLE_COMMANDS = {"ban", "unban", "kick", "mute", "unmute", "banned_list"}


async def require_moderation_role(m, command: str) -> bool:
    role = MODERATION_DEFAULT_ROLE
    try:
        lock = await one("SELECT min_role FROM command_locks WHERE chat_id=? AND command=?", (m.chat.id, command))
    except Exception:
        lock = None
    if lock and lock[0] in ROLE_POWER:
        role = lock[0]
    if not m.from_user or await power(m.bot, m.chat.id, m.from_user.id) < ROLE_POWER[role]:
        await m.reply(f"هذا الأمر لرتبة {html.escape(role)} وما فوق فقط.")
        return False
    return True


async def require_owner_basic(m):
    if not m.from_user or m.chat.type == "private" or await power(m.bot, m.chat.id, m.from_user.id) < ROLE_POWER["مالك اساسي"]:
        await m.reply("هذا الأمر للمالك الأساسي والرتب الأعلى فقط.")
        return False
    return True

@router.message(Command("start"))
async def start(m: Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📚 الأوامر", callback_data="cmdmenu:home")],
        [InlineKeyboardButton(text="➕ إضافة زينا إلى مجموعة", url="https://t.me/" + (await m.bot.get_me()).username + "?startgroup=true")]
    ])
    if m.chat.type == "private":                   # 🎮 ZEENA PLAY: زر Mini App (بالخاص بس، ولما سيرفر الألعاب شغال)
        from zina.gamehub.play.router import play_button

        if (games := play_button()) is not None:
            keyboard.inline_keyboard.append([games])
        from zina.kingdom.router import kingdom_button

        if (kingdom := kingdom_button()) is not None:  # 🏰 ZEENA KINGDOM
            keyboard.inline_keyboard.append([kingdom])
    await m.answer(
        "🖤 أهلاً بك في <b>زينا | ZEENA</b>\n"
        "بوت إدارة وحماية المجموعات. أضفني إلى مجموعتك، ثم استخدم /commands لدليل الأوامر أو /panel للإعدادات.",
        reply_markup=keyboard
    )

@router.message(F.text.regexp(ZEENA_PROFILE_PATTERN))
async def zeena_profile_call(m: Message):
    """Reply with ZEENA's available Telegram profile details and channel link."""
    try:
        bot_user = await m.bot.get_me()
    except TelegramAPIError:
        await m.reply("تعذر جلب معلومات حساب زينا الآن.")
        return

    bio = None
    try:
        short_description = await m.bot.get_my_short_description()
        bio = getattr(short_description, "short_description", None)
    except TelegramAPIError:
        pass
    if not bio:
        try:
            description = await m.bot.get_my_description()
            bio = getattr(description, "description", None)
        except TelegramAPIError:
            pass

    caption = "🖤 <b>ZEENA | زينا</b>"
    caption += f"\n{html.escape(bio)}" if bio else "\nالنبذة غير متاحة عبر Telegram Bot API."
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="♛ ZEENA | زينا", url=BOT_CHANNEL_URL)]
    ])

    try:
        photos = await m.bot.get_user_profile_photos(bot_user.id, limit=1)
        if photos.total_count and photos.photos:
            photo = max(photos.photos[0], key=lambda item: item.width * item.height)
            await m.reply_photo(photo.file_id, caption=caption, reply_markup=keyboard)
            return
    except TelegramAPIError:
        # Preserve the profile response even if Telegram does not expose photos.
        pass
    await m.reply(caption, reply_markup=keyboard)


@router.message(F.text.regexp(BOT_CALL_PATTERN))
async def bot_call_reply(m: Message):
    """Respond conversationally to a plain group call without showing a menu."""
    name = html.escape(m.from_user.first_name if m.from_user else "")
    greeting = f"هلا {name} 🖤 أنا زينا، كيف أقدر أساعدك؟" if name else "هلا 🖤 أنا زينا، كيف أقدر أساعدك؟"
    await m.reply(greeting)


@router.message(Command("help"))
async def help_command(m: Message):
    from zina.owner_commands import show_command_menu

    await show_command_menu(m)


@router.callback_query(F.data == "zinastart:settings")
async def start_settings_callback(q: CallbackQuery):
    if not q.message or q.message.chat.type == "private":
        await q.answer("افتح /panel داخل المجموعة لإدارة إعداداتها.", show_alert=True)
        return
    chat_id = q.message.chat.id
    if not q.from_user or not await can_manage_group(q.bot, chat_id, q.from_user.id):
        await q.answer("لوحة الإعدادات متاحة للمدير والرتب الأعلى فقط.", show_alert=True)
        return
    await ensure_group(chat_id)
    cfg = await one(
        "SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?",
        (chat_id,),
    )
    await q.message.edit_text(
        "⚙️ <b>لوحة إعدادات المجموعة</b>\nاختر القسم المطلوب. كل زر يفتح إعداداته:",
        reply_markup=settings_keyboard(cfg, q.from_user.id),
    )
    await q.answer()

@router.message(Command("id"))
async def id_cmd(m: Message):
    if m.chat.type != "private" and not await is_feature_enabled(m.chat.id, "id_enabled"):
        await m.answer("ميزة الآيدي معطلة في هذه المجموعة.")
        return
    u = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    if not u:
        await m.answer("تعذر تحديد آيدي الحساب من هذه الرسالة.")
        return
    await m.answer(f"🆔 آيدي الحساب: <code>{u.id}</code>\n🆔 آيدي المجموعة: <code>{m.chat.id}</code>")


pending_panel_input = {}
pending_lock_role = {}
pending_custom_command = {}
pending_word_reaction = {}
command_menu_sessions = {}
command_role_sessions = {}
COMMAND_LOCK_ROLES = ["مالك المجموعة", "مالك اساسي", "مالك", "منشئ", "مدير", "ادمن", "مميز"]
DEVELOPER_ONLY_COMMANDS = {
    "لوحة المطورين", "فريق زينا", "فريق المطورين", "رتبتي المطور", "صلاحياتي كمطور",
    "تعيين مطور", "سحب رتبة مطور", "سجل المطورين", "إحصائيات زينا",
    "احصائيات زينا", "فحص زينا", "/dev", "حالة البوت", "احصائيات البوت", "إحصائيات البوت",
}


def _command_lock_keyboard(user_id, session_token):
    roles = ["مالك المجموعة", "مالك اساسي", "مالك", "منشئ", "مدير", "ادمن", "مميز"]
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"{index + 1}. {role}",
                callback_data=f"lockrole:{user_id}:{session_token}:{index}",
            )
            for index, role in enumerate(roles[row:row + 2], start=row)
        ]
        for row in range(0, len(roles), 2)
    ])


async def _command_catalog(chat_id: int, user_id: int, mode: str):
    developer = user_id in OWNER_IDS or await is_developer(user_id) or bool(await developer_group_power(user_id))
    locked_rows = await all_rows(
        "SELECT command,min_role FROM command_locks WHERE chat_id=? ORDER BY command",
        (chat_id,),
    )
    locks = {normalize_command(command): role for command, role in locked_rows}
    if mode == "unlock":
        candidates = [command for command, _role in locked_rows]
    else:
        aliases = await all_rows("SELECT alias FROM command_aliases WHERE chat_id IN (?,0)", (chat_id,))
        candidates = [*KNOWN_COMMANDS, *BUILTIN_ALIASES.keys(), *(row[0] for row in aliases)]
        candidates.extend(("start", "help", "commands", "panel", "stats", "id"))
    unique = {}
    for command in candidates:
        normalized = normalize_command(command)
        if not normalized or (not developer and normalized in DEVELOPER_ONLY_COMMANDS):
            continue
        unique.setdefault(normalized, command)
    return [unique[key] for key in sorted(unique)], locks


def _locks_back_markup(owner_id: int) -> InlineKeyboardMarkup:
    """زر الرجوع لقسم الأوامر في لوحة الإعدادات (مربوط بصاحب اللوحة)."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⬅️ رجوع للإعدادات", callback_data=_panel_callback(owner_id, "locks"))
    ]])


def _command_menu_markup(token: str, page: int, commands: list[str], locks: dict[str, str], mode: str,
                         owner_id: int = 0):
    page_size = 12
    start = page * page_size
    chunk = commands[start:start + page_size]
    rows = []
    for index in range(start, start + len(chunk), 2):
        row = []
        for local_index in range(index, min(index + 2, start + len(chunk))):
            command = commands[local_index]
            role = locks.get(normalize_command(command))
            prefix = f"🔒 {role}: " if role else "🔓 "
            label = (prefix + command)[:60]
            row.append(InlineKeyboardButton(
                text=label,
                callback_data=f"cmdctl:pick:{token}:{local_index}",
            ))
        rows.append(row)
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="⬅️ السابق", callback_data=f"cmdctl:page:{token}:{page - 1}"))
    if start + page_size < len(commands):
        navigation.append(InlineKeyboardButton(text="التالي ➡️", callback_data=f"cmdctl:page:{token}:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton(text="إلغاء", callback_data=f"cmdctl:cancel:{token}")])
    if owner_id:
        rows.append([InlineKeyboardButton(text="⬅️ رجوع للإعدادات", callback_data=_panel_callback(owner_id, "locks"))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send_command_menu(message, user_id: int, mode: str):
    commands, locks = await _command_catalog(message.chat.id, user_id, mode)
    if mode == "unlock" and not commands:
        if message.from_user and message.from_user.is_bot:
            await message.edit_text("لا توجد أوامر مقفلة في هذه المجموعة.", reply_markup=_locks_back_markup(user_id))
        else:
            await message.answer("لا توجد أوامر مقفلة في هذه المجموعة.")
        return
    token = str(time.monotonic_ns())
    command_menu_sessions[(message.chat.id, user_id)] = {
        "token": token, "mode": mode, "commands": commands, "locks": locks,
        "expires": time.monotonic() + 300,
    }
    heading = "اختر أمراً لقفله؛ الرتبة المختارة وما فوقها ستتمكن من استخدامه." if mode == "lock" else "اختر أمراً لفتحه. تظهر الرتبة الحالية بجانب الأمر المقفول."
    text = f"🔐 <b>{'قفل' if mode == 'lock' else 'فتح'} الأوامر</b>\n{heading}\nالحالة 🔒 مقفول / 🔓 مفتوح — الصفحة 1 من {max(1, (len(commands) + 11) // 12)}"
    markup = _command_menu_markup(token, 0, commands, locks, mode, user_id)
    if message.from_user and message.from_user.is_bot and getattr(message, "message_id", None):
        await message.edit_text(text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("cmdctl:"))
async def command_lock_menu_callback(query: CallbackQuery):
    if not query.message or query.message.chat.type == "private" or not query.from_user:
        await query.answer("افتح إدارة الأوامر داخل المجموعة.", show_alert=True)
        return
    chat_id, user_id = query.message.chat.id, query.from_user.id
    if await power(query.bot, chat_id, user_id) < BASIC_POWER:
        await query.answer("إدارة قفل الأوامر لمالك المجموعة والأساسي وما فوق.", show_alert=True)
        return
    parts = (query.data or "").split(":")
    if len(parts) < 3:
        await query.answer("زر غير صالح.", show_alert=True)
        return
    action, token = parts[1], parts[2]
    state = command_menu_sessions.get((chat_id, user_id))
    if action in {"role", "back"}:
        state = command_role_sessions.get((chat_id, user_id))
    if not state or state.get("token") != token or time.monotonic() > state.get("expires", 0):
        await query.answer("انتهت صلاحية هذه القائمة. ابدأ الأمر من جديد.", show_alert=True)
        return
    if action == "cancel":
        command_menu_sessions.pop((chat_id, user_id), None)
        command_role_sessions.pop((chat_id, user_id), None)
        await query.message.edit_text("تم إلغاء إدارة الأوامر.", reply_markup=_locks_back_markup(user_id))
        await query.answer()
        return
    if action == "page":
        try:
            page = int(parts[3])
        except (ValueError, IndexError):
            await query.answer("رقم صفحة غير صالح.", show_alert=True)
            return
        commands, locks = state["commands"], state["locks"]
        if not 0 <= page < max(1, (len(commands) + 11) // 12):
            await query.answer("هذه الصفحة غير موجودة.", show_alert=True)
            return
        mode = state["mode"]
        heading = "اختر أمراً لقفله؛ الرتبة المختارة وما فوقها ستتمكن من استخدامه." if mode == "lock" else "اختر أمراً لفتحه. تظهر الرتبة الحالية بجانب الأمر المقفول."
        text = f"🔐 <b>{'قفل' if mode == 'lock' else 'فتح'} الأوامر</b>\n{heading}\nالحالة 🔒 مقفول / 🔓 مفتوح — الصفحة {page + 1} من {max(1, (len(commands) + 11) // 12)}"
        await query.message.edit_text(text, reply_markup=_command_menu_markup(token, page, commands, locks, mode, user_id))
        await query.answer()
        return
    if action == "pick":
        try:
            index = int(parts[3])
        except (ValueError, IndexError):
            await query.answer("اختيار غير صالح.", show_alert=True)
            return
        commands = state["commands"]
        if not 0 <= index < len(commands):
            await query.answer("الأمر غير موجود في هذه القائمة.", show_alert=True)
            return
        command = commands[index]
        if state["mode"] == "unlock":
            role_row = await one(
                "SELECT min_role FROM command_locks WHERE chat_id=? AND command=?",
                (chat_id, command),
            )
            if not role_row:
                await query.answer("هذا الأمر لم يعد مقفولاً.", show_alert=True)
                return
            actor_power = await power(query.bot, chat_id, user_id)
            if not can_unlock_command(actor_power, role_row[0]):
                await query.answer(f"فتح هذا الأمر يتطلب رتبة {role_row[0]} أو أعلى.", show_alert=True)
                return
            await execute("DELETE FROM command_locks WHERE chat_id=? AND command=?", (chat_id, command))
            invalidate_command_lock_cache(chat_id)
            command_menu_sessions.pop((chat_id, user_id), None)
            await query.message.edit_text(
                f"🔓 تم فتح الأمر <b>{html.escape(command)}</b> وإعادته لصلاحياته الطبيعية.",
                reply_markup=_locks_back_markup(user_id),
            )
            await query.answer("تم فتح الأمر.")
            return
        existing = await one(
            "SELECT min_role FROM command_locks WHERE chat_id=? AND command=?",
            (chat_id, command),
        )
        current_role = existing[0] if existing else None
        token = str(time.monotonic_ns())
        command_role_sessions[(chat_id, user_id)] = {
            "token": token, "command": command, "expires": time.monotonic() + 300,
        }
        roles = []
        actor_power = await power(query.bot, chat_id, user_id)
        for index, role in enumerate(COMMAND_LOCK_ROLES):
            if actor_power < ROLE_POWER[role]:
                continue
            label = f"{'✅ ' if role == current_role else ''}{role} وما فوق"
            roles.append(InlineKeyboardButton(text=label, callback_data=f"cmdctl:role:{token}:{index}"))
        markup = InlineKeyboardMarkup(inline_keyboard=[roles[row:row + 2] for row in range(0, len(roles), 2)] + [[InlineKeyboardButton(text="⬅️ رجوع", callback_data=f"cmdctl:back:{token}")]])
        # The handler validates rank again at selection time; this status is explanatory only.
        await query.message.edit_text(
            f"🔒 الأمر: <b>{html.escape(command)}</b>\n"
            + (f"مقفل حالياً عند: <b>{html.escape(current_role)}</b> وما فوق.\n" if current_role else "مفتوح حالياً.\n")
            + "اختر أدنى رتبة مسموح لها؛ الرتب الأعلى منها مسموح لها أيضاً.",
            reply_markup=markup,
        )
        await query.answer()
        return
    if action == "back":
        menu = command_menu_sessions.get((chat_id, user_id))
        if not menu:
            await query.answer("أعد فتح لوحة الأوامر.", show_alert=True)
            return
        command_role_sessions.pop((chat_id, user_id), None)
        page = 0
        await query.message.edit_text(
            f"🔐 <b>{'قفل' if menu['mode'] == 'lock' else 'فتح'} الأوامر</b>\nاختر أمراً من القائمة.",
            reply_markup=_command_menu_markup(menu["token"], page, menu["commands"], menu["locks"], menu["mode"], user_id),
        )
        await query.answer()
        return
    if action == "role":
        try:
            role_index = int(parts[3])
        except (ValueError, IndexError):
            await query.answer("اختيار رتبة غير صالح.", show_alert=True)
            return
        if not 0 <= role_index < len(COMMAND_LOCK_ROLES):
            await query.answer("الرتبة غير معروفة.", show_alert=True)
            return
        role = COMMAND_LOCK_ROLES[role_index]
        actor_power = await power(query.bot, chat_id, user_id)
        if actor_power < ROLE_POWER[role]:
            await query.answer("لا يمكنك منح صلاحية لأعلى من رتبتك.", show_alert=True)
            return
        command = state["command"]
        await execute(
            "INSERT INTO command_locks(chat_id,command,min_role,updated_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,command) DO UPDATE SET min_role=excluded.min_role,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
            (chat_id, command, role, user_id),
        )
        invalidate_command_lock_cache(chat_id)
        command_role_sessions.pop((chat_id, user_id), None)
        command_menu_sessions.pop((chat_id, user_id), None)
        await query.message.edit_text(
            f"🔒 تم قفل <b>{html.escape(command)}</b> للرتبة <b>{html.escape(role)}</b> وما فوق.",
            reply_markup=_locks_back_markup(user_id),
        )
        await query.answer("تم حفظ قفل الأمر.")
        return
    await query.answer("إجراء غير معروف.", show_alert=True)


def _panel_callback(owner_id: int, action: str) -> str:
    return f"zina:{int(owner_id)}:{action}"


def _bind_panel_markup(markup: InlineKeyboardMarkup, owner_id: int | None):
    owner_id = int(owner_id or 0)
    rows = []
    for row in markup.inline_keyboard:
        bound_row = []
        for button in row:
            callback = button.callback_data
            if callback and callback.startswith("zina:"):
                button = button.model_copy(update={"callback_data": _panel_callback(owner_id, callback.split(":", 1)[1])})
            bound_row.append(button)
        rows.append(bound_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def settings_keyboard(cfg, owner_id=None):
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🛡️ الحماية", callback_data="zina:security"),
            InlineKeyboardButton(text="👮 الإدارة", callback_data="zina:moderation"),
        ],
        [
            InlineKeyboardButton(text="👑 الرتب", callback_data="zina:roles"),
            InlineKeyboardButton(text="📜 القوانين", callback_data="zina:rules"),
        ],
        [
            InlineKeyboardButton(text="💬 الردود", callback_data="zina:responses"),
            InlineKeyboardButton(text="👋 الترحيب", callback_data="zina:welcome"),
        ],
        [
            InlineKeyboardButton(text="🔗 الروابط", callback_data="zina:links"),
            InlineKeyboardButton(text="🤖 الذكاء الاصطناعي", callback_data="zina:ai"),
        ],
        [
            InlineKeyboardButton(text="🎮 الترفيه", callback_data="zina:fun"),
            InlineKeyboardButton(text="⭐ النقاط", callback_data="zina:points"),
        ],
        [
            InlineKeyboardButton(text="🔒 قفل الأوامر", callback_data="zina:locks"),
            InlineKeyboardButton(text="📊 الإحصائيات", callback_data="zina:stats"),
        ],
        [
            InlineKeyboardButton(text="🧩 ميزات المجموعة", callback_data="zina:features"),
            InlineKeyboardButton(text="🔔 تنبيهات المالك", callback_data="zina:alerts"),
        ],
        [InlineKeyboardButton(text="🌸 نايا — زينا الاجتماعية", callback_data="zina:social")],
        [InlineKeyboardButton(text="🔄 تحديث الإعدادات",callback_data="zina:refresh")]
    ])
    return _bind_panel_markup(markup, owner_id)

async def _feature_panel_state(chat_id: int) -> dict[str, bool]:
    state = {key: default for key, _label, default in FEATURE_PANEL_SETTINGS}
    rows = await all_rows(
        "SELECT feature,enabled FROM feature_settings WHERE chat_id=?",
        (chat_id,),
    )
    for feature, enabled in rows:
        if feature in state:
            state[feature] = bool(enabled)
    return state


def _pick(selected: bool, text: str) -> str:
    """✅ على الخيار المختار حالياً، والخيار الثاني بدون علامة."""
    return f"✅ {text}" if selected else text


def _switch(enabled: bool, name: str) -> str:
    """زر تبديل واحد: يوضح الحالة الحالية بعلامة."""
    return f"{'✅' if enabled else '❌'} {name}: {'مفعّل' if enabled else 'معطّل'} · اضغط {'للتعطيل' if enabled else 'للتفعيل'}"


# ألوان الأزرار (Bot API 9.4): أخضر = شغال/مفتوح/مفعّل، أحمر = واقف/مقفول/معطّل
GREEN, RED = "success", "danger"


def _state_button(text: str, callback: str, enabled: bool) -> InlineKeyboardButton:
    """زر تبديل واحد ملوّن بحالته الحالية."""
    return InlineKeyboardButton(text=text, callback_data=callback, style=GREEN if enabled else RED)


def _pair(on_text: str, on_cb: str, off_text: str, off_cb: str, enabled: bool) -> list[InlineKeyboardButton]:
    """صف (تشغيل | إيقاف): الزر اللي يمثل الحالة الحالية ملوّن — أخضر لو شغال، أحمر لو واقف."""
    return [
        InlineKeyboardButton(text=on_text, callback_data=on_cb, **({"style": GREEN} if enabled else {})),
        InlineKeyboardButton(text=off_text, callback_data=off_cb, **({} if enabled else {"style": RED})),
    ]


def submenu_keyboard(
    section,
    cfg,
    ai_enabled=True,
    content_lock_state=None,
    feature_state=None,
    alert_enabled=True,
    owner_id=None,
):
    rows = []
    if section == "security":
        punishment = (feature_state or {}).get("protection_punishment", "restrict")
        master = bool((feature_state or {}).get("protection_master", True))
        rows = [
            _pair(_pick(master, "الحماية مفعّلة" if master else "تفعيل الحماية"), "zina:protection_set:1",
                  _pick(not master, "الحماية معطّلة" if not master else "تعطيل الحماية"), "zina:protection_set:0", master),
            [_state_button(_switch(bool(cfg[1]), "منع التكرار"), "zina:toggle:antiflood", bool(cfg[1]))],
            [_state_button(_switch(bool(cfg[2]), "منع الروابط"), "zina:toggle:anti_links", bool(cfg[2]))],
            [InlineKeyboardButton(text="🔐 أقفال أنواع المحتوى", callback_data="zina:content_locks")],
            [
                InlineKeyboardButton(text=f"{'✅ بالتقييد' if punishment == 'restrict' else 'بالتقييد'}", callback_data="zina:punishment:restrict"),
                InlineKeyboardButton(text=f"{'✅ بالطرد' if punishment == 'kick' else 'بالطرد'}", callback_data="zina:punishment:kick"),
            ],
        ]
    elif section == "welcome":
        rows = [[_state_button(_switch(bool(cfg[0]), "الترحيب"), "zina:toggle:welcome", bool(cfg[0]))]]
    elif section == "links":
        rows = [[_state_button(_switch(bool(cfg[2]), "منع الروابط"), "zina:toggle:anti_links", bool(cfg[2]))]]
    elif section == "responses":
        rows = [
            [InlineKeyboardButton(text="💬 الردود العادية", callback_data="zina:response_type:normal")],
            [InlineKeyboardButton(text="✨ الردود المميزة", callback_data="zina:response_type:special")],
            [InlineKeyboardButton(text="📝 ردود الماركداون", callback_data="zina:response_type:markdown")],
            [InlineKeyboardButton(text="👤 الردود الشخصية للأعضاء", callback_data="zina:response_type:personal")],
        ]
    elif section == "rules":
        rows = [[InlineKeyboardButton(text="✏️ تعديل القوانين", callback_data="zina:edit_rules")],
                [InlineKeyboardButton(text="📜 عرض القوانين", callback_data="zina:show_rules")]]
    elif section == "roles":
        rows = [
            [InlineKeyboardButton(text="📋 عرض رتب الأعضاء", callback_data="zina:roles_list")],
            [InlineKeyboardButton(text="ℹ️ شرح الرتب وطريقة إدارتها", callback_data="zina:roles_info")],
        ]
    elif section == "locks":
        rows = [
            [InlineKeyboardButton(text="🔒 قفل أمر", callback_data="zina:lock_command")],
            [InlineKeyboardButton(text="🔓 فتح أمر", callback_data="zina:unlock_command")],
            [InlineKeyboardButton(text="📋 عرض الأوامر المقفلة", callback_data="zina:locks_list")],
            [InlineKeyboardButton(text="ℹ️ شرح قفل وفتح الأوامر", callback_data="zina:locks_info")],
        ]
    elif section == "content_locks":
        content_lock_state = content_lock_state or {}
        rows = []
        for lock_type, label in CONTENT_LOCK_TYPES:
            locked = content_lock_state.get(lock_type, False)
            rows.append([                                 # مقفول ← زر القفل أحمر، مفتوح ← زر الفتح أخضر
                InlineKeyboardButton(text=_pick(locked, f"{'مقفول' if locked else '🔒 قفل'} {label}"),
                                     callback_data=f"zina:content_set:{lock_type}:1", **({"style": RED} if locked else {})),
                InlineKeyboardButton(text=_pick(not locked, f"{'🔓 فتح' if locked else 'مفتوح'} {label}"),
                                     callback_data=f"zina:content_set:{lock_type}:0", **({} if locked else {"style": GREEN})),
            ])
    elif section == "features":
        feature_state = feature_state or {
            key: default for key, _label, default in FEATURE_PANEL_SETTINGS
        }
        rows = []
        for key, label, default in FEATURE_PANEL_SETTINGS:
            on = feature_state.get(key, default)
            rows.append(_pair(_pick(on, f"{'مفعّل' if on else 'تفعيل'} {label}"), f"zina:feature_set:{key}:1",
                              _pick(not on, f"{'تعطيل' if on else 'معطّل'} {label}"), f"zina:feature_set:{key}:0", on))
    elif section == "alerts":
        rows = [[_state_button(_switch(bool(alert_enabled), "تنبيهات المالك"), "zina:owner_alerts_toggle",
                               bool(alert_enabled))]]
    elif section == "ai":
        rows = [
            _pair(_pick(ai_enabled, "الذكاء يعمل" if ai_enabled else "▶️ تشغيل الذكاء"), "zina:ai_set:1",
                  _pick(not ai_enabled, "⛔ إيقاف الذكاء" if ai_enabled else "الذكاء متوقف"), "zina:ai_set:0", ai_enabled),
            [InlineKeyboardButton(text="ℹ️ أوامر الذكاء الاصطناعي", callback_data="zina:ai_info")],
        ]
    elif section == "moderation":
        rows = [
            [InlineKeyboardButton(text="🔎 فحص صلاحيات زينا", callback_data="zina:bot_permissions")],
            [InlineKeyboardButton(text="ℹ️ عرض أوامر الإدارة", callback_data="zina:moderation_info")],
        ]
    elif section == "fun":
        rows = [[InlineKeyboardButton(text="ℹ️ عرض أوامر الترفيه", callback_data="zina:fun_info")]]
    elif section == "points":
        rows = [
            [InlineKeyboardButton(text="⭐ نقاطي", callback_data="zina:points_me")],
            [InlineKeyboardButton(text="🏆 المتصدرون", callback_data="zina:points_top")],
            [InlineKeyboardButton(text="ℹ️ نظام النقاط", callback_data="zina:points_info")],
        ]
    elif section == "stats":
        rows = [[InlineKeyboardButton(text="📊 تحديث الإحصائيات", callback_data="zina:stats")]]
    rows.append([InlineKeyboardButton(text="⬅️ رجوع للإعدادات", callback_data="zina:refresh")])
    return _bind_panel_markup(InlineKeyboardMarkup(inline_keyboard=rows), owner_id)

@router.message(Command("panel"))
@router.message(Command("settings"))
async def settings(m: Message):
    if m.chat.type == "private":
        await m.answer("أضف زينا إلى مجموعة ثم افتح الإعدادات من داخلها.")
        return
    if not m.from_user or not await can_manage_group(m.bot,m.chat.id,m.from_user.id):
        await m.answer("لوحة الإعدادات متاحة للمدير والرتب الأعلى فقط.")
        return
    await ensure_group(m.chat.id)
    cfg = await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?",(m.chat.id,))
    await m.answer("⚙️ <b>لوحة إعدادات المجموعة</b>\nاختر القسم المطلوب. كل زر يفتح إعداداته:",reply_markup=settings_keyboard(cfg, m.from_user.id))

@router.message(Command("stats"))
async def stats_command(m: Message):
    if m.chat.type == "private":
        await m.answer("إحصائيات المجموعة متاحة داخل المجموعات.")
        return
    if not m.from_user or not await can_manage_group(m.bot, m.chat.id, m.from_user.id):
        await m.answer("عرض إحصائيات المجموعة متاح للمدير والرتب الأعلى.")
        return
    row = await one("SELECT COUNT(*),COALESCE(SUM(messages),0) FROM stats WHERE chat_id=?", (m.chat.id,))
    pts = await one("SELECT COALESCE(SUM(delta),0) FROM points_ledger WHERE chat_id=?", (m.chat.id,))
    await m.answer(
        f"📊 <b>إحصائيات المجموعة</b>\nالأعضاء المتفاعلون: {row[0]}\n"
        f"الرسائل المسجلة: {row[1]}\nصافي حركة النقاط في المجموعة: {pts[0]}"
    )


@router.callback_query(F.data.startswith("lockrole:"))
async def command_lock_role_callback(q: CallbackQuery):
    try:
        _, owner_id, session_token, index_text = (q.data or "").split(":", 3)
        owner_id, index = int(owner_id), int(index_text)
    except (ValueError, AttributeError):
        await q.answer("زر الرتبة غير صالح.", show_alert=True)
        return
    if not q.message or q.message.chat.type == "private" or q.from_user.id != owner_id:
        await q.answer("هذه لوحة قفل الأوامر ليست لك.", show_alert=True)
        return
    key = (q.message.chat.id, owner_id)
    pending = pending_lock_role.get(key)
    if not pending:
        await q.answer("انتهت مهلة اختيار الرتبة. أعد أمر قفل امر.", show_alert=True)
        return
    command_name, expires_at, current_token = pending
    if session_token != current_token:
        await q.answer("هذه لوحة قديمة. استخدم آخر لوحة لقفل الأمر.", show_alert=True)
        return
    if time.monotonic() > expires_at:
        pending_lock_role.pop(key, None)
        await q.answer("انتهت مهلة اختيار الرتبة. أعد أمر قفل امر.", show_alert=True)
        return
    roles = ["مالك المجموعة", "مالك اساسي", "مالك", "منشئ", "مدير", "ادمن", "مميز"]
    if not 0 <= index < len(roles):
        await q.answer("اختر رتبة من القائمة.", show_alert=True)
        return
    role_name = roles[index]
    actor_power = await power(q.bot, q.message.chat.id, owner_id)
    if actor_power < ROLE_POWER[role_name]:
        await q.answer("لا يمكنك تخصيص الأمر لرتبة أعلى من رتبتك.", show_alert=True)
        return
    await execute(
        "INSERT INTO command_locks(chat_id,command,min_role,updated_by) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,command) DO UPDATE SET min_role=excluded.min_role,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (q.message.chat.id, command_name, role_name, owner_id),
    )
    invalidate_command_lock_cache(q.message.chat.id)
    pending_lock_role.pop(key, None)
    await q.message.edit_text(
        f"🔒 تم قفل الأمر <b>{html.escape(command_name)}</b> للرتبة "
        f"<b>{html.escape(role_name)}</b> وما فوق."
    )
    await q.answer("تم حفظ الرتبة المطلوبة.")


@router.callback_query(F.data.startswith("zina:"))
async def settings_callback(q: CallbackQuery):
    if not q.message or q.message.chat.type == "private":
        await q.answer("افتح اللوحة من داخل المجموعة.", show_alert=True)
        return
    chat_id = q.message.chat.id
    parts = (q.data or "").split(":", 2)
    if not q.from_user or len(parts) != 3 or not parts[1].isdigit() or int(parts[1]) != q.from_user.id:
        await q.answer("هذه الأزرار تخص صاحب الأمر الذي فتح اللوحة.", show_alert=True)
        return
    if not await can_manage_group(q.bot, chat_id, q.from_user.id):
        await q.answer("هذه اللوحة للمخولين فقط.", show_alert=True)
        return
    await ensure_group(chat_id)
    action = parts[2]
    if action == "social" or action.startswith("social:"):
        # لوحة نايا (زينا الاجتماعية) — ملفها مستقل في zina/social/panel.py
        from zina.social.panel import handle_panel

        await handle_panel(q, action)
        return
    cfg = await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?", (chat_id,))
    titles = {
        "security": "🛡️ إعدادات الحماية",
        "moderation": "👮 إعدادات الإدارة",
        "roles": "👑 إعدادات الرتب",
        "rules": "📜 إعدادات القوانين",
        "responses": "💬 إعدادات الردود",
        "welcome": "👋 إعدادات الترحيب",
        "links": "🔗 إعدادات الروابط",
        "ai": "🤖 إعدادات الذكاء الاصطناعي",
        "fun": "🎮 إعدادات الترفيه",
        "points": "⭐ إعدادات النقاط",
        "locks": "🔒 إعدادات الأوامر",
        "features": "🧩 ميزات المجموعة",
        "alerts": "🔔 تنبيهات المالك",
    }
    if action in ("lock_command", "unlock_command"):
        if await power(q.bot, chat_id, q.from_user.id) < BASIC_POWER:
            await q.answer("إدارة قفل الأوامر لمالك المجموعة والأساسي وما فوق.", show_alert=True)
            return
        await _send_command_menu(q.message, q.from_user.id, "lock" if action == "lock_command" else "unlock")
        await q.answer()
        return
    if action.startswith(("feature_toggle:", "feature_set:")):
        if action.startswith("feature_set:"):
            _, feature, enabled_text = action.split(":", 2)
            if enabled_text not in {"0", "1"}:
                await q.answer("حالة إعداد غير صالحة.", show_alert=True)
                return
            enabled = bool(int(enabled_text))
        else:
            feature = action.split(":", 1)[1]
            current = await is_feature_enabled(
                chat_id, feature,
                {key: default for key, _label, default in FEATURE_PANEL_SETTINGS}.get(feature, True),
            )
            enabled = not current
        defaults = {key: default for key, _label, default in FEATURE_PANEL_SETTINGS}
        if feature not in defaults:
            await q.answer("الميزة غير معروفة.", show_alert=True)
            return
        await set_feature_enabled(chat_id, feature, enabled, q.from_user.id)
        await q.message.edit_text(
            "🧩 <b>ميزات المجموعة</b>\nتم حفظ الإعدادات:",
            reply_markup=submenu_keyboard(
                "features", cfg, feature_state=await _feature_panel_state(chat_id), owner_id=q.from_user.id
            ),
        )
        await q.answer("تم حفظ الإعداد.")
        return
    if action.startswith("protection_set:"):
        enabled_text = action.split(":", 1)[1]
        if enabled_text not in {"0", "1"}:
            await q.answer("حالة الحماية غير صالحة.", show_alert=True)
            return
        enabled = bool(int(enabled_text))
        await set_feature_enabled(chat_id, "protection_master", enabled, q.from_user.id)
        punishment_row = await one("SELECT punishment FROM protection_prefs WHERE chat_id=?", (chat_id,))
        feature_state = {"protection_punishment": punishment_row[0] if punishment_row else "restrict", "protection_master": await is_feature_enabled(chat_id, "protection_master", True)}
        await q.message.edit_text(
            "🛡️ <b>إعدادات الحماية</b>\n"
            + ("الحماية الرئيسية مفعّلة؛ الأقفال التفصيلية محفوظة." if enabled else "الحماية الرئيسية معطّلة؛ الأقفال التفصيلية محفوظة دون حذف.")
            + "\nاختر الإعداد:",
            reply_markup=submenu_keyboard("security", cfg, feature_state=feature_state, owner_id=q.from_user.id),
        )
        await q.answer("تم حفظ الحالة مع إبقاء الأقفال التفصيلية كما هي.")
        return
    if action.startswith("punishment:"):
        punishment = action.split(":", 1)[1]
        if punishment not in {"restrict", "kick"}:
            await q.answer("العقوبة غير صالحة.", show_alert=True)
            return
        await execute(
            "INSERT INTO protection_prefs(chat_id,punishment,updated_by) VALUES(?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET punishment=excluded.punishment,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
            (chat_id, punishment, q.from_user.id),
        )
        master = await is_feature_enabled(chat_id, "protection_master", True)
        await q.message.edit_text(
            "🛡️ <b>إعدادات الحماية</b>\n"
            + ("الحماية الرئيسية مفعّلة." if master else "الحماية الرئيسية معطّلة؛ الأقفال محفوظة.")
            + "\nاختر الإعداد:",
            reply_markup=submenu_keyboard("security", cfg, feature_state={"protection_punishment": punishment, "protection_master": master}, owner_id=q.from_user.id),
        )
        await q.answer("تم حفظ عقوبة المخالفة.")
        return
    if action == "owner_alerts_toggle":
        authorized = await power(q.bot, chat_id, q.from_user.id) >= BASIC_POWER
        if not authorized:
            try:
                member = await q.bot.get_chat_member(chat_id, q.from_user.id)
                authorized = getattr(member.status, "value", member.status) == "creator"
            except TelegramAPIError:
                authorized = False
        if not authorized:
            await q.answer("تنبيهات المالك لمالك المجموعة أو المالك الأساسي وما فوق.", show_alert=True)
            return
        row = await one("SELECT enabled FROM group_alert_settings WHERE chat_id=?", (chat_id,))
        enabled = int(not (bool(row[0]) if row else True))
        await execute(
            "INSERT INTO group_alert_settings(chat_id,enabled,updated_by) VALUES(?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled, "
            "updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
            (chat_id, enabled, q.from_user.id),
        )
        await q.message.edit_text(
            "🔔 <b>تنبيهات المالك</b>\nتم حفظ الإعداد:",
            reply_markup=submenu_keyboard("alerts", cfg, alert_enabled=bool(enabled), owner_id=q.from_user.id),
        )
        await q.answer("تم حفظ الإعداد.")
        return
    if action == "content_locks":
        rows = await all_rows(
            "SELECT content_type,enabled FROM content_locks WHERE chat_id=?",
            (chat_id,),
        )
        state = content_lock_state(rows)
        await q.message.edit_text(
            "🔐 <b>أقفال أنواع المحتوى</b>\nاختر قفل أو فتح كل نوع مستقلاً. القصص والتفليش البصري لا يتيحهما Telegram Bot API كنوع قابل للفحص؛ السيلفي يندرج تحت الصور.",
            reply_markup=submenu_keyboard("content_locks", cfg, content_lock_state=state, owner_id=q.from_user.id),
        )
        await q.answer()
        return
    if action.startswith(("content_toggle:", "content_set:")):
        if action.startswith("content_set:"):
            _, content_type, enabled_text = action.split(":", 2)
            if enabled_text not in {"0", "1"}:
                await q.answer("حالة القفل غير صالحة.", show_alert=True)
                return
            enabled = int(enabled_text)
        else:
            content_type = action.split(":", 1)[1]
            enabled = 0 if await is_content_locked(chat_id, content_type) else 1
        allowed_types = {key for key, _label in CONTENT_LOCK_TYPES}
        if content_type not in allowed_types:
            await q.answer("نوع القفل غير معروف.", show_alert=True)
            return
        await execute(
            "INSERT INTO content_locks(chat_id,content_type,enabled,updated_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,content_type) DO UPDATE SET enabled=excluded.enabled, "
            "updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
            (chat_id, content_type, enabled, q.from_user.id),
        )
        invalidate_content_lock_cache(chat_id)
        rows = await all_rows(
            "SELECT content_type,enabled FROM content_locks WHERE chat_id=?",
            (chat_id,),
        )
        state = content_lock_state(rows)
        await q.message.edit_text(
            "🔐 <b>أقفال أنواع المحتوى</b>\nتم حفظ الحالة لهذه المجموعة:",
            reply_markup=submenu_keyboard("content_locks", cfg, content_lock_state=state, owner_id=q.from_user.id),
        )
        await q.answer("تم حفظ إعداد القفل.")
        return
    if action == "bot_permissions":
        bot_user = await q.bot.get_me()
        member = await q.bot.get_chat_member(chat_id, bot_user.id)
        if member.status != "administrator":
            body = "⚠️ زينا ليس مشرفاً في هذه المجموعة. ارفعه مشرفاً أولاً."
        else:
            checks = [
                ("حذف الرسائل", "can_delete_messages"),
                ("حظر وتقييد الأعضاء", "can_restrict_members"),
                ("تثبيت الرسائل", "can_pin_messages"),
                ("دعوة المستخدمين", "can_invite_users"),
                ("إدارة المجموعة", "can_manage_chat"),
            ]
            lines = ["🔎 <b>فحص صلاحيات زينا</b>"]
            lines.extend(
                f"{'🟢' if getattr(member, key, False) else '🔴'} {label}"
                for label, key in checks
            )
            body = "\n".join(lines)
        await q.message.edit_text(
            body,
            reply_markup=submenu_keyboard("moderation", cfg, owner_id=q.from_user.id),
        )
        await q.answer()
        return
    if action == "points_me":
        row = await one(
            "SELECT points FROM points WHERE chat_id=0 AND user_id=?",
            (q.from_user.id,),
        )
        await q.message.edit_text(
            f"⭐ نقاطك العالمية: {row[0] if row else 0}",
            reply_markup=submenu_keyboard("points", cfg, owner_id=q.from_user.id),
        )
        await q.answer()
        return
    if action == "points_top":
        rows = await all_rows(
            "SELECT user_id,points FROM points WHERE chat_id=0 ORDER BY points DESC,user_id LIMIT 10"
        )
        names = await linked_member_names([user_id for user_id, _points in rows])
        lines = ["🏆 <b>المتصدرون عالمياً</b>"]
        lines.extend(
            f"{index}. {names[user_id]} — {points} نقطة"
            for index, (user_id, points) in enumerate(rows, 1)
        )
        if not rows:
            lines.append("لا توجد نقاط مسجلة بعد.")
        await q.message.edit_text(
            "\n".join(lines),
            reply_markup=submenu_keyboard("points", cfg, owner_id=q.from_user.id),
        )
        await q.answer()
        return
    if action == "roles_list":
        rows = await all_rows(
            f"SELECT user_id,role FROM {ALL_ROLE_ROWS} WHERE chat_id=?",
            (chat_id,),
        )
        rows.sort(key=lambda item: ROLE_POWER.get(item[1], 0), reverse=True)
        names = await linked_member_names([user_id for user_id, _role in rows])
        body = ["👑 <b>الرتب المخصصة في المجموعة</b>"]
        body.extend(f"• {names[user_id]} — {html.escape(role)}" for user_id, role in rows)
        if not rows:
            body.append("لا توجد رتب مخصصة حتى الآن.")
        await q.message.edit_text(
            "\n".join(body),
            reply_markup=submenu_keyboard("roles", cfg, owner_id=q.from_user.id),
        )
        await q.answer()
        return
    if action == "locks_list":
        rows = await all_rows(
            "SELECT command,min_role FROM command_locks WHERE chat_id=? ORDER BY command",
            (chat_id,),
        )
        body = ["🔒 <b>الأوامر المقفلة في المجموعة</b>"]
        body.extend(f"• <code>{html.escape(command)}</code> — {html.escape(role)} وما فوق" for command, role in rows)
        if not rows:
            body.append("لا توجد أوامر مقفلة.")
        await q.message.edit_text(
            "\n".join(body),
            reply_markup=submenu_keyboard("locks", cfg, owner_id=q.from_user.id),
        )
        await q.answer()
        return
    if action == "ai_toggle" or action.startswith("ai_set:"):
        if await power(q.bot, chat_id, q.from_user.id) < BASIC_POWER:
            await q.answer("إعداد الذكاء لهذه المجموعة لمالك المجموعة والأساسي وما فوق.", show_alert=True)
            return
        group_row = await one("SELECT enabled FROM ai_settings WHERE chat_id=?", (chat_id,))
        global_row = await one("SELECT enabled FROM ai_settings WHERE chat_id=0")
        current_enabled = group_row[0] if group_row else (global_row[0] if global_row else 1)
        if action.startswith("ai_set:"):
            enabled_text = action.split(":", 1)[1]
            if enabled_text not in {"0", "1"}:
                await q.answer("حالة الذكاء غير صالحة.", show_alert=True)
                return
            enabled = int(enabled_text)
        else:
            enabled = 0 if current_enabled else 1
        await execute(
            "INSERT INTO ai_settings(chat_id,enabled) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled",
            (chat_id, enabled),
        )
        await q.message.edit_text(
            "🤖 إعدادات الذكاء الاصطناعي\n"
            + ("تم تشغيل الذكاء الاصطناعي لهذه المجموعة." if enabled else "تم إيقاف الذكاء الاصطناعي لهذه المجموعة."),
            reply_markup=submenu_keyboard("ai", cfg, ai_enabled=bool(enabled), owner_id=q.from_user.id),
        )
        await q.answer("تم تحديث الحالة.")
        return
    if action.startswith("toggle:"):
        col = action.split(":", 1)[1]
        if col not in ("welcome", "antiflood", "anti_links"):
            await q.answer("إعداد غير معروف.", show_alert=True)
            return
        row = await one(f"SELECT {col} FROM groups_cfg WHERE chat_id=?", (chat_id,))
        value = 0 if row and row[0] else 1
        await execute(f"UPDATE groups_cfg SET {col}=? WHERE chat_id=?", (value, chat_id))
        cfg = await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?", (chat_id,))
        section = "welcome" if col == "welcome" else ("links" if col == "anti_links" else "security")
        await q.message.edit_text(titles[section] + "\nتم حفظ الإعداد. يمكنك تغيير الحالة من الزر:", reply_markup=submenu_keyboard(section, cfg, owner_id=q.from_user.id))
        await q.answer("تم حفظ الإعداد.")
        return
    if action == "refresh":
        cfg = await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?", (chat_id,))
        await q.message.edit_text(
            "⚙️ <b>لوحة إعدادات المجموعة</b>\nاختر القسم المطلوب. كل زر يفتح إعداداته:",
            reply_markup=settings_keyboard(cfg, q.from_user.id)
        )
        await q.answer()
        return
    if action == "stats":
        row = await one("SELECT COUNT(*),COALESCE(SUM(messages),0) FROM stats WHERE chat_id=?", (chat_id,))
        pts = await one("SELECT COALESCE(SUM(delta),0) FROM points_ledger WHERE chat_id=?", (chat_id,))
        await q.message.edit_text(
            f"📊 <b>إحصائيات المجموعة</b>\nالأعضاء المتفاعلون: {row[0]}\nالرسائل المسجلة: {row[1]}\nصافي حركة النقاط في المجموعة: {pts[0]}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔄 تحديث", callback_data=_panel_callback(q.from_user.id, "stats"))],
                [InlineKeyboardButton(text="⬅️ رجوع للإعدادات", callback_data=_panel_callback(q.from_user.id, "refresh"))]
            ])
        )
        await q.answer()
        return
    if action in titles:
        ai_enabled = True
        feature_state = None
        alert_enabled = True
        if action == "ai":
            group_row = await one("SELECT enabled FROM ai_settings WHERE chat_id=?", (chat_id,))
            global_row = await one("SELECT enabled FROM ai_settings WHERE chat_id=0")
            ai_enabled = bool(group_row[0] if group_row else (global_row[0] if global_row else 1))
        elif action == "features":
            feature_state = await _feature_panel_state(chat_id)
        elif action == "security":
            master = await is_feature_enabled(chat_id, "protection_master", True)
            punishment_row = await one("SELECT punishment FROM protection_prefs WHERE chat_id=?", (chat_id,))
            feature_state = {"protection_punishment": punishment_row[0] if punishment_row else "restrict", "protection_master": master}
            titles[action] += "\nالحماية الرئيسية: " + ("مفعّلة" if master else "معطّلة (الأقفال محفوظة)")
        elif action == "alerts":
            alert_row = await one("SELECT enabled FROM group_alert_settings WHERE chat_id=?", (chat_id,))
            alert_enabled = bool(alert_row[0]) if alert_row else True
        await q.message.edit_text(
            titles[action] + "\nاختر الإعداد أو الإجراء المطلوب:",
            reply_markup=submenu_keyboard(
                action,
                cfg,
                ai_enabled=ai_enabled,
                feature_state=feature_state,
                alert_enabled=alert_enabled,
                owner_id=q.from_user.id,
            ),
        )
        await q.answer()
        return
    if action.startswith("response_type:"):
        response_type = action.split(":", 1)[1]
        help_text = {
            "normal": "💬 <b>الردود العادية</b>\nاستخدم «اضف رد» للإضافة، «الردود» للعرض، و«حذف رد» للحذف.",
            "special": "✨ <b>الردود المميزة</b>\nتدعم عدة ردود نصية أو وسائط للكلمة نفسها. استخدم «اضف رد مميز» للإضافة و«الردود المميزة» للعرض.",
            "markdown": "📝 <b>ردود الماركداون</b>\nاستخدم «اضف رد ماركداون» للإضافة، «ردود الماركداون» للعرض، و«حذف رد ماركداون» للحذف.",
            "personal": "👤 <b>الردود الشخصية للأعضاء</b>\nكل عضو يدير رده عبر «اضف ردي» و«إعدادات ردي». استخدم «ردود الاعضاء» لعرض القائمة.\n«رده» بالرد أو باليوزر يعرض رد العضو، و«اضف رده» بالرد أو باليوزر يسوي رد لعضو (للأساسي وفوق).",
        }
        if response_type not in help_text:
            await q.answer("نوع الرد غير معروف.", show_alert=True)
            return
        rows = []
        if response_type == "normal":
            rows.extend([
                [InlineKeyboardButton(text="➕ إضافة رد عادي", callback_data=_panel_callback(q.from_user.id, "add_reply"))],
                [InlineKeyboardButton(text="📋 عرض الردود المضافة", callback_data=f"orlist:{q.from_user.id}:normal:{chat_id}:0")],
                [InlineKeyboardButton(text="🗑 حذف رد عادي", callback_data=_panel_callback(q.from_user.id, "delete_reply"))],
            ])
        elif response_type == "special":
            rows.append([InlineKeyboardButton(text="📋 عرض الردود المميزة", callback_data=f"orlist:{q.from_user.id}:special:{chat_id}:0")])
        elif response_type == "markdown":
            rows.append([InlineKeyboardButton(text="📋 عرض ردود الماركداون", callback_data=f"orlist:{q.from_user.id}:markdown:{chat_id}:0")])
        elif response_type == "personal":
            rows.append([InlineKeyboardButton(text="📋 عرض ردود الأعضاء", callback_data=f"mrlist:{q.from_user.id}:{chat_id}:0")])
        rows.append([InlineKeyboardButton(text="⬅️ أنواع الردود", callback_data=_panel_callback(q.from_user.id, "responses"))])
        await q.message.edit_text(help_text[response_type], reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        await q.answer()
        return
    if action in ("edit_rules", "add_reply", "delete_reply"):
        pending_panel_input[(chat_id, q.from_user.id)] = (action, time.monotonic() + 300)
        prompts = {
            "edit_rules": "أرسل نص القوانين الجديد برسالة واحدة.",
            "add_reply": "أرسل الرد بهذا الشكل: الكلمة = الرد",
            "delete_reply": "أرسل الكلمة التي تريد حذف ردها.",
        }
        await q.message.answer(prompts[action])
        await q.answer("بانتظار رسالتك.")
        return
    info = {
        "show_rules": None,
        "roles_info": "ترتيب الرتب من الأعلى إلى الأقل: مطور ثانوي، مطور، اساسي، مالك اساسي، مالك، منشئ، مدير، ادمن، مميز.\nبالرد على العضو: رفع اسم الرتبة أو تنزيل اسم الرتبة. رتبة اساسي متاحة لشخصين كحد أقصى.\n«رفع استثناء» ليس رتبة: يعفي العضو من الحذف والكتم التلقائي (الكلمات الممنوعة، التنظيف، كتم المسابقات) ويمنحه صاحب القروب أو الأساسي.",
        "locks_info": "من اللوحة: اضغط «🔒 قفل أمر» واختر الأمر ثم أدنى رتبة مسموح لها، أو «🔓 فتح أمر» واختر الأمر المقفول.\nأو بالكتابة: قفل امر ثم اسم الأمر، وفتح امر ثم اسمه. الرتبة المختارة وما فوقها تستطيع تنفيذ الأمر.",
        "ai_info": "اسأل زينا: سؤال+ ثم اكتب سؤالك، وتابع بأسئلتك في نفس المحادثة؛ يحتفظ زينا بالسياق لمدة 7 أيام.\nتشغيل/إيقاف الذكاء لهذه المجموعة متاح لمالك المجموعة والأساسي وما فوق.\nتشغيل/إيقاف الذكاء لجميع المجموعات للمطور ومطور ثانوي فقط. يتطلب GROQ_API_KEY في إعدادات الاستضافة.",
        "moderation_info": "أوامر الإدارة (بالرد على العضو أو بيوزره أو آيديه): حظر، فك حظر، طرد، كتم، فك كتم، تحذير، مسح، تثبيت.\nوتقييد = كتم، وفك/الغاء تقييد = فك كتم، والغاء حظر = فك حظر.\nيجب ترقية زينا مشرفاً ومنحه الصلاحيات المطلوبة.",
        "fun_info": "أوامر الترفيه: نكتة، حقيقة، تحدي، لغز، تصويت السؤال | خيار 1 | خيار 2، شغل اسم الأغنية (اكتب اوامر الموسيقى للتفاصيل).",
        "points_info": "تُحسب نقطة عند تفاعل العضو برسالة في أي مجموعة، ويظهر الرصيد والترتيب عالمياً. الأوامر: نقاطي، سمعتي، المتصدرين.",
    }
    if action == "stats":
        row = await one("SELECT COUNT(*),COALESCE(SUM(messages),0) FROM stats WHERE chat_id=?", (chat_id,))
        pts = await one("SELECT COALESCE(SUM(delta),0) FROM points_ledger WHERE chat_id=?", (chat_id,))
        await q.message.answer(f"📊 <b>إحصائيات المجموعة</b>\nالأعضاء المتفاعلون: {row[0]}\nالرسائل المسجلة: {row[1]}\nصافي حركة النقاط في المجموعة: {pts[0]}")
    elif action == "show_rules":
        row = await one("SELECT rules FROM groups_cfg WHERE chat_id=?", (chat_id,))
        await q.message.edit_text(
            "📜 <b>قوانين المجموعة</b>\n" + html.escape(row[0] if row else "لا توجد قوانين."),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⬅️ رجوع للقوانين", callback_data=_panel_callback(q.from_user.id, "rules"))
            ]]),
        )
    elif action in info:
        info_sections = {
            "roles_info": "roles", "locks_info": "locks", "ai_info": "ai",
            "moderation_info": "moderation", "fun_info": "fun", "points_info": "points",
        }
        section = info_sections[action]
        await q.message.edit_text(
            info[action],
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⬅️ رجوع للقسم", callback_data=_panel_callback(q.from_user.id, section))
            ]]),
        )
    else:
        await q.answer("هذا الخيار غير متاح حالياً.", show_alert=True)
        return
    await q.answer()


@router.edited_message(
    F.text | F.caption | F.photo | F.video | F.audio | F.voice | F.video_note |
    F.animation | F.document | F.sticker | F.contact | F.location | F.venue | F.game | F.poll
)
async def edited_message_protection(m: Message):
    """Reapply enabled link and content locks when a group message is edited."""
    if not m.from_user or getattr(m.from_user, "is_bot", False) or m.chat.type == "private":
        return
    from zina.command_locks import is_channel_or_anonymous_admin

    if is_channel_or_anonymous_admin(m):                 # R58: تعديل منشور القناة المربوطة/المشرف المخفي مو مخالفة
        return
    if not await protection_is_enabled(m.chat.id):
        return
    cfg = await one("SELECT anti_links FROM groups_cfg WHERE chat_id=?", (m.chat.id,))
    blocked_types = message_content_types(m)
    if cfg and cfg[0] and contains_link(m.text or m.caption or "", m.entities or m.caption_entities):
        blocked_types.add("links")
    lock_rows = await all_rows(
        "SELECT content_type,enabled FROM content_locks WHERE chat_id=?",
        (m.chat.id,),
    )
    blocked_types.intersection_update(effective_content_locks(lock_rows) | {"links"})
    if (
        not blocked_types
        or await has_bot_role(m.chat.id, m.from_user.id)
        or await can_manage_group(m.bot, m.chat.id, m.from_user.id)
    ):
        return
    try:
        await m.delete()
    except TelegramAPIError:
        logger.info("Could not delete edited message with locked content in chat %s", m.chat.id)
    await apply_protection_punishment(m.bot, m.chat.id, m.from_user.id)
    await notify_group_event(
        m.bot, m.chat, m.from_user, None, "مخالفة قفل المحتوى بعد تعديل رسالة",
        "تم رصد محتوى محظور في تعديل رسالة.",
    )


def _welcome_caption(chat, user) -> str:
    display_name = html.escape(user.full_name)
    group_name = html.escape(chat.title or "المجموعة")
    # المرحلة 1 (منع الإزعاج): الترحيب مختصر — سطرين + سطر معلومات واحد
    username = f' · 🔗 <a href="tg://user?id={user.id}">@{html.escape(user.username)}</a>' if user.username else ""
    return (
        f"حيا وقوا يا <b>{display_name}</b>، نورت <b>{group_name}</b>\n"
        "أهم شيء الأخلاق والالتزام بالقوانين، وخذ راحتك لا تدفع لا إيجار ولا شي 😹🌹\n"
        f"🆔 <code>{user.id}</code>{username}"
    )


async def _send_welcome(bot, chat, user):
    await ensure_group(chat.id)
    cfg = await one("SELECT welcome FROM groups_cfg WHERE chat_id=?", (chat.id,))
    if not cfg or not cfg[0]:
        return
    caption = _welcome_caption(chat, user)
    try:
        photos = await bot.get_user_profile_photos(user.id, limit=1)
        if photos.total_count and photos.photos:
            photo = max(photos.photos[0], key=lambda item: item.width * item.height)
            await bot.send_photo(chat.id, photo.file_id, caption=caption)
            return
    except Exception:
        logger.exception("Welcome profile photo lookup/send failed for user %s", user.id)
    await bot.send_message(chat.id, caption)


@router.message(F.new_chat_members)
async def welcome(m: Message):
    for user in m.new_chat_members:
        if not user.is_bot:
            await _send_welcome(m.bot, m.chat, user)


def _is_member(member) -> bool:
    status = getattr(member.status, "value", member.status)
    if status in {"member", "administrator", "creator"}:
        return True
    return status == "restricted" and bool(getattr(member, "is_member", False))


@welcome_router.chat_member()
async def welcome_channel_member(update: ChatMemberUpdated):
    if update.chat.type == "channel":
        user = update.new_chat_member.user
        if user and not user.is_bot and not _is_member(update.old_chat_member) and _is_member(update.new_chat_member):
            await _send_welcome(update.bot, update.chat, user)
    # Let existing membership-audit and campaign handlers process this update too.
    raise SkipHandler


@router.message(F.video_chat_started)
async def video_chat_started_notice(m: Message):
    await m.answer("🎙️ بدأت المكالمة، حيّاكم")
    try:  # مراقب السب بالمكالمات (إذا مفعّل لهذا القروب) يدخل المكالمة فوراً
        from zina.music.voice_guard import on_video_chat_started
        on_video_chat_started(m.chat.id)
    except Exception:
        logger.exception("voice guard start hook failed")


@router.message(F.video_chat_ended)
async def video_chat_ended_notice(m: Message):
    try:
        from zina.music.voice_guard import on_video_chat_ended
        on_video_chat_ended(m.chat.id)
    except Exception:
        logger.exception("voice guard end hook failed")
    duration = getattr(m.video_chat_ended, "duration", 0) or 0
    minutes, seconds = divmod(duration, 60)
    elapsed = f" ({minutes}د {seconds}ث)" if duration else ""
    await m.answer(f"🔔 انتهت المكالمة{elapsed}")


@router.message(F.video_chat_participants_invited)
async def video_chat_invited_notice(m: Message):
    invited = m.video_chat_participants_invited.users or []
    if not invited:
        return
    mentions = [
        f'<a href="tg://user?id={user.id}">{html.escape(user.full_name)}</a>'
        for user in invited if not user.is_bot
    ]
    if mentions:
        await m.answer("📣 دعوة للمكالمة: " + "، ".join(mentions))


TAG_ALL_PATTERN = re.compile(r"^\.(?:تاك للكل|@all)(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
TAG_CALL_PATTERN = re.compile(r"^\.نداء$")
TAG_ROLE_PATTERN = re.compile(
    r"^\.تاك لل(مشرفين|مالكين|اساسيين|الاساسيين|الأساسيين|منشئين|المنشئين|مدراء|المدراء|ادمنية|الادمنية|مميزين|مستثنين|مالكين الأساسيين|مالكين الاساسيين|مطورين|مطورين الثانويين)(?:\s+(.*))?$",
    re.DOTALL,
)


TAG_MAX_MESSAGES = 2
TAG_NAMES_PER_MESSAGE = 120  # حد تيليجرام 4096 حرف بالرسالة


async def _send_member_tags(m: Message, user_ids, extra_text="", title="نداء"):
    unique_ids = list(dict.fromkeys(int(uid) for uid in user_ids if uid))
    if not unique_ids:
        await m.reply("لم أجد أعضاء مسجلين لهذه الرتبة.")
        return
    rows = await all_rows(
        "SELECT user_id,username,display_name FROM user_group_directory WHERE chat_id=?",
        (m.chat.id,),
    )
    member_labels = {int(uid): member_label(display_name) for uid, _username, display_name in rows}
    # المرحلة 1 (منع الإزعاج): رسالتين بالكثير (كانت 3 أو أكثر). القائمة مرتبة من الأحدث
    # تفاعلاً، فلو القروب كبير جداً ينادى أحدث TAG_NAMES_PER_MESSAGE×2 عضو.
    from zina.call_all import split_parts

    unique_ids = unique_ids[:TAG_MAX_MESSAGES * TAG_NAMES_PER_MESSAGE]
    chunks = split_parts(unique_ids, TAG_MAX_MESSAGES)
    body = html.escape(extra_text.strip()) if extra_text and extra_text.strip() else f"📢 {title}"
    for index, chunk in enumerate(chunks, 1):
        mentions = []
        for uid in chunk:
            label = member_labels.get(uid, member_label())
            mentions.append(f'<a href="tg://user?id={uid}">{html.escape(label)}</a>')
        part = f" ({index}/{len(chunks)})" if len(chunks) > 1 else ""
        text = body + part + "\n\n" + "، ".join(mentions)
        if index > 1:
            await asyncio.sleep(1.0)
        await m.answer(text)


@router.message(F.text.regexp(TAG_ALL_PATTERN))
@router.message(F.text.regexp(TAG_CALL_PATTERN))
async def tag_everyone(m: Message):
    if not await require_moderator(m):
        return
    match = TAG_ALL_PATTERN.fullmatch(m.text.strip())
    extra_text = match.group(1).strip() if match and match.group(1) else ""
    rows = await all_rows(
        "SELECT user_id FROM user_group_directory WHERE chat_id=? ORDER BY updated_at DESC", (m.chat.id,),
    )
    await _send_member_tags(m, [row[0] for row in rows], extra_text, "تاك للكل")


@router.message(F.text.regexp(TAG_ROLE_PATTERN))
async def tag_specific_role(m: Message):
    if not await require_moderator(m):
        return
    match = TAG_ROLE_PATTERN.fullmatch(m.text.strip())
    if not match:
        return
    label, extra_text = match.group(1), (match.group(2) or "").strip()
    role_map = {
        "مالكين": ["مالك", "مالك المجموعة"], "المالكين": ["مالك", "مالك المجموعة"],
        "مالكين الأساسيين": ["مالك اساسي", "اساسي", "أساسي"],
        "مالكين الاساسيين": ["مالك اساسي", "اساسي", "أساسي"],
        "مطورين": ["مطور"], "مطورين الثانويين": ["مطور ثانوي"],
        "اساسيين": ["اساسي", "أساسي", "مالك اساسي"],
        "الاساسيين": ["اساسي", "أساسي", "مالك اساسي"],
        "الأساسيين": ["اساسي", "أساسي", "مالك اساسي"],
        "منشئين": ["منشئ"], "المنشئين": ["منشئ"],
        "مدراء": ["مدير"], "المدراء": ["مدير"],
        "ادمنية": ["ادمن"], "الادمنية": ["ادمن"],
        "مميزين": ["مميز"],
    }
    if label == "مشرفين":
        ids = []
        try:
            admins = await m.bot.get_chat_administrators(m.chat.id)
            ids.extend(member.user.id for member in admins if not member.user.is_bot)
        except TelegramAPIError:
            pass
        rows = await all_rows(
            f"SELECT DISTINCT user_id FROM {ALL_ROLE_ROWS} WHERE chat_id=? AND role IN ('ادمن','مدير','منشئ','مالك','مالك اساسي','اساسي','أساسي','مالك المجموعة')",
            (m.chat.id,),
        )
    elif label == "مستثنين":
        rows = await all_rows("SELECT user_id FROM exemptions WHERE chat_id=?", (m.chat.id,))
        ids = []
    else:
        roles = role_map.get(label, [])
        placeholders = ",".join("?" for _ in roles)
        rows = await all_rows(
            f"SELECT DISTINCT user_id FROM {ALL_ROLE_ROWS} WHERE chat_id=? AND role IN ({placeholders})",
            (m.chat.id, *roles),
        ) if roles else []
        ids = []
    ids.extend(row[0] for row in rows)
    await _send_member_tags(m, ids, extra_text, "تاك للمشرفين" if label == "مشرفين" else f"تاك لـ{label}")


async def _change_exemption(m: Message, target, raising: bool) -> None:
    """«رفع/تنزيل استثناء»: a protection exemption, not a rank."""
    chat_id, uid = m.chat.id, m.from_user.id
    if not await can_manage_exemptions(m.bot, chat_id, uid):
        await m.reply("الاستثناء يمنحه مالك المجموعة أو الأساسي فقط.")
        return
    name = html.escape(getattr(target, "full_name", None) or getattr(target, "first_name", None) or "العضو")
    if raising:
        await execute(
            "INSERT INTO exemptions(chat_id,user_id,granted_by) VALUES(?,?,?) "
            "ON CONFLICT(chat_id,user_id) DO UPDATE SET granted_by=excluded.granted_by",
            (chat_id, target.id, uid),
        )
        await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)", (chat_id, uid, "رفع استثناء", target.id))
        await m.reply(
            f"✅ {name} صار مستثنى من الحماية: ما تنحذف رسائله بالكلمات الممنوعة أو التنظيف، "
            "وما ينكتم عند بدء المسابقات. (الاستثناء ليس رتبة ولا يعطي صلاحيات)"
        )
        return
    cur = await execute("DELETE FROM exemptions WHERE chat_id=? AND user_id=?", (chat_id, target.id))
    if not cur.rowcount:
        await m.reply("هذا العضو ليس مستثنى حالياً.")
        return
    await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)", (chat_id, uid, "تنزيل استثناء", target.id))
    await m.reply(f"تم تنزيل الاستثناء عن {name}.")


async def _send_filter_response(message: Message, row):
    answer, content_type, media_file_id, caption = row
    if content_type == "text" or not content_type:
        rendered = await render_reply_template(message.bot, message.chat.id, message.from_user, answer or "")
        await message.reply(rendered)
        return
    method = {
        "photo": message.reply_photo, "video": message.reply_video,
        "video_note": message.reply_video_note, "animation": message.reply_animation,
        "document": message.reply_document, "audio": message.reply_audio,
        "voice": message.reply_voice, "sticker": message.reply_sticker,
    }.get(content_type)
    if not method or not media_file_id:
        await message.reply("نوع الرد المحفوظ غير مدعوم.")
        return
    kwargs = {}
    if caption and content_type not in ("sticker", "video_note"):
        kwargs["caption"] = await render_reply_template(
            message.bot, message.chat.id, message.from_user, caption
        )
    await method(media_file_id, **kwargs)


@router.message(F.text | F.caption)
async def text_handler(m: Message):
    if not m.from_user or m.from_user.is_bot:
        return
    text = get_text(m)

    chat_id, uid = m.chat.id, m.from_user.id

    lock_state = pending_lock_role.get((chat_id, uid))
    if lock_state:
        command_name, expires_at = lock_state[:2]
        if time.monotonic() > expires_at:
            pending_lock_role.pop((chat_id, uid), None)
            await m.reply("انتهت مهلة اختيار الرتبة. أعد أمر قفل امر.")
            return
        if await power(m.bot, chat_id, uid) < BASIC_POWER:
            pending_lock_role.pop((chat_id, uid), None)
            await m.reply("هذا الإجراء لمالك المجموعة والأساسي وما فوق.")
            return
        role_options = ["مالك المجموعة", "مالك اساسي", "مالك", "منشئ", "مدير", "ادمن", "مميز"]
        choice = text.strip()
        try:
            index = int(choice) - 1
            role_name = role_options[index] if 0 <= index < len(role_options) else None
        except ValueError:
            role_name = next((r for r in role_options if choice.casefold() == r.casefold()), None)
        if not role_name:
            await m.reply(f"أرسل رقم الرتبة من 1 إلى {len(role_options)}.")
            return
        if await power(m.bot, chat_id, uid) < ROLE_POWER[role_name]:
            await m.reply("لا يمكنك تخصيص الأمر لرتبة أعلى من رتبتك.")
            return
        await execute(
            "INSERT INTO command_locks(chat_id,command,min_role,updated_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,command) DO UPDATE SET min_role=excluded.min_role,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
            (chat_id, command_name, role_name, uid),
        )
        invalidate_command_lock_cache(chat_id)
        pending_lock_role.pop((chat_id, uid), None)
        await m.reply(f"• تم وضع امر ↤︎ ({html.escape(command_name)})\n• للرتبه ↤︎ {html.escape(role_name)} فقط وما فوق")
        return

    alias_state = pending_custom_command.get((chat_id, uid))
    if alias_state:
        stage, old_command, expires_at, general = (*alias_state, False)[:4]
        if time.monotonic() > expires_at:
            pending_custom_command.pop((chat_id, uid), None)
            await m.reply("انتهت مهلة إضافة الأمر. ابدأ من جديد بكتابة: اضف امر")
            return
        if not await require_owner_basic(m):
            pending_custom_command.pop((chat_id, uid), None)
            return
        if stage == "old":
            old_command = text.strip().lstrip(".").strip()
            if not old_command or len(old_command) > 100:
                await m.reply("أرسل اسم أمر موجود وصحيح.")
                return
            pending_custom_command[(chat_id, uid)] = ("new", old_command, time.monotonic() + 300, general)
            await m.reply("أرسل الاسم الجديد الذي تريد استخدامه لهذا الأمر.")
            return
        alias = text.strip()
        if not alias or len(alias) > 60 or alias.startswith(("/", ".")):
            await m.reply("اسم الأمر الجديد غير صالح. أرسله كنص قصير بدون نقطة.")
            return
        await execute(
            "INSERT INTO command_aliases(chat_id,alias,command,created_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,alias) DO UPDATE SET command=excluded.command,created_by=excluded.created_by",
            (0 if general else chat_id, alias, old_command, uid),
        )
        pending_custom_command.pop((chat_id, uid), None)
        await m.reply(f"تم اعتماد الاسم البديل «{html.escape(alias)}» للأمر «{html.escape(old_command)}».")
        from zina.owner_commands import show_updated_shortcuts

        await show_updated_shortcuts(m)
        return

    reaction_state = pending_word_reaction.get((chat_id, uid))
    if reaction_state:
        if not await _can_manage_word_reactions(m.bot, chat_id, uid):
            pending_word_reaction.pop((chat_id, uid), None)
            await m.reply("إعداد تفاعلات الكلمات لصاحب المجموعة والمطورين فقط.")
            return
        keyword, expires_at, general = (*reaction_state, False)[:3]
        if time.monotonic() > expires_at:
            pending_word_reaction.pop((chat_id, uid), None)
            await m.reply("انتهت مهلة اختيار التفاعل. ابدأ من جديد.")
            return
        if m.chat.type == "private":                  # بالخاص = عام لكل القروبات (المطورين بس، تحقّقنا فوق)
            target_chat, scope_note = 0, " 🌐 بكل القروبات"
        else:
            actor_power = await power(m.bot, chat_id, uid)
            if actor_power < BASIC_POWER:
                pending_word_reaction.pop((chat_id, uid), None)
                await m.reply("لم تعد تملك صلاحية تعديل التفاعلات لهذه المجموعة.")
                return
            target_chat, scope_note = chat_id, ""
            if general and actor_power >= ROLE_POWER["مطور"]:
                target_chat, scope_note = 0, " 🌐 بكل القروبات"          # العام: chat_id=0
            elif general:
                scope_note = "\nملاحظة: التفاعل العام للمطورين بس، فحفظته لهذه المجموعة."
        emoji = text.strip()
        if not emoji or len(emoji) > 16:
            await m.reply("أرسل إيموجي واحداً فقط.")
            return
        # R90: تيليجرام يقبل للبوتات قائمة محددة بس (😂 و🌹 و🖤 مثلاً مو منها) — نرفض من الحين بدل ما «يحفظ وما يتفاعل»
        if canonical_reaction(emoji) not in TELEGRAM_REACTIONS:
            await m.reply("هذا الإيموجي تيليجرام ما يسمح للبوتات تتفاعل فيه. أرسل واحد من هذي:\n"
                          + " ".join(sorted(TELEGRAM_REACTIONS)))
            return
        if target_chat != 0:
            try:
                chat = await m.bot.get_chat(chat_id)
                allowed = getattr(chat, "available_reactions", None)
                if allowed is not None:
                    allowed_emojis = {canonical_reaction(getattr(item, "emoji", None) or "") for item in allowed}
                    if canonical_reaction(emoji) not in allowed_emojis:
                        await m.reply("هذا الإيموجي غير متاح كتفاعل في هذه المجموعة. اختر إيموجياً من تفاعلات المجموعة.")
                        return
            except TelegramAPIError:
                await m.reply("تعذر قراءة التفاعلات المتاحة في المجموعة.")
                return
        await execute(
            "INSERT INTO word_reactions(chat_id,keyword,emoji,created_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,keyword) DO UPDATE SET emoji=excluded.emoji,created_by=excluded.created_by",
            (target_chat, keyword, emoji, uid),
        )
        if target_chat == 0:
            _word_reaction_cache.clear()
        else:
            _word_reaction_cache.pop((id(asyncio.get_running_loop()), chat_id), None)
        pending_word_reaction.pop((chat_id, uid), None)
        await m.reply(f"تم ضبط التفاعل {emoji} للكلمة «{html.escape(keyword)}».{scope_note}")
        return

    pending_state = pending_panel_input.pop((chat_id, uid), None)
    pending_action = None
    if pending_state:
        pending_action, expires_at = pending_state
        if time.monotonic() >= expires_at:
            pending_action = None
            await m.reply("انتهت مهلة إدخال إعدادات اللوحة. افتح الإعداد وابدأ من جديد.")
        elif not await can_manage_group(m.bot, chat_id, uid):
            pending_action = None
            await m.reply("لم تعد تملك صلاحية تعديل إعدادات المجموعة.")
    if pending_action:
        if pending_action == "lock_command":
            if await power(m.bot, chat_id, uid) < BASIC_POWER:
                await m.reply("قفل الأوامر متاح لمالك المجموعة والأساسي وما فوق.")
                return
            command_name = text.strip().lstrip(".").strip()
            if not command_name or len(command_name) > 80:
                pending_panel_input[(chat_id, uid)] = (pending_action, time.monotonic() + 300)
                await m.reply("أرسل اسم أمر صحيحاً لا يتجاوز 80 حرفاً، أو اكتب «الغاء».")
                return
            session_token = str(time.monotonic_ns())
            pending_lock_role[(chat_id, uid)] = (
                command_name,
                time.monotonic() + 300,
                session_token,
            )
            await m.reply(
                f"اختر الحد الأدنى لرتبة تنفيذ الأمر <b>{html.escape(command_name)}</b>. "
                "الرتبة المختارة وما فوقها فقط تستطيع استخدامه.",
                reply_markup=_command_lock_keyboard(uid, session_token),
            )
            return
        if pending_action == "unlock_command":
            if await power(m.bot, chat_id, uid) < BASIC_POWER:
                await m.reply("فتح الأوامر متاح لمالك المجموعة والأساسي وما فوق.")
                return
            command_name = text.strip().lstrip(".").strip()
            if not command_name or len(command_name) > 80:
                pending_panel_input[(chat_id, uid)] = (pending_action, time.monotonic() + 300)
                await m.reply("أرسل اسم الأمر الصحيح الذي تريد فتحه، أو اكتب «الغاء».")
                return
            lock = await one(
                "SELECT min_role FROM command_locks WHERE chat_id=? AND command=?",
                (chat_id, command_name),
            )
            if not lock:
                await m.reply("هذا الأمر غير مقفل.")
                return
            actor_power = await power(m.bot, chat_id, uid)
            if not can_unlock_command(actor_power, lock[0]):
                await m.reply(
                    f"لا يمكنك فتح هذا الأمر؛ فتحه يتطلب رتبة <b>{html.escape(lock[0])}</b> أو رتبة أعلى."
                )
                return
            await execute(
                "DELETE FROM command_locks WHERE chat_id=? AND command=?",
                (chat_id, command_name),
            )
            await m.reply("تم فتح الأمر للجميع.")
            return
        if pending_action=="edit_rules":
            await ensure_group(chat_id)
            await execute("UPDATE groups_cfg SET rules=? WHERE chat_id=?",(text,chat_id))
            await m.reply("✅ تم تحديث قوانين المجموعة.")
            return
        if pending_action=="add_reply":
            if "=" not in text:
                pending_panel_input[(chat_id,uid)]=("add_reply", time.monotonic() + 300)
                await m.reply("الصيغة غير صحيحة. أرسل: الكلمة = الرد")
                return
            key,answer=[x.strip() for x in text.split("=",1)]
            if not key or not answer:
                pending_panel_input[(chat_id,uid)]=("add_reply", time.monotonic() + 300)
                await m.reply("يجب كتابة الكلمة والرد.")
                return
            await execute("INSERT INTO filters(chat_id,keyword,answer,content_type) VALUES(?,?,?,'text') ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,content_type='text',media_file_id=NULL,caption=''",(chat_id,key.lower(),answer))
            await m.reply("✅ تم حفظ الرد لهذه المجموعة.")
            return
        if pending_action=="delete_reply":
            await execute("DELETE FROM filters WHERE chat_id=? AND keyword=?",(chat_id,text.lower()))
            await m.reply("✅ تم حذف الرد إذا كان موجوداً.")
            return

    if m.chat.type != "private":
        await ensure_group(chat_id)
        cfg = await one("SELECT antiflood,anti_links FROM groups_cfg WHERE chat_id=?", (chat_id,))
        protection_enabled = await protection_is_enabled(chat_id)
        if protection_enabled and cfg and cfg[0] and not await has_bot_role(chat_id, uid):
            q = flood[(chat_id,uid)]
            q.append(time.monotonic())
            if (
                len(q) >= 6 and q[-1]-q[0] < 5
                and not await can_manage_group(m.bot, chat_id, uid)
                and not await _is_saved_reply_trigger(chat_id, text)
            ):
                try:
                    await m.delete()
                except TelegramAPIError:
                    logger.debug("Could not delete flood message %s", m.message_id, exc_info=True)
                await apply_protection_punishment(m.bot, chat_id, uid)
                await notify_group_event(m.bot, m.chat, m.from_user, None, "مخالفة منع التكرار", "تم حذف رسالة بسبب الإرسال المتكرر.")
                return
        if (
            protection_enabled and cfg and cfg[1] and contains_link(text, m.entities or m.caption_entities)
            and not await has_bot_role(chat_id, uid)
            and not await can_manage_group(m.bot, chat_id, uid)
        ):
                try:
                    await m.delete()
                except TelegramAPIError:
                    logger.debug("Could not delete link message %s", m.message_id, exc_info=True)
                await apply_protection_punishment(m.bot, chat_id, uid)
                await notify_group_event(m.bot, m.chat, m.from_user, None, "مخالفة نشر روابط", "تم حذف رسالة تحتوي رابطاً ممنوعاً.")
                return
        # Only apply a reaction when a configured keyword or direct bot call matched;
        # normally WordReactionMiddleware already did it (once per message).
        await react_to_keywords(m, text)
        await record_message_activity(chat_id, uid, m.message_id)

    if text == ".قفل امر" or text.startswith(".قفل امر "):
        if not m.from_user or await power(m.bot, chat_id, uid) < BASIC_POWER:
            await m.reply("قفل الأوامر متاح لمالك المجموعة والأساسي وما فوق.")
            return
        if text == ".قفل امر":
            await _send_command_menu(m, uid, "lock")
            return
        command_name = after(text, ".قفل امر").strip().lstrip(".").strip()
        if not command_name or len(command_name) > 80:
            await m.reply("اكتب: قفل امر ثم اسم الأمر الذي تريد تخصيصه.")
            return
        session_token = str(time.monotonic_ns())
        pending_lock_role[(chat_id, uid)] = (command_name, time.monotonic() + 300, session_token)
        await m.reply(
            f"اختر الحد الأدنى لرتبة تنفيذ الأمر <b>{html.escape(command_name)}</b>. "
            "الرتبة المختارة وما فوقها فقط تستطيع استخدامه.",
            reply_markup=_command_lock_keyboard(uid, session_token),
        )
        return

    if text == ".فتح امر" or text.startswith(".فتح امر "):
        if not m.from_user or await power(m.bot, chat_id, uid) < BASIC_POWER:
            await m.reply("فتح الأوامر متاح لمالك المجموعة والأساسي وما فوق.")
            return
        if text == ".فتح امر":
            await _send_command_menu(m, uid, "unlock")
            return
        command_name = after(text, ".فتح امر").strip().lstrip(".").strip()
        if not command_name:
            await m.reply("اكتب: فتح امر ثم اسم الأمر.")
            return
        lock = await one(
            "SELECT min_role FROM command_locks WHERE chat_id=? AND command=?",
            (chat_id, command_name),
        )
        if not lock:
            await m.reply("هذا الأمر غير مقفل.")
            return
        actor_power = await power(m.bot, chat_id, uid)
        if not can_unlock_command(actor_power, lock[0]):
            await m.reply(
                f"لا يمكنك فتح هذا الأمر؛ فتحه يتطلب رتبة <b>{html.escape(lock[0])}</b> أو رتبة أعلى."
            )
            return
        await execute(
            "DELETE FROM command_locks WHERE chat_id=? AND command=?",
            (chat_id, command_name),
        )
        await m.reply("تم فتح الأمر للجميع.")
        return

    if text in {".اضف امر", ".اضف امر عام"}:
        if not await require_owner_basic(m):
            return
        general = text == ".اضف امر عام"
        note = ""
        if general and await power(m.bot, chat_id, uid) < ROLE_POWER["مطور"]:
            general, note = False, "\nملاحظة: الأمر العام لكل القروبات للمطورين بس، فبينحفظ لهذه المجموعة."
        pending_custom_command[(chat_id, uid)] = ("old", "", time.monotonic() + 300, general)
        await m.reply("أرسل الأمر القديم الذي تريد إنشاء اسم بديل له." + (" 🌐 (عام لكل القروبات)" if general else "") + note)
        return

    if m.chat.type == "private" and text.startswith(("ضع تفاعل", "مسح تفاعل", "التفاعلات")):
        text = "." + text                     # بالخاص ما تنضاف النقطة تلقائي
    if text == ".التفاعلات" or text.startswith(".مسح تفاعل"):
        await _manage_word_reactions(m, text)
        return
    if text.startswith(".ضع تفاعل "):
        if not m.from_user or not await _can_manage_word_reactions(m.bot, chat_id, uid):
            await m.reply("إعداد تفاعلات الكلمات لصاحب المجموعة والمطورين فقط.")
            return
        keyword = after(text, ".ضع تفاعل").strip()
        mode = keyword.split(maxsplit=1)
        general = bool(mode and mode[0].casefold() == "عام")
        if general:
            keyword = mode[1] if len(mode) > 1 else ""
        keyword = keyword.lstrip("#").strip()
        if not keyword or len(keyword) > 50:
            await m.reply("الصيغة: ضع تفاعل #الكلمة أو ضع تفاعل عام #الكلمة")
            return
        if m.chat.type == "private":
            general = True                     # بالخاص دايم عام لكل القروبات
        pending_word_reaction[(chat_id, uid)] = (keyword, time.monotonic() + 300, general)
        await m.reply(f"أرسل الإيموجي المتاح الذي تريد وضعه كتفاعل للكلمة «{html.escape(keyword)}».")
        return

    if PROMOTE_ADMINS_PATTERN.fullmatch(text):
        await promote_admins(m)              # R64: «رفع المشرفين» ← كلهم «مالك اساسي»
        return

    if text.startswith((".رفع ", ".تنزيل ")):
        if not await is_feature_enabled(chat_id, "role_promotion"):
            await m.reply("ميزة رفع/تنزيل الرتب متوقفة لهذه المجموعة.")
            return
        if not await require_admin(m):
            return
        target = await target_reply(m)
        if not target:
            await m.reply(
                "ما لقيت صاحب اليوزر ذا 🤷‍♀️ تأكد إن اليوزر صحيح، أو رد على رسالة العضو، أو اكتب آيديه بعد الأمر."
            )
            return
        raising = text.startswith(".رفع ")
        role_name = strip_target_reference(
            after(text, ".رفع " if raising else ".تنزيل "), target
        )
        if role_name.endswith(" بالرد"):
            role_name = role_name[:-len(" بالرد")].strip()
        role_name = {
            "أساسي": "اساسي",
            "مالك أساسي": "مالك اساسي",
            "أدمن": "ادمن",
            "اسثناء": "استثناء",
        }.get(role_name, role_name)
        if role_name == EXEMPTION_NAME:
            await _change_exemption(m, target, raising)
            return
        if role_name not in ROLE_POWER or role_name == "مالك المجموعة":
            await m.reply("الرتبة غير معروفة. الرتب المتاحة: " + "، ".join(r for r in ROLE_NAMES if r != "مالك المجموعة"))
            return
        actor_power = await power(m.bot, chat_id, uid)
        actor_is_creator = await is_group_creator(m.bot, chat_id, uid)
        bot_owner = uid in OWNER_IDS          # مالك البوت: يرفع/ينزّل أي أحد بأي رتبة — حتى نفسه
        if role_name == "اساسي" and bot_owner:
            actor_is_creator = True        # مالك البوت يرفع/ينزّل «اساسي» بأي قروب (مثل مالك القروب)
        target_roles = await member_roles(chat_id, target.id)
        target_is_basic = any(name in ("اساسي", "أساسي") for name in target_roles)
        # الرتب تتجمع (الرفع ما ينزّل أحد، والتنزيل يشيل رتبة وحدة بس) ← المهم إن الرتبة نفسها أقل من رتبتك.
        # مثال: الأساسي يقدر يرفع المطور «مالك اساسي» (تنضاف له وتبقى رتبته الأعلى).
        # التنزيل: لازم رتبتك أعلى من العضو نفسه (ما أحد ينزّل اللي فوقه)
        target_power = 0 if raising else await power(m.bot, chat_id, target.id)
        if not bot_owner and not can_change_group_role(
            actor_power, target_power, role_name,
            actor_is_group_creator=actor_is_creator,
            target_is_basic=target_is_basic,
        ):
            await m.reply("لا يمكنك تعديل رتبة مساوية لرتبتك أو أعلى منها.")
            return
        if role_name == "اساسي":
            if not actor_is_creator:
                await m.reply("تعيين رتبة أساسي محصور بمالك المجموعة الأصلي.")
                return
            count_row = await one(f"SELECT COUNT(DISTINCT user_id) FROM {ALL_ROLE_ROWS} WHERE chat_id=? "
                                  "AND role IN ('اساسي','أساسي')", (chat_id,))
            if raising and not bot_owner and not target_is_basic and count_row[0] >= 2:
                await m.reply("لا يمكن تعيين رتبة أساسي لأكثر من شخصين في المجموعة.")
                return
        if raising:
            added, others = await add_member_role(chat_id, target.id, role_name)
            clear_developer_cache(target.id)
            if not added:
                await m.reply(f"العضو عنده رتبة <b>{html.escape(role_name)}</b> أصلاً.")
                return
            await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)", (chat_id,uid,"رفع رتبة " + role_name,target.id))
            await notify_group_event(m.bot, m.chat, m.from_user, target, "رفع رتبة داخل زينا", f"الرتبة الجديدة: {role_name}")
            kept = f"\nورتبته السابقة محفوظة: {html.escape('، '.join(others))}" if others else ""
            await m.reply(f"تم تعيين رتبة <b>{html.escape(role_name)}</b> للعضو.{kept}")
        else:
            current_roles = await member_roles(chat_id, target.id)
            if role_name in GROUP_DEVELOPER_ROLES:
                # رتبة المطور عامة لكل القروبات ← تنزيلها من أي قروب يشيلها من الكل (والرتب الثانية تبقى)
                removed = await remove_role_everywhere(target.id, role_name)
                clear_developer_cache(target.id)
                if not removed:
                    await m.reply(f"العضو ما عنده رتبة {html.escape(role_name)}.")
                    return
                await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)", (chat_id,uid,"تنزيل رتبة " + role_name,target.id))
                await notify_group_event(m.bot, m.chat, m.from_user, target, "تنزيل رتبة داخل زينا", f"الرتبة التي أزيلت: {role_name}")
                await m.reply(f"تمت إزالة رتبة {html.escape(role_name)} عن العضو من كل القروبات.")
                return
            if not current_roles:
                await m.reply("هذا العضو لا يملك رتبة مخصصة من زينا.")
                return
            if role_name not in current_roles:
                await m.reply(f"رتب العضو الحالية: {html.escape('، '.join(current_roles))} — وما فيها {html.escape(role_name)}.")
                return
            await remove_member_role(chat_id, target.id, role_name)
            await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)", (chat_id,uid,"تنزيل رتبة " + role_name,target.id))
            await notify_group_event(m.bot, m.chat, m.from_user, target, "تنزيل رتبة داخل زينا", f"الرتبة التي أزيلت: {role_name}")
            left = [name for name in current_roles if name != role_name]
            rest = f"\nوباقي له: {html.escape('، '.join(left))}" if left else ""
            await m.reply(f"تمت إزالة الرتبة المحددة عن العضو.{rest}")
        return

    if text in {".المحظورين", ".قائمة المحظورين"}:
        if not await require_moderation_role(m, "المحظورين"):
            return
        banned = await all_rows(
            "SELECT user_id,name FROM group_bans WHERE chat_id=? ORDER BY created_at DESC LIMIT 100",
            (chat_id,),
        )
        if not banned:
            await m.reply("ما فيه أحد محظور بزينا في القروب ذا.")
            return
        lines = [f"🚫 <b>قائمة المحظورين</b> ({len(banned)})"]
        lines.extend(
            f"{index}. <a href=\"tg://user?id={banned_id}\">{html.escape(name or str(banned_id))}</a>"
            for index, (banned_id, name) in enumerate(banned, 1)
        )
        await m.reply("\n".join(lines))
        return

    actions = {".حظر":"ban", ".فك حظر":"unban", ".طرد":"kick",
               ".كتم":"mute", ".فك كتم":"unmute", ".تحذير":"warn",
               ".مسح":"delete", ".تثبيت":"pin"}
    for prefix, action in actions.items():
        if text == prefix or text.startswith(prefix+" "):
            if action == "kick" and not await is_feature_enabled(chat_id, "kick_commands"):
                await m.reply("أوامر الطرد متوقفة لهذه المجموعة.")
                return
            if action in MODERATION_ROLE_COMMANDS:
                if not await require_moderation_role(m, prefix.lstrip(".")):
                    return
            elif not await require_moderator(m):
                return
            target = await target_reply(m)
            if action in ("delete", "pin"):
                if not m.reply_to_message:
                    await m.reply("استخدم الأمر بالرد على الرسالة.")
                    return
                try:
                    if action == "delete":
                        await m.reply_to_message.delete()
                        await m.delete()
                        await notify_group_event(m.bot, m.chat, m.from_user, m.reply_to_message.from_user, "حذف رسالة")
                    else:
                        await m.reply_to_message.pin()
                        await m.delete()
                        await notify_group_event(m.bot, m.chat, m.from_user, m.reply_to_message.from_user, "تثبيت رسالة")
                except TelegramAPIError as error:
                    await m.reply("تعذر تنفيذ الإجراء. تحقق من صلاحيات زينا.")
                    logger.warning("Telegram message action failed: %s", error)
                return
            if not target:
                await m.reply(
                    "ما لقيت صاحب اليوزر ذا 🤷‍♀️ تأكد إن اليوزر صحيح، أو رد على رسالة العضو، أو اكتب آيديه بعد الأمر."
                )
                return
            target_role = await get_role(chat_id, target.id)
            if target_role and action in {"ban", "kick", "mute"}:
                await m.reply(
                    f"لا يمكن حظر أو طرد أو كتم صاحب رتبة زينا ({html.escape(target_role)})."
                )
                return
            actor_power = await power(m.bot, chat_id, uid)
            target_power = await power(m.bot, chat_id, target.id)
            if target.id == uid or actor_power <= target_power:
                await m.reply("لا يمكنك تنفيذ هذا الإجراء على نفسك أو على عضو رتبته مساوية لرتبتك أو أعلى.")
                return
            try:
                if action == "ban":
                    # يشتغل حتى لو العضو مو داخل القروب ← تيليجرام يحطه بقائمة المحظورين وما يقدر يدخل
                    await m.bot.ban_chat_member(chat_id, target.id)
                    await execute(
                        "DELETE FROM mute_permission_snapshots WHERE chat_id=? AND user_id=?",
                        (chat_id, target.id),
                    )
                    await _remember_ban(chat_id, target, uid)
                elif action == "unban":
                    await m.bot.unban_chat_member(chat_id, target.id, only_if_banned=True)
                    await execute("DELETE FROM group_bans WHERE chat_id=? AND user_id=?", (chat_id, target.id))
                    # A restored member starts a fresh warning cycle.
                    await execute("DELETE FROM warns WHERE chat_id=? AND user_id=?", (chat_id, target.id))
                    await execute(
                        "DELETE FROM mute_permission_snapshots WHERE chat_id=? AND user_id=?",
                        (chat_id, target.id),
                    )
                elif action == "kick":
                    await m.bot.ban_chat_member(chat_id, target.id)
                    await m.bot.unban_chat_member(chat_id, target.id, only_if_banned=True)
                    await execute(
                        "DELETE FROM mute_permission_snapshots WHERE chat_id=? AND user_id=?",
                        (chat_id, target.id),
                    )
                elif action == "mute":
                    snapshot_created = await save_mute_permission_snapshot(
                        m.bot, chat_id, target.id
                    )
                    try:
                        await m.bot.restrict_chat_member(chat_id, target.id, permissions={
                            "can_send_messages":False, "can_send_audios":False,
                            "can_send_documents":False, "can_send_photos":False,
                            "can_send_videos":False, "can_send_video_notes":False,
                            "can_send_voice_notes":False, "can_send_polls":False,
                            "can_send_other_messages":False, "can_add_web_page_previews":False})
                    except Exception:
                        if snapshot_created:
                            try:
                                await execute(
                                    "DELETE FROM mute_permission_snapshots WHERE chat_id=? AND user_id=?",
                                    (chat_id, target.id),
                                )
                            except Exception:
                                logger.exception("Could not discard failed mute snapshot for %s", target.id)
                        raise
                elif action == "unmute":
                    await restore_mute_permissions(m.bot, chat_id, target.id)
                elif action == "warn":
                    await execute("INSERT INTO warns(chat_id,user_id,count) VALUES(?,?,1) ON CONFLICT(chat_id,user_id) DO UPDATE SET count=count+1", (chat_id,target.id))
                    count = (await one("SELECT count FROM warns WHERE chat_id=? AND user_id=?", (chat_id,target.id)))[0]
                    warning_note = ""
                    if count >= 3 and target_role:
                        warning_note = "\nتجاوز الحظر التلقائي لأن للعضو رتبة زينا."
                    await m.reply(
                        f"⚠️ تم تحذير {html.escape(target.full_name)}. التحذيرات: {count}/3{warning_note}"
                    )
                    if count >= 3 and not target_role:
                        await m.bot.ban_chat_member(chat_id, target.id)
                        await _remember_ban(chat_id, target, uid)
                        # Clear only after Telegram confirms the automatic ban.
                        # If the API call fails, retain the count so the next
                        # warning attempt can retry the ban instead of losing it.
                        await execute("DELETE FROM warns WHERE chat_id=? AND user_id=?", (chat_id, target.id))
                        await execute(
                            "DELETE FROM mute_permission_snapshots WHERE chat_id=? AND user_id=?",
                            (chat_id, target.id),
                        )
                await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)", (chat_id,uid,action,target.id))
                action_names = {
                    "ban": "حظر عضو", "unban": "رفع حظر عضو", "kick": "طرد عضو",
                    "mute": "كتم عضو", "unmute": "رفع كتم عضو", "warn": "تحذير عضو",
                }
                await notify_group_event(m.bot, m.chat, m.from_user, target, action_names.get(action, action))
                if action != "warn":
                    await m.reply("تم تنفيذ الأمر بنجاح.")
            except TelegramAPIError as e:
                error_text = str(e).upper()
                if action in {"mute", "unmute"} and ("PARTICIPANT" in error_text or "USER NOT FOUND" in error_text
                                                     or "MEMBER NOT FOUND" in error_text):
                    await m.reply("العضو مو داخل القروب، والكتم يحتاجه يكون داخل. تقدر تحظره (حظر) وينضاف لقائمة المحظورين.")
                else:
                    await m.reply("تعذر تنفيذ الأمر. تأكد أن زينا مشرف ولديه الصلاحية المطلوبة.")
                logger.warning("Telegram moderation error: %s", e)
            return

    if text in WELCOME_TOGGLES:
        # «تفعيل/تعطيل الترحيب»: نفس إعداد «ترحيب تشغيل/ايقاف» (يشمل ترحيب القناة بالمشتركين الجدد)
        if not await require_admin(m):
            return
        enabled = WELCOME_TOGGLES[text]
        await ensure_group(chat_id)
        await execute("UPDATE groups_cfg SET welcome=? WHERE chat_id=?", (enabled, chat_id))
        await m.reply("✅ تم تفعيل الترحيب" if enabled else "⛔ تم تعطيل الترحيب")
        return

    toggles = (".ترحيب ", ".منع الروابط ", ".منع التكرار ")
    if text.startswith(toggles):
        if not await require_admin(m):
            return
        if text not in (
            ".ترحيب تشغيل", ".ترحيب ايقاف",
            ".منع الروابط تشغيل", ".منع الروابط ايقاف",
            ".منع التكرار تشغيل", ".منع التكرار ايقاف",
        ):
            await m.reply("الصيغة غير صحيحة. استخدم تشغيل أو ايقاف.")
            return
        enabled = int(text.endswith("تشغيل"))
        col = "welcome" if text.startswith(".ترحيب ") else ("anti_links" if text.startswith(".منع الروابط ") else "antiflood")
        await execute(f"UPDATE groups_cfg SET {col}=? WHERE chat_id=?", (enabled,chat_id))
        await m.reply("تم تحديث الإعدادات.")
        return

    if text.startswith(".اضف قوانين "):
        if not await require_admin(m):
            return
        await execute("UPDATE groups_cfg SET rules=? WHERE chat_id=?", (after(text, ".اضف قوانين "),chat_id))
        await m.reply("تم حفظ القوانين.")
        return
    if text == ".قوانين":
        row = await one("SELECT rules FROM groups_cfg WHERE chat_id=?", (chat_id,))
        await m.reply("📜 <b>قوانين المجموعة</b>\n"+html.escape(row[0] if row else "لا توجد قوانين."))
        return
    if text == ".نقاطي":
        row = await one("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (uid,))
        await m.reply(f"⭐ نقاطك العالمية: {row[0] if row else 0}")
        return
    if text == ".المتصدرين":
        rows = await all_rows("SELECT user_id,points FROM points WHERE chat_id=0 ORDER BY points DESC,user_id LIMIT 10")
        names = await linked_member_names([user_id for user_id, _points in rows])
        lines = ["🏆 <b>المتصدرون عالمياً</b>"] + [f"{i}. {names[user]} — {pts} نقطة" for i,(user,pts) in enumerate(rows,1)]
        await m.reply("\n".join(lines))
        return
    if text.startswith(".اضف رد "):
        if not await require_owner_basic(m):
            return
        payload = after(text, ".اضف رد ")
        if "=" not in payload:
            await m.reply("الصيغة: .اضف رد الكلمة = الرد")
            return
        key, answer = [x.strip() for x in payload.split("=",1)]
        if not key or not answer:
            await m.reply("اكتب الكلمة والرد.")
            return
        await execute("INSERT INTO filters(chat_id,keyword,answer,content_type) VALUES(?,?,?,'text') ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,content_type='text',media_file_id=NULL,caption=''", (chat_id,key.lower(),answer))
        await m.reply("تم حفظ الرد.")
        return
    if text.startswith(".حذف رد "):
        if not await require_owner_basic(m):
            return
        await execute("DELETE FROM filters WHERE chat_id=? AND keyword=?", (chat_id,after(text, ".حذف رد ").lower()))
        await m.reply("تم حذف الرد إن كان موجوداً.")
        return
    if not text.startswith("."):
        if await is_feature_enabled(chat_id, "responses_enabled"):
            markdown_row = await one(
                "SELECT answer FROM markdown_replies WHERE chat_id=? AND keyword=?",
                (chat_id, text.casefold()),
            )
            if markdown_row:
                rendered = await render_reply_template(
                    m.bot, chat_id, m.from_user, markdown_row[0], markdown=True
                )
                await m.reply(rendered)
                return
            row = await one(
                # The group's own reply wins over an all-groups (chat_id=0) reply.
                "SELECT answer,content_type,media_file_id,caption FROM filters "
                "WHERE chat_id IN (?,0) AND keyword=? ORDER BY chat_id=0 LIMIT 1",
                (chat_id, text.lower()),
            )
            if row:
                await _send_filter_response(m, row)
                return
            special_rows = await all_rows(
                "SELECT keyword,answer,responses_per_trigger FROM special_replies "
                "WHERE chat_id IN (?,0) ORDER BY chat_id=0, LENGTH(keyword) DESC",
                (chat_id,),
            )
            for keyword, answer, response_count in special_rows:
                if keyword and _special_trigger_match(keyword, text):
                    try:
                        payload = json.loads(answer)
                    except (TypeError, ValueError):
                        payload = None
                    if isinstance(payload, dict) and isinstance(payload.get("__zeena_special_v1"), list):
                        items = payload["__zeena_special_v1"]
                    else:
                        items = [{"content_type": "text", "answer": answer, "media_file_id": None, "caption": ""}]
                    if not items:
                        return
                    count = max(1, min(int(response_count or 1), len(items)))
                    selected = random.sample(items, count)
                    for item in selected:
                        if item.get("content_type") == "text":
                            rendered = await render_reply_template(
                                m.bot, chat_id, m.from_user, item.get("answer", "")
                            )
                            await m.reply(rendered)
                        else:
                            await _send_filter_response(m, (
                                item.get("answer", ""), item.get("content_type"),
                                item.get("media_file_id"), item.get("caption", ""),
                            ))
                    return

        if (
            m.chat.type in {"group", "supergroup"}
            and await is_feature_enabled(chat_id, "group_replies")
        ):
            from zina.extra import answer_general_ai

            await answer_general_ai(m, text)

@router.my_chat_member()
async def bot_added(event: ChatMemberUpdated, bot: Bot):
    try:                                                   # R62: «إحصائيات زينا» (القروبات/الحاظرين)
        from zina.bot_stats import on_my_status

        on_my_status(event)
    except Exception:  # noqa: BLE001
        logger.debug("bot stats status", exc_info=True)
    if event.new_chat_member.status in ("administrator","member"):
        await ensure_group(event.chat.id)
    elif event.chat.type != "private" and str(getattr(event.new_chat_member.status, "value",
                                                      event.new_chat_member.status)) in ("left", "kicked"):
        from zina.social.control import spawn_zeena_gone      # زينا طلعت/انطردت ← نايا تطلع بعد

        spawn_zeena_gone(event.chat.id)
    # تنبيه خاص المالك: إضافة/إزالة/حظر زينا، أو حظرها في الخاص
    from zina.owner_notify import notify_owner_membership

    try:
        await notify_owner_membership(event, bot)
    except Exception:  # noqa: BLE001 — التنبيه ما يكسر تسجيل القروب
        logger.exception("owner membership notice failed for %s", event.chat.id)
