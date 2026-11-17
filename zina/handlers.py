import time, re, html, logging
from collections import defaultdict, deque
from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.types import Message, ChatMemberUpdated, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.exceptions import TelegramBadRequest
from zina.db import execute, one, all_rows, ensure_group
from zina.roles import power, can_manage_group, ROLE_POWER
from zina.config import OWNER_IDS
from zina.command_locks import CommandLockMiddleware

router = Router()
router.message.middleware(CommandLockMiddleware())
flood = defaultdict(lambda: deque(maxlen=8))

HELP = """🖤 <b>زينا | ZINA</b>
/help — المساعدة
/id — الآيدي
/settings — إعدادات المجموعة

<b>الإدارة (بالرد على رسالة العضو):</b>
.حظر — .فك حظر — .طرد
.كتم — .فك كتم — .تحذير
.مسح — .تثبيت

<b>المجموعة:</b>
.قوانين — .اضف قوانين [النص]
.ترحيب تشغيل — .ترحيب ايقاف
.منع الروابط تشغيل — .منع الروابط ايقاف
.منع التكرار تشغيل — .منع التكرار ايقاف

<b>قفل الأوامر (للمنشئ الأساسي وما فوق):</b>\n.قفل امر .نكتة مشرف\n.قفل امر /stats مشرف\n.فتح امر .نكتة\n\n<b>الرتب:</b>
.رفع رتبة [اسم الرتبة] (بالرد)
.تنزيل رتبة [اسم الرتبة] (بالرد)

<b>التفاعل:</b>
.نقاطي — .المتصدرين
.اضف رد [الكلمة] = [الرد]
.حذف رد [الكلمة]
"""

def get_text(m: Message):
    return (m.text or "").strip()

def after(text, prefix):
    return text[len(prefix):].strip()

async def target_reply(m):
    return m.reply_to_message.from_user if m.reply_to_message else None

async def require_admin(m):
    if not m.from_user or not await can_manage_group(m.bot, m.chat.id, m.from_user.id):
        await m.reply("هذا الأمر للمدير أو الرتب الأعلى فقط.")
        return False
    return True

async def require_moderator(m):
    if not m.from_user or await power(m.bot, m.chat.id, m.from_user.id) < ROLE_POWER["مشرف"]:
        await m.reply("هذا الأمر للمشرف أو الرتب الأعلى فقط.")
        return False
    return True

@router.message(Command("start"))
async def start(m: Message):
    await m.answer("🖤 أهلاً بك في <b>ZINA</b>.\nاكتب /help لعرض الأوامر.")


def help_home_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛡️ الحماية والإدارة",callback_data="zinahelp:moderation"),
         InlineKeyboardButton(text="⚙️ إعدادات المجموعة",callback_data="zinahelp:settings")],
        [InlineKeyboardButton(text="👑 الرتب والصلاحيات",callback_data="zinahelp:roles"),
         InlineKeyboardButton(text="💬 الردود",callback_data="zinahelp:replies")],
        [InlineKeyboardButton(text="🎉 الترفيه والألعاب",callback_data="zinahelp:fun"),
         InlineKeyboardButton(text="🤖 الذكاء الاصطناعي",callback_data="zinahelp:ai")],
        [InlineKeyboardButton(text="📊 النقاط والإحصائيات",callback_data="zinahelp:stats")]
    ])

HELP_PAGES = {
 "moderation": "🛡️ <b>الحماية والإدارة</b>\n\nالحظر والطرد والكتم والتحذير والمسح والتثبيت متاحة للمشرفين المخولين.\n\nافتح /settings لتشغيل الحماية وتخصيصها. لتنفيذ إجراء على عضو، اختر العضو أو استخدم الرد على رسالته.",
 "settings": "⚙️ <b>إعدادات المجموعة</b>\n\nافتح /settings لعرض لوحة الأزرار. يمكنك تشغيل وإيقاف الترحيب ومنع الروابط ومنع التكرار، وتعديل القوانين وإدارة الردود.",
 "roles": "👑 <b>الرتب والصلاحيات</b>\n\nالرتب المتاحة: مطور ثانوي، مطور، مشرف، مدير، منشئ، منشئ أساسي، أساسي، مالك.\n\nإدارة الرتب تتم من لوحة الإعدادات أو بأوامر الإدارة المتاحة للمخولين.",
 "replies": "💬 <b>الردود</b>\n\nافتح /settings ثم «الردود». اختر إضافة رد أو حذفه، وبعدها اكتب النص المطلوب فقط. الردود الحالية محفوظة لكل مجموعة.",
 "fun": "🎉 <b>الترفيه والألعاب</b>\n\n.نكتة — .حقيقة — .تحدي — .لغز — .نقاطي — .المتصدرين — .تصويت السؤال | خيار 1 | خيار 2",
 "ai": "🤖 <b>الذكاء الاصطناعي</b>\n\nاستخدم .سؤال ثم اكتب سؤالك. يجب ضبط GROQ_API_KEY في متغيرات السيرفر. تشغيل الذكاء وإيقافه متاحان للمخولين.",
 "stats": "📊 <b>النقاط والإحصائيات</b>\n\n.نقاطي — رصيدك\n.المتصدرين — قائمة المتصدرين\n/stats — إحصائيات المجموعة"
}

