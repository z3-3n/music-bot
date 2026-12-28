import html
import logging
import re
import time
import unicodedata

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from zina.db import all_rows, execute, record_group_message
from zina.profanity import find_insult
from zina.protection import apply_protection_punishment, protection_is_enabled
from zina.roles import ROLE_POWER, can_manage_group, has_bot_role, power

logger = logging.getLogger(__name__)
COMMAND_SOURCE_TEXT_KEY = "zeena_command_source_text"
QUERY_CACHE_TTL = 2.0
QUERY_CACHE_MAX_GROUPS = 512
_command_lock_cache_epochs = {}
_content_lock_cache_epochs = {}


def invalidate_content_lock_cache(chat_id: int) -> None:
    _content_lock_cache_epochs[chat_id] = _content_lock_cache_epochs.get(chat_id, 0) + 1
    try:  # «قفل السب» يشمل دردشة المكالمة أيضاً
        from zina.music import call_chat_guard

        call_chat_guard.invalidate(chat_id)
    except Exception:  # noqa: BLE001
        pass


def invalidate_command_lock_cache(chat_id: int) -> None:
    """Force every middleware instance to reload this group's lock definitions."""
    _command_lock_cache_epochs[chat_id] = _command_lock_cache_epochs.get(chat_id, 0) + 1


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
    ("links", "الروابط"), ("identifiers", "المعرفات"), ("mentions", "التاك"),
    ("explanations", "الشارحة"), ("edited", "التعديل"), ("animations", "المتحركة"),
    ("documents", "الملفات"), ("photos", "الصور"),
    ("videos", "الفيديو"), ("markdown", "الماركداون"), ("bots", "البوتات"),
    ("repetition", "التكرار"), ("copy_paste", "الكلايش"), ("selfies", "السيلفي"),
    ("stickers", "الملصقات"), ("inline", "الإنلاين"), ("chat", "الدردشة"),
    ("quotes", "الاقتباس"), ("forwards", "التوجيه"), ("songs", "الأغاني"),
    ("audios", "الصوت"), ("contacts", "الجهات"), ("notifications", "الإشعارات"),
    ("pin", "التثبيت"), ("media", "الوسائط"),
    ("insults", "السب"), ("persian", "الفارسية"), ("english", "الإنجليزية"),
    ("blasphemy", "الكفر"), ("adult", "المحتوى الإباحي"), ("join", "الدخول"),
    ("all", "الكل"), ("spoiler", "التشويش"), ("custom_stickers", "الملصقات المميزة"),
    ("voice", "البصمات"), ("video_notes", "الفيديو الدائري"), ("polls", "التصويتات"),
    ("games", "الألعاب"), ("locations", "المواقع"),
)

# أقفال الحماية الضرورية: مقفولة من البداية بكل قروب (طلب المالك، الجولة 34).
# أي قروب يقدر يفتحها بالأمر أو بالأزرار، وفتحه ينحفظ (صف enabled=0) فما يرجع يتقفل.
DEFAULT_CONTENT_LOCKS = frozenset({"insults", "adult", "blasphemy"})


def content_lock_state(rows) -> dict[str, bool]:
    """حالة كل قفل = الافتراضي ثم اللي محفوظ للقروب (rows = content_type, enabled)."""
    state = {key: True for key in DEFAULT_CONTENT_LOCKS}
    state.update({content_type: bool(enabled) for content_type, enabled in rows})
    return state


def effective_content_locks(rows) -> set[str]:
    return {key for key, locked in content_lock_state(rows).items() if locked}


async def is_content_locked(chat_id: int, content_type: str) -> bool:
    from zina.db import one

    row = await one("SELECT enabled FROM content_locks WHERE chat_id=? AND content_type=?", (chat_id, content_type))
    return bool(row[0]) if row else content_type in DEFAULT_CONTENT_LOCKS


_TEXT_LOCK_PATTERNS = {
    # المرحلة 1: كلمة كاملة بس (كانت تمسك «كلبي/تحقير/كفرات» وتحذف رسائل عادية)،
    # و«كلب/لعين» شلناها — مزح مو سب (قرار المالك). الباقي بقائمة words.txt.
    "insults": re.compile(r"(?<!\w)(?:يا\s*)?(?:حمار|غبي|احمق|أحمق|تافه|حقير)(?!\w)", re.IGNORECASE),
    "adult": re.compile(r"(?<!\w)(?:إباحي|اباحي|سكس|porn|xxx|nudes?)(?!\w)", re.IGNORECASE),
    "blasphemy": re.compile(r"(?<!\w)(?:ال|يا\s*)?(?:كافر|ملحد)(?!\w)", re.IGNORECASE),
}
_LINK_RE = re.compile(r"(?:https?://|www\.|t\.me/|telegram\.me/)", re.IGNORECASE)
_USERNAME_RE = re.compile(r"(?<![\w])@[A-Za-z0-9_]{3,32}")
_PERSIAN_RE = re.compile(r"[پچژگکی]")
_ENGLISH_RE = re.compile(r"[A-Za-z]")
_EXPLANATION_RE = re.compile(r"(?:^|\s)(?:شرح|اشرح|توضيح|وضح)[:：]", re.IGNORECASE)
_RECENT_TEXT: dict[tuple[int, int], tuple[str, float]] = {}


