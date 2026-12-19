"""Per-group feature controls and a few control-backed group utilities."""
import html
import logging
import sqlite3
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from zina.command_locks import CONTENT_LOCK_TYPES, invalidate_content_lock_cache
from zina.db import _connect, execute, one
from zina.roles import ROLE_POWER, power

router = Router()
logger = logging.getLogger(__name__)

# A None column means the setting is stored as a feature_settings key.
TEXT_CONTROLS = {
    "تفعيل الحماية": ("protection_master", True),
    "تعطيل الحماية": ("protection_master", False),
    "تفعيل الرابط": ("anti_links", True),
    "تعطيل الرابط": ("anti_links", False),
    "تفعيل الايدي": ("id_enabled", True),
    "تعطيل الايدي": ("id_enabled", False),
    "تفعيل الردود": ("responses_enabled", True),
    "تعطيل الردود": ("responses_enabled", False),
    "تفعيل الردود العامة": ("group_replies", True),
    "تعطيل الردود العامة": ("group_replies", False),
    "تفعيل الهمس": ("whispers", True),
    "تعطيل الهمس": ("whispers", False),
    "تفعيل الرفع": ("role_promotion", True),
    "تعطيل الرفع": ("role_promotion", False),
    "تفعيل الطرد": ("kick_commands", True),
    "تعطيل الطرد": ("kick_commands", False),
    "تفعيل من ضافني": ("who_added_me", True),
    "تعطيل من ضافني": ("who_added_me", False),
    "تفعيل اطردني": ("self_kick", True),
    "تعطيل اطردني": ("self_kick", False),
    "تفعيل الألعاب": ("games_enabled", True),
    "تعطيل الألعاب": ("games_enabled", False),
    "تفعيل الالعاب": ("games_enabled", True),
    "تعطيل الالعاب": ("games_enabled", False),
    "تشغيل الألعاب": ("games_enabled", True),
    "إيقاف الألعاب": ("games_enabled", False),
    "تشغيل الموسيقى": ("music_enabled", True),
    "إيقاف الموسيقى": ("music_enabled", False),
    "ايقاف الموسيقى": ("music_enabled", False),
    "ايقاف الألعاب": ("games_enabled", False),
    "تفعيل سب المكالمات": ("call_swear_monitor", True),
    "تعطيل سب المكالمات": ("call_swear_monitor", False),
    "تشغيل المراقب": ("owner_mention_monitor", True),
    "إيقاف المراقب": ("owner_mention_monitor", False),
    "ايقاف المراقب": ("owner_mention_monitor", False),
    # R75: ألعاب/فعاليات نايا بالقروب (اكتشف الأغنية، أكمل المثل، صح ولا خطأ …)
    "تفعيل العاب نايا": ("naya_games", True),
    "تفعيل ألعاب نايا": ("naya_games", True),
    "تشغيل العاب نايا": ("naya_games", True),
    "تشغيل ألعاب نايا": ("naya_games", True),
    "تفعيل فعاليات نايا": ("naya_games", True),
    "تشغيل فعاليات نايا": ("naya_games", True),
    "تعطيل العاب نايا": ("naya_games", False),
    "تعطيل ألعاب نايا": ("naya_games", False),
    "ايقاف العاب نايا": ("naya_games", False),
    "إيقاف ألعاب نايا": ("naya_games", False),
    "إيقاف العاب نايا": ("naya_games", False),
    "ايقاف ألعاب نايا": ("naya_games", False),
    "تعطيل فعاليات نايا": ("naya_games", False),
    "ايقاف فعاليات نايا": ("naya_games", False),
    "إيقاف فعاليات نايا": ("naya_games", False),
}
FEATURE_LABELS = {
    "anti_links": "منع الروابط",
    "protection_master": "الحماية الرئيسية",
    "id_enabled": "بطاقة الآيدي",
    "responses_enabled": "الردود",
    "group_replies": "الردود العامة",
    "whispers": "الهمس",
    "role_promotion": "رفع الرتب",
    "kick_commands": "أوامر الطرد",
    "who_added_me": "معرفة من أضافني",
    "self_kick": "اطردني",
    "games_enabled": "الألعاب",
    "music_enabled": "الموسيقى (التشغيل بالمكالمات)",
    "owner_mention_monitor": "مراقب مناداة المالك",
    "call_swear_monitor": "مراقبة السب بالمكالمات",
    "naya_games": "ألعاب نايا",
}
CONTENT_CONTROL_COMMANDS = {
    f"{action} {label}": (content_type, enabled)
    for action, enabled in (("قفل", True), ("فتح", False))
    for content_type, label in CONTENT_LOCK_TYPES
}
FEATURE_DEFAULTS = {
    "protection_master": True,
    "id_enabled": True,
    "responses_enabled": True,
    "group_replies": False,      # المرحلة 1: الردود العامة مقفلة (منع الإزعاج — قرار المالك)
    "whispers": True,
    "role_promotion": True,
    "kick_commands": True,
    "who_added_me": True,
    "self_kick": False,
    "games_enabled": True,
    "music_enabled": True,
    "anti_links": False,
    "owner_mention_monitor": True,
    "call_swear_monitor": False,
    "naya_games": True,
}


