"""⛔ منع زينا من قروبات/قنوات + منع أعضاء من استخدام زينا — لمطور البوت الأساسي (OWNER_IDS) بس. (الجولة 35)

1) «منع زينا» + رابط القروب/القناة (أو يوزرها أو آيديها، أو الأمر لحاله داخل القروب):
   كل ما أحد يضيف زينا هناك ← ترسل «اسفة🌹 تم منعي …» بالقروب وبخاص اللي أضافها، وتغادر.
   لو زينا داخل القروب الحين تغادر على طول. «الغاء منع زينا» + الرابط، و«القروبات الممنوعة» القائمة.
2) «منع من البوت» بالرد أو اليوزر أو الآيدي ← زينا ما تنفذ له أي شي بأي قروب (أوامر، ميوزك، نايا، أزرار)
   بدون كتم ولا حظر — يقدر يسولف عادي، والحماية تشتغل عليه عادي. «الغاء منع من البوت»، و«الممنوعين من البوت».
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message, User

from zina.config import OWNER_IDS
from zina.db import all_rows, execute, one

router = Router(name="developer_blocks")
logger = logging.getLogger(__name__)

OWNER_ONLY = "⛔ هذا الأمر لمطور البوت الأساسي بس."
CHAT_BAN_RE = re.compile(r"^\.?منع\s+زينا(?:\s+(\S+))?\s*$")
CHAT_UNBAN_RE = re.compile(r"^\.?(?:الغاء|إلغاء|فك|حذف)\s+منع\s+زينا(?:\s+(\S+))?\s*$")
CHAT_LIST_RE = re.compile(r"^\.?(?:القروبات الممنوعة|قائمة القروبات الممنوعة|الممنوعة من زينا)$")
USER_BAN_RE = re.compile(r"^\.?منع\s+من\s+(?:البوت|زينا)(?:\s+.*)?$", re.DOTALL)
USER_UNBAN_RE = re.compile(r"^\.?(?:الغاء|إلغاء|فك|حذف)\s+منع\s+من\s+(?:البوت|زينا)(?:\s+.*)?$", re.DOTALL)
USER_LIST_RE = re.compile(r"^\.?(?:الممنوعين من البوت|الممنوعين من زينا|قائمة الممنوعين من البوت)$")
_PUBLIC_LINK = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,31})/?$")
_PRIVATE_LINK = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/(?:\+|joinchat/)[\w-]+/?$")
_USERNAME = re.compile(r"^@([A-Za-z][A-Za-z0-9_]{3,31})$")
_CHAT_ID = re.compile(r"^-?\d{6,20}$")
_INVITE_HASH = re.compile(r"(?:\+|joinchat/)([\w-]+)")
_USER_ID = re.compile(r"(?<![\d-])([1-9]\d{4,19})(?!\d)")
WARN_EVERY = 30 * 60                       # تنبيه الممنوع مرة كل نص ساعة بالقروب
_BLOCKED: set[int] | None = None
_REFS: set[str] | None = None              # يوزرات/روابط قروبات ممنوعة زينا مو فيها — تتحول لآيدي أول ما تنضاف
IGNORED: set[int] = set()                  # متزامن: يستخدمه مسار نايا بالمكالمات
_IGNORED_LOADED = False
_WARNED: dict[tuple[int, int], float] = {}
_LEAVING: set[int] = set()


def is_owner(user) -> bool:
    return bool(user) and user.id in OWNER_IDS


async def blocked_chats() -> set[int]:
    global _BLOCKED
    if _BLOCKED is None:
        try:
            _BLOCKED = {int(r[0]) for r in await all_rows("SELECT chat_id FROM zeena_blocked_chats")}
        except Exception:  # noqa: BLE001 — مشكلة بالقاعدة ما توقف البوت
            logger.exception("ما قدرت أقرا القروبات الممنوعة")
            return set()
    return _BLOCKED


async def ignored_users() -> set[int]:
    global _IGNORED_LOADED
    if not _IGNORED_LOADED:
        try:
            IGNORED.clear()
            IGNORED.update(int(r[0]) for r in await all_rows("SELECT user_id FROM zeena_ignored_users"))
            _IGNORED_LOADED = True
        except Exception:  # noqa: BLE001
            logger.exception("ما قدرت أقرا الممنوعين من البوت")
    return IGNORED


def is_ignored(user_id: int) -> bool:
    return bool(user_id) and user_id in IGNORED and user_id not in OWNER_IDS


async def blocked_refs() -> set[str]:
    global _REFS
    if _REFS is None:
        try:
            _REFS = {str(r[0]) for r in await all_rows("SELECT ref FROM zeena_blocked_refs")}
        except Exception:  # noqa: BLE001
            logger.exception("ما قدرت أقرا روابط القروبات الممنوعة")
            return set()
    return _REFS


def _ref_of(raw: str) -> str:
    """«@User» / t.me/User ← «user». رابط خاص ← «+hash» (حساس للحروف)."""
    raw = (raw or "").strip()
    match = _USERNAME.match(raw) or _PUBLIC_LINK.match(raw)
    if match:
        return match.group(1).lower()
    match = _INVITE_HASH.search(raw) if _PRIVATE_LINK.match(raw) else None
    return "+" + match.group(1) if match else ""


def _parse_chat_id(raw: str) -> int:
    """-1001234567890 كما هو. لو انكتب بدون السالب نرجعه آيدي قروب صحيح."""
    if raw.startswith("-"):
        return int(raw)
    return -int(raw) if raw.startswith("100") and len(raw) >= 13 else int("-100" + raw)


async def match_ref(bot, chat) -> bool:
    """قروب/قناة جديدة: يوزرها أو رابطها في قائمة الممنوعة؟ ← نحفظ آيديها (لو غيروا الرابط تظل ممنوعة)."""
    refs = await blocked_refs()
    if not refs or chat is None:
        return False
    found = [u.lower() for u in [getattr(chat, "username", None), *(getattr(chat, "active_usernames", None) or [])]
             if isinstance(u, str) and u.lower() in refs]
    if not found and any(r.startswith("+") for r in refs):
        try:
            full = await bot.get_chat(chat.id)
            link = getattr(full, "invite_link", None)
            match = _INVITE_HASH.search(link) if isinstance(link, str) else None
            if match and "+" + match.group(1) in refs:
                found = ["+" + match.group(1)]
        except Exception:  # noqa: BLE001
            pass
    if not found:
        return False
    row = await one("SELECT title,by_user FROM zeena_blocked_refs WHERE ref=?", (found[0],))
    await execute("INSERT INTO zeena_blocked_chats(chat_id,username,title,by_user) VALUES(?,?,?,?) "
                  "ON CONFLICT(chat_id) DO NOTHING",
                  (chat.id, getattr(chat, "username", None) or "", getattr(chat, "title", None) or (row[0] if row else ""),
                   row[1] if row else None))
    (await blocked_chats()).add(chat.id)
    logger.info("⛔ القروب الممنوع %s انحفظ بالآيدي %s", found[0], chat.id)
    return True


def reset_cache() -> None:
    global _BLOCKED, _IGNORED_LOADED, _REFS
    _REFS = None
    _BLOCKED = None
    _IGNORED_LOADED = False
    IGNORED.clear()
    _WARNED.clear()
    _LEAVING.clear()


async def owner_link(bot, owner_id: int | None = None) -> str:
    """اسم مطور البوت الأساسي (اللي منع) برابط يفتح ملفه الشخصي — مو «تغير يوزر المطور»."""
    owner_id = owner_id if owner_id in OWNER_IDS else (min(OWNER_IDS) if OWNER_IDS else 0)
    name, username = "", ""
    try:
        chat = await bot.get_chat(owner_id)
        name = getattr(chat, "full_name", None) or getattr(chat, "first_name", None) or ""
        username = getattr(chat, "username", None) or ""
    except Exception:  # noqa: BLE001
        logger.debug("owner profile unavailable", exc_info=True)
    url = f"https://t.me/{username}" if username else f"tg://user?id={owner_id}"
    return f'<a href="{url}">{html.escape(name or (("@" + username) if username else "المطور"))}</a>'


async def _blocked_by(table: str, key: str, value: int) -> int | None:
    try:
        row = await one(f"SELECT by_user FROM {table} WHERE {key}=?", (value,))
    except Exception:  # noqa: BLE001
        return None
    return int(row[0]) if row and row[0] else None


def _is_channel(chat) -> bool:
    kind = getattr(chat, "type", None)
    return str(getattr(kind, "value", kind) or "") == "channel"


async def apology_text(bot, chat_id: int = 0, chat=None) -> str:
    """«لهذه القناة» أو «لهذه المجموعة» حسب نوعها (مو الاثنين)."""
    owner = await owner_link(bot, await _blocked_by("zeena_blocked_chats", "chat_id", chat_id))
    place = "القناة" if _is_channel(chat) else "المجموعة"
    return (f"اسفة🌹 تم منعي من الانضمام لهذه {place} من قبل المطور الاساسي {owner}\n"
            "راسل المطور لحل المشكلة")


async def _chat_info(bot, chat_id: int, chat=None):
    """بيانات القروب/القناة (قبل ما تغادر — بعدها تلجرام ما يعطيها)."""
    if chat is not None and getattr(chat, "type", None):
        return chat
    try:
        found = await bot.get_chat(chat_id)
        if getattr(found, "type", None):
            return found
    except Exception:  # noqa: BLE001
        pass
    return chat


async def _notify_left(bot, chat_id: int, chat, adder) -> None:
    """خاص المطور + قروب/قناة المطورين: زينا غادرت الممنوع حسب أمره."""
    from zina.owner_notify import _dm_owners, _person

    place = "القناة" if _is_channel(chat) else "المجموعة"
    title = html.escape(getattr(chat, "title", None) or "بدون اسم")
    username = getattr(chat, "username", None)
    if not username:                               # انمنعت بيوزرها قبل ما تنضاف
        row = await one("SELECT username,title FROM zeena_blocked_chats WHERE chat_id=?", (chat_id,))
        username = (row[0] if row and row[0] else None)
        if title == "بدون اسم" and row and row[1]:
            title = html.escape(row[1])
    lines = [f"🚪 <b>زينا غادرت {place} الممنوعة</b> (حسب أمرك «منع زينا»)",
             f"النوع: {'قناة' if place == 'القناة' else 'مجموعة'}",
             f"الاسم: <b>{title}</b>",
             f"الآيدي: <code>{chat_id}</code>"]
    if username:
        lines.append(f"الرابط: https://t.me/{html.escape(username)}")
    if adder and not getattr(adder, "is_bot", False):
        lines.append(f"اللي أضافها: {_person(adder)}")
    lines.append(f"للإلغاء: <code>الغاء منع زينا {chat_id}</code>")
    try:
        await _dm_owners(bot, "\n".join(lines))
    except Exception:  # noqa: BLE001 — التنبيه ما يوقف المغادرة
        logger.exception("تنبيه مغادرة القروب الممنوع ما وصل %s", chat_id)


async def ignored_text(bot, user) -> str:
    from zina.member_names import member_link

    name = member_link(user.id, getattr(user, "full_name", None) or getattr(user, "first_name", None))
    owner = await owner_link(bot, await _blocked_by("zeena_ignored_users", "user_id", user.id))
    return (f"🚫 {name} تم منعك من استخدام زينا (الأوامر والميوزك ونايا) من قبل المطور الاساسي {owner}\n"
            "راسل المطور لحل المشكلة")


async def leave_blocked_chat(bot, chat_id: int, adder=None, chat=None) -> None:
    """ترسل الاعتذار بالقروب وبخاص اللي أضافها، وتغادر، وتبلغ المطور (خاصه + قروب المطورين)."""
    if chat_id in _LEAVING:
        return
    _LEAVING.add(chat_id)
    try:
        chat = await _chat_info(bot, chat_id, chat)
        text = await apology_text(bot, chat_id, chat)
        try:
            await bot.send_message(chat_id, text)
        except TelegramAPIError:
            pass                                  # قناة ما تقدر تنشر فيها، أو ما عندها صلاحية الكتابة
        if adder and not getattr(adder, "is_bot", False) and adder.id not in OWNER_IDS:
            try:
                await bot.send_message(adder.id, text)
            except TelegramAPIError:
                pass                              # ما بدأ محادثة مع البوت
        try:
            await bot.leave_chat(chat_id)
        except TelegramAPIError:
            logger.info("ما قدرت أغادر القروب الممنوع %s", chat_id)
        logger.info("⛔ زينا غادرت القروب/القناة الممنوعة %s", chat_id)
        await _notify_left(bot, chat_id, chat, adder)
        try:
            from zina.social.control import zeena_gone        # نايا تطلع بعد

            await zeena_gone(chat_id)
        except Exception:  # noqa: BLE001
            logger.debug("naya leave", exc_info=True)
    finally:
        _LEAVING.discard(chat_id)                 # يمنع التكرار بنفس اللحظة بس — لو رجعوا أضافوها تغادر مرة ثانية


# ═══════════════════════════ منع زينا من قروب/قناة ═══════════════════════════
async def _resolve_chat(message: Message, raw: str | None):
    """(آيدي، اسم، يوزر) أو (None، سبب)."""
    raw = (raw or "").strip()
    if not raw:
        if message.chat.type in ("group", "supergroup", "channel"):
            return message.chat.id, message.chat.title or "", message.chat.username or ""
        return None, "اكتب رابط القروب أو القناة: <code>منع زينا https://t.me/username</code> (أو يوزرها أو آيديها -100…)"
    if _CHAT_ID.match(raw):
        target: int | str = _parse_chat_id(raw)
    elif _USERNAME.match(raw):
        target = raw
    elif _PUBLIC_LINK.match(raw):
        target = "@" + _PUBLIC_LINK.match(raw).group(1)
    elif _PRIVATE_LINK.match(raw):
        return await _resolve_private_link(raw) or ("ref", _ref_of(raw), "")
    else:
        return None, "ما فهمت الرابط. أرسل رابط مثل https://t.me/username أو @username أو آيدي -100…"
    try:
        chat = await message.bot.get_chat(target)
        if getattr(chat, "id", None):
            return chat.id, getattr(chat, "title", None) or getattr(chat, "full_name", None) or "", \
                getattr(chat, "username", None) or ""
    except TelegramAPIError:
        pass
    if isinstance(target, int):
        return target, "", ""                      # زينا مو فيه: نحفظ الآيدي وتنمنع أول ما تنضاف
    return await _resolve_private_link(target) or ("ref", _ref_of(target), "")  # يوزر: نحاول بالمساعد، وإلا نحفظه


async def _resolve_private_link(link: str):
    """حسابات المستخدم (المساعد/نايا) تحل اليوزر العام حتى لو زينا مو فيه، والرابط الخاص لو هم داخله."""
    try:
        from zina.member_targets import _user_accounts
    except Exception:  # noqa: BLE001
        return None
    for client in _user_accounts():
        try:
            chat = await asyncio.wait_for(client.get_chat(link), 10)
        except Exception:  # noqa: BLE001
            continue
        chat_id = getattr(chat, "id", None)
        if chat_id:
            return int(chat_id), getattr(chat, "title", "") or "", getattr(chat, "username", "") or ""
    return None


def _chat_label(chat_id: int, title: str, username: str) -> str:
    name = html.escape(title or "قروب/قناة")
    if username:
        name = f'<a href="https://t.me/{username}">{name}</a>'
    return f"{name} — <code>{chat_id}</code>"


@router.message(F.text.regexp(CHAT_BAN_RE), F.from_user.func(is_owner))
async def block_chat(message: Message):
    chat_id, title, *rest = await _resolve_chat(message, CHAT_BAN_RE.match(message.text.strip()).group(1))
    if chat_id is None:
        await message.reply(title)
        return
    if chat_id == "ref":
        await _block_ref(message, title)
        return
    username = rest[0] if rest else ""
    if username:                                   # تكفي الآيدي — بس نخلي اليوزر بعد لو تغير الآيدي (ترقية لسوبر قروب)
        await execute("INSERT INTO zeena_blocked_refs(ref,title,by_user) VALUES(?,?,?) ON CONFLICT(ref) DO NOTHING",
                      (username.lower(), title, message.from_user.id))
        (await blocked_refs()).add(username.lower())
    await execute("INSERT INTO zeena_blocked_chats(chat_id,username,title,by_user) VALUES(?,?,?,?) "
                  "ON CONFLICT(chat_id) DO UPDATE SET username=excluded.username,title=excluded.title,"
                  "by_user=excluded.by_user,at=CURRENT_TIMESTAMP", (chat_id, username, title, message.from_user.id))
    (await blocked_chats()).add(chat_id)
    await message.reply(f"⛔ تم منع زينا من: {_chat_label(chat_id, title, username)}\n"
                        "أي أحد يضيفها هناك تعتذر وتغادر. للإلغاء: <code>الغاء منع زينا</code> + الرابط.")
    await _leave_if_inside(message.bot, chat_id)


def _ref_label(ref: str) -> str:
    if ref.startswith("+"):
        return f"https://t.me/{html.escape(ref)}"
    return f'<a href="https://t.me/{ref}">@{ref}</a>'


async def _block_ref(message: Message, ref: str) -> None:
    """زينا مو بالقروب وتلجرام ما عطانا آيديه ← نحفظ اليوزر/الرابط، وأول ما أحد يضيفها نحفظ الآيدي وتغادر."""
    await execute("INSERT INTO zeena_blocked_refs(ref,title,by_user) VALUES(?,?,?) ON CONFLICT(ref) DO UPDATE SET "
                  "by_user=excluded.by_user,at=CURRENT_TIMESTAMP", (ref, "", message.from_user.id))
    (await blocked_refs()).add(ref)
    await message.reply(f"⛔ تم منع زينا من: {_ref_label(ref)}\n"
                        "زينا مو داخله الحين، وأول ما أحد يضيفها هناك تحفظ آيدي القروب (لو غيروا الرابط يظل ممنوع) "
                        "وتعتذر وتغادر.\nللإلغاء: <code>الغاء منع زينا</code> + الرابط.")


async def _leave_if_inside(bot, chat_id: int) -> None:
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id, me.id)
    except TelegramAPIError:
        return
    if str(getattr(member.status, "value", member.status)) in ("member", "administrator", "restricted"):
        await leave_blocked_chat(bot, chat_id)


@router.message(F.text.regexp(CHAT_UNBAN_RE), F.from_user.func(is_owner))
async def unblock_chat(message: Message):
    raw = CHAT_UNBAN_RE.match(message.text.strip()).group(1)
    ref = _ref_of(raw or "")
    removed = 0
    if ref:                                        # يوزر/رابط: نشيله، ونشيل الآيدي اللي انحفظ منه
        cur = await execute("DELETE FROM zeena_blocked_refs WHERE ref=?", (ref,))
        removed += getattr(cur, "rowcount", 0) or 0
        (await blocked_refs()).discard(ref)
        if not ref.startswith("+"):
            for (cid,) in await all_rows("SELECT chat_id FROM zeena_blocked_chats WHERE lower(username)=?", (ref,)):
                await execute("DELETE FROM zeena_blocked_chats WHERE chat_id=?", (cid,))
                (await blocked_chats()).discard(int(cid))
                removed += 1
    chat_id, title, *rest = await _resolve_chat(message, raw)
    if chat_id is None or chat_id == "ref":
        if removed:
            await message.reply(f"✅ تم الغاء منع زينا من: {_ref_label(ref)}\nيقدرون يضيفونها من جديد.")
        else:
            await message.reply(title if chat_id is None else "هذا القروب/القناة مو ممنوع أصلاً.")
        return
    cur = await execute("DELETE FROM zeena_blocked_chats WHERE chat_id=?", (chat_id,))
    (await blocked_chats()).discard(chat_id)
    if rest and rest[0]:
        await execute("DELETE FROM zeena_blocked_refs WHERE ref=?", (rest[0].lower(),))
        (await blocked_refs()).discard(rest[0].lower())
    if not (getattr(cur, "rowcount", 1) or removed):
        await message.reply("هذا القروب/القناة مو ممنوع أصلاً.")
        return
    await message.reply(f"✅ تم الغاء منع زينا من: {_chat_label(chat_id, title, rest[0] if rest else '')}\n"
                        "يقدرون يضيفونها من جديد.")


@router.message(F.text.regexp(CHAT_LIST_RE), F.from_user.func(is_owner))
async def list_blocked_chats(message: Message):
    rows = await all_rows("SELECT chat_id,title,username FROM zeena_blocked_chats ORDER BY at DESC LIMIT 100")
    known = {(u or "").lower() for _c, _t, u in rows}
    refs = [r for (r,) in await all_rows("SELECT ref FROM zeena_blocked_refs ORDER BY at DESC LIMIT 100") if r not in known]
    if not rows and not refs:
        await message.reply("ما فيه قروبات أو قنوات ممنوعة.")
        return
    lines = [f"⛔ <b>القروبات والقنوات الممنوعة</b> ({len(rows) + len(refs)})"]
    lines += [f"{i}. {_chat_label(int(cid), title or '', username or '')}" for i, (cid, title, username) in enumerate(rows, 1)]
    lines += [f"{i}. {_ref_label(ref)} — ⏳ ينحفظ آيديه أول ما تنضاف له" for i, ref in enumerate(refs, len(rows) + 1)]
    await message.reply("\n".join(lines))


# ═══════════════════════════ منع عضو من استخدام زينا ═══════════════════════════
async def _user_target(message: Message) -> User | None:
    from zina.member_targets import resolve_member_target, resolve_username_anywhere

    target = await resolve_member_target(message)
    if target:
        return target
    text = message.text or ""
    match = re.search(r"@([A-Za-z][A-Za-z0-9_]{3,31})", text)
    if match:
        return await resolve_username_anywhere(match.group(1))
    match = _USER_ID.search(text)
    if match:
        user_id = int(match.group(1))
        row = await one("SELECT display_name FROM user_group_directory WHERE user_id=? ORDER BY updated_at DESC LIMIT 1",
                        (user_id,))
        return User(id=user_id, is_bot=False, first_name=(row[0] if row and row[0] else "العضو"))
    return None


def _name(user) -> str:
    from zina.member_names import member_link

    return member_link(user.id, getattr(user, "full_name", None) or getattr(user, "first_name", None))


@router.message(F.text.regexp(USER_BAN_RE), F.from_user.func(is_owner))
async def ignore_user(message: Message):
    target = await _user_target(message)
    if not target:
        await message.reply("رد على رسالة العضو، أو اكتب <code>منع من البوت @اليوزر</code> أو آيديه.")
        return
    me = await message.bot.get_me()
    if target.id in OWNER_IDS or target.id == me.id:
        await message.reply("ما ينفع على هذا الشخص 🙂")
        return
    name = getattr(target, "full_name", None) or getattr(target, "first_name", None) or ""
    await execute("INSERT INTO zeena_ignored_users(user_id,name,by_user) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE "
                  "SET name=excluded.name,by_user=excluded.by_user,at=CURRENT_TIMESTAMP",
                  (target.id, name, message.from_user.id))
    (await ignored_users()).add(target.id)
    await message.reply(f"🚫 تم منع {_name(target)} من استخدام زينا بكل القروبات "
                        "(الأوامر والميوزك ونايا والأزرار) — بدون كتم ولا حظر.")


@router.message(F.text.regexp(USER_UNBAN_RE), F.from_user.func(is_owner))
async def unignore_user(message: Message):
    target = await _user_target(message)
    if not target:
        await message.reply("رد على رسالة العضو، أو اكتب <code>الغاء منع من البوت @اليوزر</code> أو آيديه.")
        return
    cur = await execute("DELETE FROM zeena_ignored_users WHERE user_id=?", (target.id,))
    (await ignored_users()).discard(target.id)
    if not getattr(cur, "rowcount", 1):
        await message.reply(f"{_name(target)} مو ممنوع أصلاً.")
        return
    await message.reply(f"✅ تم الغاء منع {_name(target)} — يقدر يستخدم زينا من جديد.")


@router.message(F.text.regexp(USER_LIST_RE), F.from_user.func(is_owner))
async def list_ignored(message: Message):
    rows = await all_rows("SELECT user_id,name FROM zeena_ignored_users ORDER BY at DESC LIMIT 100")
    if not rows:
        await message.reply("ما فيه أحد ممنوع من البوت.")
        return
    from zina.member_names import member_link

    lines = [f"🚫 <b>الممنوعين من البوت</b> ({len(rows)})"]
    lines += [f"{i}. {member_link(int(uid), name or 'عضو')} — <code>{uid}</code>" for i, (uid, name) in enumerate(rows, 1)]
    await message.reply("\n".join(lines))


# ═══════════════════════════ التطبيق ═══════════════════════════
def _looks_like_command(text: str) -> bool:
    """يكلّم البوت؟ (أمر معروف أو اسم البوت/نايا أو تشغيل) — عشان نعلمه إنه ممنوع."""
    from zina.command_locks import KNOWN_COMMANDS, normalize_command

    clean = normalize_command((text or "").lstrip(". "))
    if not clean:
        return False
    words = clean.split()
    if words[0] in ("شغل", "تشغيل", "يوت", "بحث", "زينا", "بوت", "نايا", "مفضلاتي"):
        return True
    known = _known_normalized(KNOWN_COMMANDS, normalize_command)
    return any(" ".join(words[:n]) in known for n in (3, 2, 1))


_KNOWN_CACHE: set[str] = set()


def _known_normalized(known, normalize) -> set[str]:
    if not _KNOWN_CACHE:
        _KNOWN_CACHE.update(normalize(command) for command in known)
    return _KNOWN_CACHE


class DeveloperBlocksMiddleware(BaseMiddleware):
    """قروب ممنوع ← تغادر. عضو ممنوع ← البوت ما ينفذ له شي (الحماية قبلها تكون اشتغلت عادي)."""

    async def __call__(self, handler, event, data):
        bot = data.get("bot") or getattr(event, "bot", None)
        if isinstance(event, ChatMemberUpdated):                       # my_chat_member
            status = str(getattr(event.new_chat_member.status, "value", event.new_chat_member.status))
            if status in ("member", "administrator") and (event.chat.id in await blocked_chats()
                                                          or await match_ref(bot, event.chat)):
                await leave_blocked_chat(bot, event.chat.id, event.from_user, event.chat)
            return await handler(event, data)
        chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
        if chat is not None and chat.type != "private" and (
                chat.id in await blocked_chats()
                or (getattr(chat, "username", None) and await match_ref(bot, chat))):
            await leave_blocked_chat(bot, chat.id, chat=chat)
            return None
        user = getattr(event, "from_user", None)
        if not user or user.id in OWNER_IDS or user.id not in await ignored_users():
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            try:
                await event.answer("🚫 تم منعك من استخدام زينا من قبل المطور الأساسي. راسل المطور.", show_alert=True)
            except TelegramAPIError:
                pass
            return None
        if isinstance(event, Message) and _looks_like_command(event.text or event.caption or ""):
            key = (event.chat.id, user.id)
            now = time.monotonic()
            if now - _WARNED.get(key, float("-inf")) >= WARN_EVERY:
                _WARNED[key] = now
                try:
                    await event.reply(await ignored_text(bot, user))
                except TelegramAPIError:
                    pass
        return None


# غير المطور الأساسي يكتب أوامر المنع ← نعلمه إنها للمطور (بدل ما تنحسب «منع كلمة»)
@router.message(F.text.regexp(CHAT_BAN_RE) | F.text.regexp(CHAT_UNBAN_RE) | F.text.regexp(CHAT_LIST_RE)
                | F.text.regexp(USER_BAN_RE) | F.text.regexp(USER_UNBAN_RE) | F.text.regexp(USER_LIST_RE))
async def owner_only(message: Message):
    await message.reply(OWNER_ONLY)
