"""«منع كلمة + الكلمة»: delete any group message containing a banned word.

المرحلة 1 (منع الإزعاج): الأمر صار «منع كلمة …» عشان أي كلام يبدأ بـ «منع» ما
يتحول لكلمة ممنوعة بالغلط، والمطابقة صارت على الكلمة كاملة (كان «كس» يحذف «كسر»).

Everybody's message is deleted except members granted «استثناء» (and the
people who can grant it: group owner, «اساسي», bot developers). Edited
messages are checked too, so a word cannot be sneaked in by editing.
"""
import functools
import html
import logging
import re
import time
import unicodedata

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import Message

from zina.db import all_rows, execute, one
from zina.roles import ROLE_POWER, can_manage_exemptions, is_exempt, power

router = Router()
logger = logging.getLogger(__name__)

MANAGE_POWER = ROLE_POWER["مدير"]
MAX_WORDS = 200
MAX_WORD_LEN = 60
# «منع الروابط تشغيل» / «منع التكرار ايقاف» are existing protection toggles.
_RESERVED = ("الروابط", "التكرار")
# «منع زينا …» و«منع من البوت» أوامر المطور (developer_blocks) — مو كلمات ممنوعة
_NOT_WORD = r"(?!زينا(?:\s|$)|من\s+(?:البوت|زينا)(?:\s|$))"
ADD_RE = re.compile(r"^\.?منع\s+كلم[ةه]\s+(.+)$", re.DOTALL)
# الإلغاء يقبل «الغاء منع كلمة X» والصيغة القديمة «الغاء منع X» (عشان تنشال الكلمات القديمة)
REMOVE_RE = re.compile(
    r"^\.?(?:الغاء|إلغاء|حذف|فك)\s+منع\s+" + _NOT_WORD + r"(?:كلم[ةه]\s+(?=\S))?(.+)$", re.DOTALL,
)
# بادئات عربية شائعة قبل الكلمة الممنوعة (يا زفت، والزفت، بالزفت)
_PREFIXES = r"(?:يا\s*|وال|بال|فال|كال|لل|ال|و|ب|ف|ل)?"
LIST_WORDS = {"الكلمات الممنوعة", "قائمة المنع", "الممنوعات"}
CLEAR_WORDS = {"مسح الكلمات الممنوعة", "مسح قائمة المنع"}
_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_CACHE: dict[int, tuple[float, list[str]]] = {}
_CACHE_TTL = 5.0


def normalize(text: str) -> str:
    """Casefold and strip tashkeel/tatweel so «كَلِمـة» matches «كلمة»."""
    value = unicodedata.normalize("NFKC", text or "").casefold()
    value = _DIACRITICS.sub("", value)
    value = value.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")
    return " ".join(value.split())


@functools.lru_cache(maxsize=4096)
def _word_regex(word: str) -> re.Pattern:
    key = normalize(word)
    return re.compile(rf"(?<!\w){_PREFIXES}{re.escape(key)}(?!\w)")


def find_banned(text: str, words) -> str | None:
    """الكلمة كاملة بس: «كس» ما تمسك «كسر»، و«زفت» تمسك «يا زفت/الزفت»."""
    body = normalize(text)
    if not body:
        return None
    for word in sorted(words, key=len, reverse=True):
        if word and normalize(word) and _word_regex(word).search(body):
            return word
    return None


def invalidate(chat_id: int) -> None:
    _CACHE.pop(chat_id, None)


async def banned_words(chat_id: int) -> list[str]:
    now = time.monotonic()
    cached = _CACHE.get(chat_id)
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    rows = await all_rows("SELECT word FROM banned_words WHERE chat_id=? ORDER BY word", (chat_id,))
    words = [row[0] for row in rows]
    if len(_CACHE) > 2048:
        _CACHE.clear()
    _CACHE[chat_id] = (now, words)
    return words


def _is_word_command(text: str) -> bool:
    value = (text or "").strip()
    return bool(ADD_RE.match(value) or REMOVE_RE.match(value))


async def _spared(message: Message) -> bool:
    user = message.from_user
    if not user:
        return True
    if await is_exempt(message.chat.id, user.id):
        return True
    return await can_manage_exemptions(message.bot, message.chat.id, user.id)


