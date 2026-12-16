"""لوحة أزرار الأوامر (/commands، «الاوامر»، /help) — ملوّنة ومرتبة بالرتب.

الشاشة الرئيسية:
    1 أوامر الحماية · 2 أوامر الادمنية · 3 أوامر المدراء · 4 أوامر المالكين
    5 أوامر المالك الأساسي · 6 أوامر التسلية والألعاب · 7 أوامر Dev (للمطورين بس)
    ✨ ميزات بوت زينا ✨          (زر طويل أخضر)
    📩 ارسل ميزة أو أمر أو خلل…   (زر طويل أحمر ← يفتح خاص المطور)

كل قسم فيه أزرار فرعية، وكل زر فرعي يشرح أوامره. الأزرار كلها مربوطة بصاحب القائمة:
    cmdmenu:<آيدي صاحب القائمة>:<الإجراء>[:...]
الألوان من Bot API 9.4 (style = primary أزرق / success أخضر / danger أحمر).
"""
from __future__ import annotations

import html
import logging
import time
from dataclasses import dataclass

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.command_locks import CONTENT_LOCK_TYPES
from zina.config import OWNER_IDS
from zina.db import all_rows, execute, one

logger = logging.getLogger(__name__)

BLUE, GREEN, RED = "primary", "success", "danger"
PAGE_CHARS = 3300
DEV_ONLY_ALERT = "هذا الزر خاص بالمطورين فقط."
REPORT_LABEL = "📩 ارسل ميزة او امر او خلل للمطور لاصلاحه او اضافته بالبوت"


def button(text: str, callback_data: str | None = None, style: str | None = None, url: str | None = None):
    data = {"text": text}
    if url:
        data["url"] = url
    else:
        data["callback_data"] = callback_data
    if style:
        data["style"] = style
    return InlineKeyboardButton(**data)


@dataclass(frozen=True)
class Node:
    label: str
    text: str = ""
    children: tuple[str, ...] = ()
    style: str = BLUE
    action: tuple[str, str] | None = None     # (نص الزر، callback بدون آيدي) يفتح لوحة شغالة
    pickable: bool = True                     # يطلع بقائمة «اختيار ميزات زينا»


_LOCK_NAMES = "، ".join(label for _key, label in CONTENT_LOCK_TYPES)

