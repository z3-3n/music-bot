"""R64: «رفع المشرفين» — يرفع كل مشرفين القروب (مشرفين تيليجرام) لرتبة «مالك اساسي» بزينا مرة وحدة.

- من يقدر: نفس قاعدة «رفع مالك اساسي» العادية — رتبتك لازم أعلى من مالك اساسي
  (مالك القروب الأصلي، الأساسي، المطورين، مالك البوت).
- ما ينرفع: البوتات، ومالك القروب الأصلي (رتبته أعلى أصلاً)، واللي رتبته بزينا أعلى من مالك اساسي.
- اللي عنده «مالك اساسي» من قبل ينذكر إنه «عنده الرتبة أصلاً».
- الرفع يضيف الرتبة ويحفظ رتبته السابقة (نفس «رفع» العادي)، ويتسجل بالسجل (audit).
"""

import html
import logging
import re

from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from zina.db import execute
from zina.developer_alerts import notify_group_event
from zina.group_controls import is_feature_enabled
from zina.roles import ROLE_POWER, add_member_role, clear_developer_cache, member_roles, power

logger = logging.getLogger(__name__)

TARGET_ROLE = "مالك اساسي"
PROMOTE_ADMINS_PATTERN = re.compile(r"^\.?رفع (?:المشرفين|المشرفين مالك اساسي|المشرفين مالك أساسي)$")


def _link(user) -> str:
    name = html.escape(getattr(user, "full_name", None) or getattr(user, "first_name", None) or "عضو")
    return f'<a href="tg://user?id={int(user.id)}">{name}</a>'


async def promote_admins(m: Message) -> None:
    chat_id = m.chat.id
    if m.chat.type == "private" or not m.from_user:
        await m.reply("هذا الأمر داخل القروب بس.")
        return
    if not await is_feature_enabled(chat_id, "role_promotion"):
        await m.reply("ميزة رفع/تنزيل الرتب متوقفة لهذه المجموعة.")
        return
    actor_power = await power(m.bot, chat_id, m.from_user.id)
    if actor_power <= ROLE_POWER[TARGET_ROLE]:
        await m.reply("هذا الأمر لمالك القروب والأساسي والرتب الأعلى فقط.")
        return
    try:
        admins = await m.bot.get_chat_administrators(chat_id)
    except TelegramAPIError:
        logger.info("promote-admins: cannot list admins in %s", chat_id, exc_info=True)
        await m.reply("ما قدرت أجيب قائمة المشرفين، تأكد إن زينا مشرفة بالقروب.")
        return

    promoted, already = [], []
    for admin in admins:
        user = getattr(admin, "user", None)
        if not user or user.is_bot or getattr(admin, "status", "") == "creator":
            continue
        roles = await member_roles(chat_id, user.id)
        if TARGET_ROLE in roles:
            already.append(user)
            continue
        if any(ROLE_POWER.get(name, 0) > ROLE_POWER[TARGET_ROLE] for name in roles):
            continue                       # رتبته بزينا أعلى أصلاً
        added, _others = await add_member_role(chat_id, user.id, TARGET_ROLE)
        clear_developer_cache(user.id)
        if not added:
            already.append(user)
            continue
        await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)",
                      (chat_id, m.from_user.id, "رفع رتبة " + TARGET_ROLE, user.id))
        promoted.append(user)

    if not promoted and not already:
        await m.reply("ما فيه مشرفين أرفعهم (غير مالك القروب والبوتات).")
        return
    lines = []
    if promoted:
        lines.append(f"✅ تم رفع {len(promoted)} مشرف لرتبة <b>{TARGET_ROLE}</b>:")
        lines.extend(f"• {_link(user)}" for user in promoted)
    else:
        lines.append(f"كل المشرفين عندهم رتبة <b>{TARGET_ROLE}</b> أصلاً.")
    if promoted and already:
        lines.append("")
        lines.append("وعندهم الرتبة أصلاً: " + "، ".join(_link(user) for user in already))
    lines.append(f"\nبواسطة: {_link(m.from_user)}")
    await m.reply("\n".join(lines))
    if promoted:
        try:
            await notify_group_event(m.bot, m.chat, m.from_user, None, "رفع المشرفين داخل زينا",
                                     f"انرفع {len(promoted)} مشرف لرتبة {TARGET_ROLE}")
        except Exception:
            logger.debug("promote-admins notify failed", exc_info=True)
