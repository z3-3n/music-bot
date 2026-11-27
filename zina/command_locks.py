import html
import logging
import re
import time

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from zina.db import all_rows, execute, record_group_message
from zina.roles import ROLE_POWER, can_manage_group, has_bot_role, power

logger = logging.getLogger(__name__)
QUERY_CACHE_TTL = 2.0
QUERY_CACHE_MAX_GROUPS = 512


async def _cached_rows(cache, key, query, args):
    now = time.monotonic()
    entry = cache.get(key)
    if entry and now - entry[0] < QUERY_CACHE_TTL:
        return entry[1]
    rows = await all_rows(query, args)
    if len(cache) >= QUERY_CACHE_MAX_GROUPS:
        cache.clear()
    cache[key] = (now, rows)
    return rows


CONTENT_LOCK_TYPES = (
    ("forwards", "التوجيه"), ("photos", "الصور"), ("videos", "الفيديو"),
    ("audios", "الصوتيات"), ("voice", "البصمات"), ("video_notes", "رسائل الفيديو الدائرية"),
    ("stickers", "الملصقات"), ("animations", "المتحركة"), ("documents", "الملفات"),
    ("contacts", "جهات الاتصال"), ("mentions", "المنشن"), ("locations", "المواقع"),
    ("games", "الألعاب"), ("polls", "التصويتات"),
)


def message_content_types(message: Message) -> set[str]:
    """Return lockable content types present in a Telegram message."""
    found = set()
    if getattr(message, "forward_origin", None) or getattr(message, "forward_date", None):
        found.add("forwards")
    fields = {
        "photos": "photo", "videos": "video", "audios": "audio", "voice": "voice",
        "video_notes": "video_note", "stickers": "sticker", "animations": "animation",
        "documents": "document", "contacts": "contact", "games": "game", "polls": "poll",
    }
    for content_type, field in fields.items():
        if getattr(message, field, None):
            found.add(content_type)
    if getattr(message, "location", None) or getattr(message, "venue", None):
        found.add("locations")
    entities = (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or [])
    if any(getattr(entity.type, "value", entity.type) in ("mention", "text_mention") for entity in entities):
        found.add("mentions")
    return found

