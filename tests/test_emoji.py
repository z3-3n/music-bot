import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import emoji, rank_commands


class CustomEmojiTests(unittest.IsolatedAsyncioTestCase):
    def test_uses_unicode_when_no_custom_emoji_ids_are_configured(self):
        with patch.object(emoji, "CUSTOM_EMOJI_IDS", ()):
            self.assertEqual(emoji.custom_emoji("🌟"), "🌟")

    def test_renders_a_configured_custom_emoji_tag(self):
        with patch.object(emoji, "CUSTOM_EMOJI_IDS", ("5368324170671202286", "2")):
            self.assertEqual(
                emoji.custom_emoji("🌟", 1),
                '<tg-emoji emoji-id="2">🌟</tg-emoji>',
            )

    async def test_custom_emoji_id_command_reads_replied_message_entities(self):
        entity = SimpleNamespace(type="custom_emoji", custom_emoji_id="5368324170671202286")
        message = SimpleNamespace(
            reply_to_message=SimpleNamespace(entities=[entity], caption_entities=[]),
            reply=AsyncMock(),
        )
        await rank_commands.custom_emoji_id_command(message)
        message.reply.assert_awaited_once()
        self.assertIn("5368324170671202286", message.reply.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
