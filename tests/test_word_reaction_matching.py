import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SetMessageReaction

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
        self.assertEqual(handlers._select_word_reaction("يا بوت", []), "❤️")
        self.assertIsNone(handlers._select_word_reaction("هذا البوت في المجموعة", []))

    def test_ordinary_messages_do_not_get_a_default_reaction(self):
        self.assertIsNone(handlers._select_word_reaction("كلام عادي بدون كلمة مفعلة", []))

    def test_requested_builtin_triggers_work_in_sentences_and_alone(self):
        expected = {
            "بوت": "❤️", "زينا": "❤️", "اسود": "❤️‍🔥", "أسود": "❤️‍🔥",
            "المطور": "❤️‍🔥", "ههههه": "🤣", "وو": "🤣", "هه": "🤣", "متت": "🤣",
        }
        self.assertEqual(dict(handlers.DEFAULT_WORD_REACTIONS), expected)
        for keyword, emoji in expected.items():
            with self.subTest(keyword=keyword):
                self.assertEqual(handlers._select_word_reaction(keyword, handlers.DEFAULT_WORD_REACTIONS), emoji)
                self.assertEqual(
                    handlers._select_word_reaction(f"هذه جملة فيها {keyword} تماماً", handlers.DEFAULT_WORD_REACTIONS),
                    emoji,
                )

    def test_exact_keyword_matches_when_it_is_the_entire_message(self):
        self.assertEqual(handlers._select_word_reaction("اسود", [("اسود", "🖤")]), "🖤")

    def test_legacy_global_reaction_rules_are_ignored_but_specific_keywords_still_work(self):
        rows = [("عام", "❤️"), ("للجميع", "❤️"), ("كل الرسائل", "❤️"), ("اسود", "🖤")]
        self.assertIsNone(handlers._select_word_reaction("كلام عادي", rows))
        self.assertEqual(handlers._select_word_reaction("اسود", rows), "🖤")


class WordReactionApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_reaction_uses_first_allowed_group_emoji_when_preference_is_unavailable(self):
        bot = SimpleNamespace(
            get_chat=AsyncMock(return_value=SimpleNamespace(available_reactions=[
                SimpleNamespace(emoji="❤️"), SimpleNamespace(emoji="🔥"),
            ])),
            set_message_reaction=AsyncMock(),
        )
        with (
            patch.dict(handlers._available_reaction_cache, {}, clear=True),
            patch.dict(handlers._invalid_reaction_cache, {}, clear=True),
        ):
            await handlers._apply_message_reaction(bot, -100789, 51, "🖤")
        bot.set_message_reaction.assert_awaited_once_with(
            chat_id=-100789,
            message_id=51,
            reaction=[{"type": "emoji", "emoji": "❤️"}],
        )

    async def test_reaction_invalid_is_cached_and_fallback_is_attempted_once(self):
        invalid = TelegramBadRequest(
            method=SetMessageReaction(chat_id=-100789, message_id=51),
            message="REACTION_INVALID",
        )
        bot = SimpleNamespace(
            get_chat=AsyncMock(return_value=SimpleNamespace(available_reactions=None)),
            set_message_reaction=AsyncMock(side_effect=[invalid, None, None]),
        )
        with (
            patch.dict(handlers._available_reaction_cache, {}, clear=True),
            patch.dict(handlers._invalid_reaction_cache, {}, clear=True),
        ):
            await handlers._apply_message_reaction(bot, -100789, 51, "🖤")
            await handlers._apply_message_reaction(bot, -100789, 52, "🖤")
        self.assertEqual(bot.set_message_reaction.await_count, 3)
        calls = bot.set_message_reaction.await_args_list
        self.assertEqual(calls[0].kwargs["reaction"][0]["emoji"], "🖤")
        self.assertEqual(calls[1].kwargs["reaction"][0]["emoji"], "❤️")
        self.assertEqual(calls[2].kwargs["reaction"][0]["emoji"], "❤️")
        bot.get_chat.assert_awaited_once_with(-100789)

    async def test_reaction_is_skipped_when_group_disables_all_reactions(self):
        bot = SimpleNamespace(
            get_chat=AsyncMock(return_value=SimpleNamespace(available_reactions=[])),
            set_message_reaction=AsyncMock(),
        )
        with patch.dict(handlers._available_reaction_cache, {}, clear=True):
            await handlers._apply_message_reaction(bot, -100789, 51, "🖤")
        bot.set_message_reaction.assert_not_awaited()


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

    async def test_antiflood_does_not_delete_a_valid_saved_reply_trigger(self):
        message = self.message("hello")
        now = handlers.time.monotonic()
        flood_state = {(message.chat.id, message.from_user.id): handlers.deque([now - 1] * 5, maxlen=8)}
        with (
            patch.object(handlers, "flood", flood_state),
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(
                handlers,
                "one",
                new=AsyncMock(side_effect=[
                    (1, 0), None, (1,), None,
                    ("saved answer", "text", None, ""),
                ]),
            ),
            patch.object(handlers, "has_bot_role", new=AsyncMock(return_value=False)),
            patch.object(handlers, "can_manage_group", new=AsyncMock(return_value=False)),
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()),
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "_send_filter_response", new=AsyncMock()) as send_reply,
            patch.object(handlers, "notify_group_event", new=AsyncMock()) as notify,
        ):
            await handlers.text_handler(message)
        message.delete.assert_not_awaited()
        send_reply.assert_awaited_once()
        notify.assert_not_awaited()

    async def test_antiflood_does_not_punish_telegram_administrators(self):
        message = self.message("ordinary message")
        now = handlers.time.monotonic()
        flood_state = {(message.chat.id, message.from_user.id): handlers.deque([now - 1] * 5, maxlen=8)}
        with (
            patch.object(handlers, "flood", flood_state),
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(side_effect=[(1, 0), None, None, None])),
            patch.object(handlers, "protection_is_enabled", new=AsyncMock(return_value=True)),
            patch.object(handlers, "has_bot_role", new=AsyncMock(return_value=False)),
            patch.object(handlers, "can_manage_group", new=AsyncMock(return_value=True)),
            patch.object(handlers, "_is_saved_reply_trigger", new=AsyncMock()) as saved_reply_check,
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()),
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "is_feature_enabled", new=AsyncMock(return_value=True)),
            patch.object(handlers, "all_rows", new=AsyncMock(return_value=[])),
            patch.object(handlers, "apply_protection_punishment", new=AsyncMock()) as punish,
            patch.object(handlers, "notify_group_event", new=AsyncMock()) as notify,
            patch("zina.extra.answer_general_ai", new=AsyncMock()),
        ):
            await handlers.text_handler(message)
        message.delete.assert_not_awaited()
        punish.assert_not_awaited()
        notify.assert_not_awaited()
        saved_reply_check.assert_not_awaited()

    async def test_saved_reply_probe_uses_exact_markdown_matching_first(self):
        with (
            patch.object(handlers, "one", new=AsyncMock(return_value=("answer",))) as one,
            patch.object(handlers, "all_rows", new=AsyncMock()) as all_rows,
        ):
            self.assertTrue(await handlers._is_saved_reply_trigger(-100789, "  مرحباً  "))
        self.assertEqual(
            one.await_args.args,
            (
                "SELECT 1 FROM markdown_replies WHERE chat_id=? AND keyword=?",
                (-100789, "مرحباً".casefold()),
            ),
        )
        all_rows.assert_not_awaited()

    async def test_saved_reply_probe_keeps_filter_exact_and_special_substring_paths_separate(self):
        with (
            patch.object(handlers, "one", new=AsyncMock(side_effect=[None, ("answer",)])) as one,
            patch.object(handlers, "all_rows", new=AsyncMock()) as all_rows,
        ):
            self.assertTrue(await handlers._is_saved_reply_trigger(-100789, "Keyword"))
        self.assertEqual(one.await_args_list[1].args[1], (-100789, "keyword"))
        all_rows.assert_not_awaited()

        with (
            patch.object(handlers, "one", new=AsyncMock(return_value=None)),
            patch.object(handlers, "all_rows", new=AsyncMock(return_value=[("inside",)])) as all_rows,
        ):
            self.assertTrue(await handlers._is_saved_reply_trigger(-100789, "a sentence inside here"))
        all_rows.assert_awaited_once_with(
            "SELECT keyword FROM special_replies WHERE chat_id IN (?,0)", (-100789,)
        )

    async def test_ordinary_group_message_does_not_receive_a_default_reaction(self):
        message = self.message("رسالة عادية لا تحتوي كلمة تفاعل")
        with (
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(return_value=None)),
            patch.object(handlers, "protection_is_enabled", new=AsyncMock(return_value=False)),
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()) as apply_reaction,
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "is_feature_enabled", new=AsyncMock(return_value=False)),
            patch.object(handlers, "all_rows", new=AsyncMock(return_value=[])),
            patch("zina.extra.answer_general_ai", new=AsyncMock()) as general_ai,
        ):
            await handlers.text_handler(message)
        apply_reaction.assert_not_awaited()
        general_ai.assert_not_awaited()

    async def test_saved_markdown_replies_work_when_group_ai_replies_are_off(self):
        message = self.message("ترحيب")

        async def lookup(sql, params=()):
            if "SELECT answer FROM markdown_replies" in sql:
                return ("**أهلاً**",)
            return None

        async def feature_enabled(_chat_id, feature):
            return feature == "responses_enabled"

        with (
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(side_effect=lookup)),
            patch.object(handlers, "protection_is_enabled", new=AsyncMock(return_value=False)),
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()),
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "is_feature_enabled", new=AsyncMock(side_effect=feature_enabled)),
            patch.object(handlers, "render_reply_template", new=AsyncMock(return_value="<b>أهلاً</b>")) as render,
            patch.object(handlers, "all_rows", new=AsyncMock(return_value=[])),
            patch("zina.extra.answer_general_ai", new=AsyncMock()) as general_ai,
        ):
            await handlers.text_handler(message)
        render.assert_awaited_once_with(message.bot, message.chat.id, message.from_user, "**أهلاً**", markdown=True)
        message.reply.assert_awaited_once_with("<b>أهلاً</b>")
        general_ai.assert_not_awaited()

    async def test_middleware_reacts_to_a_keyword_sent_alone(self):
        message = self.message("اسود")
        next_handler = AsyncMock(return_value="handled")
        with (
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[("اسود", "🔥")])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()) as apply_reaction,
        ):
            result = await handlers.WordReactionMiddleware()(next_handler, message, {})
        self.assertEqual(result, "handled")
        apply_reaction.assert_awaited_once_with(message.bot, -100789, 51, "🔥")
        next_handler.assert_awaited_once_with(message, {})

    async def test_middleware_reacts_even_if_an_earlier_router_will_handle_the_message(self):
        message = self.message("اليوم الجو لطيف جداً")
        next_handler = AsyncMock(return_value="handled")
        with (
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[("#الجو", "🔥")])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()) as apply_reaction,
        ):
            await handlers.WordReactionMiddleware()(next_handler, message, {})
        apply_reaction.assert_awaited_once_with(message.bot, -100789, 51, "🔥")

    async def test_middleware_does_not_react_to_incoming_photos_without_text(self):
        message = self.message("")
        message.photo = [SimpleNamespace(file_id="member-photo")]
        next_handler = AsyncMock(return_value="handled")
        with (
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock()) as load_rows,
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()) as apply_reaction,
        ):
            await handlers.WordReactionMiddleware()(next_handler, message, {})
        load_rows.assert_not_awaited()
        apply_reaction.assert_not_awaited()

    async def test_exact_keyword_saved_reply_still_runs_in_core_handler(self):
        message = self.message("اسود")
        with (
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(
                handlers,
                "one",
                new=AsyncMock(side_effect=[None, None, ("هذا رد الكلمة", "text", None, "")]),
            ),
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "_send_filter_response", new=AsyncMock()) as send_reply,
        ):
            await handlers.text_handler(message)
        send_reply.assert_awaited_once()

    async def test_setup_commands_accept_hash_with_plain_and_general_forms(self):
        with (
            patch.dict(handlers.pending_word_reaction, {}, clear=True),
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(return_value=None)),
            patch.object(handlers, "all_rows", new=AsyncMock(return_value=[])),
            patch.object(handlers, "_word_reactions_for_chat", new=AsyncMock(return_value=[])),
            patch.object(handlers, "_apply_message_reaction", new=AsyncMock()),
            patch.object(handlers, "record_message_activity", new=AsyncMock()),
            patch.object(handlers, "_can_manage_word_reactions", new=AsyncMock(return_value=True)),
        ):
            for command in (".ضع تفاعل #الجو", ".ضع تفاعل عام #الجو"):
                message = self.message(command)
                key = (message.chat.id, message.from_user.id)
                await handlers.text_handler(message)
                self.assertEqual(handlers.pending_word_reaction[key][0], "الجو")
                message.reply.assert_awaited_once()
                handlers.pending_word_reaction.pop(key, None)


if __name__ == "__main__":
    unittest.main()