def message_content_types(message: Message) -> set[str]:
    """Classify Telegram content into configurable group protection locks."""
    found: set[str] = set()
    text = (getattr(message, "text", None) or getattr(message, "caption", None) or "")
    entities = (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or [])
    if text:
        found.update(("chat",))
        if len(text.strip()) >= 4:
            key = (message.chat.id, message.from_user.id if message.from_user else 0)
            normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
            old = _RECENT_TEXT.get(key)
            current = time.monotonic()
            if old and old[0] == normalized and current - old[1] <= 60:
                found.add("repetition")
            _RECENT_TEXT[key] = (normalized, current)
            if len(_RECENT_TEXT) > 4096:
                cutoff = current - 60
                for recent_key, recent_value in list(_RECENT_TEXT.items()):
                    if recent_value[1] < cutoff:
                        _RECENT_TEXT.pop(recent_key, None)
                if len(_RECENT_TEXT) > 4096:
                    _RECENT_TEXT.clear()
    entity_types = {getattr(entity.type, "value", entity.type) for entity in entities}
    media_fields = {
        "photos": "photo", "videos": "video", "audios": "audio", "voice": "voice",
        "video_notes": "video_note", "stickers": "sticker", "animations": "animation",
        "documents": "document", "contacts": "contact", "games": "game", "polls": "poll",
    }
    for kind, field in media_fields.items():
        if getattr(message, field, None):
            found.add(kind)
    if getattr(message, "forward_origin", None) or getattr(message, "forward_date", None):
        found.add("forwards")
    if getattr(message, "location", None) or getattr(message, "venue", None):
        found.add("locations")
    if getattr(message, "pinned_message", None):
        found.add("pin")
    service_fields = (
        "pinned_message", "new_chat_members", "left_chat_member", "new_chat_title",
        "new_chat_photo", "delete_chat_photo", "group_chat_created",
        "supergroup_chat_created", "channel_chat_created", "migrate_to_chat_id",
        "migrate_from_chat_id", "video_chat_started", "video_chat_ended",
        "video_chat_scheduled", "video_chat_participants_invited",
        "forum_topic_created", "forum_topic_edited", "forum_topic_closed",
        "forum_topic_reopened", "general_forum_topic_hidden",
        "general_forum_topic_unhidden",
    )
    if any(getattr(message, field, None) for field in service_fields):
        found.add("notifications")
    if getattr(message, "new_chat_members", None):
        found.add("join")
        if any(getattr(member, "is_bot", False) for member in message.new_chat_members):
            found.add("bots")
    if getattr(message, "via_bot", None):
        found.add("inline")
    if getattr(message, "reply_to_message", None):
        found.add("quotes")
    if "text_mention" in entity_types or _USERNAME_RE.search(text):
        found.add("identifiers")
    if entity_types.intersection({"mention", "text_mention"}):
        found.add("mentions")
    if "url" in entity_types or "text_link" in entity_types or _LINK_RE.search(text):
        found.add("links")
    if entity_types.intersection({"bold", "italic", "underline", "strikethrough", "spoiler", "code", "pre", "text_link"}):
        found.add("markdown")
    if "spoiler" in entity_types:
        found.add("spoiler")
    if text and _PERSIAN_RE.search(text):
        found.add("persian")
    if text and _ENGLISH_RE.search(text):
        found.add("english")
    for lock_type, pattern in _TEXT_LOCK_PATTERNS.items():
        if text and pattern.search(text):
            found.add(lock_type)
    # قائمة السب القوية (words.txt) — تكمّل الكلمات الأساسية فوق
    if text and "insults" not in found and find_insult(text):
        found.add("insults")
    if text and _EXPLANATION_RE.search(text):
        found.add("explanations")
    if getattr(message, "edit_date", None):
        found.add("edited")
    if any(getattr(getattr(entity, "type", None), "value", None) == "custom_emoji" for entity in entities):
        found.add("custom_stickers")
    sticker = getattr(message, "sticker", None)
    if sticker and getattr(sticker, "custom_emoji_id", None):
        found.add("custom_stickers")
    if getattr(message, "photo", None):
        found.add("selfies")
    if getattr(message, "audio", None) or getattr(message, "voice", None):
        found.add("songs")
    if text and re.search(r"(?:^|\s)(?:id|آيدي|ايدي)[:= ]+\d+", text, re.IGNORECASE):
        found.add("identifiers")
    if text and len(text) > 250 and len(set(text)) < 8:
        found.add("copy_paste")
    if getattr(message, "message_id", None):
        found.add("all")
    if any(getattr(message, field, None) for field in ("photo", "video", "audio", "voice", "video_note", "sticker", "animation", "document")):
        found.add("media")
    return found