NODES: dict[str, Node] = {
    # ═══════════════════════════ 1) الحماية ═══════════════════════════
    "prot": Node("🛡 أوامر الحماية", "🛡 <b>أوامر الحماية</b>\nاختر القسم:",
                 ("p_locks", "p_guard", "m_toggles", "p_cmdlock", "p_words", "p_clean", "p_alerts", "p_welcome",
                  "p_exempt"), pickable=False),
    "p_locks": Node("🔐 قفل وفتح المحتوى", f"""🔐 <b>قفل وفتح المحتوى</b> — للمدير وفوق
<code>قفل</code> + النوع يحذف أي رسالة من هالنوع، و<code>فتح</code> + النوع يرجعه. مثال: <code>قفل الصور</code> / <code>فتح الصور</code>.
الأنواع: {_LOCK_NAMES}.
أصحاب الرتب والمشرفين ما ينحذف لهم شي، والمستثنى (رفع استثناء) بعد.
أو من الأزرار تحت: 🟢 أخضر = مفتوح، 🔴 أحمر = مقفول.
🛡 من البداية بكل قروب: السب والمحتوى الإباحي والكفر مقفولة، والحماية ومنع التكرار شغالة.""", action=("🔐 أزرار قفل وفتح المحتوى", "zina:content_locks")),
    "p_cmdlock": Node("🔒 قفل الأوامر", """🔒 <b>قفل الأوامر</b> — للأساسي ومالك القروب وفوق
<code>قفل امر</code> + اسم الأمر ← تختار أقل رتبة تقدر تستخدمه، و<code>فتح امر</code> + اسم الأمر يرجعه للكل.
أوامر الإدارة (حظر، كتم، طرد…) افتراضياً للمالك وفوق.""", action=("🔒 لوحة قفل الأوامر", "zina:locks")),
    "p_guard": Node("🛡 الحماية والروابط والتكرار", """🛡 <b>الحماية والروابط والتكرار</b> — للمدير وفوق
<code>تفعيل الحماية</code> / <code>تعطيل الحماية</code> — مفتاح الحماية الرئيسي.
<code>منع الروابط تشغيل</code> / <code>منع الروابط ايقاف</code>
<code>منع التكرار تشغيل</code> / <code>منع التكرار ايقاف</code>
وعقوبة المخالف (حذف/كتم/تقييد/طرد) تتحدد من لوحة الحماية.
بالأزرار: 🟢 أخضر = شغال، 🔴 أحمر = واقف.""", action=("🛡 إعدادات الحماية", "zina:security")),
    "p_words": Node("🚫 منع الكلمات", """🚫 <b>منع الكلمات</b> — للمدير وفوق
<code>منع الكلمة</code> — أي رسالة فيها الكلمة تنحذف.
<code>الغاء منع الكلمة</code> (أو حذف منع / فك منع) — يرجعها مسموحة.
<code>قفل السب</code> و<code>قفل الكفر</code> و<code>قفل المحتوى الإباحي</code> فلاتر جاهزة."""),
    "p_clean": Node("🧹 التنظيف التلقائي", """🧹 <b>التنظيف التلقائي والذكي</b>
<code>التنظيف</code> — لوحة التنظيف (لصاحب القروب والأساسي): الأنواع، الوقت، العدد، رسالة التنظيف، تنظيف القنوات وإخفاء الأمر.
للادمن وفوق: <code>تفعيل/تعطيل التنظيف التلقائي</code>، <code>تفعيل/تعطيل التنظيف الذكي</code>، <code>تفعيل/تعطيل تنظيف القنوات</code>، <code>تفعيل/تعطيل إخفاء الأمر</code>.
للمالك وفوق: <code>ضع وقت التنظيف 10 دقائق</code>، <code>ضع عدد التنظيف 50</code>، <code>ضع رسالة التنظيف النص</code>، و<code>مسح + النوع</code> مثل <code>مسح الصور</code>."""),
    "p_alerts": Node("🎙 سب المكالمات والإنذارات", """🎙 <b>سب المكالمات والإنذارات</b>
<code>تفعيل سب المكالمات</code> / <code>تعطيل سب المكالمات</code> — نايا تراقب المكالمة وتكتم اللي يسب وتنبهه (للمدير وفوق، والافتراضي معطّل).
<code>ضع قروب السجل</code> أو <code>ضع قناة السجل</code> — قروب أو قناة يوصلها كل اللي يصير بالقروب: الحظر والكتم والطرد، رفع وتنزيل الرتب، الدخول والخروج، تقرير نشاط يومي وتقرير نايا الأسبوعي (لمالك القروب والأساسي وفوق). اكتب بعده يوزر القناة أو آيديها، أو الأمر لحاله وحوّل رسالة منها. و<code>حذف قروب السجل</code> / <code>حذف قناة السجل</code> (الاسم القديم: <code>ضع قروب الانذارات</code> / <code>حذف قروب الانذارات</code>).
<code>تفعيل الانذارات</code> / <code>تعطيل الانذارات</code> — يشغّل ويوقف قروب/قناة السجل (للأساسي وفوق).
مراقب مناداة المالك يتحكم فيه من مفاتيح الميزات."""),
    "p_welcome": Node("👋 الترحيب والقوانين", """👋 <b>الترحيب والقوانين</b> — للمدير وفوق
<code>تفعيل الترحيب</code> / <code>تعطيل الترحيب</code> (أو <code>ترحيب تشغيل</code> / <code>ترحيب ايقاف</code>) — يشمل ترحيب القناة بالمشتركين الجدد.
<code>اضف قوانين</code> ثم النص، و<code>قوانين</code> لعرضها لأي أحد."""),
    "p_exempt": Node("✅ الاستثناء", """✅ <b>الاستثناء</b> — لمالك القروب والأساسي
<code>رفع استثناء</code> / <code>تنزيل استثناء</code> بالرد — يعفي العضو من الحذف والكتم التلقائي (مو رتبة وما يعطي صلاحيات).
<code>المستثنين</code> لعرض القائمة."""),

    # ═══════════════════════════ 2) الادمنية ═══════════════════════════
    "adm": Node("👮 أوامر الادمنية", "👮 <b>أوامر الادمنية</b> — للادمن وما فوق\nاختر القسم:",
                ("a_msgs", "a_tags", "a_info"), pickable=False),
    "a_msgs": Node("⚠️ التحذير والمسح والتثبيت", """⚠️ <b>التحذير والمسح والتثبيت</b> — للادمن وفوق
<code>تحذير</code> بالرد أو باليوزر أو الآيدي — بعد 3 تحذيرات ينحظر العضو تلقائياً (إلا أصحاب الرتب).
<code>مسح</code> بالرد — يحذف الرسالة.
<code>تثبيت</code> بالرد — يثبت الرسالة."""),
    "a_tags": Node("📣 التاك والنداء", """📣 <b>التاك والنداء</b>
للادمن وفوق: <code>تاك للكل</code> / <code>@all</code>، <code>تاك للمشرفين</code>، <code>تاك للمالكين</code>، <code>تاك للاساسيين</code>، <code>تاك للمنشئين</code>، <code>تاك للمدراء</code>، <code>تاك للادمنية</code>، <code>تاك للمميزين</code>، <code>تاك للمستثنين</code>، <code>تاك للمالكين الاساسيين</code>، <code>تاك للمطورين</code>، <code>تاك للمطورين الثانويين</code>.
لأي أحد: <code>نادهم</code> / <code>ناديهم</code> / <code>نداء</code> — نداء مخفي للأعضاء بأسمائهم."""),
    "a_info": Node("🔎 كشف الأعضاء", """🔎 <b>كشف الأعضاء</b>
<code>كشف</code> بالرد أو اليوزر — معلومات العضو ورتبته.
عن عضو (بالرد أو اليوزر): <code>رتبته</code>، <code>تفاعله</code>، <code>اسمه</code>، <code>لقبه</code>، <code>نبذته</code> (أو <code>نبذته بالرد</code> / <code>بايو بالرد</code>)، <code>نقاطه</code>، <code>سمعته</code>، <code>رصيده</code>، <code>رده</code>.
<code>من ضافني</code> و<code>جهاتي</code> لسجل الإضافات."""),

    # ═══════════════════════════ 3) المدراء ═══════════════════════════
    "mgr": Node("🧑‍💼 أوامر المدراء", "🧑‍💼 <b>أوامر المدراء</b> — للمدير وما فوق\nاختر القسم:",
                ("m_ranks", "m_settings", "m_whisper", "m_contests", "m_points", "m_misc"), pickable=False),
    "m_ranks": Node("👑 رفع وتنزيل الرتب", """👑 <b>رفع وتنزيل الرتب</b> — للمدير وفوق
بالرد أو اليوزر أو الآيدي: <code>رفع</code> + الرتبة أو <code>تنزيل</code> + الرتبة.
الرتب من الأعلى: مطور ثانوي، مطور، اساسي، مالك اساسي، مالك، منشئ، مدير، ادمن، مميز.
تقدر تعطي رتبة أقل من رتبتك بس. العضو يقدر يكون عنده أكثر من رتبة: الرفع يضيف الرتبة ويحفظ السابقة، والتنزيل يشيل رتبة وحدة بس.
«رفع اساسي» لمالك القروب الأصلي ومطور البوت بس.
القوائم: <code>المالكين</code>، <code>المالكين الأساسيين</code>، <code>الأساسيين</code>، <code>المنشئين</code>، <code>المدراء</code>، <code>الادمنية</code>، <code>المميزين</code>، <code>المطورين</code>، <code>المطورين الثانويين</code>.""",
                    action=("👑 إدارة الرتب", "zina:roles")),
    "m_toggles": Node("🎛 التفعيل والتعطيل", """🎛 <b>التفعيل والتعطيل</b> — للمدير وفوق (أو من الأزرار تحت: 🟢 مفعّل، 🔴 معطّل)
<code>تفعيل</code> / <code>تعطيل</code> + : الحماية، الرابط، الآيدي، الردود، الردود العامة، الهمس، الرفع، الطرد، من ضافني، اطردني، الالعاب، الموسيقى.
مثال: <code>تفعيل الرابط</code> / <code>تعطيل الرابط</code>، <code>تفعيل الردود العامة</code> / <code>تعطيل الردود العامة</code>، <code>تفعيل الالعاب</code> / <code>تعطيل الالعاب</code>، <code>تشغيل الموسيقى</code> / <code>ايقاف الموسيقى</code>.
<code>تشغيل المراقب</code> / <code>ايقاف المراقب</code> — مراقب مناداة المالك.
<code>تفعيل رتب التسلية</code> / <code>تعطيل رتب التسلية</code>، <code>تفعيل ردود الاعضاء</code> / <code>تعطيل ردود الاعضاء</code>.
<code>تفعيل الايدي بالصورة</code> / <code>تعطيل الايدي بالصورة</code>.""", action=("🎛 مفاتيح الميزات", "zina:features")),
    "m_settings": Node("⚙️ إعدادات المجموعة", """⚙️ <b>إعدادات المجموعة</b> — للمدير وفوق
<code>/panel</code> أو <code>/settings</code> — لوحة إعدادات المجموعة: الترحيب، الروابط، الحماية، الإدارة، الردود، الذكاء، الألعاب، النقاط، الأقفال والميزات.""",
                       action=("⚙️ فتح إعدادات المجموعة", "cmdmenu:panel")),
    "m_whisper": Node("🤫 إعدادات الهمس", """🤫 <b>إعدادات الهمس</b> — للمدير وفوق
<code>تفعيل اهمس</code> / <code>تعطيل اهمس</code>.
<code>حد الهمسات 10</code> — كم همسة مسموحة لكل عضو بالدقيقة (الافتراضي 3).
<code>استثناء همسات</code> / <code>الغاء استثناء همسات</code> بالرد أو اليوزر، و<code>المستثنين من الهمسات</code> للقائمة."""),
    "m_contests": Node("🗳 التصويت والسحوبات", """🗳 <b>التصويت والسحوبات</b> — للمدير وفوق
<code>تصويت</code> لبدء إعداد تصويت، و<code>اغلاق التصويت</code> / <code>انهاء التصويت</code> / <code>نتائج التصويت</code>.
<code>سحب الجائزة | المدة بالدقائق | عدد الفائزين</code> لإنشاء سحب، <code>السحوبات</code> للجاري، و<code>الغاء السحب رقم</code>.
<code>روابط الروليت</code> و<code>احصائيات الروليت</code> للمتسابقين.""", action=("🏆 لوحة المسابقات", "comp:home")),
    "m_points": Node("⭐ النقاط", """⭐ <b>النقاط</b> — للمدير وفوق
<code>اضف نقاط</code> / <code>خصم نقاط</code> بالرد على العضو ثم العدد.""", action=("⭐ النقاط والمتصدرون", "zina:points")),
    "m_misc": Node("🧩 أوامر ثانية للمدراء", """🧩 <b>أوامر ثانية للمدراء</b>
<code>تفعيل التشويش</code> / <code>تعطيل التشويش</code> بالرد على صورة.
<code>حذف ردي</code> — تحذف ردك أنت، وبالرد على عضو تحذف رده (للمالك وفوق)."""),

    # ═══════════════════════════ 4) المالكين ═══════════════════════════
    "own": Node("👑 أوامر المالكين", "👑 <b>أوامر المالكين</b> — للمالك وما فوق\nاختر القسم:",
                ("o_ban", "o_banned", "o_clean"), pickable=False),
    "o_ban": Node("⛔ الحظر والطرد والكتم", """⛔ <b>الحظر والطرد والكتم والتقييد</b> — للمالك وفوق (افتراضياً)
بالرد أو اليوزر أو الآيدي: <code>حظر</code> / <code>فك حظر</code>، <code>طرد</code>، <code>كتم</code> / <code>فك كتم</code>، <code>تقييد</code> / <code>فك تقييد</code>.
الحظر يشتغل حتى لو العضو مو داخل القروب أو زينا ما شافته — باليوزر يكفي.
ما ينفع على أصحاب رتب زينا. ولو تبي تغيّر رتبة أي أمر منها: <code>قفل امر حظر</code> واختر الرتبة."""),
    "o_banned": Node("🚫 قائمة المحظورين", """🚫 <b>قائمة المحظورين</b>
<code>المحظورين</code> — قائمة المحظورين بأسمائهم (للمالك وفوق).
<code>فك حظر</code> + اليوزر أو الآيدي — يشيله من القائمة.
<code>مسح المحظورين</code> — يفك الحظر عن الكل (للمالك الأساسي وفوق)."""),
    "o_clean": Node("🧹 ضبط التنظيف", """🧹 <b>ضبط التنظيف</b> — للمالك وفوق
<code>ضع وقت التنظيف 10 دقائق</code>، <code>ضع عدد التنظيف 50</code>، <code>ضع رسالة التنظيف النص</code>.
<code>مسح + النوع</code> مثل <code>مسح الصور</code> أو <code>مسح الملصقات</code>."""),

    # ═══════════════════════════ 5) المالك الأساسي ═══════════════════════════
    "main": Node("🏰 أوامر المالك الأساسي", "🏰 <b>أوامر المالك الأساسي</b> — للمالك الأساسي وما فوق\nاختر القسم:",
                 ("x_replies", "shortcuts", "x_lists", "x_audio", "x_contests", "x_football", "x_owner", "x_basic"),
                 pickable=False),
    "x_replies": Node("💬 الردود", """💬 <b>الردود</b> — للمالك الأساسي وفوق
<code>اضف رد</code> ثم الكلمة والرد، أو <code>اضف رد الكلمة = الرد</code>. <code>الردود</code> للعرض و<code>حذف رد الكلمة</code> للحذف.
<code>اضف رد مميز</code> (رد بأكثر من رسالة ووسائط) و<code>الردود المميزة</code> و<code>مسح رد مميز</code>.
<code>اضف رد ماركداون</code> و<code>ردود الماركداون</code> و<code>حذف رد ماركداون</code> / <code>مسح رد ماركداون</code>.
<code>اضف رده</code> (رد خاص لعضو) للأساسي وفوق.""", action=("💬 إعدادات الردود", "zina:responses")),
    "shortcuts": Node("⚡ الاختصارات والأوامر المضافة", """⚡ <b>الاختصارات</b> — الإضافة للمالك الأساسي وفوق
<code>اضف امر</code> ← أرسل الأمر الأصلي ثم الاسم الجديد. <code>مسح امر الاسم</code> أو <code>حذف امر الاسم</code> لحذفه، و<code>الأوامر المضافة</code> للقائمة."""),
    "x_lists": Node("🗑 مسح القوائم", """🗑 <b>مسح القوائم</b> — للمالك الأساسي وفوق
<code>مسح</code> + اسم القائمة: المالكين، المالكين الأساسيين، المدراء، الادمنية، المميزين، المنشئين، المستثنين، الردود، ردود الماركداون، الردود المميزة، الأوامر المضافة، الصوتيات، المتفاعلين، المحظورين.
<code>مسح 20</code> يحذف آخر 20 رسالة (حتى 100)، و<code>ضع عدد المسح 30</code> للعدد الافتراضي.
<code>مسح الميديا</code> بالرد، و<code>مسح عدد المتفاعلين</code>، و<code>ضع عدد المتفاعلين 20</code> (كم واحد يطلع بقائمة المتفاعلين)."""),
    "x_audio": Node("🔊 الصوتيات", """🔊 <b>الصوتيات المحفوظة</b>
<code>الصوتيات</code> للعرض (لأي أحد).
للمالك الأساسي وفوق: <code>اضف صوت الاسم</code>، <code>مسح صوت الاسم</code>، <code>مسح الصوتيات</code>."""),
    "x_contests": Node("🏆 إدارة المسابقات", """🏆 <b>إدارة المسابقات</b> — للمالك الأساسي وفوق
<code>مسابقة</code> لإنشاء مسابقة (تقدر تسوي أكثر من مسابقة بنفس الوقت)، <code>انهاء المسابقة</code> و<code>انهاء المسابقات</code>، و<code>مسح المسودات</code>.
<code>توكيل</code> بالرد — بادئ المسابقة أو مالك القروب يوكّل شخص يتحكم فيها معه.
<code>روليت متسابق الكود [عدد الفائزين]</code> — روليت المتسابق بقناته أو قروبه.""",
                       action=("🏆 لوحة المسابقات", "comp:home")),
    "x_football": Node("⚽ إدارة نتائج الكرة", """⚽ <b>إدارة نتائج الكرة</b> — للمالك الأساسي وفوق
<code>تفعيل نتائج الكرة</code> / <code>تعطيل نتائج الكرة</code>، <code>اضف دوري</code> / <code>حذف دوري</code> (أو <code>شيل دوري</code>).
وكل أمر يتعطل لحاله: <code>تعطيل مباريات اليوم</code> / <code>تفعيل مباريات اليوم</code>، <code>تعطيل دوريات الكرة</code> / <code>تفعيل دوريات الكرة</code>، <code>تعطيل احداث المباراة</code> / <code>تفعيل احداث المباراة</code>."""),
    "x_owner": Node("🏷 المالك ونايا", """🏷 <b>المالك وأوامر نايا</b> — للمالك الأساسي وفوق
<code>تغير يوزر المالك</code> — يحدد مالك القروب داخل البوت، و<code>المالك</code> يعرضه لأي أحد.
<code>نايا ريستارت</code>، <code>نايا ردي صوت</code> / <code>نايا ردي كتابة</code> / <code>نايا ردي كول</code>."""),
    "x_basic": Node("💎 أوامر الأساسي", """💎 <b>أوامر الأساسي</b> — للأساسي ومالك القروب وفوق
<code>قفل امر</code> + اسم الأمر ← تختار أقل رتبة تقدر تستخدمه، و<code>فتح امر</code> + اسم الأمر يرجعه.
<code>لوحة نايا</code> / <code>تفعيل نايا</code> / <code>تعطيل نايا</code>، <code>ذاكرة نايا</code> و<code>حذف ذاكرة نايا</code>.
<code>التنظيف</code> (لوحة التنظيف)، <code>تفعيل/تعطيل الانذارات</code>، <code>اضف رده</code>.
<code>تشغيل الذكاء</code> / <code>ايقاف الذكاء</code> — ذكاء زينا بهذا القروب."""),

    # ═══════════════════════════ 6) التسلية والألعاب ═══════════════════════════
    "fun": Node("🎮 أوامر التسلية والألعاب", "🎮 <b>أوامر التسلية والألعاب</b> — لكل الأعضاء\nاختر القسم:",
                ("g_games", "g_question", "g_judge", "g_xo", "g_fun", "g_ranks", "g_music", "g_member",
                 "g_bank", "g_whisper", "g_football", "g_service"), pickable=False),
    "g_games": Node("🎲 الألعاب", """🎲 <b>الألعاب</b>
<code>الألعاب</code> لعرضها. حزم الأسئلة: لغز، رياضيات، عواصم، أعلام، إنجليزي، إيموجي، دين، عامة، كلمات، حروف، المختلف، العكس، أمثلة، الأسرع، ترتيب، تفكيك، كتابة، اسألني، حزورة، خمن، معاني، بات.
أكثر من عضو يلعب بنفس الوقت، والنقاط تنضاف لحسابه بالبنك."""),
    "g_question": Node("❓ لعبة السؤال (س)", """❓ <b>لعبة السؤال</b>
اكتب <code>س</code> أو <code>سؤال</code> ← زينا تعطيك سؤال بأزرار، وكل عضو يطلب سؤاله بنفس الوقت (ما فيه «لعبة شغالة»).
<code>سؤال ذكاء</code> — أسئلة يولدها الذكاء الاصطناعي.
الجواب الصح يعطيك نقاط."""),
    "g_judge": Node("⚖️ احكام", """⚖️ <b>احكام</b>
اللي يبدأ يكتب <code>احكام</code>، والأعضاء يدخلون من زر «🎮 ادخل اللعبة».
بعدها يكتب <code>نعم</code> والبوت يختار شخصين: واحد ينحكم عليه والثاني يحكم. «نعم» مرة ثانية جولة جديدة، و<code>انهاء احكام</code> ينهيها."""),
    "g_xo": Node("❌⭕ اكس او", """❌⭕ <b>اكس او</b>
<code>اكس او</code> ← تختار ضد عضو من القروب أو ضد الذكاء، وبثلاث لوحات: 3×3 (3 بصف)، 5×6 (4 بصف)، 6×8 (5 بصف).
فيها «❓ طريقة اللعب» و«💡 تلميح»، وتقدر تلعب أكثر من لعبة بنفس الوقت."""),
    "g_fun": Node("😂 التسلية", """😂 <b>التسلية</b>
<code>نكتة</code>، <code>حقيقة</code>، <code>تحدي</code>، <code>روليت</code>، <code>عقاب</code>، <code>كت تويت</code>، <code>زووم</code>.
<code>شبيهي</code> / <code>شبيهتي</code> — صورة شبيهك تطلع فوراً."""),
    "g_ranks": Node("🎭 رتب التسلية", """🎭 <b>رتب التسلية</b>
<code>رتب التسلية</code> — قائمة أقسام التسلية (28 قسم).
<code>تفعيل رتب التسلية</code> / <code>تعطيل رتب التسلية</code> للمدير وفوق."""),
    "g_music": Node("🎵 الموسيقى", """🎵 <b>الموسيقى</b>
<code>شغل</code> + اسم الأغنية أو الرابط (أو بالرد على ملف صوتي) ← تشتغل بالمكالمة.
<code>بث</code> + اسم المقطع أو الرابط (أو بالرد على فيديو) ← فيديو بالمكالمة (صوت وصورة).
<code>يوت</code> + اسم ← ترسل الأغنية كملف. <code>بحث</code> + اسم (تختار 🎵 صوت أو 🎬 فيديو).
<code>فيد</code> + اسم المقطع أو الرابط ← يرسل المقطع فيديو (أكبر مدة 10 دقايق، وأكبر حجم 50 ميجا).
<code>تخطي</code>، <code>السابق</code>، <code>ايقاف</code>، <code>القائمة</code> / <code>الانتظار</code>.
<code>مفضلاتي</code> — قوائمك المفضلة. <code>اوامر الموسيقى</code> للتفاصيل.
التحكم (ايقاف/تخطي) للمشرفين وصاحب الطلب."""),
    "g_member": Node("👤 أوامر الأعضاء", """👤 <b>أوامر الأعضاء</b>
<code>ايدي</code> / <code>ا</code> — بطاقة الآيدي. <code>رتبتي</code>، <code>صلاحياتي</code>، <code>تعديلاتي</code>، <code>تفاعلي</code>.
<code>اسمي</code>، <code>لقبي</code>، <code>البايو</code> / <code>نبذتي</code>، <code>افتار</code>، <code>معرف ايموجي</code>.
<code>انا ولد</code> / <code>انا بنت</code> عشان يخاطبك الذكاء بصيغتك، <code>جنسي</code> و<code>مسح جنسي</code>.
🖤 <code>اعجاباتي</code> — عدد إعجاباتك. <code>اهداء 100 اعجاب</code> بالرد على شخص — تهديه من إعجاباتك.
<code>اضف ردي</code> / <code>اضف ردي مميز</code> (يشتغل حتى داخل جملة) / <code>ردي</code> / <code>إعدادات ردي</code> — ردك الشخصي، و<code>تفعيل ردي</code> / <code>تعطيل ردي</code>، <code>تفعيل ردي بالصورة</code> / <code>تعطيل ردي بالصورة</code>.
<code>الساعة</code>، <code>التاريخ</code>، <code>المالك</code>، <code>المطور</code>، <code>زينا</code>."""),
    "g_bank": Node("💰 البنك والنقاط", """💰 <b>البنك والنقاط</b>
<code>نقاطي</code>، <code>سمعتي</code>، <code>رصيدي</code> / <code>حسابي</code>، <code>كشف حساب</code> / <code>سجل البنك</code>، <code>متصدرين البنك</code>، <code>المتصدرين</code>.
<code>مكافأتي</code> للمكافأة اليومية، و<code>تحويل</code> بالرد على المستلم ثم العدد."""),
    "g_whisper": Node("🤫 الهمسات", """🤫 <b>الهمسات</b>
بالرد على عضو: <code>همس</code> / <code>همسة</code> / <code>اهمس</code>، أو <code>اهمس @اليوزر</code> / <code>ه @اليوزر</code>.
<code>ه</code> لحالها همسة للجميع أو لأول عدد. <code>همسات</code> لإدارة همساتك. <code>اهمسلي</code> — زينا ترسل لك همسة سرية بالصنعاني لك وحدك.
<code>قفل همستي</code> / <code>فتح همستي</code> / <code>حذف همستي</code> (أو <code>مسح همستي</code>).
تفاصيل كل ميزة بقسم «✨ ميزات بوت زينا ← إضافات الهمسة»."""),
    "g_football": Node("⚽ نتائج الكرة", """⚽ <b>نتائج الكرة</b>
<code>مباريات اليوم</code>، <code>دوريات الكرة</code>، <code>نتائج الكرة</code>.
<code>احداث المباراة الهلال</code> — الأحداث، و<code>احصائيات المباراة الهلال</code> / <code>تفاصيل المباراة الهلال</code> — الإحصائيات."""),
    "g_service": Node("🛠 أوامر خدمية", """🛠 <b>أوامر خدمية</b>
<code>/start</code>، <code>/help</code>، <code>/commands</code>، <code>/id</code>، <code>/stats</code>.
<code>قوانين</code>، <code>صيح</code> لتنبيه عضو بالخاص، <code>أرسل خاص</code> للمخولين.
<code>من ضافني</code>، <code>اطردني</code> (لو مفعّل)."""),

    # ═══════════════════════════ 7) Dev ═══════════════════════════
    "dev": Node("🧑‍💻 7. أوامر Dev", "🧑‍💻 <b>أوامر Dev</b> — للمطورين بس\nاختر القسم:",
                ("d_panel", "d_global", "d_bcast", "d_owner"), pickable=False),
    "d_panel": Node("🧰 لوحة المطورين", """🧰 <b>لوحة المطورين</b>
<code>/dev</code> / <code>لوحة المطورين</code>، <code>فريق زينا</code>، <code>سجل المطورين</code>، <code>فحص زينا</code>، <code>إحصائيات زينا</code>.
<code>تعيين مطور الرتبة الآيدي</code> و<code>سحب رتبة مطور الآيدي</code>، <code>فريق المطورين</code>، <code>رتبتي المطور</code> / <code>صلاحياتي كمطور</code>.
رتبة «مطور» المرفوعة من أي قروب تشتغل بكل القروبات.""", pickable=False),
    "d_global": Node("🌐 الأوامر العامة", """🌐 <b>الأوامر العامة (كل القروبات)</b> — للمطورين
<code>اضف رد عام</code>، <code>اضف رد مميز عام</code> / <code>مسح رد مميز عام الكلمة</code>، <code>اضف امر عام</code>، <code>ضع تفاعل عام</code>.
<code>تشغيل الذكاء للجميع</code> / <code>ايقاف الذكاء للجميع</code> — الذكاء بكل القروبات.
للمطور وفوق: <code>ضع تفاعل</code> / <code>ضع تفاعل عام</code> تفاعلات الكلمات.
🌐 للمطور الثانوي ومالك البوت بس (بالرد أو اليوزر أو الآيدي):
<code>حظر عام</code> — ينحظر من كل القروبات اللي فيها زينا، وأي قروب يدخله بعدين. <code>الغاء حظر عام</code> يرجعه.
<code>كتم عام</code> — رسايله تنحذف وينكتم بكل القروبات. <code>الغاء كتم عام</code> يرجعه.
<code>المحظورين عام</code> / <code>المكتومين عام</code> — القوائم.""",
                     pickable=False),
    "d_bcast": Node("📣 إذاعة المطورين", """📣 <b>إذاعة المطورين</b> — للمطور والمطور الثانوي ومالك البوت
<b>بالأزرار:</b> اضغط «📣 ابدأ إذاعة» تحت (أو أرسل <code>اذاعة</code> بخاص البوت) ← تختار لمين ← ترسل الرسالة ← تأكد ← تنرسل.
<b>أو بالأوامر:</b> رد على الرسالة اللي تبي تذيعها (نص، صورة، فيديو، صوت…) أو اكتب الكلام بعد الأمر:
<code>اذاعة خاص</code> — لكل مشتركين البوت بخاصهم.
<code>اذاعة قروبات</code> — لكل القروبات والقنوات، و<code>اذاعة قروبات بالتثبيت</code> مع التثبيت.
<code>اذاعة عام</code> — للكل (القروبات والقنوات + المشتركين)، و<code>اذاعة عام بالتثبيت</code>.
<code>ايقاف الاذاعة</code> — يوقف إذاعتك (ومالك البوت يوقف أي إذاعة).
لو البوت انعاد تشغيله الإذاعة تكمل من حيث وقفت.""", pickable=False, action=("📣 ابدأ إذاعة", "bc:start")),
    "d_owner": Node("👑 أوامر مطور البوت", """👑 <b>أوامر مطور البوت الأساسي</b>
<code>تحديث البوت</code> — يسحب آخر تحديث ويرجع يكمل من حيث وقف. <code>اعادة تشغيل البوت</code>.
<code>فحص الذكاء</code> / <code>فحص نفيديا</code> — يتأكد إن مفاتيح الذكاء (NVIDIA، Gemini، Groq، OpenRouter) شغالة.
<code>ضع قروب المطور</code> أو <code>ضع قناة المطور</code> — قروب أو قناة يوصلها «نادي المطور» و«صيح» لك، إضافة زينا وحظرها والمشتركين الجدد (يوزر/آيدي/منشور محوّل)، و<code>حذف قروب المطور</code> / <code>حذف قناة المطور</code> (الاسم القديم: <code>ضع اشعارات المطورين</code>).
<code>تغير يوزر المطور</code> — يغيّر اللي يطلع بأمر «المطور».
<code>اختيار ميزات زينا</code> — تختار أي أوامر تطلع بزر «ميزات بوت زينا»، و<code>ازالة ميزات زينا</code> — تشيل أي ميزة منه (حتى الأساسية).
⛔ <code>منع زينا</code> + رابط القروب/القناة (أو يوزرها أو آيديها، أو الأمر لحاله داخل القروب) — كل ما أحد يضيفها تعتذر وتغادر، و<code>الغاء منع زينا</code> + الرابط، و<code>القروبات الممنوعة</code>.
👁 <code>مراقبة قروب</code> + آيديه أو يوزره — كل أمر ينكتب لزينا هناك، وكل رد عليها وكل زر، يوصلك بخاصك مع اسم الشخص والموضوع، و<code>الغاء مراقبة قروب</code> + الآيدي، و<code>القروبات المراقبة</code>، و<code>قروبات الموضوعات</code> (القروبات اللي فيها «الموضوعات» مع آيديها).
🚫 <code>منع من البوت</code> بالرد أو اليوزر أو الآيدي — زينا ما تنفذ له أي شي بأي قروب (أوامر، ميوزك، نايا، أزرار) بدون كتم ولا حظر، و<code>الغاء منع من البوت</code>، و<code>الممنوعين من البوت</code>.""", pickable=False),

    # ═══════════════════════════ ✨ ميزات بوت زينا ═══════════════════════════
    "feat": Node("✨ ميزات بوت زينا ✨", "✨ <b>ميزات بوت زينا</b>\nإضافات ما تلقاها بأي بوت ثاني:",
                 ("f_contests", "naya", "f_music_panel", "f_favs", "f_top", "f_ai", "g_question", "wh", "f_log",
                  "f_likes", "f_myspecial", "f_vstream", "f_video"),
                 style=GREEN, pickable=False),
    "f_likes": Node("🖤 إهداء الإعجابات", """🖤 <b>إهداء الإعجابات</b>
الإعجابات صار لها قيمة: كل واحد يقدر يهدي من إعجاباته لأي أحد.
<code>اهداء 100 اعجاب</code> بالرد على الشخص — تنخصم منك وتنضاف له.
<code>اعجاباتي</code> — تشوف كم إعجاب عندك، و<code>توب الاعجابات</code> لأكثر الناس إعجابات.
والمطور يهدي اللي يضيفون زينا وينشرونها 🎁"""),
    "f_myspecial": Node("✨ ردي المميز", """✨ <b>ردي المميز</b>
مثل <code>اضف ردي</code> بالضبط، بس كلمة ردك تشتغل حتى لو أحد كتبها داخل كلامه 😍
مثال: كلمة ردك «عبود» ← أحد يكتب «وينك يا عبود؟» وزينا تجيب ردك.
اكتب <code>اضف ردي مميز</code> (أو بالرد على صورة/ملصق/رسالة)، وبعدها أرسل كلمة الرد.
الكلمة لازم تجي لحالها: «عبودي» ما تنحسب. لازم تكون <code>ردود الاعضاء</code> مفعّلة بالقروب.
ترجّعه عادي بـ <code>اضف ردي</code>، وتحذفه بـ <code>حذف ردي</code>."""),
    "f_vstream": Node("📺 البث بالمكالمة", """📺 <b>البث بالمكالمة (فيديو)</b>
مو بس أغاني — زينا تشغّل <b>فيديو بالصوت والصورة</b> داخل المكالمة، والكل يتفرج سوا 🍿
<code>بث</code> + اسم المقطع أو الرابط ← يشتغل فيديو بالمكالمة.
أو رد على فيديو واكتب <code>بث</code>.
التحكم نفس الأغاني: <code>تخطي</code>، <code>ايقاف</code>، <code>القائمة</code> وأزرار اللوحة.
لازم تكون المكالمة مفتوحة، والتشغيل للجميع والتحكم للمشرفين وصاحب الطلب."""),
    "f_video": Node("🎬 فيديو أو صوت", """🎬 <b>حمّل المقطع فيديو أو صوت</b>
<code>فيد</code> + اسم المقطع أو الرابط ← زينا ترسل لك المقطع <b>فيديو</b> بالقروب أو بالخاص.
أكبر مدة 10 دقايق، وأكبر حجم 50 ميجا (ولو كبر تنزّل الجودة لحالها).
<code>بحث</code> + كلمة ← تطلع النتائج، وتضغط اللي تبيه وتختار: 🎵 <b>صوت</b> أو 🎬 <b>فيديو</b>.
الاختيار لك أنت بس — محد يقدر يضغطه بدالك."""),
    "f_log": Node("📡 قروب السجل", """📡 <b>قروب السجل</b> — لمالك القروب والأساسي وفوق
• <b>قروب جديد للإنذارات:</b> سوّ قروب جديد وارفع زينا مشرفة فيه، واكتب فيه <code>ضع قروب السجل</code> (أو <code>ضع قروب الانذارات</code>) وبعده رابط أو آيدي قروبك القديم — وإنذارات القديم توصل للجديد (بدون ما تنشر رابط الجديد بالقديم).
• <b>قناة:</b> اكتب داخل قروبك <code>ضع قناة السجل</code> وبعده يوزر القناة أو آيديها (أو الأمر لحاله وحوّل منشور منها)، وزينا مشرفة فيها.
يوصله كل اللي يصير بقروبك:
• الحظر والكتم والطرد والتحذير، ورفع وتنزيل الرتب.
• دخول وخروج الأعضاء، وتغيير اسم القروب وصورته والتثبيت.
• 📊 تقرير نشاط كل يوم: عدد الرسائل، أكثر 5 متفاعلين، إجراءات الإدارة ونشاط نايا.
• 🌸 تقرير نايا الأسبوعي.
<code>تعطيل الانذارات</code> يوقفه مؤقتاً، و<code>حذف قروب السجل</code> يشيله."""),
    "f_contests": Node("🏆 المسابقات", """🏆 <b>المسابقات</b>
أكثر من مسابقة بنفس القروب، بأسئلة أو بتصويت أو بسحوبات.
تصويت «يستحق»: منشور «هل يستحق #الاسم» بالقناة يصير متسابق تلقائياً، وأي تعليق موافقة تحت منشوره ينحسب له.
اشتراك المتسابق بنفسه من زر «🙋 الاشتراك بالمسابقة» ← يتحقق من الاشتراك وينشر بروفايله ويعطيه كوده.
روليت المتسابقين وروابطهم، وإحصائيات كم دخل من رابط كل متسابق.""", action=("🏆 لوحة المسابقات", "comp:home")),
    "naya": Node("🌸 المساعدة نايا", "🌸 <b>نايا — زينا الاجتماعية</b>\nكل شي يخص نايا هنا:",
                 ("n_about", "n_cmds", "n_call", "n_panel", "n_status"), pickable=False),
    "n_about": Node("📖 شرح ميزات نايا", """📖 <b>وش تسوي نايا؟</b>
شخصية ذكاء اصطناعي بحساب خاص فيها، تسولف باللهجة الصنعانية وتحيي القروب. ما تدعي إنها إنسانة أبداً.
• ترد على أي أحد يناديها باسمها، وتتذكر سوالفك لمدة أسبوع.
• تفتح سوالف لحالها كل شوي، وتسوي فعاليات وأسئلة بالقروب.
• تدخل المكالمة وتسمع وترد بالصوت أو الكتابة، وتقدر تراقب السب وتكتم اللي يسب.
• <code>صوت+ الكلام</code> ← بصمة بصوتها تقول الكلام نفسه بالضبط.
• نجوم وتفاعل الأعضاء معها تنحسب بالبنك."""),
    "n_cmds": Node("📜 أوامر نايا", """📜 <b>أوامر نايا</b>
لأي أحد: ناديها باسمها «نايا …»، <code>صوت+ الكلام</code>، <code>حالة نايا</code>، <code>نايا اصعدي</code> / <code>نايا اطلعي من المكالمة</code>.
للأساسي وفوق: <code>تفعيل نايا</code> / <code>تعطيل نايا</code>، <code>لوحة نايا</code> (أو <code>اعدادات نايا</code>)، <code>ذاكرة نايا</code> (أو <code>وش تتذكر نايا</code>)، <code>حذف ذاكرة نايا</code> (أو <code>مسح ذاكرة نايا</code>)، <code>نايا غادري</code>، <code>فتح نايا غادري</code> / <code>قفل نايا غادري</code>، <code>تفعيل تنشيط القروب</code> / <code>تعطيل تنشيط القروب</code>.
للمالك الأساسي وفوق: <code>نايا ريستارت</code>، <code>نايا ردي صوت</code> / <code>نايا ردي كتابة</code> / <code>نايا ردي كول</code>."""),
    "n_call": Node("📞 نايا بالمكالمة", """📞 <b>نايا بالمكالمة</b>
<code>نايا اصعدي</code> / <code>نايا راقبي</code> ← تصعد المكالمة وتسولف وتراقب. <code>نايا راقبي بصمت</code> ← تسمع بدون ما ترد.
<code>نايا انزلي</code> / <code>نايا اطلعي</code> ← تطلع (ولو مراقبة السب شغالة: للمالك الأساسي وفوق).
ترد بس على اللي يكلمها، وتطلع لحالها لو المكالمة فاضية أو الكل مكتوم أو اشتغلت موسيقى.
مع <code>تفعيل سب المكالمات</code> أول سبّة: كتم وتنبيه."""),
    "n_panel": Node("🎛 لوحة نايا", """🎛 <b>لوحة نايا</b> — للأساسي ومالك القروب وفوق
منها تفعّلها وتعطلها، وتختار مستوى نشاطها، وتشغل ذاكرتها أو توقفها أو تمسحها.""", action=("🎛 فتح لوحة نايا", "zina:social"),
                    pickable=False),
    "n_status": Node("📊 حالة نايا", "", pickable=False),
    "f_music_panel": Node("🎛 شكل لوحة التحكم بالميوزك", """🎛 <b>لوحة التحكم بالميوزك</b>
لما تشغل أغنية بـ <code>شغل</code> تطلع هاللوحة تحت الأغنية: تشغيل وإيقاف مؤقت، السابق والتالي، ±10 ثواني، من البداية، التكرار، العشوائي، قائمة الانتظار و❤️ المفضلة.
هذي معاينة لشكلها 👇 (الأزرار هنا ما تتحكم بشي)."""),
    "f_favs": Node("❤️ قوائم مفضلاتي", """❤️ <b>قوائم مفضلاتي</b>
اضغط ❤️ تحت أي أغنية تنحفظ بمفضلتك. <code>مفضلاتي</code> يفتح قوائمك: عود، قرآن، خليجي … وتقدر تضيف قائمة جديدة من «➕ إضافة مفضلة جديدة»، وتشغل منها بضغطة."""),
    "f_top": Node("🏅 التوب", """🏅 <b>التوب</b>
<code>توب</code> — لوحات صدارة عامة لكل القروبات: الأغاني المفضلة، الأكثر تشغيل، إعجابات الأعضاء، المتفاعلين، وأصحاب النقاط بالبنك."""),
    "f_ai": Node("🤖 اسأل الذكاء", """🤖 <b>اسأل الذكاء الاصطناعي</b>
اكتب <code>سؤال+</code> وبعدها سؤالك، مثال: <code>سؤال+ وش أفضل طريقة أذاكر فيها؟</code>
اسأله أي شي: معلومة، ترجمة، فكرة، حل مسألة… ويكمل معك المحادثة ويتذكر سياق القروب.
يخاطبك بصيغتك (ولد/بنت) — تقدر تحددها بـ <code>انا ولد</code> / <code>انا بنت</code>."""),
    "wh": Node("💌 إضافات الهمسة", "💌 <b>إضافات الهمسة</b>\nكل ميزة لها زر:",
               ("w_confirm", "w_edit", "w_lock", "w_delete", "w_all", "w_user"), pickable=False),
    "w_confirm": Node("✅ تأكيد قبل الإرسال", """✅ <b>تأكيد الإرسال</b>
بعد ما تكتب همستك، زينا تعرض لك معاينة وتطلب تأكيد الإرسال ← ما تنرسل بالغلط."""),
    "w_edit": Node("✏️ تعديل بعد الإرسال", """✏️ <b>تعديل الهمسة بعد إرسالها</b>
من زر «🟢 تعديل الهمسة» أو من <code>همسات</code> ← تكتب النص الجديد وتأكد، وبطاقتها بالقروب نفسها تتعدل (ما تنحذف وتنرسل جديدة)."""),
    "w_lock": Node("🔒 قفل وفتح الهمسة", """🔒 <b>قفل الهمسة وفتحها</b>
<code>قفل همستي</code> ← آخر همسة لك تنقفل وما تنقرا. <code>فتح همستي</code> ← ترجع تنقرا."""),
    "w_delete": Node("🗑 حذف الهمسة", """🗑 <b>حذف الهمسة</b>
<code>حذف همستي</code> ← تنحذف آخر همسة لك من القروب ومن عند المستلم — مفيدة لو ضاعت بين الرسايل."""),
    "w_all": Node("👥 همسة للكل أو لأول عدد", """👥 <b>همسة للكل أو لأول عدد</b>
اكتب <code>ه</code> لحالها (بدون رد ولا يوزر) ← تختار: يشوفها الكل، أو أول عدد معين من الأعضاء بس.
النص الطويل ينقرا بالقروب صفحات."""),
    "w_user": Node("@ الهمس باليوزر", """@ <b>الهمس باليوزر</b>
<code>اهمس @اليوزر</code> أو <code>ه @اليوزر</code> ← بدون ما ترد على رسالته. والوسائط تنفتح بالخاص."""),
}