def _toggle_keyboard(chat_id: int, feature: str, enabled: bool, owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ مفعّل" if enabled else "تفعيل",
            callback_data=f"gctl:{chat_id}:{feature}:{owner_id}:1",
        ),
        InlineKeyboardButton(
            text="✅ معطّل" if not enabled else "تعطيل",
            callback_data=f"gctl:{chat_id}:{feature}:{owner_id}:0",
        ),
    ]])


async def is_feature_enabled(chat_id: int, feature: str, default: bool | None = None) -> bool:
    if default is None:
        default = FEATURE_DEFAULTS.get(feature, True)
    try:
        if feature == "anti_links":
            row = await one("SELECT anti_links FROM groups_cfg WHERE chat_id=?", (chat_id,))
        else:
            row = await one(
                "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature=?",
                (chat_id, feature),
            )
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error).lower():
            raise
        return bool(default)
    return bool(row[0]) if row else bool(default)


async def set_feature_enabled(chat_id: int, feature: str, enabled: bool, user_id: int | None = None):
    value = int(enabled)
    if feature == "call_swear_monitor":
        try:
            from zina.music import call_chat_guard

            call_chat_guard.invalidate(chat_id)
        except Exception:  # noqa: BLE001
            pass
    if feature == "anti_links":
        await execute("UPDATE groups_cfg SET anti_links=? WHERE chat_id=?", (value, chat_id))
        return
    if feature == "games_enabled" and not enabled:
        # Cancel only open sessions. Historical sessions, points, and member data stay intact.
        async with _connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                "UPDATE game_sessions SET status='cancelled' WHERE chat_id=? AND status='active'",
                (chat_id,),
            )
            await db.execute(
                "UPDATE ai_quiz_sessions SET status='cancelled',completed_at=? "
                "WHERE chat_id=? AND status IN ('generating','active')",
                (time.time(), chat_id),
            )
            await db.execute(
                "UPDATE xo_games SET status='cancelled' WHERE chat_id=? AND status IN ('waiting','active')",
                (chat_id,),
            )
            await db.execute(
                "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,?,?,?) "
                "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
                (chat_id, feature, value, user_id),
            )
            await db.commit()
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (chat_id, feature, value, user_id),
    )


async def _stop_naya_event(chat_id: int) -> str:
    """R75: «تعطيل العاب نايا» وفيه لعبة شغالة ← تنتهي."""
    try:
        from zina.social.events import core as events

        ev = events.running(chat_id)
        if ev is not None and events.cancel(chat_id):
            await events.edit(ev, "🛑 انلغت الفعالية (ألعاب نايا انعطلت).")
            return "\n🛑 وانتهت الفعالية اللي كانت شغالة."
    except Exception:
        logger.exception("naya games stop failed")
    return ""


async def _authorized(message: Message) -> bool:
    if message.chat.type == "private" or not message.from_user:
        await message.reply("إعدادات الميزات متاحة داخل المجموعة فقط.")
        return False
    if await power(message.bot, message.chat.id, message.from_user.id) < ROLE_POWER["مدير"]:
        await message.reply("تغيير إعدادات المجموعة متاح للمدير والرتب الأعلى.")
        return False
    return True


@router.message(F.text.in_(set(TEXT_CONTROLS) | {f".{command}" for command in TEXT_CONTROLS}))
async def group_control_command(message: Message):
    if not await _authorized(message):
        return
    command = message.text.strip().lstrip(".")
    feature, enabled = TEXT_CONTROLS[command]
    if feature == "anti_links":
        await execute(
            "INSERT OR IGNORE INTO groups_cfg(chat_id) VALUES(?)", (message.chat.id,)
        )
    await set_feature_enabled(message.chat.id, feature, enabled, message.from_user.id)
    extra = ""
    if feature == "call_swear_monitor":
        try:
            from zina.music.voice_guard import on_toggle
            note = on_toggle(message.chat.id, enabled)
            extra = f"\n{note}" if note else ""      # تحذير قصير بس لو فيه شي يمنعها تشتغل
        except Exception:
            logger.exception("voice guard toggle hook failed")
    if feature == "naya_games" and not enabled:
        extra += await _stop_naya_event(message.chat.id)
    # الأمر ينفّذ ويأكد بس: «✅ تم تفعيل سب المكالمات» — بدون شرح وبدون أزرار (طلب المالك)
    await message.reply(f"{'✅' if enabled else '⛔'} تم {html.escape(command)}{extra}")


@router.message(F.text.in_(set(CONTENT_CONTROL_COMMANDS) | {f".{command}" for command in CONTENT_CONTROL_COMMANDS}))
async def content_lock_command(message: Message):
    if not await _authorized(message):
        return
    content_type, enabled = CONTENT_CONTROL_COMMANDS[message.text.strip().lstrip(".")]
    await execute(
        "INSERT INTO content_locks(chat_id,content_type,enabled,updated_by) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,content_type) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, content_type, int(enabled), message.from_user.id),
    )
    invalidate_content_lock_cache(message.chat.id)
    state = "🔒 تم قفل" if enabled else "🔓 تم فتح"
    await message.reply(f"{state} <b>{dict(CONTENT_LOCK_TYPES)[content_type]}</b> لهذه المجموعة.")