@router.message(Command("help"))
async def help_cmd(m: Message):
    await m.answer("🖤 <b>مساعدة زينا</b>\nاختر القسم الذي تريد معرفة تفاصيله:",reply_markup=help_home_keyboard())

@router.callback_query(F.data.startswith("zinahelp:"))
async def help_callback(q: CallbackQuery):
    section=q.data.split(":",1)[1]
    if section=="home":
        await q.message.edit_text("🖤 <b>مساعدة زينا</b>\nاختر القسم الذي تريد معرفة تفاصيله:",reply_markup=help_home_keyboard())
    elif section in HELP_PAGES:
        await q.message.edit_text(HELP_PAGES[section],reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ رجوع للأقسام",callback_data="zinahelp:home")],
            [InlineKeyboardButton(text="⚙️ فتح الإعدادات",callback_data="zinahelp:settings_open")]
        ]))
    elif section=="settings_open":
        await q.answer("أرسل /settings داخل المجموعة لفتح لوحة الإعدادات.",show_alert=True)
        return
    await q.answer()

@router.message(Command("id"))
async def id_cmd(m: Message):
    u = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    await m.answer(f"🆔 آيدي الحساب: <code>{u.id}</code>\n🆔 آيدي المجموعة: <code>{m.chat.id}</code>")


pending_panel_input = {}

def settings_keyboard(cfg):
    def state(label, value):
        return f"{'🟢' if value else '🔴'} {label}: {'تشغيل' if value else 'إيقاف'}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=state("الترحيب",cfg[0]),callback_data="zina:toggle:welcome"),
         InlineKeyboardButton(text=state("منع التكرار",cfg[1]),callback_data="zina:toggle:antiflood")],
        [InlineKeyboardButton(text=state("منع الروابط",cfg[2]),callback_data="zina:toggle:anti_links")],
        [InlineKeyboardButton(text="📜 القوانين",callback_data="zina:rules"),
         InlineKeyboardButton(text="💬 الردود",callback_data="zina:responses")],
        [InlineKeyboardButton(text="👑 الرتب والصلاحيات",callback_data="zina:roles"),
         InlineKeyboardButton(text="🔒 قفل الأوامر",callback_data="zina:locks")],
        [InlineKeyboardButton(text="🤖 الذكاء الاصطناعي",callback_data="zina:ai"),
         InlineKeyboardButton(text="📊 الإحصائيات",callback_data="zina:stats")],
        [InlineKeyboardButton(text="🔄 تحديث اللوحة",callback_data="zina:refresh")]
    ])