# Commands are written without a dot by users. The dot remains an internal
# dispatch marker so ordinary conversation text is not mistaken for commands.
KNOWN_COMMANDS = (
    "تشغيل الذكاء للجميع", "ايقاف الذكاء للجميع",
    "تشغيل الذكاء للكل", "ايقاف الذكاء للكل",
    "تشغيل الذكاء", "ايقاف الذكاء", "سؤال+", "اكس او", "البايو", "بايو", "نبذتي", "نبذته بالرد", "بايو بالرد", "اضف ردي", "ردي", "حذف ردي", "تفعيل ردود الاعضاء", "تعطيل ردود الاعضاء", "تفعيل التشويش", "تاك للكل", "@all", "نداء", "تاك للمشرفين", "تاك للمالكين", "تاك للاساسيين", "تاك للمنشئين", "تاك للمدراء", "تاك للادمنية", "تاك للمميزين", "تاك للمستثنين", "تاك للمالكين الأساسيين", "تاك للمالكين الاساسيين", "تاك للمطورين", "تاك للمطورين الثانويين", "منع التكرار", "منع الروابط",
    "ضع عدد المسح", "ضع عدد المتفاعلين", "اضف قوانين", "حذف رد ماركداون", "مسح رد ماركداون", "اضف رد ماركداون", "ردود الماركداون", "حذف رد", "مسح رد", "اضف رد", "الردود", "رفع", "تنزيل",
    "قفل امر", "فتح امر", "اضف امر", "ضع تفاعل", "مسح الميديا", "امسح", "مسح", "مسح عدد المتفاعلين",
    "فك حظر", "فك كتم", "حظر", "طرد", "كتم", "فك",
    "تحذير", "مسح", "تثبيت", "ترحيب", "قوانين",
    "نقاطي", "سمعتي", "المتصدرين", "رصيدي", "البنك", "حسابي", "كشف حساب", "سجل البنك", "متصدرين البنك", "تحويل", "مكافأتي", "اضف نقاط", "خصم نقاط", "نكتة", "حقيقة",
    "تحدي", "روليت", "أحكام", "عقاب", "كت تويت", "زووم", "الألعاب", "العاب", "قائمة الألعاب", "بات", "لغز", "حزورة", "رياضيات", "عواصم", "أعلام", "إنجليزي", "ايموجي", "إيموجي", "دين", "عامة", "أسئلة", "اسئلة", "سؤال", "خمن", "معاني", "كلمات", "حروف", "المختلف", "العكس", "أمثلة", "الأسرع", "ترتيب", "تفكيك", "كتابة", "اسألني", "تصويت", "موسيقى",
    "أرسل خاص", "ارسل خاص", "اضف صوت", "مسح صوت", "مسح الصوتيات", "الصوتيات",
    "رتب التسلية", "تفعيل رتب التسلية", "تعطيل رتب التسلية", "تفعيل الانذارات", "تعطيل الانذارات", "لوحة المطورين", "فريق زينا", "فريق المطورين", "رتبتي المطور", "صلاحياتي كمطور", "تعيين مطور", "سحب رتبة مطور", "سجل المطورين", "إحصائيات زينا", "احصائيات زينا", "فحص زينا", "جهاتي", "الاختصارات", "المتفاعلين", "معرف ايموجي", "ايدي",
    "اضف رد مميز", "مسح رد مميز", "الردود المميزة", "مسح امر", "الأوامر", "الاوامر", "اوامر", "الأوامر المضافة", "الاوامر المضافة",
    "همس", "همسة", "همسه", "اهمس", "اهمسلي", "ه", "همسات", "تفعيل اهمس", "تعطيل اهمس", "صيح", "ردود الاعضاء", "إعدادات ردي", "تفعيل ردي", "تعطيل ردي", "تفعيل ردي بالصورة", "تعطيل ردي بالصورة", "تفعيل الايدي بالصورة", "تعطيل الايدي بالصورة", "تفعيل التشويش", "تعطيل التشويش", "مسابقة", "سحب", "السحوبات", "الغاء السحب", "الأساسيين", "الأساسي", "المالكين الأساسيين",
    "المالكين", "المدراء", "الأدمنية", "الادمنية", "المميزين", "المستثنين",
    "المنشئين", "المنشئ", "المطورين", "المطورين الثانويين",
    "اغلاق التصويت", "إنهاء التصويت", "انهاء التصويت", "نتائج التصويت",
    "رتبتي", "صلاحياتي", "تعديلاتي", "افتار", "الساعة", "الوقت", "التاريخ", "اسمي", "لقبي", "كشف",
)


BUILTIN_ALIASES = {
    "مت": "المتفاعلين",
    "ا": "ايدي",
    "ايدي": "ايدي",
    "اا": "افتار",
    "افتاري": "افتار",
    "صورتي": "افتار",
    "ت": "تثبيت",
    "ث": "تثبيت",
    "ما": "رفع مالك",
    "اس": "رفع مالك اساسي",
    "كت": "كت تويت",
}

def normalize_command(value: str) -> str:
    """Normalize a command token while keeping any arguments for prefix matching."""
    value = " ".join((value or "").strip().lstrip("./").casefold().split())
    if not value:
        return ""
    parts = value.split(" ", 1)
    parts[0] = parts[0].split("@", 1)[0]
    return " ".join(parts)


def strip_zeena_command_prefix(text: str) -> str | None:
    """Strip an explicit Arabic/English bot-name prefix only before a known command."""
    match = re.match(r"^(?:يا\s+)?(?:زينا|zeena)[\s,:،؛.!؟]+(.+)$", text or "", re.IGNORECASE)
    if not match:
        return None
    command_text = match.group(1).strip()
    candidate = normalize_command(command_text)
    if not candidate:
        return None
    known = [*KNOWN_COMMANDS, *BUILTIN_ALIASES]
    if any(
        candidate == normalize_command(command)
        or candidate.startswith(normalize_command(command) + " ")
        for command in known
    ):
        return command_text
    return None


