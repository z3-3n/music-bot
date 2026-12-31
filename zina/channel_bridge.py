"""البوت بالقناة مثل القروب.

تيليجرام يرسل منشورات القناة كـ ``channel_post`` (مو رسالة عادية)، وكل أوامر البوت مربوطة بالرسائل.
هنا: كل منشور فيه نص (أو وصف صورة) يتحول لرسالة من **مالك القناة** ويمشي على نفس معالجات القروب
(الأوامر، «زينا»/«بوت»، الردود العامة والمضافة…). تيليجرام ما يقول مين المشرف اللي نشر، فكل مشرفين
القناة يحسبون مالكها (``roles.power``)، وضغط مشرف على زر «لصاحب الأمر» ينحسب للمالك (``ChannelCallbackMiddleware``).
الحذف والعقوبات ما تمس المنشورات: المالك والمشرفين مستثنين مثل مالك القروب.
"""

from __future__ import annotations

import logging
import time

import re

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, Update, User


router = Router(name="channel_bridge")
log = logging.getLogger(__name__)

DISPATCHER = None  # يتعبأ من main.build_dispatcher
_CREATOR_CACHE: dict[int, tuple[float, User | None]] = {}
_CREATOR_TTL = 600.0


async def channel_owner(bot, chat_id: int) -> User | None:
    now = time.monotonic()
    cached = _CREATOR_CACHE.get(chat_id)
    if cached and now - cached[0] < _CREATOR_TTL:
        return cached[1]
    owner = None
    try:
        for member in await bot.get_chat_administrators(chat_id):
            if getattr(member.status, "value", member.status) == "creator":
                owner = member.user
                break
    except TelegramAPIError:
        log.info("Could not read the channel owner of %s", chat_id)
    if len(_CREATOR_CACHE) > 2048:
        _CREATOR_CACHE.clear()
    _CREATOR_CACHE[chat_id] = (now, owner)
    return owner


@router.channel_post(F.text | F.caption)
async def channel_command(post: Message, event_update: Update | None = None):
    if DISPATCHER is None:
        return
    from zina.roles import remember_channel

    remember_channel(post.chat.id)
    owner = await channel_owner(post.bot, post.chat.id)
    if owner is None:
        return
    message = post.model_copy(update={"from_user": owner})
    update_id = getattr(event_update, "update_id", 0) or 0
    await DISPATCHER.feed_update(post.bot, Update(update_id=update_id, message=message))


_ADMIN_CACHE: dict[tuple[int, int], tuple[float, bool]] = {}


async def _is_channel_admin(bot, chat_id: int, user_id: int) -> bool:
    key = (chat_id, user_id)
    now = time.monotonic()
    cached = _ADMIN_CACHE.get(key)
    if cached and now - cached[0] < 60:
        return cached[1]
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        ok = getattr(member.status, "value", member.status) in ("creator", "administrator")
    except TelegramAPIError:
        ok = False
    if len(_ADMIN_CACHE) > 4096:
        _ADMIN_CACHE.clear()
    _ADMIN_CACHE[key] = (now, ok)
    return ok


# أزرار «ألعاب التحدي» (og: اللعب/الدخول، ogm: قائمتها): كل مشرف يلعب باسمه — لو انحسب للمالك كان كل المشرفين
# يصيرون لاعب واحد («أنت داخل ✅» وما ينضافون). صلاحيات إدارة اللعبة للمشرفين بالقناة: online_games.router.
OWN_IDENTITY_PREFIXES = ("og:", "ogm:")


class ChannelCallbackMiddleware(BaseMiddleware):
    """بالقناة: ضغط أي مشرف ينحسب لمالك القناة (نفس قاعدة المنشورات)، عشان أزرار «صاحب الأمر» والمسودات تشتغل.
    المشتركين (مو مشرفين) يبقون بأسمائهم (تصويت/ألعاب)، والزر اللي فيه آيدي المشرف نفسه يبقى له،
    وأزرار ألعاب التحدي (OWN_IDENTITY_PREFIXES) تبقى باسم اللي ضغط."""

    async def __call__(self, handler, event, data):
        if (isinstance(event, CallbackQuery) and event.message and event.from_user and event.data
                and not event.data.startswith(OWN_IDENTITY_PREFIXES)):
            chat = getattr(event.message, "chat", None)
            if chat is not None and chat.type == "channel":
                from zina.roles import remember_channel

                remember_channel(chat.id)
                owner = await channel_owner(event.bot, chat.id)
                tokens = set(re.split(r"[:_|,;]", event.data))
                if (
                    owner is not None and owner.id != event.from_user.id
                    and str(event.from_user.id) not in tokens
                    and await _is_channel_admin(event.bot, chat.id, event.from_user.id)
                ):
                    event = event.model_copy(update={"from_user": owner})
        return await handler(event, data)
