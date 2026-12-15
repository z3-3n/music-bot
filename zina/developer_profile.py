"""«تغير يوزر المطور» — مالك البوت (OWNER_IDS) بس يحدد مين يطلع بأمر «المطور» بكل القروبات.

- «تغير يوزر المطور @user» (أو الأمر لحاله والبوت يطلب اليوزر) ← «المطور» يعرض صاحب اليوزر ذا.
- هذا للعرض بس: صلاحيات المطور الحقيقية (OWNER_IDS) ما تتغير.
"""

from __future__ import annotations

import logging
import re
import time

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.types import Message, User

from zina.config import OWNER_IDS
from zina.db import execute, one
from zina.member_names import member_link

router = Router(name="developer_profile")
log = logging.getLogger(__name__)

CHANGE_RE = re.compile(r"^\.?\s*تغي?ير\s+يوزر\s+المطور(?:\s+(.+))?\s*$", re.DOTALL)
_TARGET = re.compile(r"^\s*(?:@([A-Za-z][A-Za-z0-9_]{3,31})|([1-9][0-9]{4,19}))\s*$")
PENDING_SECONDS = 300
pending: dict[tuple[int, int], float] = {}
OWNER_ONLY = "⛔ «تغير يوزر المطور» لمطور البوت الأساسي بس."


async def _table() -> None:
    await execute("""CREATE TABLE IF NOT EXISTS bot_developer_profile(
        id INTEGER PRIMARY KEY CHECK (id = 1),
        user_id INTEGER NOT NULL,
        username TEXT,
        display_name TEXT,
        set_by INTEGER,
        set_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


async def shown_developer() -> tuple[int, str, str] | None:
    """(آيدي، يوزر، اسم) المطور اللي حدده المالك، أو None (يطلع المالك نفسه)."""
    try:
        await _table()
        row = await one("SELECT user_id, username, display_name FROM bot_developer_profile WHERE id=1")
    except Exception:  # noqa: BLE001
        log.exception("قراءة يوزر المطور فشلت")
        return None
    return (int(row[0]), row[1] or "", row[2] or "") if row else None


def _is_owner(message: Message) -> bool:
    return bool(message.from_user) and message.from_user.id in OWNER_IDS


async def _from_directory(username: str = "", user_id: int = 0) -> User | None:
    if username:
        row = await one("SELECT user_id, username, display_name FROM user_group_directory "
                        "WHERE username=? COLLATE NOCASE ORDER BY updated_at DESC LIMIT 1", (username,))
        if not row:
            row = await one("SELECT user_id, username, display_name FROM bot_subscribers "
                            "WHERE username=? COLLATE NOCASE LIMIT 1", (username,))
    else:
        row = await one("SELECT user_id, username, display_name FROM user_group_directory "
                        "WHERE user_id=? ORDER BY updated_at DESC LIMIT 1", (user_id,))
    if not row:
        return None
    return User(id=int(row[0]), is_bot=False, first_name=row[2] or "المطور", username=row[1] or None)


async def _from_accounts(username: str) -> User | None:
    """اليوزر ما مر على البوت: نسأل حساب المساعد أو حساب نايا (يقدرون يفتحون أي يوزر عام)."""
    clients = []
    try:
        from zina.music import engine

        if engine.ASSISTANT is not None and engine.ENABLED:
            clients.append(engine.ASSISTANT)
    except Exception:  # noqa: BLE001
        pass
    try:
        from zina.social import service

        if service.CLIENT is not None and service.READY:
            clients.append(service.CLIENT)
    except Exception:  # noqa: BLE001
        pass
    for client in clients:
        try:
            found = await client.get_users(username)
        except Exception as exc:  # noqa: BLE001
            log.info("ما قدرت أفتح يوزر %s: %s", username, exc)
            continue
        if found and not getattr(found, "is_bot", False):
            name = " ".join(part for part in (found.first_name, getattr(found, "last_name", None)) if part)
            return User(id=int(found.id), is_bot=False, first_name=name or "المطور",
                        username=getattr(found, "username", None) or username)
    return None


async def resolve(message: Message, text: str) -> User | None:
    for entity in message.entities or []:
        if getattr(entity, "type", None) == "text_mention" and entity.user:
            return entity.user
    match = _TARGET.match(text or "")
    if not match:
        return None
    if match.group(2):
        user_id = int(match.group(2))
        return await _from_directory(user_id=user_id) or User(id=user_id, is_bot=False, first_name="المطور")
    username = match.group(1)
    return await _from_directory(username=username) or await _from_accounts(username)


async def _save(message: Message, target: User) -> None:
    await _table()
    await execute(
        "INSERT INTO bot_developer_profile(id,user_id,username,display_name,set_by) VALUES(1,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET user_id=excluded.user_id, username=excluded.username, "
        "display_name=excluded.display_name, set_by=excluded.set_by, set_at=CURRENT_TIMESTAMP",
        (target.id, target.username or "", target.full_name, message.from_user.id))
    await message.reply(f"✅ صار مطور البوت {member_link(target.id, target.full_name)}\n"
                        "أي أحد يكتب «المطور» بأي قروب يطلع له هو.")


async def _apply(message: Message, text: str) -> None:
    target = await resolve(message, text)
    if not target:
        await message.reply("ما لقيت صاحب اليوزر ذا 🤷‍♀️ تأكد منه، أو خلّه يكتب أي شي بقروب فيه البوت وجرب مرة ثانية.")
        return
    if target.is_bot:
        await message.reply("ما ينفع بوت يكون المطور. ارسل يوزر شخص.")
        return
    pending.pop((message.chat.id, message.from_user.id), None)
    await _save(message, target)


@router.message(F.text.regexp(CHANGE_RE))
async def change_developer(message: Message):
    if not _is_owner(message):
        await message.reply(OWNER_ONLY)
        return
    rest = (CHANGE_RE.match(message.text or "").group(1) or "").strip()
    if rest or any(getattr(e, "type", None) == "text_mention" for e in message.entities or []):
        await _apply(message, rest)
        return
    pending[(message.chat.id, message.from_user.id)] = time.monotonic() + PENDING_SECONDS
    await message.reply("ارسل يوزر المطور الجديد (مثل @user).")


class PendingDeveloperFilter(BaseFilter):
    """ياخذ بس رسالة شكلها يوزر/آيدي/منشن من المالك اللي طلب — باقي الكلام يمشي عادي."""

    async def __call__(self, message: Message) -> bool:
        if not message.from_user:
            return False
        key = (message.chat.id, message.from_user.id)
        expires = pending.get(key)
        if not expires:
            return False
        if time.monotonic() > expires:
            pending.pop(key, None)
            return False
        if any(getattr(e, "type", None) == "text_mention" and e.user for e in (message.entities or [])):
            return True
        return bool(_TARGET.match(message.text or ""))


@router.message(PendingDeveloperFilter())
async def save_pending_developer(message: Message):
    if not _is_owner(message):
        pending.pop((message.chat.id, message.from_user.id), None)
        return
    await _apply(message, message.text or "")
