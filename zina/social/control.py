"""تفعيل وتعطيل نايا بقروب (من الأمر أو من اللوحة) — نفس المسار للاثنين."""
from __future__ import annotations

import asyncio
import html
import logging

from zina.social import activity, config, context, group_memory, initiative, service, settings, style, talk

log = logging.getLogger("zina.social")

_BACKGROUND: set[asyncio.Task] = set()


def intro_text() -> str:
    name = config.name()
    return (
        f"هلا والله بالجميع 🌸 أنا {name}، شخصية ذكاء اصطناعي من عيلة زينا — مش إنسانة، بس أحب السوالف.\n"
        "بفتح لكم مواضيع وفعاليات بين وقت ووقت، والأهم إنكم تسولفون مع بعض 😌\n"
        f"تشتوا تكلموني؟ ابدأوا رسالتكم بـ «{name}» أو ردوا على رسالتي."
    )


def farewell_text() -> str:
    return "أشوفكم على خير 🌸 لو اشتقتوا لي، صاحب القروب يرجّعني بكلمة."


async def can_control(bot, chat_id: int, user_id: int) -> bool:
    """صاحب القروب والأساسي وما فوق."""
    from zina.roles import BASIC_POWER, power

    try:
        return await power(bot, chat_id, user_id) >= BASIC_POWER
    except Exception:  # noqa: BLE001
        return False


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def _join_and_introduce(bot, chat_id: int) -> None:
    try:
        notes = await service.ensure_member(chat_id)
    except Exception as exc:  # noqa: BLE001
        await bot.send_message(chat_id, f"⚠️ تفعّلت {config.name()} بس ما قدرت تدخل القروب: {html.escape(str(exc))}")
        return
    sent = await service.send(chat_id, intro_text())
    if notes or not sent:
        lines = [*notes]
        if not sent:
            lines.append(f"ما قدرت {config.name()} ترسل بالقروب — تأكدوا إن الأعضاء يقدرون يكتبون.")
        await bot.send_message(chat_id, "⚠️ " + "\n".join(html.escape(line) for line in lines))


async def _say_goodbye_and_leave(chat_id: int) -> None:
    if service.READY:
        await service.send(chat_id, farewell_text())
        await service.leave(chat_id)


async def enable(bot, chat_id: int, actor: int) -> str:
    await settings.set_enabled(chat_id, True, actor)
    name = config.name()
    if not service.READY:
        return f"✅ تم تفعيل {name}\n⚠️ حسابها مو شغال حالياً ({html.escape(service.REASON)})"
    _spawn(_join_and_introduce(bot, chat_id))
    return f"✅ تم تفعيل {name}"


# ═══════════ «نايا غادري»: تطلع من القروب ═══════════
# ما تطلع من أي قروب لحالها أبداً. تطلع بس بـ «تعطيل نايا» أو «نايا غادري» من الأساسي وفوق (وصاحب القروب)،
# وصاحب القروب يقدر يفتح «نايا غادري» للأعضاء («فتح نايا غادري») — مقفول افتراضياً.
LEAVE_OPEN_FLAG = "leave_open"
LEAVE_OPEN: set[int] = set()
_FLAGS_LOADED = {"done": False}


async def _load_flags() -> None:
    if _FLAGS_LOADED["done"]:
        return
    from zina.social import db

    rows = await db.all_rows("SELECT chat_id FROM social_chat_flags WHERE flag=? AND value=1", (LEAVE_OPEN_FLAG,))
    LEAVE_OPEN.update(int(row[0]) for row in rows)
    _FLAGS_LOADED["done"] = True


async def leave_open(chat_id: int) -> bool:
    try:
        await _load_flags()
    except Exception:  # noqa: BLE001
        log.debug("naya flags", exc_info=True)
        return False                                # لو ما قدرنا نقرا: يبقى مقفول
    return chat_id in LEAVE_OPEN