# Commands are written without a dot by users. The dot remains an internal
# dispatch marker so ordinary conversation text is not mistaken for commands.
KNOWN_COMMANDS = (
    "تشغيل الذكاء للجميع", "ايقاف الذكاء للجميع",
    "تشغيل الذكاء للكل", "ايقاف الذكاء للكل",
    "تشغيل الذكاء الاصطناعي", "إيقاف الذكاء الاصطناعي", "ايقاف الذكاء الاصطناعي",
    "تشغيل الذكاء", "ايقاف الذكاء",
    "تفعيل الحماية", "تعطيل الحماية", "تفعيل الرابط", "تعطيل الرابط",
    "تفعيل الايدي", "تعطيل الايدي", "تفعيل الردود", "تعطيل الردود",
    "تفعيل الردود العامة", "تعطيل الردود العامة", "تفعيل الهمس", "تعطيل الهمس",
    "تفعيل الرفع", "تعطيل الرفع", "تفعيل الطرد", "تعطيل الطرد",
    "تفعيل من ضافني", "تعطيل من ضافني", "من ضافني",
    "تفعيل اطردني", "تعطيل اطردني", "اطردني",
    "تفعيل الألعاب", "تعطيل الألعاب", "تفعيل الالعاب", "تعطيل الالعاب",
    "تفعيل العاب نايا", "تفعيل ألعاب نايا", "تشغيل العاب نايا", "تشغيل ألعاب نايا", "تفعيل فعاليات نايا", "تشغيل فعاليات نايا", "تعطيل العاب نايا", "تعطيل ألعاب نايا", "ايقاف العاب نايا", "إيقاف ألعاب نايا", "إيقاف العاب نايا", "ايقاف ألعاب نايا", "تعطيل فعاليات نايا", "ايقاف فعاليات نايا", "إيقاف فعاليات نايا",
    "تشغيل الألعاب", "إيقاف الألعاب", "ايقاف الألعاب",
    "تشغيل الموسيقى", "إيقاف الموسيقى", "ايقاف الموسيقى",
    "تشغيل المراقب", "إيقاف المراقب", "ايقاف المراقب",
    "تفعيل سب المكالمات", "تعطيل سب المكالمات",
    "سؤال+",  "اكس او", "البايو", "بايو", "نبذتي", "نبذته بالرد", "بايو بالرد", "اضف ردي", "اضف ردي مميز", "ردي", "حذف ردي", "اضف رده", "انهاء المسابقة", "إنهاء المسابقة", "المالك", "تغير يوزر المالك", "تغير يوزر المطور", "احكام", "انهاء احكام", "إنهاء احكام", "شبيهي", "شبيهتي", "انهاء المسابقات", "إنهاء المسابقات", "تفعيل ردود الاعضاء", "تعطيل ردود الاعضاء", "تفعيل التشويش", "تاك للكل", "@all", "نادهم", "ناديهم", "نداء", "تاك للمشرفين", "تاك للمالكين", "تاك للاساسيين", "تاك للمنشئين", "تاك للمدراء", "تاك للادمنية", "تاك للمميزين", "تاك للمستثنين", "تاك للمالكين الأساسيين", "تاك للمالكين الاساسيين", "تاك للمطورين", "تاك للمطورين الثانويين", "منع التكرار", "منع الروابط",
    "ضع عدد المسح", "ضع عدد المتفاعلين", "اضف قوانين", "حذف رد ماركداون", "مسح رد ماركداون", "اضف رد ماركداون", "ردود الماركداون", "حذف رد", "مسح رد", "اضف رد", "الردود", "رفع", "تنزيل", "رفع المشرفين",
    "قفل امر", "فتح امر", "اضف امر", "ضع تفاعل", "مسح تفاعل", "التفاعلات", "مسح الميديا", "امسح", "مسح", "مسح عدد المتفاعلين",
    "فك حظر", "فك كتم", "حظر", "طرد", "كتم", "فك",
    "تحذير", "مسح", "تثبيت", "ترحيب", "قوانين", "تفعيل الترحيب", "تعطيل الترحيب", "تشغيل الترحيب", "ايقاف الترحيب", "إيقاف الترحيب", "تفعيل ترحيب", "تعطيل ترحيب",
    "نقاطي", "سمعتي", "المتصدرين", "رصيدي", "البنك", "حسابي", "كشف حساب", "سجل البنك", "متصدرين البنك", "تحويل", "مكافأتي", "اضف نقاط", "خصم نقاط", "نكتة", "حقيقة",
    "تحدي", "روليت", "أحكام", "عقاب", "كت تويت", "زووم", "الألعاب", "الالعاب", "العاب", "قائمة الالعاب", "قائمة الألعاب", "بات", "لغز", "حزورة", "رياضيات", "عواصم", "أعلام", "إنجليزي", "ايموجي", "إيموجي", "دين", "عامة", "أسئلة", "اسئلة", "سؤال", "خمن", "معاني", "كلمات", "حروف", "المختلف", "العكس", "أمثلة", "الأسرع", "ترتيب", "تفكيك", "كتابة", "اسألني", "توب", "توب الاعجابات", "توب المفضلة", "توب التشغيل", "توب المتفاعلين", "توب البنك", "توب الالعاب", "خمن الاغنية", "خمن الأغنية", "اغاني ايموجي", "اغنية ايموجي", "اغاني", "أغاني", "تصويت", "موسيقى",
    "أرسل خاص", "ارسل خاص", "اضف صوت", "مسح صوت", "مسح الصوتيات", "الصوتيات",
    "رتب التسلية", "تفعيل رتب التسلية", "تعطيل رتب التسلية", "تفعيل الانذارات", "تعطيل الانذارات", "ضع قناة السجل", "حذف قناة السجل", "ضع قروب الانذارات", "حذف قروب الانذارات", "ضع قناة المطور", "حذف قناة المطور", "ضع قروب السجل", "حذف قروب السجل", "ضع قروب المطور", "حذف قروب المطور", "ضع اشعارات المطورين", "حظر عام", "كتم عام", "الغاء حظر عام", "الغاء كتم عام", "المحظورين عام", "المكتومين عام", "لوحة المطورين", "فريق زينا", "فريق المطورين", "رتبتي المطور", "صلاحياتي كمطور", "تعيين مطور", "سحب رتبة مطور", "سجل المطورين", "إحصائيات زينا", "احصائيات زينا", "حالة البوت", "احصائيات البوت", "فحص زينا", "جهاتي", "الاختصارات", "المتفاعلين", "معرف ايموجي", "ايدي",
    "اضف رد مميز", "مسح رد مميز", "الردود المميزة", "مسح امر", "حذف امر", "الأوامر", "الاوامر", "اوامر", "الأوامر المضافة", "الاوامر المضافة",
    "همس", "همسة", "همسه", "اهمس", "اهمسلي", "ه", "همسات", "قفل همستي", "فتح همستي", "حذف همستي", "مسح همستي", "روليت متسابق", "تفعيل اهمس", "تعطيل اهمس", "حد الهمسات", "استثناء همسات", "الغاء استثناء همسات", "المستثنين من الهمسات", "صيح", "ردود الاعضاء", "إعدادات ردي", "تفعيل ردي", "تعطيل ردي", "تفعيل ردي بالصورة", "تعطيل ردي بالصورة", "تفعيل الايدي بالصورة", "تعطيل الايدي بالصورة", "تفعيل التشويش", "تعطيل التشويش", "مسابقة", "توكيل", "سحب", "السحوبات", "الغاء السحب", "الأساسيين", "الأساسي", "المالكين الأساسيين",
    "المالكين", "المدراء", "الأدمنية", "الادمنية", "المميزين", "المستثنين",
    "المنشئين", "المنشئ", "المطورين", "المطورين الثانويين",
    "اغلاق التصويت", "إنهاء التصويت", "انهاء التصويت", "نتائج التصويت",
    "المحظورين", "قائمة المحظورين", "مسح المحظورين", "اختيار ميزات زينا", "ازالة ميزات زينا",
    "رتبتي", "صلاحياتي", "تعديلاتي", "افتار", "الساعة", "الوقت", "التاريخ", "اسمي", "لقبي", "موقعي", "كشف",
)
# R80 الألعاب الأونلاين بالمتصفح (لازم تطابق zina/web_games/router.ALL_COMMANDS)
KNOWN_COMMANDS += (
    "العاب اونلاين", "العاب أونلاين", "الالعاب الاونلاين", "الألعاب الأونلاين", "ارسم وخمن", "أرسم وخمن",
)
# R66 ألعاب التحدي (لازم تطابق zina/online_games/registry.ALL_COMMANDS)
KNOWN_COMMANDS += (
    "العاب التحدي", "ألعاب التحدي",
    "خمن الرقم", "كلمة السر", "كلمه السر", "حجرة ورقة مقص", "حجره ورقه مقص", "اربعة بخط", "أربعة بخط", "اربعه بخط",
    "تحدي اسئلة", "تحدي أسئلة", "تحدي اسئله", "الجاسوس", "روليت الاقصاء", "روليت الإقصاء",
    "سلسلة الكلمات", "سلسله الكلمات",
    "الغام", "ألغام", "الالغام", "الألغام", "المشابه", "الكنز", "رتب الارقام", "رتب الأرقام", "الذاكرة", "الذاكره",
    "وين المختلف", "اللون", "البطاطا", "البطاطا الحارة", "البطاطا الحاره",
)
# 🏰 ZEENA KINGDOM (لازم تطابق zina/kingdom/router.COMMANDS)
KNOWN_COMMANDS += ("المملكة", "المملكه", "مملكتي", "زينا كينجدم", "مملكة زينا", "مملكه زينا")
KNOWN_COMMANDS += ("نسخة المملكة القديمة", "نسخه المملكه القديمه", "نسخة المملكه القديمه")   # router.BACKUP_COMMANDS
# أوامر الموسيقى اللي تشتغل بدون "/" (لازم تطابق MUSIC_BARE_COMMANDS في zina/music/commands.py)
KNOWN_COMMANDS += (
    "يوت", "بحث", "شغل", "تشغيل", "مفضلاتي", "مفضلتي",
    "تخطي", "ايقاف", "القائمة", "الانتظار", "اوامر الموسيقى", "أوامر الموسيقى", "السابق", "بث", "فيد",
)
# أوامر نايا (زينا الاجتماعية) — لازم تطابق SOCIAL_COMMANDS في zina/social/commands.py
KNOWN_COMMANDS += (
    "تفعيل نايا", "تفعيل زينا الاجتماعية", "تعطيل نايا", "تعطيل زينا الاجتماعية",
    "لوحة نايا", "اعدادات نايا", "إعدادات نايا", "حالة نايا", "حذف ذاكرة نايا", "مسح ذاكرة نايا",
    "ذاكرة نايا", "وش تتذكر نايا",
    "نايا غادري", "غادري نايا", "نايا غادري القروب", "نايا اطلعي من القروب", "فتح نايا غادري", "قفل نايا غادري",
    "نايا ريستارت", "ريستارت نايا", "نايا رستارت",
    "فحص الذكاء", "فحص نفيديا",
    "فحص التحميل", "حذف الكوكيز",
    "فحص الاستضافة", "اختبار النفق", "اختبار كلاودفلير", "اختبار تيلسكيل",
    "تشغيل النفق", "حالة النفق", "ايقاف النفق",
    "نايا ردي صوت", "نايا ردي بالصوت", "نايا ردي بصوتك",
    "نايا احكي صوت", "نايا احكي بالصوت", "نايا احكي بصوتك",
    "نايا ردي كتابة", "نايا ردي كتابه", "نايا ردي بالكتابة", "نايا ردي بالكتابه",
    "نايا ردي بالمحادثة", "نايا ردي بالمحادثه", "نايا ردي محادثة",
    "نايا ردي كول", "نايا ردي بالكول",
    "تعطيل تنشيط القروب", "ايقاف تنشيط القروب", "إيقاف تنشيط القروب", "تفعيل تنشيط القروب", "تشغيل تنشيط القروب",
)
# ⚽ نتائج الكرة — لازم تطابق FOOTBALL_COMMANDS في zina/football.py
KNOWN_COMMANDS += (
    "تفعيل نتائج الكرة", "تفعيل نتايج الكرة", "تعطيل نتائج الكرة", "تعطيل نتايج الكرة",
    "دوريات الكرة", "مباريات اليوم", "نتائج الكرة", "نتايج الكرة",
    "اضف دوري", "أضف دوري", "اضافة دوري", "إضافة دوري", "حذف دوري", "شيل دوري",
    "احداث المباراة", "أحداث المباراة", "احداث مباراة", "أحداث مباراة", "احداث المباريات", "أحداث المباريات",
    "تفاصيل المباراة", "تفاصيل مباراة", "احصائيات المباراة", "إحصائيات المباراة", "احصائيات مباراة", "إحصائيات مباراة",
    "تعطيل مباريات اليوم", "تفعيل مباريات اليوم", "تعطيل دوريات الكرة", "تفعيل دوريات الكرة",
    "تعطيل احداث المباراة", "تفعيل احداث المباراة", "تعطيل أحداث المباراة", "تفعيل أحداث المباراة",
    "تعطيل احداث المباريات", "تفعيل احداث المباريات", "تعطيل أحداث المباريات", "تفعيل أحداث المباريات",
)
KNOWN_COMMANDS += tuple(
    command
    for _action in ("قفل", "فتح")
    for _key, label in CONTENT_LOCK_TYPES
    for command in (f"{_action} {label}",)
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
    # صيغ مشهورة للإدارة كانت ما تسوي شي — نفس أوامر الكتم/الحظر
    "تقييد": "كتم",
    "فك تقييد": "فك كتم",
    "فك التقييد": "فك كتم",
    "الغاء تقييد": "فك كتم",
    "إلغاء تقييد": "فك كتم",
    "الغاء التقييد": "فك كتم",
    "إلغاء التقييد": "فك كتم",
    "الغاء كتم": "فك كتم",
    "إلغاء كتم": "فك كتم",
    "الغاء الكتم": "فك كتم",
    "إلغاء الكتم": "فك كتم",
    # المرحلة 2 (R68): صيغ «اضف ردي/رده» الملزوقة والمختصرة ← الأمر الأصلي (وقفل الأمر يمشي عليها)
    "ضف ردي": "اضف ردي",
    "اضفردي": "اضف ردي",
    "ضفردي": "اضف ردي",
    "اضفرديمميز": "اضف ردي مميز",
    "اضف رديمميز": "اضف ردي مميز",
    "ضفرديمميز": "اضف ردي مميز",
    "ضف رديمميز": "اضف ردي مميز",
    "ضف رده": "اضف رده",
    "اضفرده": "اضف رده",
    "ضفرده": "اضف رده",
    "اضفردهمميز": "اضف رده مميز",
    "اضف ردهمميز": "اضف رده مميز",
    "ضفردهمميز": "اضف رده مميز",
    "ضف ردهمميز": "اضف رده مميز",
    "الغاء حظر": "فك حظر",
    "إلغاء حظر": "فك حظر",
    "الغاء الحظر": "فك حظر",
    "إلغاء الحظر": "فك حظر",
}

