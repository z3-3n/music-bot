"""أوامر نايا + استقبال الكلام الموجّه لها.

هذا الراوتر أول واحد بالترتيب (عشان ترد بسرعة)، لكنه ما يمسك إلا:
- أوامر نايا نفسها (تفعيل/تعطيل/لوحة/حالة نايا)، و
- الكلام الموجّه لها (يبدأ باسمها، أو منشن لها، أو رد على رسالتها وما هو أمر).
أي رسالة ثانية تكمل لأوامر زينا والموسيقى مثل ما كانت بالضبط.
"""
from __future__ import annotations

import html

from aiogram import Router
from aiogram.filters import BaseFilter
from aiogram.types import Message

from zina.social import addressing, ai, config, context, control, initiative, memory, panel, service, settings, talk

router = Router(name="zeena_social")

ENABLE_COMMANDS = ("تفعيل نايا", "تفعيل زينا الاجتماعية")
DISABLE_COMMANDS = ("تعطيل نايا", "تعطيل زينا الاجتماعية")
PANEL_COMMANDS = ("لوحة نايا", "اعدادات نايا", "إعدادات نايا")
STATUS_COMMANDS = ("حالة نايا",)
FORGET_COMMANDS = ("حذف ذاكرة نايا", "مسح ذاكرة نايا")
SOCIAL_COMMANDS = (*ENABLE_COMMANDS, *DISABLE_COMMANDS, *PANEL_COMMANDS, *STATUS_COMMANDS, *FORGET_COMMANDS)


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


@router.message(SocialCommand(PANEL_COMMANDS))
async def panel_command(message: Message):
    if await _allowed(message):
        await panel.show(message, message.chat.id, message.from_user.id, edit=False)


@router.message(SocialCommand(FORGET_COMMANDS))
async def forget_command(message: Message):
    """يمسح ذاكرة نايا لهذا القروب (محادثاتها ومواقفها). الأسماء اللي قالها الأعضاء تبقى."""
    if await _allowed(message):
        await memory.forget_chat(message.chat.id)
        context.forget(message.chat.id)
        await message.reply(f"🧹 تم مسح ذاكرة {config.name()} لهذا القروب (سوالفها ومواقفها).")


@router.message(SocialCommand(STATUS_COMMANDS))
async def status_command(message: Message):
    group = await settings.get(message.chat.id)
    name = config.name()
    extra = ""
    if group.enabled:
        try:
            extra = "\n" + html.escape(await initiative.status_line(message.chat.id, group)).replace("• ", "")
        except Exception:  # noqa: BLE001
            extra = ""
    await message.reply(
        f"🌸 {name}: {'✅ مفعّلة' if group.enabled else '❌ معطّلة'} بهذا القروب\n"
        f"حسابها: {html.escape(service.status_line())}\n"
        f"ذكاؤها: {html.escape(ai.status_line())}{extra}"
    )


@router.message(AddressedToNaya())
async def addressed(message: Message):
    """الكلام الموجّه لنايا: ترد بالذكاء بالخلفية (وزينا ما يرد عليه)."""
    talk.spawn_reply(message)