MAIN_SECTIONS = ("prot", "adm", "mgr", "own", "main", "fun")
LEGACY_SECTIONS = {
    "moderation": "adm", "ranks": "m_ranks", "bans": "o_ban", "locks": "p_locks", "toggles": "m_toggles",
    "group_settings": "m_settings", "protection": "prot", "replies": "x_replies", "ai": "f_ai",
    "whispers": "g_whisper", "contests": "f_contests", "fun_marriage": "g_fun", "games": "g_games",
    "services": "g_service", "shortcuts": "shortcuts", "custom": "shortcuts", "channels": "fun",
    "profile": "g_member", "economy": "g_bank", "media": "g_music", "developers": "dev",
}
DEV_NODES = {"dev", "d_panel", "d_global", "d_bcast", "d_owner"}
_PARENTS: dict[str, str] = {}
for _key, _node in NODES.items():
    for _child in _node.children:
        _PARENTS.setdefault(_child, _key)          # المشترك (مثل لعبة السؤال) ← الرجوع حسب من وين انفتح


def _cb(owner_id: int, action: str) -> str:
    return f"cmdmenu:{int(owner_id)}:{action}"


def _is_dev_node(key: str) -> bool:
    return key in DEV_NODES


async def is_developer(user_id: int) -> bool:
    if not user_id:
        return False
    if user_id in OWNER_IDS:
        return True
    try:
        from zina.developers import is_developer as team_member
        if await team_member(user_id):                      # فريق المطورين («تعيين مطور»)
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        from zina.roles import group_developer_role       # «رفع مطور / رفع مطور ثانوي» بأي قروب
        return bool(await group_developer_role(user_id))
    except Exception:  # noqa: BLE001
        return False


