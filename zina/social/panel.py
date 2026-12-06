"""لوحة نايا داخل لوحة إعدادات زينا (زر «🌸 نايا — زينا الاجتماعية»).

الأزرار كلها بنفس نظام لوحة زينا: zina:<صاحب اللوحة>:social...
فما أحد غير اللي فتح اللوحة يقدر يضغطها، والرجوع يرجع للوحة زينا.
"""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from zina.social import ai, config, control, service, settings

DENIED = "لوحة {name} لصاحب القروب والأساسي وما فوق."


def _cb(owner_id: int, action: str) -> str:
    return f"zina:{int(owner_id)}:{action}"


def main_button(owner_id: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=f"🌸 {config.name()} — زينا الاجتماعية", callback_data=_cb(owner_id, "social"))


def panel_text(group: settings.GroupSettings) -> str:
    name = config.name()
    state = "✅ مفعّلة" if group.enabled else "❌ معطّلة"
    return (
        f"🌸 <b>{name} — زينا الاجتماعية</b>\n"
        "شخصية ذكاء اصطناعي تحيي القروب بالسوالف والفعاليات، وتخلي الأعضاء يسولفون مع بعض.\n\n"
        f"• الحالة بهذا القروب: {state}\n"
        f"• حساب {name}: {service.status_line()}\n"
        f"• ذكاؤها: {ai.status_line()}\n"
        f"• مستوى النشاط: {group.level_label}\n\n"
        f"للكلام معها: ابدأ رسالتك بـ «{name}» أو رد على رسالتها.\n"
        "<i>قريباً: تفتح مواضيع لحالها، نبض القروب، مع أو ضد، فريق ضد فريق، من معنا؟، خمن المشهور، "
        "ملك الضحك، النجوم، التقارير، والذاكرة الدائمة.</i>"
    )


def panel_markup(group: settings.GroupSettings, owner_id: int) -> InlineKeyboardMarkup:
    name = config.name()
    toggle = (
        InlineKeyboardButton(text=f"✅ {name}: مفعّلة · اضغط للتعطيل", callback_data=_cb(owner_id, "social:off"))
        if group.enabled else
        InlineKeyboardButton(text=f"❌ {name}: معطّلة · اضغط للتفعيل", callback_data=_cb(owner_id, "social:on"))
    )
    levels = [
        InlineKeyboardButton(
            text=("✅ " if key == group.activity_level else "") + label,
            callback_data=_cb(owner_id, f"social:level:{key}"),
        )
        for key, label in config.ACTIVITY_LEVELS.items()
    ]
    return InlineKeyboardMarkup(inline_keyboard=[
        [toggle],
        [InlineKeyboardButton(text="📶 مستوى النشاط:", callback_data=_cb(owner_id, "social:level_info"))],
        levels,
        [InlineKeyboardButton(text="🔄 تحديث الحالة", callback_data=_cb(owner_id, "social"))],
        [InlineKeyboardButton(text="⬅️ رجوع للإعدادات", callback_data=_cb(owner_id, "refresh"))],
    ])


LEVEL_INFO = ("هادئ: مبادرات قليلة جداً · متوسط: مناسب لأغلب القروبات · نشيط: تفتح مواضيع أكثر "
              "(وتبقى تسكت لما الأعضاء يسولفون مع بعض).")


async def show(message, chat_id: int, owner_id: int, *, edit: bool) -> None:
    group = await settings.get(chat_id)
    text, markup = panel_text(group), panel_markup(group, owner_id)
    if edit:
        await message.edit_text(text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup)


async def handle_panel(query, action: str) -> None:
    """يستقبل أزرار zina:<owner>:social... (صاحب اللوحة متحقق منه قبل)."""
    chat_id = query.message.chat.id
    owner_id = query.from_user.id
    if not await control.can_control(query.bot, chat_id, owner_id):
        await query.answer(DENIED.format(name=config.name()), show_alert=True)
        return
    note = None
    if action == "social:on":
        note = await control.enable(query.bot, chat_id, owner_id)
    elif action == "social:off":
        note = await control.disable(chat_id, owner_id)
    elif action.startswith("social:level:"):
        level = action.rsplit(":", 1)[1]
        if level not in config.ACTIVITY_LEVELS:
            await query.answer("مستوى غير صالح.", show_alert=True)
            return
        await settings.set_level(chat_id, level, owner_id)
        note = f"تم: مستوى النشاط {config.ACTIVITY_LEVELS[level]}"
    elif action == "social:level_info":
        await query.answer(LEVEL_INFO, show_alert=True)
        return
    elif action != "social":
        await query.answer("إجراء غير معروف.", show_alert=True)
        return
    await show(query.message, chat_id, owner_id, edit=True)
    if note and action in ("social:on", "social:off"):
        await query.message.answer(note)
        await query.answer()
    else:
        await query.answer(note or None)