async def set_leave_open(chat_id: int, value: bool) -> None:
    from zina.social import db

    await db.execute("INSERT INTO social_chat_flags(chat_id, flag, value) VALUES(?,?,?) "
                     "ON CONFLICT(chat_id, flag) DO UPDATE SET value=excluded.value",
                     (chat_id, LEAVE_OPEN_FLAG, int(value)))
    (LEAVE_OPEN.add if value else LEAVE_OPEN.discard)(chat_id)


async def may_leave_group(bot, chat_id: int, user_id: int) -> bool:
    return await can_control(bot, chat_id, user_id) or await leave_open(chat_id)


async def disable(chat_id: int, actor: int) -> str:
    await _switch_off(chat_id, actor)
    _spawn(_say_goodbye_and_leave(chat_id))
    return f"⛔ تم تعطيل {config.name()}"


async def _switch_off(chat_id: int, actor: int | None) -> None:
    await settings.set_enabled(chat_id, False, actor)
    activity.forget(chat_id)
    context.forget(chat_id)
    style.forget(chat_id)
    talk.forget(chat_id)
    from zina.social import events

    events.forget(chat_id)                          # فعالية شغالة؟ تنلغي
    initiative.forget(chat_id)
    group_memory.drop_pending(chat_id)


# ═══════════ نايا تشتغل بس بالقروبات اللي فيها زينا ═══════════
# زينا انطردت / غادرت / انمنعت من القروب ← نايا تتعطل فيه وتطلع من مكالمته ومن القروب بصمت.
# ترجع بـ «تفعيل نايا» بعد ما يرجعون يضيفون زينا.
async def zeena_gone(chat_id: int) -> None:
    try:
        await settings.ensure_loaded()
        if settings.is_enabled_cached(chat_id):
            await _switch_off(chat_id, None)
        try:
            from zina.social import voice_call

            await voice_call.leave(chat_id)
        except Exception:  # noqa: BLE001
            log.debug("naya call leave", exc_info=True)
        if service.READY:
            await service.leave(chat_id)
            log.info("🌸 نايا طلعت من %s لأن زينا مو فيه", chat_id)
    except Exception:  # noqa: BLE001 — ما يوقف شي
        log.exception("naya zeena_gone %s", chat_id)


def spawn_zeena_gone(chat_id: int) -> None:
    _spawn(zeena_gone(chat_id))


async def zeena_present(bot, chat_id: int) -> bool | None:
    """زينا عضو بالقروب؟ None = ما ندري (خطأ مؤقت) ← ما نسوي شي."""
    from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id, me.id)
    except TelegramForbiddenError:
        return False
    except TelegramBadRequest as exc:
        return False if "not found" in str(exc).lower() else None
    except Exception:  # noqa: BLE001
        return None
    status = str(getattr(getattr(member, "status", None), "value", getattr(member, "status", "")))
    return status not in ("left", "kicked")


def spawn_sweep(bot) -> None:
    _spawn(sweep_zeena_absent(bot))
    _spawn(presence_loop(bot))                     # R61: وأي قروب/قناة ضافوا نايا فيه وزينا مو فيه ← تشرح وتطلع
    _watch_new_adds(bot)


# ═══════════ R61: نايا ما تجلس بقروب أو قناة زينا مو فيها ═══════════
# أحد ضاف حساب نايا لقروب/قناة ما فيها زينا ← ترسل «التحكم فيني عن طريق بوت زينا…» وتطلع.
# فحص كل 5 دقايق لكل محادثات حساب نايا + فوري لو التحديثات شغالة (رسالة «انضم» فيها نايا).
PRESENCE_EVERY = 300.0
PRESENT_CACHE = 1800.0                             # زينا موجودة ← ما نعيد الفحص 30 دقيقة
_PRESENT_OK: dict[int, float] = {}
_EXPLAINED: set[int] = set()


async def not_here_text(bot) -> str:
    username = ""
    try:
        username = (await bot.me()).username or ""
    except Exception:  # noqa: BLE001
        pass
    name = config.name()
    bot_ref = f"بوت زينا @{username}" if username else "بوت زينا"
    return (f"هلا والله 🌸 التحكم بـ{name} يكون عن طريق {bot_ref}.\n"
            f"ضيفوا زينا للقروب وارفعوها مشرفة، وبعدها فعّلوني من خلالها بكلمة «تفعيل {name}». أشوفكم هناك 🌸")


