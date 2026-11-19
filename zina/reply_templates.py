import html

from zina.roles import get_role, ROLE_POWER


async def render_reply_template(bot, chat_id: int, user, answer: str) -> str:
    """Expand ZEENA reply placeholders for the user who triggered the reply."""
    if not user:
        return html.escape(answer)

    full_name = user.full_name or user.first_name or str(user.id)
    username = f"@{user.username}" if user.username else "لا يوجد"
    clickable_name = (
        f'<a href="tg://user?id={user.id}">{html.escape(full_name)}</a>'
    )

    role = await get_role(chat_id, user.id)
    title = ""
    try:
        member = await bot.get_chat_member(chat_id, user.id)
        title = getattr(member, "custom_title", None) or ""
        if role:
            role_label = role
        elif member.status == "creator":
            role_label = "مالك المجموعة"
        elif member.status == "administrator":
            role_label = "مدير"
        else:
            role_label = "عضو"
    except Exception:
        role_label = role or "عضو"

    values = {
        "#الاسم": html.escape(full_name),
        "#اليوزر_نيم": clickable_name,
        "#اليوزر": html.escape(username),
        "#الايدي": str(user.id),
        "#الرتبة": html.escape(role_label),
        "#اللقب": html.escape(title or "لا يوجد"),
    }
    rendered = answer
    for marker, value in values.items():
        rendered = rendered.replace(marker, value)
    return rendered