# ═══════════════════════════ زر «ارسل للمطور» ═══════════════════════════
_REPORT_URL: tuple[float, str | None] | None = None


async def developer_url(bot) -> str | None:
    """رابط خاص المطور (t.me/يوزر). بدون يوزر ← None (الزر يعطي تنبيه بدل ما يكسر القائمة)."""
    global _REPORT_URL
    if _REPORT_URL and time.monotonic() - _REPORT_URL[0] < 1800:
        return _REPORT_URL[1]
    url = None
    try:
        from zina.developer_profile import shown_developer
        shown = await shown_developer()
        username = shown[1] if shown else ""
        if not username and OWNER_IDS:
            user = await bot.get_chat(min(OWNER_IDS))
            username = getattr(user, "username", None) or ""
        if username:
            url = f"https://t.me/{username.lstrip('@')}"
    except Exception:  # noqa: BLE001
        logger.debug("ما قدرت أجيب يوزر المطور", exc_info=True)
    _REPORT_URL = (time.monotonic(), url)
    return url


# ═══════════════════════════ الميزات المختارة ═══════════════════════════
async def _featured_table() -> None:
    await execute("CREATE TABLE IF NOT EXISTS zeena_featured(node TEXT PRIMARY KEY, "
                  "added_at DATETIME DEFAULT CURRENT_TIMESTAMP)")


