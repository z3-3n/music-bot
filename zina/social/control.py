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
        return (f"✅ تم تفعيل {name} لهذا القروب.\n"
                f"بس حسابها مو شغال حالياً ({html.escape(service.REASON)}) — أول ما يشتغل بتدخل.")
    _spawn(_join_and_introduce(bot, chat_id))
    return f"✅ تم تفعيل {name} لهذا القروب — بتدخل وتعرّف بنفسها الحين."


async def disable(chat_id: int, actor: int) -> str:
    await settings.set_enabled(chat_id, False, actor)
    activity.forget(chat_id)
    context.forget(chat_id)
    style.forget(chat_id)
    talk.forget(chat_id)
    from zina.social import events

    events.forget(chat_id)                          # فعالية شغالة؟ تنلغي
    initiative.forget(chat_id)
    group_memory.drop_pending(chat_id)
    _spawn(_say_goodbye_and_leave(chat_id))
    return f"❌ تم تعطيل {config.name()} لهذا القروب."