class CommandTextMiddleware(BaseMiddleware):
    def __init__(self):
        super().__init__()
        self._query_cache = {}

    async def __call__(self, handler, event, data):
        if not isinstance(event, Message):
            return await handler(event, data)
        if event.from_user and event.from_user.is_bot:
            return await handler(event, data)
        if event.from_user and event.chat.type != "private":
            await record_group_message(
                event.chat.id,
                event.from_user.id,
                event.from_user.username,
                event.from_user.full_name,
                photo=bool(event.photo),
                comment=bool(
                    event.reply_to_message
                    and event.reply_to_message.photo
                    and (event.text or event.caption)
                ),
            )
        text = (event.text or "").strip()
        if text.lstrip(".").strip().casefold() in {"الغاء", "إلغاء"} and event.from_user:
            # Cancel only user-level interactive input. Active contests, command
            # protection setup, and features with their own stop controls remain untouched.
            from zina.handlers import (
                pending_custom_command,
                pending_panel_input,
                pending_word_reaction,
            )
            from zina.media_commands import _pending_audio
            from zina.member_replies import pending_replies
            from zina.owner_commands import (
                pending_normal_replies,
                pending_special_replies,
            )

            key = (event.chat.id, event.from_user.id)
            pending_maps = (
                pending_custom_command,
                pending_panel_input,
                pending_word_reaction,
                pending_normal_replies,
                pending_special_replies,
                pending_replies,
                _pending_audio,
            )
            cancelled = False
            for mapping in pending_maps:
                cancelled = mapping.pop(key, None) is not None or cancelled
            await event.reply(
                "تم إلغاء العملية الجارية." if cancelled
                else "لا توجد عملية قابلة للإلغاء حالياً. المسابقات وأوامر الحماية لها تحكمها الخاص."
            )
            return
        if event.text and event.chat.type != "private" and event.from_user:
            from zina.handlers import pending_custom_command

            key = (event.chat.id, event.from_user.id)
            state = pending_custom_command.get(key)
            if state:
                stage, old_command, expires_at = state
                if time.monotonic() >= expires_at:
                    pending_custom_command.pop(key, None)
                    await event.reply("انتهت مهلة إضافة الأمر. ابدأ من جديد بكتابة: اضف امر")
                    return
                if await power(event.bot, event.chat.id, event.from_user.id) < ROLE_POWER["مالك اساسي"]:
                    pending_custom_command.pop(key, None)
                    await event.reply("إضافة الأوامر الجديدة للمالك الأساسي والرتب الأعلى فقط.")
                    return
                if stage == "old":
                    old_command = text.strip()
                    if old_command.startswith("/"):
                        old_command = old_command[1:].split("@", 1)[0].strip()
                    else:
                        old_command = old_command.lstrip(".").strip()
                    if not old_command or len(old_command) > 100:
                        await event.reply("أرسل اسم أمر موجود وصحيح.")
                        return
                    pending_custom_command[key] = ("new", old_command, time.monotonic() + 300)
                    await event.reply(
                        f"تم استلام الأمر «{html.escape(old_command)}» دون تنفيذه. "
                        "أرسل الآن الاسم الجديد الذي تريد استخدامه له."
                    )
                    return
                alias = text.strip()
                if not alias or len(alias) > 60 or alias.startswith(("/", ".")):
                    await event.reply("اسم الأمر الجديد غير صالح. أرسله كنص قصير بدون نقطة.")
                    return
                await execute(
                    "INSERT INTO command_aliases(chat_id,alias,command,created_by) VALUES(?,?,?,?) "
                    "ON CONFLICT(chat_id,alias) DO UPDATE SET command=excluded.command,created_by=excluded.created_by",
                    (event.chat.id, alias, old_command, event.from_user.id),
                )
                self._query_cache.pop(("aliases", event.chat.id), None)
                pending_custom_command.pop(key, None)
                await event.reply(
                    f"✅ تم حفظ «{html.escape(alias)}» كاختصار للأمر «{html.escape(old_command)}». "
                    f"اكتب «{html.escape(alias)}» لاحقاً لتنفيذ الأمر."
                )
                return

        if event.chat.type != "private" and text:
            prefixed_command = strip_zeena_command_prefix(text)
            if prefixed_command:
                text = prefixed_command
                event = event.model_copy(update={"text": text})

        if not event.text or event.chat.type == "private":
            return await handler(event, data)
        if not text or text.startswith((".", "/", "!")):
            return await handler(event, data)

        # Built-in aliases are reserved and always available in every group.
        # Match the longest alias first and carry any command arguments through.
        for alias in sorted(BUILTIN_ALIASES, key=len, reverse=True):
            if text.casefold() == alias.casefold() or text.casefold().startswith(alias.casefold() + " "):
                arguments = text[len(alias):]
                event = event.model_copy(
                    update={"text": "." + BUILTIN_ALIASES[alias] + arguments}
                )
                return await handler(event, data)

        # Built-in command names are reserved and cannot be shadowed by a
        # group alias (for example mapping «الأوامر» to an old settings command).
        for command in sorted(KNOWN_COMMANDS, key=len, reverse=True):
            if text == command or text.startswith((command + " ", command + "\n")):
                event = event.model_copy(update={"text": "." + text})
                return await handler(event, data)

        # Custom aliases are group-specific. Match whole alias phrases (not
        # partial words), and preserve arguments after the alias for the target.
        rows = await _cached_rows(
            self._query_cache,
            ("aliases", event.chat.id),
            "SELECT alias,command FROM command_aliases WHERE chat_id=?",
            (event.chat.id,),
        )
        for alias, command in sorted(rows, key=lambda row: len(row[0]), reverse=True):
            if text.casefold() == alias.casefold() or text.casefold().startswith(alias.casefold() + " "):
                arguments = text[len(alias):]
                target = normalize_command(command)
                for builtin in sorted(BUILTIN_ALIASES, key=len, reverse=True):
                    if target.casefold() == builtin.casefold() or target.casefold().startswith(builtin.casefold() + " "):
                        target = BUILTIN_ALIASES[builtin] + target[len(builtin):]
                        break
                event = event.model_copy(update={"text": "." + target + arguments})
                return await handler(event, data)

        return await handler(event, data)