async def _naya_chats() -> list:
    chats = []
    if not service.READY or service.CLIENT is None:
        return chats
    async for dialog in service.CLIENT.get_dialogs():
        chat = getattr(dialog, "chat", None)
        kind = str(getattr(getattr(chat, "type", None), "value", getattr(chat, "type", "")) or "").lower()
        if chat is not None and kind in ("group", "supergroup", "channel"):
            chats.append(chat)
    return chats


async def explain_and_leave(bot, chat_id: int) -> None:
    if chat_id not in _EXPLAINED:
        _EXPLAINED.add(chat_id)
        try:
            await service.send(chat_id, await not_here_text(bot))
        except Exception:  # noqa: BLE001 — قناة ما تقدر تكتب فيها مثلاً: تطلع بدون رسالة
            log.debug("naya not-here notice failed", exc_info=True)
    await zeena_gone(chat_id)
    log.info("🌸 نايا طلعت من %s: ضافوها وزينا مو فيه", chat_id)


async def check_chat(bot, chat_id: int) -> bool:
    """True لو طلعت. زينا موجودة/ما ندري ← تبقى."""
    import time

    if time.monotonic() - _PRESENT_OK.get(chat_id, float("-inf")) < PRESENT_CACHE:
        return False
    present = await zeena_present(bot, chat_id)
    if present is None:
        return False
    if present:
        _PRESENT_OK[chat_id] = time.monotonic()
        return False
    await explain_and_leave(bot, chat_id)
    return True


async def leave_where_zeena_absent(bot) -> int:
    from zina.developer_blocks import blocked_chats

    gone = 0
    try:
        blocked = set(await blocked_chats())
        for chat in await _naya_chats():
            if chat.id in blocked:                 # الممنوعة لها مسارها (تطلع بصمت)
                continue
            if await check_chat(bot, chat.id):
                gone += 1
            await asyncio.sleep(0.3)
    except Exception:  # noqa: BLE001
        log.exception("naya presence check")
    return gone


async def presence_loop(bot) -> None:
    while True:
        await leave_where_zeena_absent(bot)
        await asyncio.sleep(PRESENCE_EVERY)


def _watch_new_adds(bot) -> None:
    """لو تحديثات حساب نايا شغالة: أول ما ينضاف حسابها لقروب نفحصه على طول (بدل ما ننتظر 5 دقايق)."""
    client = service.CLIENT
    if client is None or not hasattr(client, "add_handler"):
        return
    try:
        from pyrogram import filters
        from pyrogram.handlers import MessageHandler
    except Exception:  # noqa: BLE001
        return

    async def on_join(_client, message) -> None:
        members = getattr(message, "new_chat_members", None) or []
        if any(getattr(user, "id", None) == service.ME_ID for user in members):
            _PRESENT_OK.pop(message.chat.id, None)
            await asyncio.sleep(3)                 # لو ضافوا زينا ونايا مع بعض
            await check_chat(bot, message.chat.id)

    try:
        client.add_handler(MessageHandler(on_join, filters.new_chat_members), group=-5)
    except Exception:  # noqa: BLE001
        log.debug("naya join watcher", exc_info=True)


async def sweep_zeena_absent(bot) -> int:
    """بعد التشغيل: نايا تطلع من القروبات الممنوعة ومن أي قروب مفعّلة فيه وزينا مو موجودة."""
    from zina.developer_blocks import blocked_chats

    gone = 0
    try:
        await settings.ensure_loaded()
        blocked = set(await blocked_chats())
        for chat_id in sorted(set(settings.ENABLED) | blocked):
            if chat_id in blocked or await zeena_present(bot, chat_id) is False:
                await zeena_gone(chat_id)
                gone += 1
            await asyncio.sleep(0.3)
    except Exception:  # noqa: BLE001
        log.exception("naya sweep")
    return gone
