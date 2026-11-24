from aiogram import BaseMiddleware
from aiogram.types import Message

from zina.db import all_rows, execute
from zina.roles import ROLE_POWER, power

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
    "اضف رد مميز", "مسح رد مميز", "الردود المميزة", "مسح امر", "الأوامر", "الأوامر المضافة",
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
    value = (value or "").strip().lstrip("./").casefold()
    return value.split("@", 1)[0].strip()


class CommandTextMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if not isinstance(event, Message):
            return await handler(event, data)
        if event.from_user and not event.from_user.is_bot and event.chat.type != "private":
            await execute(
                "INSERT INTO user_group_directory(chat_id,user_id,username) VALUES(?,?,?) "
                "ON CONFLICT(chat_id,user_id) DO UPDATE SET username=excluded.username,updated_at=CURRENT_TIMESTAMP",
                (event.chat.id,event.from_user.id,event.from_user.username),
            )
            if event.photo:
                await execute(
                    "INSERT INTO stats(chat_id,user_id,photos) VALUES(?,?,1) "
                    "ON CONFLICT(chat_id,user_id) DO UPDATE SET photos=photos+1",
                    (event.chat.id,event.from_user.id),
                )
            if (event.reply_to_message and event.reply_to_message.photo
                    and (event.text or event.caption)):
                await execute(
                    "INSERT INTO stats(chat_id,user_id,comments) VALUES(?,?,1) "
                    "ON CONFLICT(chat_id,user_id) DO UPDATE SET comments=comments+1",
                    (event.chat.id,event.from_user.id),
                )
        if not event.text or event.chat.type == "private":
            return await handler(event, data)
        text = event.text.strip()
        if not text or text.startswith((".", "/", "!")):
            return await handler(event, data)

        # Built-in aliases are reserved and always available in every group.
        builtin = BUILTIN_ALIASES.get(text.casefold())
        if builtin:
            event.text = "." + builtin
            return await handler(event, data)

        # Custom aliases are group-specific and only apply to an exact match.
        rows = await all_rows(
            "SELECT alias,command FROM command_aliases WHERE chat_id=?",
            (event.chat.id,),
        )
        exact = next(((alias, command) for alias, command in rows if text.casefold() == alias.casefold()), None)
        if exact:
            event.text = "." + exact[1].lstrip("./")
            return await handler(event, data)

        for command in sorted(KNOWN_COMMANDS, key=len, reverse=True):
            if text == command or text.startswith((command + " ", command + "\n")):
                event.text = "." + text
                break
        return await handler(event, data)


class CommandLockMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if not isinstance(event, Message) or not event.text or event.chat.type == "private":
            return await handler(event, data)
        text = event.text.strip()
        incoming = normalize_command(text)
        if not incoming or incoming.startswith(("قفل امر", "فتح امر")):
            return await handler(event, data)
        rows = await all_rows(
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
