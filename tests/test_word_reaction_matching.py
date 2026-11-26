import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import handlers


class WordReactionMatchingTests(unittest.TestCase):
    def test_keyword_matches_inside_a_long_sentence_even_when_saved_with_hash(self):
        selected = handlers._select_word_reaction(
            "اليوم الجو جميل جداً وبعدها سنخرج مع الأصدقاء",
            [("#الجو", "🔥")],
        )
        self.assertEqual(selected, "🔥")

    def test_matching_ignores_arabic_diacritics_and_punctuation(self):
        selected = handlers._select_word_reaction(
            "مَرْحَباً، يا أصدقاء!",
            [("مرحبا", "🌹")],
        )
        self.assertEqual(selected, "🌹")

    def test_explicit_keyword_reaction_takes_priority_over_default_bot_reaction(self):
        selected = handlers._select_word_reaction(
            "يا بوت، تعال هنا",
            [("بوت", "🔥")],
        )
        self.assertEqual(selected, "🔥")

    def test_exact_keyword_matches_when_it_is_the_entire_message(self):
        self.assertEqual(handlers._select_word_reaction("اسود", [("اسود", "🖤")]), "🖤")

    def test_general_reaction_is_fallback_and_specific_keyword_wins(self):
        rows = [("عام", "✨"), ("اسود", "🖤")]
        self.assertEqual(handlers._select_word_reaction("كلام عادي", rows), "✨")
        self.assertEqual(handlers._select_word_reaction("اسود", rows), "🖤")


class WordReactionHandlerTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def message(text, chat_id=-100789):
        return SimpleNamespace(
            text=text,
            caption=None,
            entities=[],
            caption_entities=[],
            message_id=51,
            chat=SimpleNamespace(id=chat_id, type="supergroup", title="مجموعة اختبار"),
            from_user=SimpleNamespace(id=71, is_bot=False, full_name="مدير المجموعة"),
            bot=SimpleNamespace(),
            reply=AsyncMock(),
            delete=AsyncMock(),
        )

    async def test_configured_keyword_reacts_when_it_appears_in_a_sentence(self):
        message = self.message("اليوم الجو لطيف جداً في صنعاء")
        with (
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(return_value=None)),
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[("#الجو", "🔥")])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()) as apply_reaction,
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "all_rows", new=AsyncMock(return_value=[])),
        ):
            await handlers.text_handler(message)
        apply_reaction.assert_awaited_once_with(message.bot, -100789, 51, "🔥")

    async def test_exact_keyword_reaction_is_attempted_even_when_saved_reply_matches(self):
        message = self.message("اسود")
        with (
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(
                handlers,
                "one",
                new=AsyncMock(side_effect=[None, None, ("هذا رد الكلمة", "text", None, "")]),
            ),
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[("اسود", "🔥")])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()) as apply_reaction,
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "_send_filter_response", new=AsyncMock()) as send_reply,
        ):
            await handlers.text_handler(message)
        apply_reaction.assert_awaited_once_with(message.bot, -100789, 51, "🔥")
        send_reply.assert_awaited_once()

    async def test_setup_command_accepts_and_normalizes_leading_hash(self):
        message = self.message(".ضع تفاعل #الجو")
        key = (message.chat.id, message.from_user.id)
        with (
            patch.dict(handlers.pending_word_reaction, {}, clear=True),
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(return_value=None)),
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()),
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "_can_manage_word_reactions", new=AsyncMock(return_value=True)),
        ):
            await handlers.text_handler(message)
            self.assertEqual(handlers.pending_word_reaction[key][0], "الجو")
        message.reply.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