@router.callback_query(F.data.startswith("gctl:"))
async def group_control_callback(query: CallbackQuery):
    if not query.message or query.message.chat.type == "private" or not query.from_user:
        await query.answer("لوحة إعدادات غير صالحة.", show_alert=True)
        return
    try:
        _, chat_text, feature, owner_text, enabled_text = (query.data or "").split(":", 4)
        chat_id, owner_id, enabled_int = int(chat_text), int(owner_text), int(enabled_text)
    except (ValueError, AttributeError):
        await query.answer("زر إعداد غير صالح.", show_alert=True)
        return
    if chat_id != query.message.chat.id or query.from_user.id != owner_id or feature not in FEATURE_LABELS or enabled_int not in (0, 1):
        await query.answer("هذا الزر لا يخصك أو لا يخص هذه المجموعة.", show_alert=True)
        return
    if await power(query.bot, chat_id, query.from_user.id) < ROLE_POWER["مدير"]:
        await query.answer("تغيير إعدادات المجموعة متاح للمدير والرتب الأعلى.", show_alert=True)
        return
    await set_feature_enabled(chat_id, feature, bool(enabled_int), query.from_user.id)
    await query.message.edit_reply_markup(
        reply_markup=_toggle_keyboard(chat_id, feature, bool(enabled_int), owner_id)
    )
    await query.answer("تم حفظ الإعداد." if enabled_int else "تم التعطيل مع حفظ بقية إعداداتك.")


@router.message(F.text.in_({".من ضافني", "من ضافني"}))
async def who_added_me(message: Message):
    if message.chat.type == "private" or not message.from_user:
        await message.reply("هذا الأمر متاح داخل المجموعة.")
        return
    if not await is_feature_enabled(message.chat.id, "who_added_me"):
        await message.reply("ميزة معرفة من أضافك متوقفة في هذه المجموعة.")
        return
    row = await one(
        "SELECT added_by FROM contact_additions WHERE chat_id=? AND added_user_id=?",
        (message.chat.id, message.from_user.id),
    )
    if not row:
        await message.reply("لا توجد لدينا معلومة مسجلة عن الشخص الذي أضافك.")
        return
    actor = await one(
        "SELECT display_name,username FROM user_group_directory WHERE chat_id=? AND user_id=?",
        (message.chat.id, row[0]),
    )
    from zina.member_names import member_link

    await message.reply(f"👥 الذي أضافك: <b>{member_link(row[0], actor[0] if actor else None)}</b>")


@router.message(F.text.in_({".اطردني", "اطردني"}))
async def self_kick_command(message: Message):
    if message.chat.type == "private" or not message.from_user:
        await message.reply("استخدم هذا الأمر داخل المجموعة التي تريد مغادرتها.")
        return
    if not await is_feature_enabled(message.chat.id, "self_kick"):
        await message.reply("ميزة «اطردني» معطلة في هذه المجموعة.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ نعم، أخرجني", callback_data=f"selfkick:{message.chat.id}:{message.from_user.id}"),
        InlineKeyboardButton(text="إلغاء", callback_data="selfkick:cancel"),
    ]])
    await message.reply("هل تريد أن يخرجك زينا من هذه المجموعة؟", reply_markup=keyboard)


@router.callback_query(F.data.startswith("selfkick:"))
async def self_kick_callback(query: CallbackQuery):
    if not query.message or not query.from_user:
        await query.answer("تعذر تحديد المجموعة.", show_alert=True)
        return
    if query.data == "selfkick:cancel":
        await query.message.edit_text("تم إلغاء طلب الخروج.")
        await query.answer()
        return
    try:
        _, chat_text, user_text = (query.data or "").split(":", 2)
        chat_id, user_id = int(chat_text), int(user_text)
    except ValueError:
        await query.answer("زر غير صالح.", show_alert=True)
        return
    if chat_id != query.message.chat.id or user_id != query.from_user.id:
        await query.answer("هذا الزر ليس لك.", show_alert=True)
        return
    if not await is_feature_enabled(chat_id, "self_kick"):
        await query.answer("الميزة متوقفة الآن.", show_alert=True)
        return
    try:
        await query.bot.ban_chat_member(chat_id, user_id)
        await query.bot.unban_chat_member(chat_id, user_id, only_if_banned=True)
        await query.message.edit_text("تم تنفيذ طلبك وإخراجك من المجموعة.")
        await query.answer()
    except TelegramAPIError:
        logger.info("Self-kick failed in chat %s for %s", chat_id, user_id, exc_info=True)
        await query.answer("تعذر إخراجك. قد يحتاج زينا صلاحية حظر الأعضاء.", show_alert=True)