def normalize_command(value: str) -> str:
    """Normalize a command token while keeping any arguments for prefix matching."""
    value = " ".join((value or "").strip().lstrip("./").casefold().split())
    if not value:
        return ""
    parts = value.split(" ", 1)
    parts[0] = parts[0].split("@", 1)[0]
    return " ".join(parts)


# ── المرحلة 3 (R69): كل أمر يشتغل بالهاء والتاء المربوطة (حقيقه = حقيقة، اضف ردة = اضف رده) ──
_TAA_FOLD = str.maketrans("ة", "ه")
_TAA_INDEX: tuple[int, dict[str, list[str]], list[str]] | None = None


def fold_taa(value: str) -> str:
    """ة ← ه (الطول ما يتغير، فنقدر نقص من النص الأصلي بنفس المكان)."""
    return (value or "").translate(_TAA_FOLD)


# أوامر لها معالج خاص (regex/مجموعات) ومو بـ KNOWN_COMMANDS — نفس الشي تشتغل بالهاء والتاء
TAA_EXTRA_COMMANDS = (
    "ضع رسالة التنظيف",
    "ضع قناة الانذارات", "حذف قناة الانذارات", "ضع قناة اشعارات المطور", "ضع قروب اشعارات المطور",
    "حذف قناة اشعارات المطور", "حذف قروب اشعارات المطور",
    "القروبات الممنوعة", "قائمة القروبات الممنوعة", "الممنوعة من زينا", "قائمة الممنوعين من البوت",
    "قائمة الحظر العام", "قائمة الكتم العام", "منع كلمة",
)


