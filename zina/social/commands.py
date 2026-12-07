"""أوامر نايا + استقبال الكلام الموجّه لها.

هذا الراوتر أول واحد بالترتيب (عشان ترد بسرعة)، لكنه ما يمسك إلا:
- أوامر نايا نفسها (تفعيل/تعطيل/لوحة/حالة نايا)، و
- الكلام الموجّه لها (يبدأ باسمها، أو منشن لها، أو رد على رسالتها وما هو أمر).
أي رسالة ثانية تكمل لأوامر زينا والموسيقى مثل ما كانت بالضبط.
"""
from __future__ import annotations

import html
import logging

from aiogram import Router
from aiogram.filters import BaseFilter
from aiogram.types import Message

from zina.social import (addressing, ai, config, context, control, group_memory, initiative, memory, panel, service,
                         settings, talk, voice, voice_call)

router = Router(name="zeena_social")
log = logging.getLogger("zina.social")

ENABLE_COMMANDS = ("تفعيل نايا", "تفعيل زينا الاجتماعية")
DISABLE_COMMANDS = ("تعطيل نايا", "تعطيل زينا الاجتماعية")
PANEL_COMMANDS = ("لوحة نايا", "اعدادات نايا", "إعدادات نايا")
STATUS_COMMANDS = ("حالة نايا",)
FORGET_COMMANDS = ("حذف ذاكرة نايا", "مسح ذاكرة نايا")
SHOW_MEMORY_COMMANDS = ("ذاكرة نايا", "وش تتذكر نايا")
LEAVE_GROUP_COMMANDS = ("نايا غادري", "غادري نايا", "نايا غادري القروب", "نايا اطلعي من القروب")
LEAVE_OPEN_COMMANDS = ("فتح نايا غادري",)
LEAVE_CLOSE_COMMANDS = ("قفل نايا غادري",)
RESTART_COMMANDS = ("نايا ريستارت", "ريستارت نايا", "نايا رستارت")
SOCIAL_COMMANDS = (*ENABLE_COMMANDS, *DISABLE_COMMANDS, *PANEL_COMMANDS, *STATUS_COMMANDS, *FORGET_COMMANDS,
                   *SHOW_MEMORY_COMMANDS, *LEAVE_GROUP_COMMANDS, *LEAVE_OPEN_COMMANDS, *LEAVE_CLOSE_COMMANDS,
                   *RESTART_COMMANDS)


def _clean(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip(".").split())


class SocialCommand(BaseFilter):
    def __init__(self, commands):
        self.commands = {_clean(c) for c in commands}

    async def __call__(self, message: Message) -> bool:
        return bool(message.text) and message.chat.type in {"group", "supergroup"} \
            and _clean(message.text) in self.commands


