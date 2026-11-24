import html
import logging
import re

from aiogram.exceptions import TelegramAPIError

from zina.db import one
from zina.roles import get_role

logger = logging.getLogger(__name__)


def markdown_to_html(source: str) -> str:
    """Convert a safe, deliberately small Markdown subset to Telegram HTML."""
    text = (source or "").replace(r"\_", "_")
    links = []

    def hold_link(match):
        label = match.group(1)
        url = match.group(2)
        if not re.match(r"^https?://", url, re.IGNORECASE):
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
    """Expand profile and group-stat placeholders for the user who triggered the reply."""
    if not user:
        return markdown_to_html(answer) if markdown else html.escape(answer or "")

    answer = (answer or "").replace(r"\_", "_")
    rendered = markdown_to_html(answer) if markdown else html.escape(answer)
    markers = (
        "#اليوزر_نيم", "#الرتبه", "#الرتبة", "#الاسم", "#اليوزر", "#الايدي",
        "#اللقب", "#الرسائل", "#التعديل", "#النقاط", "#الصور", "#التفاعل",
        "#البايو", "#الجهات", "#التعليقات",
    )
    needed = {marker for marker in markers if marker in rendered}
    if not needed:
        return rendered

    full_name = user.full_name or user.first_name or str(user.id)
    username = f"@{user.username}" if user.username else "لا يوجد"
    clickable_name = f'<a href="tg://user?id={user.id}">{html.escape(full_name)}</a>'
    group_chat = chat_id < 0

    role_label = "عضو"
    title = "لا يوجد"
    if group_chat and needed.intersection({"#الرتبه", "#الرتبة", "#اللقب"}):
        role = await get_role(chat_id, user.id)
        try:
            member = await bot.get_chat_member(chat_id, user.id)
            title = getattr(member, "custom_title", None) or title
            if member.status == "creator":
                role_label = "مالك المجموعة"
            elif role:
                role_label = role
            elif member.status == "administrator":
                role_label = "مدير"
            else:
                role_label = role or "عضو"
        except TelegramAPIError:
            role_label = role or "عضو"

    messages = photos = comments = 0
    stat_markers = {"#الرسائل", "#الصور", "#التعليقات", "#التفاعل"}
    if group_chat and needed.intersection(stat_markers):
        stats = await one(
            "SELECT messages,photos,comments FROM stats WHERE chat_id=? AND user_id=?",
            (chat_id, user.id),
        )
        messages, photos, comments = stats or (0, 0, 0)
    total_messages = 0
    if group_chat and "#التفاعل" in needed:
        total = await one("SELECT COALESCE(SUM(messages),0) FROM stats WHERE chat_id=?", (chat_id,))
        total_messages = total[0] if total else 0
    interaction = f"{(messages * 100 / total_messages):.1f}%" if total_messages else "0%"

    points = None
    if group_chat and "#النقاط" in needed:
        points = await one("SELECT points FROM points WHERE chat_id=? AND user_id=?", (chat_id, user.id))
    edits = None
    if group_chat and "#التعديل" in needed:
        edits = await one("SELECT COUNT(*) FROM audit WHERE chat_id=? AND actor=?", (chat_id, user.id))
    contacts = None
    if group_chat and "#الجهات" in needed:
        contacts = await one("SELECT COUNT(*) FROM contact_additions WHERE chat_id=? AND added_by=?", (chat_id, user.id))

    bio = "غير متوفرة"
    if "#البايو" in needed:
        try:
            profile = await bot.get_chat(user.id)
            bio = getattr(profile, "bio", None) or bio
        except TelegramAPIError:
            logger.debug("Could not fetch profile bio for %s", user.id, exc_info=True)

    values = {
        "#اليوزر_نيم": clickable_name,
        "#الرتبه": html.escape(role_label),
        "#الرتبة": html.escape(role_label),
        "#الاسم": html.escape(full_name),
        "#اليوزر": html.escape(username),
        "#الايدي": str(user.id),
        "#اللقب": html.escape(title),
        "#الرسائل": str(messages),
        "#التعديل": str(edits[0] if edits else 0),
        "#النقاط": str(points[0] if points else 0),
        "#الصور": str(photos),
        "#التفاعل": interaction,
        "#البايو": html.escape(bio),
        "#الجهات": str(contacts[0] if contacts else 0),
        "#التعليقات": str(comments),
    }
    for marker, value in values.items():
        rendered = rendered.replace(marker, value)
    return rendered
