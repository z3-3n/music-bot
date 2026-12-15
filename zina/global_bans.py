"""🌐 الحظر العام والكتم العام — للمطور الثانوي ومالك البوت بس.

«حظر عام» بالرد أو اليوزر أو الآيدي ← ينحظر من كل القروبات اللي فيها زينا (مشرفة):
  من القروب الحالي فوراً، ومن القروبات اللي شافته فيها زينا، وأي قروب يكتب فيه أو يدخله بعدين.
«كتم عام» ← رسايله تنحذف بكل القروبات وينكتم فيها.
«الغاء حظر عام» / «الغاء كتم عام» يرجعونه، و«المحظورين عام» / «المكتومين عام» القوائم.

ما ينفع على مالك البوت ولا على اللي رتبته مثلك أو أعلى.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatPermissions, Message

from zina.config import OWNER_IDS
from zina.db import all_rows, execute

router = Router(name="global_bans")
logger = logging.getLogger(__name__)

MIN_POWER = 1000                                   # مطور ثانوي (ومالك البوت 1100)
KINDS = {"ban": "حظر عام", "mute": "كتم عام"}
APPLY_DELAY = 0.05                                 # بين القروبات عشان حدود تلجرام
ADD_RE = re.compile(r"^\.?(حظر|كتم) عام(?:\s+.*)?$")
DEL_RE = re.compile(r"^\.?(?:الغاء|إلغاء|فك|رفع) (حظر|كتم) عام(?:\s+.*)?$")
LIST_RE = re.compile(r"^\.?(?:(المحظورين|المكتومين) عام|قائمة (الحظر|الكتم) العام)$")
_CACHE: dict[str, set[int]] | None = None
_MUTED_APPLIED: set[tuple[int, int]] = set()      # (قروب، عضو) انكتم فيه خلاص — ما نعيد الطلب كل رسالة
_tasks: set[asyncio.Task] = set()
_MUTE = ChatPermissions(can_send_messages=False, can_send_audios=False, can_send_documents=False,
                        can_send_photos=False, can_send_videos=False, can_send_video_notes=False,
                        can_send_voice_notes=False, can_send_polls=False, can_send_other_messages=False,
                        can_add_web_page_previews=False)
_OPEN = ChatPermissions(can_send_messages=True, can_send_audios=True, can_send_documents=True,
                        can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
                        can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
                        can_add_web_page_previews=True)


def _kind(word: str) -> str:
    return "ban" if word in ("حظر", "الحظر", "المحظورين") else "mute"


async def cache() -> dict[str, set[int]]:
    global _CACHE
    if _CACHE is None:
        loaded: dict[str, set[int]] = {"ban": set(), "mute": set()}
        try:
            for user_id, kind in await all_rows("SELECT user_id, kind FROM global_sanctions"):
                loaded.setdefault(kind, set()).add(int(user_id))
        except Exception:  # noqa: BLE001 — مشكلة بالقاعدة ما توقف البوت
            logger.exception("ما قدرت أقرا الحظر العام")
            return loaded
        _CACHE = loaded
    return _CACHE


def reset_cache() -> None:
    global _CACHE
    _CACHE = None
    _MUTED_APPLIED.clear()


async def _actor_power(message: Message) -> int:
    from zina.roles import developer_group_power, power

    if message.from_user.id in OWNER_IDS:
        return 1100
    if message.chat.type == "private":
        return await developer_group_power(message.from_user.id)
    return await power(message.bot, message.chat.id, message.from_user.id)


async def _target(message: Message):
    from zina.member_targets import resolve_member_target

    return await resolve_member_target(message)


def _name(user) -> str:
    from zina.member_names import member_link

    return member_link(user.id, getattr(user, "full_name", None) or getattr(user, "first_name", None))


async def _known_groups(user_id: int) -> list[int]:
    rows = await all_rows("SELECT DISTINCT chat_id FROM user_group_directory WHERE user_id=? AND chat_id<0",
                          (user_id,))
    return [int(row[0]) for row in rows]


async def _apply(bot, chat_id: int, user_id: int, kind: str, on: bool) -> bool:
    try:
        if kind == "ban":
            if on:
                await bot.ban_chat_member(chat_id, user_id)
            else:
                await bot.unban_chat_member(chat_id, user_id, only_if_banned=True)
        else:
            permissions = _MUTE
            if not on:
                chat = await bot.get_chat(chat_id)
                permissions = getattr(chat, "permissions", None) or _OPEN
            await bot.restrict_chat_member(chat_id, user_id, permissions)
            if on:
                _MUTED_APPLIED.add((chat_id, user_id))
            else:
                _MUTED_APPLIED.discard((chat_id, user_id))
        return True
    except TelegramAPIError:
        return False


async def _apply_everywhere(bot, user_id: int, kind: str, on: bool, skip: int | None) -> int:
    done = 0
    for chat_id in await _known_groups(user_id):
        if chat_id == skip:
            continue
        done += await _apply(bot, chat_id, user_id, kind, on)
        await asyncio.sleep(APPLY_DELAY)
    logger.info("🌐 %s %s للعضو %s في %s قروب", "تطبيق" if on else "فك", kind, user_id, done)
    return done


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ═══════════════════════════ الأوامر ═══════════════════════════
@router.message(F.text.regexp(ADD_RE))
async def add_sanction(message: Message):
    from zina.roles import developer_group_power

    if not message.from_user:
        return
    kind = _kind(ADD_RE.match(message.text.strip()).group(1))
    label = KINDS[kind]
    actor_power = await _actor_power(message)
    if actor_power < MIN_POWER:
        await message.reply(f"⛔ «{label}» للمطور الثانوي ومالك البوت بس.")
        return
    target = await _target(message)
    if not target:
        await message.reply(f"رد على رسالة العضو، أو اكتب «{label} @اليوزر» أو آيديه.")
        return
    me = await message.bot.get_me()
    if target.id in (message.from_user.id, me.id) or target.id in OWNER_IDS:
        await message.reply("ما ينفع على هذا الشخص 🙂")
        return
    if await developer_group_power(target.id) >= actor_power:
        await message.reply("ما تقدر على أحد رتبته مثلك أو أعلى منك.")
        return
    await execute("INSERT INTO global_sanctions(user_id, kind, by_user) VALUES(?,?,?) "
                  "ON CONFLICT(user_id, kind) DO UPDATE SET by_user=excluded.by_user, at=CURRENT_TIMESTAMP",
                  (target.id, kind, message.from_user.id))
    await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)",
                  (message.chat.id, message.from_user.id, label, target.id))
    (await cache()).setdefault(kind, set()).add(target.id)
    here = message.chat.id if message.chat.type != "private" else None
    if here:
        await _apply(message.bot, here, target.id, kind, True)
    _spawn(_apply_everywhere(message.bot, target.id, kind, True, here))
    what = "انحظر من كل القروبات اللي فيها زينا" if kind == "ban" else "انكتم بكل القروبات اللي فيها زينا"
    await message.reply(f"🌐 تم {label} على {_name(target)} — {what}.")


@router.message(F.text.regexp(DEL_RE))
async def remove_sanction(message: Message):
    if not message.from_user:
        return
    kind = _kind(DEL_RE.match(message.text.strip()).group(1))
    label = KINDS[kind]
    if await _actor_power(message) < MIN_POWER:
        await message.reply(f"⛔ «الغاء {label}» للمطور الثانوي ومالك البوت بس.")
        return
    target = await _target(message)
    if not target:
        await message.reply(f"رد على رسالة العضو، أو اكتب «الغاء {label} @اليوزر» أو آيديه.")
        return
    cur = await execute("DELETE FROM global_sanctions WHERE user_id=? AND kind=?", (target.id, kind))
    (await cache()).setdefault(kind, set()).discard(target.id)
    if not getattr(cur, "rowcount", 1):
        await message.reply(f"{_name(target)} ما عليه {label}.")
        return
    await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)",
                  (message.chat.id, message.from_user.id, "الغاء " + label, target.id))
    here = message.chat.id if message.chat.type != "private" else None
    if here:
        await _apply(message.bot, here, target.id, kind, False)
    _spawn(_apply_everywhere(message.bot, target.id, kind, False, here))
    await message.reply(f"✅ تم الغاء {label} عن {_name(target)}.")


@router.message(F.text.regexp(LIST_RE))
async def list_sanctions(message: Message):
    from zina.member_names import linked_member_names

    if not message.from_user:
        return
    match = LIST_RE.match(message.text.strip())
    kind = _kind(match.group(1) or match.group(2))
    label = KINDS[kind]
    if await _actor_power(message) < MIN_POWER:
        await message.reply(f"⛔ قائمة {label} للمطور الثانوي ومالك البوت بس.")
        return
    rows = await all_rows("SELECT user_id FROM global_sanctions WHERE kind=? ORDER BY at DESC LIMIT 100", (kind,))
    if not rows:
        await message.reply(f"ما فيه أحد عليه {label}.")
        return
    names = await linked_member_names([row[0] for row in rows])
    lines = [f"🌐 <b>قائمة {html.escape(label)}</b> ({len(rows)})"]
    lines += [f"{i}. {names.get(int(uid)) or uid} — <code>{uid}</code>" for i, (uid,) in enumerate(rows, 1)]
    await message.reply("\n".join(lines))


# ═══════════════════════════ التطبيق التلقائي ═══════════════════════════
class GlobalSanctionsMiddleware(BaseMiddleware):
    """المحظور عام يكتب أو يدخل أي قروب ← ينحظر. المكتوم عام ← رسالته تنحذف وينكتم. الباقي يكمل عادي."""

    async def __call__(self, handler, event, data):
        chat = getattr(event, "chat", None)
        if chat is None or getattr(chat, "type", "private") not in ("group", "supergroup"):
            return await handler(event, data)
        sanctions = await cache()
        if not (sanctions.get("ban") or sanctions.get("mute")):
            return await handler(event, data)
        bot = data.get("bot") or getattr(event, "bot", None)
        if isinstance(event, Message):
            for member in event.new_chat_members or []:
                if member.id in sanctions.get("ban", ()):
                    await _apply(bot, chat.id, member.id, "ban", True)
            user = event.from_user
            if user and user.id not in OWNER_IDS:
                if user.id in sanctions.get("ban", ()):
                    await _delete(event)
                    await _apply(bot, chat.id, user.id, "ban", True)
                    return None
                if user.id in sanctions.get("mute", ()):
                    await _delete(event)
                    if (chat.id, user.id) not in _MUTED_APPLIED:
                        await _apply(bot, chat.id, user.id, "mute", True)
                    return None
            return await handler(event, data)
        member = getattr(getattr(event, "new_chat_member", None), "user", None)          # chat_member
        status = str(getattr(getattr(event.new_chat_member, "status", ""), "value",
                             getattr(event.new_chat_member, "status", ""))) if member else ""
        if member and status in ("member", "restricted") and member.id in sanctions.get("ban", ()):
            await _apply(bot, chat.id, member.id, "ban", True)
        return await handler(event, data)


async def _delete(message: Message) -> None:
    try:
        await message.delete()
    except TelegramAPIError:
        pass