async def hidden_builtin() -> set[str]:
    """ميزات زينا الأساسية اللي شالها المطور بـ«ازالة ميزات زينا»."""
    try:
        await execute("CREATE TABLE IF NOT EXISTS zeena_featured_hidden(node TEXT PRIMARY KEY)")
        rows = await all_rows("SELECT node FROM zeena_featured_hidden")
    except Exception:  # noqa: BLE001
        return set()
    return {row[0] for row in rows}


async def current_features() -> list[str]:
    """اللي يطلع بزر «ميزات بوت زينا» الحين: الأساسية (إلا المشالة) + اللي اختارها المطور."""
    builtin = NODES["feat"].children
    hidden = await hidden_builtin()
    return [key for key in builtin if key not in hidden] + [key for key in await featured_nodes() if key not in builtin]


async def featured_nodes() -> list[str]:
    try:
        await _featured_table()
        rows = await all_rows("SELECT node FROM zeena_featured ORDER BY added_at, node")
    except Exception:  # noqa: BLE001
        return []
    return [row[0] for row in rows if row[0] in NODES]


def pickable_nodes() -> list[str]:
    seen, ordered = set(), []
    for section in (*MAIN_SECTIONS, "feat"):
        stack = list(NODES[section].children)
        while stack:
            key = stack.pop(0)
            node = NODES[key]
            if node.children:
                stack = list(node.children) + stack
            if node.pickable and key not in seen and key not in NODES["feat"].children:
                seen.add(key)
                ordered.append(key)
    return ordered


