"""Build clickable member labels from the freshest names seen in any group.

طلب المالك: العضو ينذكر باسمه كرابط لحسابه (#اليوزر_نيم) — مش @يوزر ولا آيدي.
"""
import html

from zina.db import all_rows

FALLBACK_NAME = "عضو"


def member_label(display_name: str | None = None, *_ignored) -> str:
    """اسم العرض بس (بدون @يوزر ولا آيدي)."""
    name = " ".join((display_name or "").split())
    return name or FALLBACK_NAME


def member_link(user_id: int, display_name: str | None = None) -> str:
    """الاسم كرابط لحساب صاحبه (HTML)."""
    return f'<a href="tg://user?id={int(user_id)}">{html.escape(member_label(display_name))}</a>'


async def linked_member_names(user_ids: list[int] | tuple[int, ...]) -> dict[int, str]:
    ids = list(dict.fromkeys(int(user_id) for user_id in user_ids))
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = await all_rows(
        "SELECT user_id,username,display_name FROM user_group_directory "
        f"WHERE user_id IN ({placeholders}) ORDER BY updated_at DESC",
        tuple(ids),
    )
    labels: dict[int, str] = {}
    for user_id, _username, display_name in rows:
        if user_id not in labels and (display_name or "").strip():
            labels[user_id] = display_name
    return {user_id: member_link(user_id, labels.get(user_id)) for user_id in ids}
