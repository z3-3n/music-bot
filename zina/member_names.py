"""Build clickable member labels from the freshest names seen in any group."""
import html

from zina.db import all_rows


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
    labels = {}
    for user_id, username, display_name in rows:
        if user_id in labels:
            continue
        labels[user_id] = f"@{username}" if username else (display_name or f"عضو {user_id}")
    return {
        user_id: f'<a href="tg://user?id={user_id}">{html.escape(labels.get(user_id, f"عضو {user_id}"))}</a>'
        for user_id in ids
    }