def _extra_taa_commands() -> list[str]:
    """أوامر المعالجات الخاصة (تنقرا وقت التشغيل عشان ما يصير استيراد دائري)."""
    extra = list(TAA_EXTRA_COMMANDS)
    try:
        from zina import auto_clean, contests, member_lookup, updater
        from zina.music import commands as music_commands

        extra += [*auto_clean.SETTINGS_TEXTS, *auto_clean.MESSAGE_CLEAR]
        extra += ["مسح " + word for word in auto_clean.TYPE_WORDS]
        extra += [*contests.PURGE_DRAFTS_TEXTS, *member_lookup.COMMANDS, *updater.RESTART_COMMANDS]
        extra += [*music_commands.FAV_WORDS, *music_commands.CONTROL_WORDS, *music_commands.QUEUE_WORDS]
    except Exception:  # noqa: BLE001 — لو موديول ما انحمل نكمل بالباقي
        logger.debug("taa extra commands partially loaded", exc_info=True)
    return extra


def _taa_index():
    global _TAA_INDEX
    base = len(KNOWN_COMMANDS) + len(BUILTIN_ALIASES)
    if _TAA_INDEX is not None and _TAA_INDEX[0] == base:
        return _TAA_INDEX
    grouped: dict[str, list[str]] = {}
    for command in [*KNOWN_COMMANDS, *BUILTIN_ALIASES, *_extra_taa_commands()]:
        # الأوامر بحرف واحد («ه») ما ننحسب لها «ة» لحالها
        if len(command) < 2 or ("ه" not in command and "ة" not in command):
            continue
        spellings = grouped.setdefault(fold_taa(command), [])
        if command not in spellings:
            spellings.append(command)
    _TAA_INDEX = (base, grouped, sorted(grouped, key=len, reverse=True))
    return _TAA_INDEX


