"""Optional Telegram custom-emoji rendering with Unicode fallback."""
import html
import os
import re

CUSTOM_EMOJI_IDS = tuple(
    value.strip()
    for value in os.getenv("CUSTOM_EMOJI_IDS", "").split(",")
    if value.strip().isdigit()
)


def custom_emoji(fallback: str = "✨", slot: int = 0) -> str:
    """Render one configured custom emoji, or its ordinary Unicode fallback."""
    if not CUSTOM_EMOJI_IDS:
        return fallback
    emoji_id = CUSTOM_EMOJI_IDS[slot % len(CUSTOM_EMOJI_IDS)]
    # Telegram requires a single emoji character inside the custom-emoji tag.
    # Callers use known single-emoji fallbacks; this guard avoids malformed markup.
    if not re.fullmatch(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+", fallback):
        fallback = "✨"
    return f'<tg-emoji emoji-id="{html.escape(emoji_id, quote=True)}">{fallback}</tg-emoji>'