class CommandLockMiddleware(BaseMiddleware):
    def __init__(self):
        super().__init__()
        self._query_cache = {}

    async def __call__(self, handler, event, data):
        if (
            not isinstance(event, Message)
            or event.chat.type == "private"
            or (event.from_user and event.from_user.is_bot)
        ):
            return await handler(event, data)

        if event.from_user:
            content_types = message_content_types(event)
            if content_types:
                rows = await _cached_rows(
                    self._query_cache,
                    ("content_locks", event.chat.id),
                    "SELECT content_type FROM content_locks WHERE chat_id=? AND enabled=1",
                    (event.chat.id,),
                )
                locked_types = content_types.intersection(row[0] for row in rows)
                if (
                    locked_types
                    and not await has_bot_role(event.chat.id, event.from_user.id)
                    and not await can_manage_group(event.bot, event.chat.id, event.from_user.id)
                ):
                    try:
                        await event.delete()
                    except TelegramAPIError:
                        logger.info(
                            "Could not delete locked content (%s) in chat %s",
                            ",".join(sorted(locked_types)), event.chat.id,
                        )
                    # Never pass locked content to downstream feature handlers,
                    # even if Telegram permissions prevented deletion.
                    return

        if not event.text:
            return await handler(event, data)
        text = event.text.strip()
        incoming = normalize_command(text)
        if not incoming or incoming.startswith(("قفل امر", "فتح امر")):
            return await handler(event, data)
        rows = await _cached_rows(
            self._query_cache,
            ("command_locks", event.chat.id),
            "SELECT command,min_role FROM command_locks WHERE chat_id=?",
            (event.chat.id,),
        )
        matches = [
            (command, role) for command, role in rows
            if incoming == normalize_command(command)
            or incoming.startswith(normalize_command(command) + " ")
        ]
        if matches:
            _, role = max(matches, key=lambda item: len(normalize_command(item[0])))
            current_power = await power(event.bot, event.chat.id, event.from_user.id) if event.from_user else 0
            if current_power < ROLE_POWER.get(role, 10**9):
                await event.reply(f"عذراً، هذا الأمر يخص رتبة <b>{role}</b> وما فوق.")
                return
        return await handler(event, data)