def taa_canonical(text: str, *, whole_only: bool = False) -> str | None:
    """لو النص أمر معروف بس مكتوب بالهاء بدل التاء المربوطة (أو العكس) يرجّعه بالكتابة المسجلة
    (مع الوسائط بعده كما هي). يرجّع None لو مكتوب صح أصلاً أو مو أمر."""
    if not text or ("ه" not in text and "ة" not in text):
        return None
    dots = len(text) - len(text.lstrip("."))
    body = text[dots:]
    folded = fold_taa(body)
    _count, grouped, ordered = _taa_index()
    for key in ordered:
        if folded == key or (not whole_only and folded.startswith((key + " ", key + "\n"))):
            head = body[:len(key)]
            spellings = grouped[key]
            if head in spellings:
                return None                      # مكتوب بإحدى الكتابات المسجلة
            return text[:dots] + spellings[0] + body[len(key):]
    return None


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
    candidate = fold_taa(candidate)
    if any(
        candidate == fold_taa(normalize_command(command))
        or candidate.startswith(fold_taa(normalize_command(command)) + " ")
        for command in known
    ):
        return command_text
    return None


_TEXT_MIDDLEWARES: list = []


def clear_alias_caches() -> None:
    """بعد حذف/إضافة اختصار عام: كل القروبات تقرا الجديد فوراً."""
    for middleware in _TEXT_MIDDLEWARES:
        for key in [k for k in middleware._query_cache if k[0] == "aliases"]:
            middleware._query_cache.pop(key, None)


