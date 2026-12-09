"""حماية دردشة المكالمة (رسائل داخل المكالمة الصوتية — غير دردشة القروب).

تلجرام صار يسمح بكتابة رسائل داخل المكالمة نفسها، وهذي الرسائل ما تنحفظ بسجل القروب،
فبوت زينا ما يشوفها. اللي يشوفها هو أي حساب داخل المكالمة — يعني حساب المساعد.

- يشتغل بالقروبات اللي مفعّل فيها «تفعيل سب المكالمات» أو «قفل السب».
- المساعد لازم يكون داخل المكالمة (أغاني شغالة أو مراقبة سب المكالمات شغالة).
- مراجعة المرحلة 6: لو نايا داخل المكالمة، هي اللي تتعامل مع الرسائل (بحسابها)، والمساعد يتركها
  عشان ما يتعاقب الشخص مرتين. المساعد يتعامل بس لو نايا مو بالمكالمة (يعني أغاني شغالة).
- الرسالة اللي فيها سب تنحذف من المكالمة (يحتاج المساعد صلاحية «إدارة المكالمات»)،
  وصاحبها ياخذ عقوبة الحماية حق زينا. المشرفين وأصحاب الرتب والمستثنين ما يتعاقبون.

أي خطأ هنا ينكتب بالسجل بس، وما يأثر على الأغاني أو زينا.
"""
from __future__ import annotations

import asyncio
import logging
import time

from zina.music import engine as E

log = logging.getLogger("zina.music.callchat")

CALL_CHATS: dict[int, int] = {}          # call.id -> chat_id
_LOOKUP_AT: dict[int, float] = {}        # آخر بحث عن مكالمة مجهولة
_ENABLED_CACHE: dict[int, tuple[float, bool]] = {}
_ENABLED_TTL = 30.0
_BACKGROUND: set[asyncio.Task] = set()


def contains_insult(text: str) -> bool:
    if not text:
        return False
    from zina.command_locks import _TEXT_LOCK_PATTERNS
    from zina.profanity import find_insult

    return bool(_TEXT_LOCK_PATTERNS["insults"].search(text) or find_insult(text))


async def protection_enabled(chat_id: int) -> bool:
    now = time.monotonic()
    cached = _ENABLED_CACHE.get(chat_id)
    if cached and now - cached[0] < _ENABLED_TTL:
        return cached[1]
    from zina.db import one
    from zina.group_controls import is_feature_enabled

    enabled = False
    try:
        enabled = await is_feature_enabled(chat_id, "call_swear_monitor", False)
        if not enabled:
            row = await one(
                "SELECT enabled FROM content_locks WHERE chat_id=? AND content_type='insults'", (chat_id,)
            )
            enabled = bool(row and row[0])
    except Exception:  # noqa: BLE001
        log.debug("call chat guard: settings unavailable", exc_info=True)
    _ENABLED_CACHE[chat_id] = (now, enabled)
    return enabled


def invalidate(chat_id: int | None = None) -> None:
    if chat_id is None:
        _ENABLED_CACHE.clear()
    else:
        _ENABLED_CACHE.pop(chat_id, None)


def _candidate_chats() -> set[int]:
    chats = {chat_id for chat_id, st in E.STATES.items() if st.current}
    try:
        from zina.music import voice_guard

        chats |= set(voice_guard.LISTENING)
    except Exception:  # noqa: BLE001
        pass
    return chats


async def chat_for_call(call_id: int) -> int | None:
    """يربط رقم المكالمة بالقروب (من القروبات اللي المساعد داخل مكالمتها)."""
    if call_id in CALL_CHATS:
        return CALL_CHATS[call_id]
    now = time.monotonic()
    if now - _LOOKUP_AT.get(call_id, float("-inf")) < 10:
        return None
    _LOOKUP_AT[call_id] = now
    from zina.music.voice_guard import _input_call

    known = set(CALL_CHATS.values())
    for chat_id in _candidate_chats() - known:
        try:
            call = await _input_call(chat_id)
        except Exception as exc:  # noqa: BLE001
            log.debug("input call %s: %s", chat_id, exc)
            continue
        if call is not None:
            CALL_CHATS[call.id] = chat_id
            if call.id == call_id:
                return chat_id
    return CALL_CHATS.get(call_id)


def _naya_sessions() -> dict:
    try:
        from zina.social import voice_call

        return voice_call.SESSIONS
    except Exception:  # noqa: BLE001
        return {}


