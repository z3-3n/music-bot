import html
import re

from zina.roles import get_role, ROLE_POWER


def markdown_to_html(source: str) -> str:
    """Convert a safe, deliberately small Markdown subset to Telegram HTML."""
    text = source or ""
    links = []

    def hold_link(match):
        label = match.group(1)
        url = match.group(2)
        if not re.match(r"^https?://", url, re.I):
            return match.group(0)
        token = f"ZEENALINKTOKEN{len(links)}"
        links.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>')
        return token

    # Extract links before escaping so ampersands are escaped exactly once in
    # the Telegram HTML attribute, and labels cannot inject HTML.
    text = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", hold_link, text)
    text = html.escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", text)
    text = re.sub(r"_(.+?)_", r"<i>\1</i>", text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    for index, link in enumerate(links):
        text = text.replace(f"ZEENALINKTOKEN{index}", link)
    return text


async def render_reply_template(bot, chat_id: int, user, answer: str, markdown: bool = False) -> str:
    """Expand reply placeholders for the user who triggered the reply."""
    if not user:
        return markdown_to_html(answer) if markdown else html.escape(answer)
    answer = markdown_to_html(answer) if markdown else html.escape(answer)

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