class CommandTextMiddleware(BaseMiddleware):
    def __init__(self):
        super().__init__()
        self._query_cache = {}
        _TEXT_MIDDLEWARES.append(self)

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
        if event.chat.type != "private" and event.from_user and text and isinstance(data, dict):
            data[COMMAND_SOURCE_TEXT_KEY] = text
        if text.lstrip(".").strip().casefold() in {"الغاء", "إلغاء"} and event.from_user:
            # Cancel only user-level interactive input. Active contests, command
            # protection setup, and features with their own stop controls remain untouched.
            from zina.handlers import (
                pending_custom_command,
                pending_panel_input,
                pending_word_reaction,
            )
            from zina.media_commands import _pending_audio
            from zina.group_owner import pending_owner_change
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
                pending_owner_change,
                _pending_audio,
            )
            cancelled = False
            for mapping in pending_maps:
                cancelled = mapping.pop(key, None) is not None or cancelled
            if event.chat.type == "private":
                from zina.contests import cancel_private_wizard

                cancelled = await cancel_private_wizard(event.from_user.id, event.bot) or cancelled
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
                stage, old_command, expires_at, general = (*state, False)[:4]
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
                    pending_custom_command[key] = ("new", old_command, time.monotonic() + 300, general)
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
                    (0 if general else event.chat.id, alias, old_command, event.from_user.id),
                )
                for cache_key in [k for k in self._query_cache if k[0] == "aliases"]:
                    if general or cache_key == ("aliases", event.chat.id):
                        self._query_cache.pop(cache_key, None)
                pending_custom_command.pop(key, None)
                await event.reply(
                    f"✅ تم حفظ «{html.escape(alias)}» كاختصار للأمر «{html.escape(old_command)}»"
                    + (" 🌐 بكل القروبات" if general else "") + ". "
                    f"اكتب «{html.escape(alias)}» لاحقاً لتنفيذ الأمر."
                )
                from zina.owner_commands import show_updated_shortcuts

                await show_updated_shortcuts(event)
                return

        if event.chat.type != "private" and text:
            prefixed_command = strip_zeena_command_prefix(text)
            if prefixed_command:
                text = prefixed_command
                event = event.model_copy(update={"text": text})

        if text and event.text:                      # R69: الهاء/التاء المربوطة (قروبات وخاص)
            # بالخاص الرسالة كلها لازم تكون الأمر — عشان نص إذاعة/معالج يبدأ بكلمة أمر ما يتغير
            fixed = taa_canonical(text, whole_only=event.chat.type == "private")
            if fixed is not None:
                text = fixed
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
            # اختصارات القروب أولاً، ثم العامة (chat_id=0) اللي تشتغل بكل القروبات
            "SELECT alias,command FROM command_aliases WHERE chat_id IN (?,0) ORDER BY chat_id=0",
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