# ═══════════════════════════ بناء الشاشات ═══════════════════════════
HOME_TEXT = ("📚 <b>دليل أوامر زينا</b>\n"
             "اختر القسم، وكل قسم فيه أزرار لأوامره. بعض الأوامر تحتاج رتبة معينة.")


async def home_markup(owner_id: int, bot=None) -> InlineKeyboardMarkup:
    labels = [f"{NODES[k].label.split(' ', 1)[0]} {i}. {NODES[k].label.split(' ', 1)[1]}"
              for i, k in enumerate(MAIN_SECTIONS, 1)]
    rows = [[button(labels[i], _cb(owner_id, f"n:{MAIN_SECTIONS[i]}"), BLUE),
             button(labels[i + 1], _cb(owner_id, f"n:{MAIN_SECTIONS[i + 1]}"), BLUE)]
            for i in range(0, len(MAIN_SECTIONS), 2)]
    rows.append([button(NODES["dev"].label, _cb(owner_id, "n:dev"), BLUE)])
    rows.append([button(NODES["feat"].label, _cb(owner_id, "n:feat"), GREEN)])
    url = await developer_url(bot) if bot is not None else None
    rows.append([button(REPORT_LABEL, url=url, style=RED) if url
                 else button(REPORT_LABEL, _cb(owner_id, "report"), RED)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _pages(text: str) -> list[str]:
    pages, current = [], ""
    for line in text.split("\n"):
        if current and len(current) + len(line) + 1 > PAGE_CHARS:
            pages.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    pages.append(current)
    return pages or [""]


async def _shortcuts_text(chat_id: int | None) -> str:
    from zina.command_locks import BUILTIN_ALIASES

    lines = [NODES["shortcuts"].text, "", "<b>اختصارات زينا المدمجة:</b>"]
    lines += [f"• <code>{html.escape(a)}</code> ← <code>{html.escape(c)}</code>" for a, c in BUILTIN_ALIASES.items()]
    custom = await all_rows(
        "SELECT CASE WHEN chat_id=0 THEN '🌐 ' || alias ELSE alias END,command FROM command_aliases "
        "WHERE chat_id IN (?,0) ORDER BY chat_id=0, alias COLLATE NOCASE", (chat_id,),
    ) if chat_id is not None else []
    lines.append("<b>اختصارات القروب المضافة عبر «اضف امر»:</b>")
    lines += ([f"{i}. <code>{html.escape(a)}</code> ← <code>{html.escape(c)}</code>"
               for i, (a, c) in enumerate(custom, 1)] or ["لا توجد اختصارات مضافة لهذه المجموعة بعد."])
    return "\n".join(lines)


async def naya_status_text(chat_id: int | None) -> str:
    if chat_id is None:
        return "📊 <b>حالة نايا</b>\nاكتب «حالة نايا» داخل القروب عشان تشوف حالتها فيه."
    try:
        from zina.social.commands import status_text
        return "📊 <b>حالة نايا</b>\n" + await status_text(chat_id)
    except Exception:  # noqa: BLE001
        logger.debug("حالة نايا ما ظهرت", exc_info=True)
        return "📊 <b>حالة نايا</b>\nما قدرت أجيب حالتها الحين — اكتب «حالة نايا» بالقروب."


def _music_preview(owner_id: int) -> list[list[InlineKeyboardButton]]:
    noop = _cb(owner_id, "noop")
    names = [["▶️ تشغيل", "⏸ ايقاف مؤقت"], ["⏮ السابق", "⏹ ايقاف", "⏭ تخطي"],
             ["⏪ -10 ث", "🔄 من البداية", "⏩ +10 ث"], ["🔁 التكرار: مطفي", "🔀 عشوائي"],
             ["📜 قائمة الانتظار", "❤️ مفضلة"]]
    return [[button(name, noop) for name in row] for row in names]


async def node_view(key: str, owner_id: int, page: int, chat_id: int | None,
                    parent: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    node = NODES[key]
    if parent not in NODES or key not in NODES[parent].children and parent != "feat":
        parent = _PARENTS.get(key)
    via = f":{parent}" if parent else ""
    rows: list[list[InlineKeyboardButton]] = []
    if key == "shortcuts":
        text = await _shortcuts_text(chat_id)
    elif key == "n_status":
        text = await naya_status_text(chat_id)
    else:
        text = node.text
    pages = _pages(text)
    page = max(0, min(page, len(pages) - 1))
    body = pages[page]
    if key == "feat":
        children = await current_features()
    else:
        children = list(node.children)
    for index in range(0, len(children), 2):
        rows.append([button(NODES[c].label, _cb(owner_id, f"n:{c}:0:{key}"), NODES[c].style if c != "naya" else GREEN)
                     for c in children[index:index + 2]])
    if key == "f_music_panel":
        rows.extend(_music_preview(owner_id))
    if node.action and not (key == "n_panel" and chat_id is None):
        label, callback = node.action
        prefix, rest = callback.split(":", 1)
        if prefix == "comp":
            callback = f"comp:owner:{owner_id}:{rest}"
        else:
            callback = f"{prefix}:{owner_id}:{rest}"
        rows.append([button(label, callback, GREEN)])
    if len(pages) > 1:
        nav = []
        if page > 0:
            nav.append(button("⬅️ السابق", _cb(owner_id, f"n:{key}:{page - 1}{via}"), BLUE))
        nav.append(button(f"{page + 1}/{len(pages)}", _cb(owner_id, "noop")))
        if page < len(pages) - 1:
            nav.append(button("التالي ➡️", _cb(owner_id, f"n:{key}:{page + 1}{via}"), BLUE))
        rows.append(nav)
    back = [button("↩️ رجوع", _cb(owner_id, f"n:{parent}"), RED)] if parent else []
    back.append(button("🏠 الرئيسية", _cb(owner_id, "home"), RED))
    rows.append(back)
    return body, InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit_or_send(target, text: str, markup: InlineKeyboardMarkup) -> None:
    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=markup)
        except TelegramAPIError as error:
            if "not modified" not in str(error).lower():
                await target.answer("تعذر تحديث القائمة الحالية. أعد فتح /commands.", show_alert=True)
                return
        await target.answer()
    else:
        await target.answer(text, reply_markup=markup)


async def show(target: Message | CallbackQuery, key: str | None = None, page: int = 0,
               parent: str | None = None) -> None:
    message = target.message if isinstance(target, CallbackQuery) else target
    actor = target.from_user if isinstance(target, CallbackQuery) else getattr(message, "from_user", None)
    owner_id = actor.id if actor else 0
    key = LEGACY_SECTIONS.get(key, key) if key else None
    chat = getattr(message, "chat", None)
    chat_id = chat.id if chat is not None and getattr(chat, "type", "private") != "private" else None
    if key in NODES:
        if _is_dev_node(key) and not await is_developer(owner_id):
            if isinstance(target, CallbackQuery):
                await target.answer(DEV_ONLY_ALERT, show_alert=True)
                return
            key = None
    if key in NODES:
        text, markup = await node_view(key, owner_id, int(page), chat_id, parent)
    else:
        text, markup = HOME_TEXT, await home_markup(owner_id, getattr(message, "bot", None))
    await _edit_or_send(target, text, markup)


# ═══════════════════════════ «اختيار ميزات زينا» (لمطور البوت) ═══════════════════════════
PICK_PAGE = 8


async def picker_view(owner_id: int, page: int) -> tuple[str, InlineKeyboardMarkup]:
    keys = pickable_nodes() + list(NODES["feat"].children)     # الأساسية آخر شي (تقدر تشيلها وترجعها)
    chosen = set(await current_features())
    pages = max(1, (len(keys) + PICK_PAGE - 1) // PICK_PAGE)
    page = max(0, min(page, pages - 1))
    rows = []
    for key in keys[page * PICK_PAGE:(page + 1) * PICK_PAGE]:
        mark = "✅" if key in chosen else "⬜"
        rows.append([button(f"{mark} {NODES[key].label}", _cb(owner_id, f"pt:{key}:{page}"),
                            GREEN if key in chosen else None)])
    nav = []
    if page > 0:
        nav.append(button("⬅️ السابق", _cb(owner_id, f"pk:{page - 1}"), BLUE))
    nav.append(button(f"{page + 1}/{pages}", _cb(owner_id, "noop")))
    if page < pages - 1:
        nav.append(button("التالي ➡️", _cb(owner_id, f"pk:{page + 1}"), BLUE))
    rows.append(nav)
    rows.append([button("✨ معاينة ميزات زينا", _cb(owner_id, "n:feat"), GREEN)])
    text = ("✨ <b>اختيار ميزات زينا</b>\n"
            f"اضغط على أي أمر عشان يطلع (✅) أو يختفي (⬜) من زر «ميزات بوت زينا». المختار: {len(chosen)}")
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def toggle_featured(key: str) -> bool:
    if key in NODES["feat"].children:                          # ميزة أساسية: نخفيها أو نرجعها
        await hidden_builtin()
        if await one("SELECT 1 FROM zeena_featured_hidden WHERE node=?", (key,)):
            await execute("DELETE FROM zeena_featured_hidden WHERE node=?", (key,))
            return True
        await execute("INSERT INTO zeena_featured_hidden(node) VALUES(?)", (key,))
        return False
    await _featured_table()
    if await one("SELECT 1 FROM zeena_featured WHERE node=?", (key,)):
        await execute("DELETE FROM zeena_featured WHERE node=?", (key,))
        return False
    await execute("INSERT INTO zeena_featured(node) VALUES(?)", (key,))
    return True


async def remove_feature(key: str) -> bool:
    """يشيل الميزة من «ميزات زينا» (أساسية أو مختارة). False لو مو موجودة أصلاً."""
    if key not in await current_features():
        return False
    if key in NODES["feat"].children:
        await execute("INSERT OR IGNORE INTO zeena_featured_hidden(node) VALUES(?)", (key,))
    else:
        await execute("DELETE FROM zeena_featured WHERE node=?", (key,))
    return True


async def remover_view(owner_id: int, page: int) -> tuple[str, InlineKeyboardMarkup]:
    keys = await current_features()
    pages = max(1, (len(keys) + PICK_PAGE - 1) // PICK_PAGE)
    page = max(0, min(page, pages - 1))
    rows = [[button(f"❌ {NODES[key].label}", _cb(owner_id, f"rm:{key}:{page}"), RED)]
            for key in keys[page * PICK_PAGE:(page + 1) * PICK_PAGE]]
    nav = []
    if page > 0:
        nav.append(button("⬅️ السابق", _cb(owner_id, f"rk:{page - 1}"), BLUE))
    if pages > 1:
        nav.append(button(f"{page + 1}/{pages}", _cb(owner_id, "noop")))
    if page < pages - 1:
        nav.append(button("التالي ➡️", _cb(owner_id, f"rk:{page + 1}"), BLUE))
    if nav:
        rows.append(nav)
    rows.append([button("✨ معاينة ميزات زينا", _cb(owner_id, "n:feat"), GREEN)])
    text = ("🗑 <b>ازالة ميزات زينا</b>\n"
            + (f"اضغط ❌ على الميزة اللي تبي تشيلها من زر «ميزات بوت زينا». الموجود: {len(keys)}\n"
               "<i>ترجعها بأمر «اختيار ميزات زينا».</i>" if keys else "ما فيه ميزات بزر «ميزات بوت زينا» الحين."))
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def open_remover(message: Message) -> None:
    if not message.from_user or message.from_user.id not in OWNER_IDS:
        await message.reply("⛔ «ازالة ميزات زينا» لمطور البوت الأساسي بس.")
        return
    text, markup = await remover_view(message.from_user.id, 0)
    await message.answer(text, reply_markup=markup)


async def open_picker(message: Message) -> None:
    if not message.from_user or message.from_user.id not in OWNER_IDS:
        await message.reply("⛔ «اختيار ميزات زينا» لمطور البوت الأساسي بس.")
        return
    text, markup = await picker_view(message.from_user.id, 0)
    await message.answer(text, reply_markup=markup)


# ═══════════════════════════ الأزرار ═══════════════════════════
async def handle_callback(query: CallbackQuery) -> None:
    parts = (query.data or "").split(":")
    user_id = query.from_user.id if query.from_user else 0
    if len(parts) == 2:                                   # زر قديم بدون صاحب (cmdmenu:home من /start)
        await show(query)
        return
    if len(parts) < 3 or not parts[1].isdigit() or int(parts[1]) != user_id:
        await query.answer("هذه الأزرار تخص صاحب الأمر الذي فتح القائمة.", show_alert=True)
        return
    action = parts[2]
    if action == "n" and len(parts) >= 4:
        page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        await show(query, parts[3], page, parts[5] if len(parts) > 5 else None)
    elif action == "section" and len(parts) >= 4:            # أزرار الرسائل القديمة
        page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        await show(query, parts[3], page)
    elif action == "custom":
        await show(query, "shortcuts")
    elif action == "noop":
        await query.answer("هذي معاينة بس 👀")
    elif action == "report":
        await query.answer("المطور ما حط يوزر لحسابه بعد — جرّب أمر «المطور» ومنه تفتح خاصه.", show_alert=True)
    elif action in {"rk", "rm"}:
        if user_id not in OWNER_IDS:
            await query.answer("لمطور البوت الأساسي بس.", show_alert=True)
            return
        note = None
        if action == "rm" and len(parts) >= 4 and parts[3] in NODES:
            note = "🗑 انشالت من ميزات زينا" if await remove_feature(parts[3]) else "انشالت من قبل"
            page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        else:
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        text, markup = await remover_view(user_id, page)
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except TelegramAPIError:
            pass
        await query.answer(note or "")
    elif action in {"pk", "pt"}:
        if user_id not in OWNER_IDS:
            await query.answer("لمطور البوت الأساسي بس.", show_alert=True)
            return
        if action == "pt" and len(parts) >= 4 and parts[3] in NODES:
            added = await toggle_featured(parts[3])
            page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
            note = "✅ انضاف لميزات زينا" if added else "⬜ انشال من ميزات زينا"
        else:
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
            note = None
        text, markup = await picker_view(user_id, page)
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except TelegramAPIError:
            pass
        await query.answer(note or "")
    else:
        await show(query)
