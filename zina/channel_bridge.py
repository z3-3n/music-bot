"""أوامر البوت داخل القناة.

تيليجرام يرسل منشورات القناة كـ ``channel_post`` (مو رسالة عادية)، وكل أوامر البوت مربوطة بالرسائل،
عشان كذا كان البوت ما يرد بالقناة. هنا: إذا منشور القناة **أمر معروف** (أو اختصار، أو «نعم» للعبة احكام،
أو رد على خطوة أمر بدأه المالك بالقناة) يتحول لرسالة من **مالك القناة** ويمشي على نفس أوامر القروب.
المنشورات العادية ما تنلمس أبداً (لا حذف ولا رد).
"""

from __future__ import annotations

import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, Update, User

from zina.command_locks import BUILTIN_ALIASES, KNOWN_COMMANDS, strip_zeena_command_prefix
from zina.db import all_rows

router = Router(name="channel_bridge")
log = logging.getLogger(__name__)

DISPATCHER = None  # يتعبأ من main.build_dispatcher
_CREATOR_CACHE: dict[int, tuple[float, User | None]] = {}
_CREATOR_TTL = 600.0


# أوامر تنمسك بالاسم مباشرة (مو من قائمة الأوامر المعروفة) — لازم تنعد هنا عشان تمشي بالقناة.
_EXTRA_EXACT = {
    "س", "الالعاب", "الألعاب", "قائمة الألعاب", "المطور", "نادي المطور",
    "المسابقات", "اسئلة", "أسئلة", "تصويت", "توكيل", "كتم الكل", "الغاء كتم الكل", "إلغاء كتم الكل",
    "فريق زينا", "فريق المطورين", "احصائيات زينا", "إحصائيات زينا", "فحص زينا", "لوحة المطورين",
    "سجل المطورين", "رتبتي المطور", "صلاحياتي كمطور", "الردود المميزة", "ردود الماركداون",
    "الأوامر المضافة", "الاوامر المضافة", "ردود الاعضاء", "ردود الأعضاء", "همسات",
}
_extra_cache: tuple[set[str], tuple] | None = None


def _extras() -> tuple[set[str], tuple]:
    """(نصوص مطابقة، أنماط/دوال) — من نفس الثوابت اللي تستخدمها الأوامر."""
    global _extra_cache
    if _extra_cache is None:
        from zina import ai_quiz, games, group_controls, rank_commands, tops
        from zina.call_all import CALL_ALL_PATTERN
        from zina.extra import AI_TOGGLE_PATTERN

        exact = set(_EXTRA_EXACT)
        exact |= {name.lstrip(".") for name in ai_quiz.AI_QUIZ_COMMANDS}
        exact |= set(group_controls.TEXT_CONTROLS) | set(group_controls.CONTENT_CONTROL_COMMANDS)
        exact |= set(rank_commands.ROLE_ALIASES)
        checks = (
            games.XO_COMMAND_PATTERN.match,
            CALL_ALL_PATTERN.match,
            AI_TOGGLE_PATTERN.match,
            lambda t: tops.parse_top(t)[0],
        )
        _extra_cache = (exact, checks)
    return _extra_cache


def _matches(text: str, command: str) -> bool:
    return text == command or text.startswith((command + " ", command + "\n"))


async def _is_command(chat_id: int, user_id: int, text: str) -> bool:
    text = (strip_zeena_command_prefix(text) or text).strip()
    if not text:
        return False
    if text.startswith(("/", ".")):
        return True
    folded = text.casefold()
    if any(_matches(folded, alias.casefold()) for alias in BUILTIN_ALIASES):
        return True
    if any(_matches(text, command) for command in KNOWN_COMMANDS):
        return True
    exact, checks = _extras()
    if text in exact or any(check(text) for check in checks):
        return True
    rows = await all_rows("SELECT alias FROM command_aliases WHERE chat_id IN (?,0)", (chat_id,))
    if any(_matches(text, row[0]) for row in rows if row[0]):
        return True
    return _has_pending_step(chat_id, user_id, text)


def _has_pending_step(chat_id: int, user_id: int, text: str) -> bool:
    """خطوة ثانية لأمر بدأه المالك بالقناة (اضف رد/اضف امر/…) أو «نعم» للعبة احكام."""
    key = (chat_id, user_id)
    from zina import judgment_game
    from zina.group_owner import pending_owner_change
    from zina.handlers import pending_custom_command, pending_panel_input, pending_word_reaction
    from zina.member_replies import pending_replies
    from zina.owner_commands import pending_normal_replies, pending_special_replies

    if text in judgment_game.GO_TEXTS and judgment_game._game_of(chat_id, user_id):
        return True
    return any(key in pending for pending in (
        pending_custom_command, pending_panel_input, pending_word_reaction, pending_owner_change,
        pending_replies, pending_normal_replies, pending_special_replies,
    ))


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


@router.channel_post(F.text)
async def channel_command(post: Message, event_update: Update | None = None):
    if DISPATCHER is None:
        return
    owner = await channel_owner(post.bot, post.chat.id)
    if owner is None or not await _is_command(post.chat.id, owner.id, post.text or ""):
        return
    message = post.model_copy(update={"from_user": owner})
    update_id = getattr(event_update, "update_id", 0) or 0
    await DISPATCHER.feed_update(post.bot, Update(update_id=update_id, message=message))