class BannedWordsMiddleware(BaseMiddleware):
    """Outer middleware for message + edited_message updates."""

    async def __call__(self, handler, event, data):
        if (
            not isinstance(event, Message)
            or event.chat.type not in ("group", "supergroup")
            or not event.from_user
            or event.from_user.is_bot
        ):
            return await handler(event, data)
        text = event.text or event.caption or ""
        if not text or _is_word_command(text):
            return await handler(event, data)
        words = await banned_words(event.chat.id)
        if not words or not find_banned(text, words):
            return await handler(event, data)
        if await _spared(event):
            return await handler(event, data)
        try:
            await event.delete()
        except TelegramAPIError:
            logger.info("Could not delete banned-word message in %s", event.chat.id)
        # Never pass the banned content on to other features (AI, replies...).
        return None


class _ManagerCommand(BaseFilter):
    """Match only for managers so ordinary chat starting with «منع» flows on."""

    def __init__(self, pattern=None, exact=None):
        self.pattern = pattern
        self.exact = exact

    async def __call__(self, message: Message):
        if message.chat.type not in ("group", "supergroup") or not message.from_user:
            return False
        text = (message.text or "").strip()
        if self.exact is not None:
            if text.lstrip(".") not in self.exact:
                return False
        else:
            match = self.pattern.match(text)
            if not match:
                return False
            word = match.group(1).strip()
            if self.pattern is ADD_RE and word.split(maxsplit=1)[0] in _RESERVED:
                return False
        return await power(message.bot, message.chat.id, message.from_user.id) >= MANAGE_POWER


@router.message(F.text, _ManagerCommand(pattern=REMOVE_RE))
async def unban_word(message: Message):
    word = REMOVE_RE.match(message.text.strip()).group(1).strip()
    cur = await execute(
        "DELETE FROM banned_words WHERE chat_id=? AND word=?", (message.chat.id, normalize(word))
    )
    invalidate(message.chat.id)
    await message.reply(
        f"✅ ألغيت منع «{html.escape(word)}»." if cur.rowcount else "هذي الكلمة مو ممنوعة أصلاً."
    )


@router.message(F.text, _ManagerCommand(pattern=ADD_RE))
async def ban_word(message: Message):
    word = ADD_RE.match(message.text.strip()).group(1).strip()
    key = normalize(word)
    if not key or len(key) > MAX_WORD_LEN or "\n" in word:
        await message.reply(f"اكتب: منع كلمة + الكلمة (سطر واحد وبحد {MAX_WORD_LEN} حرف).")
        return
    count = await one("SELECT COUNT(*) FROM banned_words WHERE chat_id=?", (message.chat.id,))
    if count and count[0] >= MAX_WORDS:
        await message.reply(f"وصلت الحد ({MAX_WORDS} كلمة). احذف بعضها بـ «الغاء منع كلمة + الكلمة».")
        return
    await execute(
        "INSERT OR IGNORE INTO banned_words(chat_id,word,added_by) VALUES(?,?,?)",
        (message.chat.id, key, message.from_user.id),
    )
    invalidate(message.chat.id)
    try:
        # Hide the banned word itself from the chat.
        await message.delete()
    except TelegramAPIError:
        pass
    await message.answer(
        "🚫 تم منع الكلمة. أي رسالة فيها تنحذف، إلا المستثنين.\n"
        "للاستثناء: رد على العضو واكتب «رفع استثناء» (للمالك والأساسي).\n"
        "للإلغاء: «الغاء منع كلمة + الكلمة» · القائمة: «الكلمات الممنوعة»"
    )


@router.message(F.text, _ManagerCommand(exact=LIST_WORDS))
async def list_banned_words(message: Message):
    words = await banned_words(message.chat.id)
    if not words:
        await message.reply("ما فيه كلمات ممنوعة بهذي المجموعة.")
        return
    lines = [f"🚫 <b>الكلمات الممنوعة</b> ({len(words)})"]
    lines += [f"{i}. <tg-spoiler>{html.escape(w)}</tg-spoiler>" for i, w in enumerate(words, 1)]
    await message.reply("\n".join(lines))


@router.message(F.text, _ManagerCommand(exact=CLEAR_WORDS))
async def clear_banned_words(message: Message):
    cur = await execute("DELETE FROM banned_words WHERE chat_id=?", (message.chat.id,))
    invalidate(message.chat.id)
    await message.reply(f"🧹 تم مسح قائمة المنع ({cur.rowcount} كلمة).")
