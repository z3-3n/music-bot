"""لوحة نايا داخل لوحة إعدادات زينا (زر «🌸 نايا — زينا الاجتماعية»).

الأزرار كلها بنفس نظام لوحة زينا: zina:<صاحب اللوحة>:social...
فما أحد غير اللي فتح اللوحة يقدر يضغطها، والرجوع يرجع للوحة زينا.
"""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from zina.social import ai, config, control, group_memory, initiative, service, settings

DENIED = "لوحة {name} لصاحب القروب والأساسي وما فوق."


def _cb(owner_id: int, action: str) -> str:
    return f"zina:{int(owner_id)}:{action}"


def main_button(owner_id: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=f"🌸 {config.name()} — زينا الاجتماعية", callback_data=_cb(owner_id, "social"))


def panel_text(group: settings.GroupSettings, extra: str = "") -> str:
    name = config.name()
    state = "✅ مفعّلة" if group.enabled else "❌ معطّلة"
    return (
        f"🌸 <b>{name} — زينا الاجتماعية</b>\n"
        "شخصية ذكاء اصطناعي تحيي القروب بالسوالف والفعاليات، وتخلي الأعضاء يسولفون مع بعض.\n\n"
        f"• الحالة بهذا القروب: {state}\n"
        f"• حساب {name}: {service.status_line()}\n"
        f"• ذكاؤها: {ai.status_line()}\n"
        f"• مستوى النشاط: {group.level_label}\n"
        + (f"{extra}\n" if extra else "")
        + "\n"
        f"للكلام معها: ابدأ رسالتك بـ «{name}» أو رد على رسالتها.\n"
        "<i>قريباً: نبض القروب، مع أو ضد، فريق ضد فريق، من معنا؟، خمن المشهور، "
        "ملك الضحك، النجوم، والتقارير.</i>"
    )


def panel_markup(group: settings.GroupSettings, owner_id: int, *, confirm_wipe: bool = False) -> InlineKeyboardMarkup:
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
    initiatives = (
        InlineKeyboardButton(text="✅ تفتح سوالف لحالها · اضغط للإيقاف", callback_data=_cb(owner_id, "social:init:off"))
        if group.initiatives else
        InlineKeyboardButton(text="❌ تفتح سوالف لحالها · اضغط للتشغيل", callback_data=_cb(owner_id, "social:init:on"))
    )
    memory = (
        InlineKeyboardButton(text="✅ الذاكرة: تتذكر · اضغط للإيقاف", callback_data=_cb(owner_id, "social:mem:off"))
        if group.memory else
        InlineKeyboardButton(text="❌ الذاكرة: موقفة · اضغط للتشغيل", callback_data=_cb(owner_id, "social:mem:on"))
    )
    if confirm_wipe:
        memory_rows = [
            [InlineKeyboardButton(text="⚠️ أكيد تمسح كل ذاكرتها عن القروب؟", callback_data=_cb(owner_id, "social:mem:ask"))],
            [InlineKeyboardButton(text="🧹 ايوه امسح", callback_data=_cb(owner_id, "social:mem:wipe")),
             InlineKeyboardButton(text="↩️ لا", callback_data=_cb(owner_id, "social"))],
        ]
    else:
        memory_rows = [[InlineKeyboardButton(text="🧠 وش تتذكر", callback_data=_cb(owner_id, "social:mem:show")),
                        InlineKeyboardButton(text="🧹 مسح الذاكرة", callback_data=_cb(owner_id, "social:mem:ask"))]]
    return InlineKeyboardMarkup(inline_keyboard=[
        [toggle],
        [InlineKeyboardButton(text="📶 مستوى النشاط:", callback_data=_cb(owner_id, "social:level_info"))],
        levels,
        [initiatives],
        [memory],
        *memory_rows,
        [InlineKeyboardButton(text="🔄 تحديث الحالة", callback_data=_cb(owner_id, "social"))],
        [InlineKeyboardButton(text="⬅️ رجوع للإعدادات", callback_data=_cb(owner_id, "refresh"))],
    ])


LEVEL_INFO = ("لما يهدأ القروب تفتح سالفة: هادئ 3 باليوم (بعد ساعة هدوء) · متوسط 6 (بعد 40 دقيقة) · "
              "نشيط 10 (بعد 25 دقيقة). بس بأوقات نشاط القروب، وتسكت لما الأعضاء يسولفون مع بعض، "
              "ولو ما أحد رد عليها تتراجع.")


async def memory_line(chat_id: int, group: settings.GroupSettings) -> str:
    if not group.memory:
        return "• الذاكرة: ❌ موقفة (ما تجمع ولا تتذكر شي)"
    await group_memory.get(chat_id)
    return f"• الذاكرة: ✅ ({group_memory.status_text(chat_id)})"


async def show(message, chat_id: int, owner_id: int, *, edit: bool, confirm_wipe: bool = False) -> None:
    group = await settings.get(chat_id)
    extras = []
    for maker in (initiative.status_line, memory_line):
        try:
            extras.append(await maker(chat_id, group))
        except Exception:  # noqa: BLE001
            pass
    text = panel_text(group, "\n".join(extras))
    markup = panel_markup(group, owner_id, confirm_wipe=confirm_wipe)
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
    elif action in ("social:init:on", "social:init:off"):
        on = action.endswith(":on")
        await settings.set_initiatives(chat_id, on, owner_id)
        note = "تم: بتفتح سوالف لحالها لما يهدأ القروب" if on else "تم: ما بتفتح سوالف لحالها (بس ترد لما أحد يكلمها)"
    elif action in ("social:mem:on", "social:mem:off"):
        on = action.endswith(":on")
        await settings.set_memory(chat_id, on, owner_id)
        if not on:
            group_memory.drop_pending(chat_id)
        note = ("تم: بتتذكر سوالف القروب" if on else
                "تم: وقفت الذاكرة — ما بتجمع ولا تستخدم شي (اللي محفوظ تمسحه بزر «🧹 مسح الذاكرة»)")
    elif action == "social:mem:ask":
        await show(query.message, chat_id, owner_id, edit=True, confirm_wipe=True)
        await query.answer()
        return
    elif action == "social:mem:wipe":
        from zina.social.commands import wipe_memory

        await wipe_memory(chat_id)
        note = "🧹 تم مسح ذاكرتها عن القروب"
    elif action == "social:mem:show":
        from zina.social.commands import memory_report

        await query.message.answer(await memory_report(chat_id))
        await query.answer()
        return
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