TELEGRAM_SERVICE_IDS = {777000, 1087968824}   # منشورات القناة المربوطة، المشرف المخفي (اللي يكتب «باسم قناته» يبقى يتحاسب)


def is_channel_or_anonymous_admin(message) -> bool:
    """منشور القناة المربوطة (يجي من «Telegram» 777000) أو مشرف مخفي (باسم القروب نفسه) — مو عضو يخالف.
    R58: قبل كانت الحماية تحذف منشورات القناة بقروب التعليقات لما تنعدل وتطلع «مخالفة» من Telegram (777000)."""
    if getattr(message, "is_automatic_forward", None):
        return True
    user = getattr(message, "from_user", None)
    if user is not None and user.id in TELEGRAM_SERVICE_IDS:
        return True
    sender_chat = getattr(message, "sender_chat", None)
    return sender_chat is not None and sender_chat.id == getattr(getattr(message, "chat", None), "id", None)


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

        if event.from_user and not is_channel_or_anonymous_admin(event) and await protection_is_enabled(event.chat.id):
            content_types = message_content_types(event)
            if content_types:
                rows = await _cached_rows(
                    self._query_cache,
                    ("content_locks", event.chat.id, _content_lock_cache_epochs.get(event.chat.id, 0)),
                    "SELECT content_type,enabled FROM content_locks WHERE chat_id=?",
                    (event.chat.id,),
                )
                locked_types = content_types.intersection(effective_content_locks(rows))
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
                    if event.new_chat_members and locked_types.intersection({"join", "bots", "all"}):
                        entrants = event.new_chat_members or []
                        if "join" not in locked_types and "all" not in locked_types:
                            entrants = [entrant for entrant in entrants if getattr(entrant, "is_bot", False)]
                        for entrant in entrants:
                            await apply_protection_punishment(event.bot, event.chat.id, entrant.id)
                    else:
                        await apply_protection_punishment(event.bot, event.chat.id, event.from_user.id)
                    # Never pass locked content to downstream feature handlers,
                    # even if Telegram permissions prevented deletion.
                    return

        if not event.text:
            return await handler(event, data)
        text = event.text.strip()
        incoming_candidates = {normalize_command(text)}
        source_text = data.get(COMMAND_SOURCE_TEXT_KEY) if isinstance(data, dict) else None
        if source_text:
            incoming_candidates.add(normalize_command(source_text))
        incoming_candidates.discard("")
        if not incoming_candidates or any(
            candidate.startswith(("قفل امر", "فتح امر")) for candidate in incoming_candidates
        ):
            return await handler(event, data)
        rows = await _cached_rows(
            self._query_cache,
            (
                "command_locks",
                event.chat.id,
                _command_lock_cache_epochs.get(event.chat.id, 0),
            ),
            "SELECT command,min_role FROM command_locks WHERE chat_id=?",
            (event.chat.id,),
        )
        matches = [
            (command, role) for command, role in rows
            if any(
                fold_taa(candidate) == fold_taa(normalize_command(command))
                or fold_taa(candidate).startswith(fold_taa(normalize_command(command)) + " ")
                for candidate in incoming_candidates
            )
        ]
        if matches:
            _, role = max(matches, key=lambda item: len(normalize_command(item[0])))
            current_power = await power(event.bot, event.chat.id, event.from_user.id) if event.from_user else 0
            if current_power < ROLE_POWER.get(role, 10**9):
                await event.reply(f"عذراً، هذا الأمر يخص رتبة <b>{role}</b> وما فوق.")
                return
        return await handler(event, data)