def submenu_keyboard(section):
    rows = []
    if section == "responses":
        rows = [
            [InlineKeyboardButton(text="➕ إضافة رد للمجموعة",callback_data="zina:add_reply")],
            [InlineKeyboardButton(text="🗑 حذف رد",callback_data="zina:delete_reply")],
        ]
    elif section == "rules":
        rows = [[InlineKeyboardButton(text="✏️ تعديل القوانين",callback_data="zina:edit_rules")]]
    elif section == "roles":
        rows = [[InlineKeyboardButton(text="ℹ️ طريقة إدارة الرتب",callback_data="zina:roles_info")]]
    elif section == "locks":
        rows = [[InlineKeyboardButton(text="ℹ️ إدارة قفل الأوامر",callback_data="zina:locks_info")]]
    elif section == "ai":
        rows = [[InlineKeyboardButton(text="ℹ️ إعداد الذكاء الاصطناعي",callback_data="zina:ai_info")]]
    rows.append([InlineKeyboardButton(text="⬅️ رجوع للإعدادات",callback_data="zina:refresh")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.message(Command("settings"))
async def settings(m: Message):
    if m.chat.type == "private":
        await m.answer("أضف زينا إلى مجموعة ثم افتح الإعدادات من داخلها.")
        return
    if not m.from_user or not await can_manage_group(m.bot,m.chat.id,m.from_user.id):
        await m.answer("لوحة الإعدادات متاحة للمدير والرتب الأعلى فقط.")
        return
    await ensure_group(m.chat.id)
    cfg = await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?",(m.chat.id,))
    await m.answer("⚙️ <b>لوحة إعدادات المجموعة</b>\nاختر القسم أو اضغط على الحالة لتشغيلها وإيقافها:",reply_markup=settings_keyboard(cfg))

@router.callback_query(F.data.startswith("zina:"))
async def settings_callback(q: CallbackQuery):
    if not q.message or q.message.chat.type == "private":
        await q.answer("افتح اللوحة من داخل المجموعة.",show_alert=True); return
    chat_id=q.message.chat.id
    if not q.from_user or not await can_manage_group(q.bot,chat_id,q.from_user.id):
        await q.answer("هذه اللوحة للمخولين فقط.",show_alert=True); return
    await ensure_group(chat_id)
    action=q.data.split(":",1)[1]
    if action in ("toggle:welcome","toggle:antiflood","toggle:anti_links"):
        col=action.split(":")[1]
        row=await one(f"SELECT {col} FROM groups_cfg WHERE chat_id=?",(chat_id,))
        new_value=0 if row and row[0] else 1
        await execute(f"UPDATE groups_cfg SET {col}=? WHERE chat_id=?",(new_value,chat_id))
        cfg=await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?",(chat_id,))
        await q.message.edit_text("⚙️ <b>لوحة إعدادات المجموعة</b>\nتم حفظ التغيير. اختر إعداداً آخر:",reply_markup=settings_keyboard(cfg))
        await q.answer("تم حفظ الإعداد.")
        return
    if action=="refresh":
        cfg=await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?",(chat_id,))
        await q.message.edit_text("⚙️ <b>لوحة إعدادات المجموعة</b>\nاختر القسم أو اضغط على الحالة لتشغيلها وإيقافها:",reply_markup=settings_keyboard(cfg))
    elif action in ("rules","responses","roles","locks","ai"):
        titles={"rules":"📜 إعدادات القوانين","responses":"💬 إدارة الردود","roles":"👑 الرتب والصلاحيات","locks":"🔒 قفل الأوامر","ai":"🤖 إعدادات الذكاء الاصطناعي"}
        await q.message.edit_text(titles[action]+"\nاختر الإجراء:",reply_markup=submenu_keyboard(action))
    elif action in ("edit_rules","add_reply","delete_reply"):
        pending_panel_input[(chat_id,q.from_user.id)]=action
        prompts={
          "edit_rules":"أرسل نص القوانين الجديد برسالة واحدة.",
          "add_reply":"أرسل الرد بهذا الشكل: الكلمة = الرد",
          "delete_reply":"أرسل الكلمة التي تريد حذف ردها."
        }
        await q.message.answer(prompts[action])
        await q.answer()
        return
    elif action=="stats":
        row=await one("SELECT COUNT(*),COALESCE(SUM(messages),0) FROM stats WHERE chat_id=?",(chat_id,))
        await q.message.answer(f"📊 <b>إحصائيات المجموعة</b>\nالأعضاء المتفاعلون: {row[0]}\nالرسائل المسجلة: {row[1]}")
    elif action=="roles_info":
        await q.message.answer("لإدارة الرتب، استخدم الرد على العضو ثم اختر الرتبة من أمر الرفع أو التنزيل. قائمة الرتب: مطور ثانوي، مطور، مشرف، مدير، منشئ، منشئ أساسي، أساسي، مالك.")
    elif action=="locks_info":
        await q.message.answer("قفل وفتح الأوامر متاح للمنشئ الأساسي وما فوق. مثال: .قفل امر .نكتة مشرف — .فتح امر .نكتة")
    elif action=="ai_info":
        await q.message.answer("إعداد الذكاء الاصطناعي يحتاج مفتاح GROQ_API_KEY. إعداد التشغيل الحالي موجود في إعدادات السيرفر؛ لوحة التحكم لا تغيّر المفتاح السري.")
    await q.answer()


@router.message(F.new_chat_members)
async def welcome(m: Message):
    await ensure_group(m.chat.id)
    cfg = await one("SELECT welcome FROM groups_cfg WHERE chat_id=?", (m.chat.id,))
    if cfg and cfg[0]:
        for u in m.new_chat_members:
            if not u.is_bot:
                await m.answer(f"أهلاً بك {html.escape(u.full_name)} 🖤\nنورت المجموعة، اطلع على القوانين.")

@router.message(F.text)
async def text_handler(m: Message):
    if not m.from_user or m.from_user.is_bot:
        return
    text = get_text(m)

    chat_id, uid = m.chat.id, m.from_user.id
    pending_action=pending_panel_input.pop((chat_id,uid),None)
    if pending_action:
        if pending_action=="edit_rules":
            await ensure_group(chat_id)
            await execute("UPDATE groups_cfg SET rules=? WHERE chat_id=?",(text,chat_id))
            await m.reply("✅ تم تحديث قوانين المجموعة.")
            return
        if pending_action=="add_reply":
            if "=" not in text:
                pending_panel_input[(chat_id,uid)]="add_reply"
                await m.reply("الصيغة غير صحيحة. أرسل: الكلمة = الرد")
                return
            key,answer=[x.strip() for x in text.split("=",1)]
            if not key or not answer:
                pending_panel_input[(chat_id,uid)]="add_reply"
                await m.reply("يجب كتابة الكلمة والرد.")
                return
            await execute("INSERT INTO filters(chat_id,keyword,answer) VALUES(?,?,?) ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer",(chat_id,key.lower(),answer))
            await m.reply("✅ تم حفظ الرد لهذه المجموعة.")
            return
        if pending_action=="delete_reply":
            await execute("DELETE FROM filters WHERE chat_id=? AND keyword=?",(chat_id,text.lower()))
            await m.reply("✅ تم حذف الرد إذا كان موجوداً.")
            return

    if m.chat.type != "private":
        await ensure_group(chat_id)
        await execute("INSERT INTO stats(chat_id,user_id,messages) VALUES(?,?,1) ON CONFLICT(chat_id,user_id) DO UPDATE SET messages=messages+1", (chat_id,uid))
        await execute("INSERT INTO points(chat_id,user_id,points) VALUES(?,?,1) ON CONFLICT(chat_id,user_id) DO UPDATE SET points=points+1", (chat_id,uid))
        cfg = await one("SELECT antiflood,anti_links FROM groups_cfg WHERE chat_id=?", (chat_id,))
        if cfg and cfg[0]:
            q = flood[(chat_id,uid)]
            q.append(time.monotonic())
            if len(q) >= 6 and q[-1]-q[0] < 5:
                try:
                    await m.delete()
                except Exception:
                    pass
                return
        if cfg and cfg[1] and re.search(r"(https?://|t\.me/|www\.)", text, re.I):
            if not await can_manage_group(m.bot, chat_id, uid):
                try:
                    await m.delete()
                except Exception:
                    pass
                return

    if text.startswith(".قفل امر ") or text == ".قفل امر":
        if not m.from_user or await power(m.bot, chat_id, uid) < ROLE_POWER["منشئ أساسي"]:
            await m.reply("🔒 قفل الأوامر وفتحها للمنشئ الأساسي وما فوق فقط.")
            return
        payload = after(text, ".قفل امر")
        if not payload or " " not in payload:
            await m.reply("الصيغة: .قفل امر [الأمر] [الرتبة]\nمثال: .قفل امر .نكتة مشرف")
            return
        command_name, role_name = payload.rsplit(" ", 1)
        command_name = command_name.strip().lower()
        role_name = role_name.strip()
        if not command_name.startswith((".", "/")) or command_name in (".قفل امر", ".فتح امر"):
            await m.reply("اكتب اسم الأمر بشكل صحيح، مثل: .نكتة")
            return
        if role_name not in ROLE_POWER:
            await m.reply("الرتبة غير معروفة. الرتب: " + "، ".join(ROLE_POWER.keys()))
            return
        await execute(
            "INSERT INTO command_locks(chat_id,command,min_role,updated_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,command) DO UPDATE SET min_role=excluded.min_role,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
            (chat_id, command_name, role_name, uid),
        )
        await m.reply(f"🔒 تم قفل الأمر <code>{html.escape(command_name)}</code> لرتبة <b>{html.escape(role_name)}</b> وما فوق.")
        return

    if text.startswith(".فتح امر ") or text == ".فتح امر":
        if not m.from_user or await power(m.bot, chat_id, uid) < ROLE_POWER["منشئ أساسي"]:
            await m.reply("🔒 قفل الأوامر وفتحها للمنشئ الأساسي وما فوق فقط.")
            return
        command_name = after(text, ".فتح امر").strip().lower()
        if not command_name.startswith((".", "/")):
            await m.reply("الصيغة: .فتح امر [الأمر]\nمثال: .فتح امر .نكتة")
            return
        cur = await execute("DELETE FROM command_locks WHERE chat_id=? AND command=?", (chat_id, command_name))
        if cur.rowcount:
            await m.reply(f"🔓 تم فتح الأمر <code>{html.escape(command_name)}</code> للجميع.")
        else:
            await m.reply("هذا الأمر غير مقفل.")
        return

    if text.startswith(".رفع رتبة ") or text.startswith(".تنزيل رتبة "):
        if not await require_admin(m):
            return
        target = await target_reply(m)
        if not target:
            await m.reply("استخدم الأمر بالرد على رسالة العضو.")
            return
        raising = text.startswith(".رفع رتبة ")
        role_name = after(text, ".رفع رتبة " if raising else ".تنزيل رتبة ")
        if role_name not in ROLE_POWER:
            await m.reply("الرتبة غير معروفة. الرتب: " + "، ".join(ROLE_POWER.keys()))
            return
        actor_power = await power(m.bot, chat_id, uid)
        target_power = await power(m.bot, chat_id, target.id)
        if actor_power <= target_power or actor_power <= ROLE_POWER[role_name]:
            await m.reply("لا يمكنك تعديل رتبة مساوية لرتبتك أو أعلى منها.")
            return
        if raising:
            await execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET role=excluded.role", (chat_id,target.id,role_name))
            await m.reply(f"تم تعيين رتبة <b>{html.escape(role_name)}</b>.")
        else:
            current = await one("SELECT role FROM roles WHERE chat_id=? AND user_id=?", (chat_id,target.id))
            if not current:
                await m.reply("هذا العضو لا يملك رتبة مخصصة من زينا.")
                return
            if current[0] != role_name:
                await m.reply(f"رتبة العضو الحالية هي {html.escape(current[0])} وليست {html.escape(role_name)}.")
                return
            await execute("DELETE FROM roles WHERE chat_id=? AND user_id=?", (chat_id,target.id))
            await m.reply("تمت إزالة الرتبة المحددة عن العضو.")
        return

    actions = {".حظر":"ban", ".فك حظر":"unban", ".طرد":"kick",
               ".كتم":"mute", ".فك كتم":"unmute", ".تحذير":"warn",
               ".مسح":"delete", ".تثبيت":"pin"}
    for prefix, action in actions.items():
        if text == prefix or text.startswith(prefix+" "):
            if not await require_moderator(m):
                return
            target = await target_reply(m)
            if action == "delete":
                if m.reply_to_message:
                    await m.reply_to_message.delete()
                    await m.delete()
                else:
                    await m.reply("استخدم الأمر بالرد على الرسالة.")
                return
            if action == "pin":
                if m.reply_to_message:
                    await m.reply_to_message.pin()
                    await m.delete()
                else:
                    await m.reply("استخدم الأمر بالرد على الرسالة.")
                return
            if not target:
                await m.reply("استخدم الأمر بالرد على رسالة العضو.")
                return
            try:
                if action == "ban":
                    await m.bot.ban_chat_member(chat_id, target.id)
                elif action == "unban":
                    await m.bot.unban_chat_member(chat_id, target.id, only_if_banned=True)
                elif action == "kick":
                    await m.bot.ban_chat_member(chat_id, target.id)
                    await m.bot.unban_chat_member(chat_id, target.id, only_if_banned=True)
                elif action == "mute":
                    await m.bot.restrict_chat_member(chat_id, target.id, permissions={
                        "can_send_messages":False, "can_send_audios":False,
                        "can_send_documents":False, "can_send_photos":False,
                        "can_send_videos":False, "can_send_video_notes":False,
                        "can_send_voice_notes":False, "can_send_polls":False,
                        "can_send_other_messages":False, "can_add_web_page_previews":False})
                elif action == "unmute":
                    await m.bot.restrict_chat_member(chat_id, target.id, permissions={
                        "can_send_messages":True, "can_send_audios":True,
                        "can_send_documents":True, "can_send_photos":True,
                        "can_send_videos":True, "can_send_video_notes":True,
                        "can_send_voice_notes":True, "can_send_polls":True,
                        "can_send_other_messages":True, "can_add_web_page_previews":True})
                elif action == "warn":
                    await execute("INSERT INTO warns(chat_id,user_id,count) VALUES(?,?,1) ON CONFLICT(chat_id,user_id) DO UPDATE SET count=count+1", (chat_id,target.id))
                    count = (await one("SELECT count FROM warns WHERE chat_id=? AND user_id=?", (chat_id,target.id)))[0]
                    await m.reply(f"⚠️ تم تحذير {html.escape(target.full_name)}. التحذيرات: {count}/3")
                    if count >= 3:
                        await m.bot.ban_chat_member(chat_id, target.id)
                await execute("INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)", (chat_id,uid,action,target.id))
                if action != "warn":
                    await m.reply("تم تنفيذ الأمر بنجاح.")
            except TelegramBadRequest as e:
                await m.reply("تعذر تنفيذ الأمر. تأكد أن زينا مشرف ولديه الصلاحية المطلوبة.")
                logging.warning("Telegram moderation error: %s", e)
            return

    toggles = (".ترحيب ", ".منع الروابط ", ".منع التكرار ")
    if text.startswith(toggles):
        if not await require_admin(m):
            return
        if text not in (
            ".ترحيب تشغيل", ".ترحيب ايقاف",
            ".منع الروابط تشغيل", ".منع الروابط ايقاف",
            ".منع التكرار تشغيل", ".منع التكرار ايقاف",
        ):
            await m.reply("الصيغة غير صحيحة. استخدم تشغيل أو ايقاف.")
            return
        enabled = int(text.endswith("تشغيل"))
        col = "welcome" if text.startswith(".ترحيب ") else ("anti_links" if text.startswith(".منع الروابط ") else "antiflood")
        await execute(f"UPDATE groups_cfg SET {col}=? WHERE chat_id=?", (enabled,chat_id))
        await m.reply("تم تحديث الإعدادات.")
        return

    if text.startswith(".اضف قوانين "):
        if not await require_admin(m):
            return
        await execute("UPDATE groups_cfg SET rules=? WHERE chat_id=?", (after(text, ".اضف قوانين "),chat_id))
        await m.reply("تم حفظ القوانين.")
        return
    if text == ".قوانين":
        row = await one("SELECT rules FROM groups_cfg WHERE chat_id=?", (chat_id,))
        await m.reply("📜 <b>قوانين المجموعة</b>\n"+html.escape(row[0] if row else "لا توجد قوانين."))
        return
    if text == ".نقاطي":
        row = await one("SELECT points FROM points WHERE chat_id=? AND user_id=?", (chat_id,uid))
        await m.reply(f"⭐ نقاطك: {row[0] if row else 0}")
        return
    if text == ".المتصدرين":
        rows = await all_rows("SELECT user_id,points FROM points WHERE chat_id=? ORDER BY points DESC LIMIT 10", (chat_id,))
        lines = ["🏆 <b>المتصدرون</b>"] + [f"{i}. <code>{user}</code> — {pts} نقطة" for i,(user,pts) in enumerate(rows,1)]
        await m.reply("\n".join(lines))
        return
    if text.startswith(".اضف رد "):
        if not await require_admin(m):
            return
        payload = after(text, ".اضف رد ")
        if "=" not in payload:
            await m.reply("الصيغة: .اضف رد الكلمة = الرد")
            return
        key, answer = [x.strip() for x in payload.split("=",1)]
        if not key or not answer:
            await m.reply("اكتب الكلمة والرد.")
            return
        await execute("INSERT INTO filters(chat_id,keyword,answer) VALUES(?,?,?) ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer", (chat_id,key.lower(),answer))
        await m.reply("تم حفظ الرد.")
        return
    if text.startswith(".حذف رد "):
        if not await require_admin(m):
            return
        await execute("DELETE FROM filters WHERE chat_id=? AND keyword=?", (chat_id,after(text, ".حذف رد ").lower()))
        await m.reply("تم حذف الرد إن كان موجوداً.")
        return
    if not text.startswith("."):
        row = await one("SELECT answer FROM filters WHERE chat_id=? AND keyword=?", (chat_id,text.lower()))
        if row:
            await m.reply(html.escape(row[0]))

@router.my_chat_member()
async def bot_added(event: ChatMemberUpdated, bot: Bot):
    if event.new_chat_member.status in ("administrator","member"):
        await ensure_group(event.chat.id)