class AddressedToNaya(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return await addressing.is_addressed(message)


async def _allowed(message: Message) -> bool:
    if message.from_user and await control.can_control(message.bot, message.chat.id, message.from_user.id):
        return True
    await message.reply(panel.DENIED.format(name=config.name()))
    return False


@router.message(SocialCommand(ENABLE_COMMANDS))
async def enable_command(message: Message):
    if await _allowed(message):
        await message.reply(await control.enable(message.bot, message.chat.id, message.from_user.id))


@router.message(SocialCommand(DISABLE_COMMANDS))
async def disable_command(message: Message):
    if await _allowed(message):
        await message.reply(await control.disable(message.chat.id, message.from_user.id))


@router.message(SocialCommand(LEAVE_GROUP_COMMANDS))
async def leave_group_command(message: Message):
    """«نايا غادري»: تطلع من القروب (وتتعطل فيه). للأساسي وفوق وصاحب القروب — أو الكل لو انفتح."""
    if not message.from_user:
        return
    if not await control.may_leave_group(message.bot, message.chat.id, message.from_user.id):
        await message.reply(f"«{config.name()} غادري» للأساسي وفوق بس 😌 (صاحب القروب يقدر يفتحه للأعضاء: "
                            f"«فتح {config.name()} غادري»)")
        return
    await message.reply(await control.disable(message.chat.id, message.from_user.id))


@router.message(SocialCommand((*LEAVE_OPEN_COMMANDS, *LEAVE_CLOSE_COMMANDS)))
async def leave_lock_command(message: Message):
    """صاحب القروب (والأساسي وفوق) يفتح/يقفل «نايا غادري» للأعضاء. مقفول افتراضياً."""
    if not await _allowed(message):
        return
    opened = _clean(message.text) in {_clean(c) for c in LEAVE_OPEN_COMMANDS}
    await control.set_leave_open(message.chat.id, opened)
    name = config.name()
    await message.reply(f"🔓 تم فتح «{name} غادري» للأعضاء — أي عضو يقدر يطلّعها من القروب." if opened else
                        f"🔒 تم قفل «{name} غادري» — للأساسي وفوق وصاحب القروب بس.")


@router.message(SocialCommand(RESTART_COMMANDS))
async def restart_command(message: Message):
    """«نايا ريستارت»: لو علّقت أو سكتت — ترجع تشتغل بدون ما تطلع من المكالمة ولا تنسى ذاكرتها."""
    from zina.roles import ROLE_POWER, power

    if not message.from_user or not settings.is_enabled_cached(message.chat.id):
        return
    if await power(message.bot, message.chat.id, message.from_user.id) < ROLE_POWER["ادمن"]:
        await message.reply(f"«{config.name()} ريستارت» للأدمن وفوق 😌")
        return
    text = await voice_call.restart_chat(message.chat.id)
    if not await service.send(message.chat.id, text, reply_to=message.message_id):
        await message.reply(f"⚠️ {config.name()} ما ردت — حسابها: {html.escape(service.REASON)}")


@router.message(SocialCommand(PANEL_COMMANDS))
async def panel_command(message: Message):
    if await _allowed(message):
        await panel.show(message, message.chat.id, message.from_user.id, edit=False)


@router.message(SocialCommand(FORGET_COMMANDS))
async def forget_command(message: Message):
    """يمسح ذاكرة نايا لهذا القروب (محادثاتها ومواقفها وملخص القروب). الأسماء اللي قالها الأعضاء تبقى."""
    if await _allowed(message):
        await wipe_memory(message.chat.id)
        await message.reply(f"🧹 تم مسح ذاكرة {config.name()} لهذا القروب (سوالفها ومواقفها وملخص القروب).")


async def wipe_memory(chat_id: int) -> None:
    await memory.forget_chat(chat_id)
    await group_memory.forget(chat_id)
    context.forget(chat_id)


@router.message(SocialCommand(SHOW_MEMORY_COMMANDS))
async def show_memory_command(message: Message):
    """يعرض لصاحب القروب وش تتذكر نايا عن القروب (شفافية)."""
    if await _allowed(message):
        await message.reply(await memory_report(message.chat.id))


async def memory_report(chat_id: int) -> str:
    name = config.name()
    if not settings.memory_on_cached(chat_id):
        return f"🧠 ذاكرة {name} موقفة بهذا القروب (ما تجمع ولا تتذكر شي). تشغلونها من «لوحة نايا»."
    summary, _updated = await group_memory.get(chat_id)
    people = await memory.people_count(chat_id)
    lines = [f"🧠 <b>وش تتذكر {name} عن القروب</b>",
             f"• سوالفها مع {people} عضو (آخر أسبوع)",
             f"• {group_memory.status_text(chat_id)}"]
    if summary:
        lines.append("\n" + html.escape(summary))
    else:
        lines.append(f"\nالملخص يتسوى لحاله بعد ما يسولف القروب شوية (كل {group_memory.SUMMARY_EVERY // 3600} "
                     "ساعات بالكثير).")
    lines.append("\n<i>للمسح: «حذف ذاكرة نايا» — وللإيقاف: «لوحة نايا».</i>")
    return "\n".join(lines)


@router.message(SocialCommand(STATUS_COMMANDS))
async def status_command(message: Message):
    group = await settings.get(message.chat.id)
    name = config.name()
    extra = ""
    if group.enabled:
        try:
            lines = [await initiative.status_line(message.chat.id, group), await panel.memory_line(message.chat.id, group)]
            extra = "\n" + html.escape("\n".join(lines)).replace("• ", "")
        except Exception:  # noqa: BLE001
            extra = ""
    await message.reply(
        f"🌸 {name}: {'✅ مفعّلة' if group.enabled else '❌ معطّلة'} بهذا القروب\n"
        f"حسابها: {html.escape(service.status_line())}\n"
        f"ذكاؤها: {html.escape(ai.status_line())}{extra}"
        f"\n{html.escape(_voice_status())}"
    )


def _voice_status() -> str:
    try:
        return "🎙 " + voice.status_line()
    except Exception:  # noqa: BLE001
        return "🎙 الصوت: غير معروف"


@router.message(AddressedToNaya())
async def addressed(message: Message):
    """الكلام الموجّه لنايا: ترد بالذكاء بالخلفية (وزينا ما يرد عليه).

    المرحلة 6: «نايا تعالي المكالمة / اطلعي من المكالمة» ← أوامر المكالمة،
    و«نايا قولي بصوتك ...» ← ترد ببصمة بدل الكتابة.
    """
    if voice.enabled():
        try:
            if await voice_call.handle_command(message):
                return
        except Exception:  # noqa: BLE001
            log.exception("🎙 أمر مكالمة نايا فشل")
        if voice.wants_voice(message.text):
            talk.spawn_reply(message, voice="note")
            return
    talk.spawn_reply(message)