def _naya_id() -> int:
    try:
        from zina.social import service

        return service.ME_ID or -1
    except Exception:  # noqa: BLE001
        return -1


async def _naya_chat_for_call(call_id: int, client) -> int | None:
    """رقم المكالمة ← القروب، من المكالمات اللي نايا داخلها."""
    if call_id in CALL_CHATS and CALL_CHATS[call_id] in _naya_sessions():
        return CALL_CHATS[call_id]
    from zina.music.voice_guard import _input_call

    for chat_id in list(_naya_sessions()):
        try:
            call = await _input_call(chat_id, client)
        except Exception as exc:  # noqa: BLE001
            log.debug("naya input call %s: %s", chat_id, exc)
            continue
        if call is not None:
            CALL_CHATS[call.id] = chat_id
            if call.id == call_id:
                return chat_id
    return None


async def delete_in_call(call, message_id: int, client=None) -> bool:
    try:
        from pyrogram.raw import functions

        await (client or E.ASSISTANT).invoke(functions.phone.DeleteGroupCallMessages(call=call, messages=[message_id]))
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("💬 ما قدرت أحذف رسالة من دردشة المكالمة (المساعد يحتاج إدارة المكالمات): %s", exc)
        return False


async def _naya_reply(call, user_id: int, text: str, client, users=None) -> None:
    try:
        chat_id = await _naya_chat_for_call(getattr(call, "id", 0), client)
        if chat_id is None:
            return
        from zina.social import voice_call

        await voice_call.handle_call_chat(chat_id, user_id, text, users)
    except Exception:  # noqa: BLE001
        log.exception("💬 نايا ما قدرت تقرا رسالة دردشة المكالمة")


async def handle_call_message(call, message, client=None, users=None) -> bool:
    """يرجّع True لو الرسالة كانت سب وتعاملنا معها. client: الحساب اللي وصلته (المساعد أو نايا)."""
    text = getattr(getattr(message, "message", None), "text", "") or ""
    user_id = getattr(getattr(message, "from_id", None), "user_id", 0) or 0
    if not text or not user_id or user_id in (E.ASSISTANT_ID, _naya_id()):
        return False
    is_naya = client is not None and client is not E.ASSISTANT
    if getattr(message, "from_admin", False) or not contains_insult(text):
        if is_naya:                                 # نايا داخل المكالمة: تقرا الرسالة وترد عليها
            await _naya_reply(call, user_id, text, client, users)
        return False
    if is_naya:
        chat_id = await _naya_chat_for_call(getattr(call, "id", 0), client)
    else:
        chat_id = await chat_for_call(getattr(call, "id", 0))
        if chat_id is not None and chat_id in _naya_sessions():
            return False                    # نايا داخل المكالمة وهي تتعامل معها
    if chat_id is None or not await protection_enabled(chat_id):
        return False
    from zina.music import voice_guard
    from zina.roles import can_manage_group, has_bot_role, is_exempt

    try:
        if (await has_bot_role(chat_id, user_id) or await is_exempt(chat_id, user_id)
                or await can_manage_group(E.BOT, chat_id, user_id)):
            return False
    except Exception:  # noqa: BLE001
        log.debug("call chat guard: rank check failed", exc_info=True)
        return False
    deleted = await delete_in_call(call, message.id, client if is_naya else None)
    await voice_guard.punish(chat_id, user_id, where="chat", deleted=deleted)
    return True


async def on_raw_update(_client, update, _users, _chats) -> None:
    try:
        from pyrogram.raw import types

        if not isinstance(update, types.UpdateGroupCallMessage):
            return
    except Exception:  # noqa: BLE001
        return
    task = asyncio.create_task(_safe_handle(update, _client, _users))
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def _safe_handle(update, client=None, users=None) -> None:
    try:
        await handle_call_message(update.call, update.message, client, users)
    except Exception:  # noqa: BLE001
        log.exception("💬 حماية دردشة المكالمة")


def register(client) -> bool:
    try:
        from pyrogram.handlers import RawUpdateHandler

        client.add_handler(RawUpdateHandler(on_raw_update), group=7)
    except Exception as exc:  # noqa: BLE001
        log.warning("💬 حماية دردشة المكالمة ما اشتغلت: %s", exc)
        return False
    log.info("💬 حماية دردشة المكالمة جاهزة")
    return True
