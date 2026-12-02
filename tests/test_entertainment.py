import time
import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.types import Chat, Message, User

from zina.command_locks import (
    BUILTIN_ALIASES,
    KNOWN_COMMANDS,
    CommandLockMiddleware,
    CommandTextMiddleware,
    invalidate_command_lock_cache,
    normalize_command,
    strip_zeena_command_prefix,
)
from zina.games import GAME_ALIASES, GAME_PACK, SAFE_ENTERTAINMENT
from zina.media_commands import FUN_RANKS
from zina.owner_commands import (
    COMMAND_LIST_ALIASES,
    COMMAND_MENU_ACTIONS,
    COMMAND_MENU_SECTIONS,
    command_menu_keyboard,
)


class EntertainmentCatalogTests(unittest.TestCase):
    def test_fun_rank_catalog_contains_all_requested_categories(self):
        expected = {
            "دين", "عامة", "المختلف", "أمثلة", "العكس", "حزورة", "معاني",
            "بات", "خمن", "الأسرع", "إيموجي", "أسئلة", "اسألني", "لغز",
            "روليت", "رياضيات", "إنجليزي", "كت تويت", "حروف", "أحكام",
            "عقاب", "زووم", "كتابة", "كلمات", "ترتيب", "عواصم", "تفكيك", "أعلام",
        }
        self.assertTrue(expected.issubset(set(FUN_RANKS)))

    def test_all_game_commands_are_recognized_without_dot(self):
        commands = {
            "دين", "عامة", "المختلف", "أمثلة", "العكس", "حزورة", "معاني",
            "بات", "خمن", "الأسرع", "إيموجي", "أسئلة", "اسألني", "لغز",
            "رياضيات", "إنجليزي", "حروف", "كتابة", "كلمات", "ترتيب",
            "عواصم", "تفكيك", "أعلام",
        }
        self.assertTrue(commands.issubset(set(KNOWN_COMMANDS)))

    def test_aliases_route_to_the_intended_entertainment_commands(self):
        self.assertEqual(GAME_ALIASES["بات"], "الأسرع")
        self.assertEqual(GAME_ALIASES["حزورة"], "لغز")
        self.assertEqual(GAME_ALIASES["خمن"], "إيموجي")
        self.assertEqual(GAME_ALIASES["معاني"], "إنجليزي")
        self.assertEqual(BUILTIN_ALIASES["كت"], "كت تويت")
        self.assertEqual(normalize_command(".كت تويت"), "كت تويت")

    def test_command_list_and_custom_alias_commands_are_recognized(self):
        self.assertIn("الأوامر", KNOWN_COMMANDS)
        self.assertIn("الاوامر", KNOWN_COMMANDS)
        self.assertIn("اوامر", KNOWN_COMMANDS)
        self.assertIn("الأوامر المضافة", KNOWN_COMMANDS)
        self.assertIn("الاوامر المضافة", KNOWN_COMMANDS)
        self.assertTrue({"الأوامر", "الاوامر", "اوامر"}.issubset(COMMAND_LIST_ALIASES))
        self.assertIn("اضف امر", KNOWN_COMMANDS)
        self.assertIn("حذف امر", KNOWN_COMMANDS)

    def test_general_reaction_and_alias_commands_keep_their_arguments(self):
        import asyncio

        async def check_commands():
            from zina.command_locks import CommandTextMiddleware

            bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
            dispatch = AsyncMock(side_effect=lambda event, _data: event.text)
            try:
                with patch("zina.command_locks.record_group_message", new=AsyncMock()):
                    for text, expected in (
                        ("ضع تفاعل عام #الكلمة", ".ضع تفاعل عام #الكلمة"),
                        ("اضف امر عام", ".اضف امر عام"),
                        ("حذف امر اختصار", ".حذف امر اختصار"),
                    ):
                        message = Message(
                            message_id=1,
                            date=datetime.now(UTC),
                            chat=Chat(id=-100123, type="supergroup"),
                            from_user=User(id=55, is_bot=False, first_name="Owner"),
                            text=text,
                        ).as_(bot)
                        self.assertEqual(await CommandTextMiddleware()(dispatch, message, {}), expected)
            finally:
                await bot.session.close()

        asyncio.run(check_commands())

    def test_bot_name_prefix_is_removed_only_for_recognized_commands(self):
        self.assertEqual(strip_zeena_command_prefix("زينا ضع تفاعل اسود"), "ضع تفاعل اسود")
        self.assertEqual(strip_zeena_command_prefix("يا زينا، حظر @p5_9p"), "حظر @p5_9p")
        self.assertEqual(strip_zeena_command_prefix("زينا اا"), "اا")
        self.assertIsNone(strip_zeena_command_prefix("زينا كيف حالك"))

    def test_command_menu_has_nineteen_paginated_categories(self):
        self.assertEqual(len(COMMAND_MENU_SECTIONS), 20)
        default_callbacks = {
            button.callback_data
            for row in command_menu_keyboard().inline_keyboard
            for button in row
        }
        self.assertNotIn("cmdmenu:0:section:developers", default_callbacks)
        callbacks = set()
        for page in range(4):
            keyboard = command_menu_keyboard(include_developer=True, page=page)
            callbacks.update(
                button.callback_data
                for row in keyboard.inline_keyboard
                for button in row
            )
        self.assertEqual(
            {f"cmdmenu:0:section:{key}" for key in COMMAND_MENU_SECTIONS}
            | {"cmdmenu:0:panel", "cmdmenu:0:page:0", "cmdmenu:0:page:1", "cmdmenu:0:page:2", "cmdmenu:0:page:3"},
            callbacks,
        )
        self.assertIn("رفع استثناء", COMMAND_MENU_SECTIONS["ranks"][1])
        self.assertIn("/settings", COMMAND_MENU_SECTIONS["group_settings"][1])
        self.assertIn("ليس دليلاً للأوامر", COMMAND_MENU_SECTIONS["group_settings"][1])
        self.assertIn("/panel", COMMAND_MENU_SECTIONS["group_settings"][1])
        self.assertIn("لا يوجد", COMMAND_MENU_SECTIONS["media"][1])
        self.assertIn("الاختصارات", COMMAND_MENU_SECTIONS["shortcuts"][0])
        self.assertIn("اضف امر", COMMAND_MENU_SECTIONS["shortcuts"][1])

    def test_category_action_buttons_reuse_existing_control_callbacks(self):
        expected_callbacks = {
            "zina:moderation", "zina:roles", "zina:locks", "zina:features",
            "zina:security", "zina:responses", "zina:ai", "comp:home",
            "zina:fun", "zina:points", "cmdmenu:panel",
        }
        self.assertTrue(
            expected_callbacks.issubset({callback for _label, callback in COMMAND_MENU_ACTIONS.values()})
        )
        self.assertNotIn("channels", COMMAND_MENU_ACTIONS)
        self.assertNotIn("profile", COMMAND_MENU_ACTIONS)
        self.assertNotIn("developers", COMMAND_MENU_ACTIONS)

    def test_safe_entertainment_catalog_is_populated(self):
        expected = {".روليت", ".أحكام", ".عقاب", ".كت تويت", ".زووم"}
        self.assertTrue(expected.issubset(SAFE_ENTERTAINMENT))
        self.assertTrue(all(items for items in SAFE_ENTERTAINMENT.values()))

    def test_entertainment_games_have_question_packs(self):
        expected = {"دين", "عامة", "المختلف", "العكس", "أمثلة", "الأسرع",
                    "رياضيات", "عواصم", "أعلام", "إنجليزي", "إيموجي"}
        self.assertTrue(expected.issubset(GAME_PACK))


class CommandAliasDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_bot_name_prefix_dispatches_named_moderation_command_with_target(self):
        from zina.command_locks import CommandTextMiddleware

        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        message = Message(
            message_id=10,
            date=datetime.now(UTC),
            chat=Chat(id=-100123, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Owner"),
            text="زينا حظر @p5_9p",
        ).as_(bot)
        handler = AsyncMock(side_effect=lambda event, _data: event.text)
        try:
            with (
                patch("zina.command_locks.record_group_message", new=AsyncMock()),
                patch("zina.command_locks.all_rows", new=AsyncMock(return_value=[])),
            ):
                result = await CommandTextMiddleware()(handler, message, {})
            self.assertEqual(result, ".حظر @p5_9p")
            handler.assert_awaited_once()
        finally:
            await bot.session.close()

    async def test_add_command_prompt_starts_flow_and_captures_builtin_without_dispatch(self):
        from zina.command_locks import CommandTextMiddleware
        from zina.handlers import pending_custom_command, text_handler

        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        key = (-100123, 55)
        start_message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=-100123, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Owner"),
            text="اضف امر",
        ).as_(bot)
        old_command_message = Message(
            message_id=2,
            date=datetime.now(UTC),
            chat=Chat(id=-100123, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Owner"),
            text="ا",
        ).as_(bot)
        async def dispatch_handler(event, _data):
            return await text_handler(event)

        dispatch = AsyncMock(side_effect=dispatch_handler)
        try:
            with (
                patch.dict(pending_custom_command, {}, clear=True),
                patch("zina.command_locks.record_group_message", new=AsyncMock()),
                patch("zina.command_locks.all_rows", new=AsyncMock(return_value=[])),
                patch("zina.command_locks.power", new=AsyncMock(return_value=800)),
                patch("zina.handlers.require_owner_basic", new=AsyncMock(return_value=True)),
                patch("zina.handlers.ensure_group", new=AsyncMock()),
                patch("zina.handlers.one", new=AsyncMock(return_value=None)),
                patch("zina.handlers._word_reactions_for_chat", new=AsyncMock(return_value=[])),
                patch("zina.handlers._apply_message_reaction", new=AsyncMock()),
                patch("zina.handlers.record_message_activity", new=AsyncMock()),
                patch.object(Message, "reply", new=AsyncMock()),
            ):
                await CommandTextMiddleware()(dispatch, start_message, {})
                self.assertEqual(pending_custom_command[key][0], "old")
                dispatch.reset_mock()
                await CommandTextMiddleware()(dispatch, old_command_message, {})
                self.assertEqual(pending_custom_command[key][0:2], ("new", "ا"))
                dispatch.assert_not_awaited()
        finally:
            await bot.session.close()

    async def test_add_command_captures_old_command_without_running_it_then_alias_runs_it(self):
        from zina.command_locks import CommandTextMiddleware
        from zina.handlers import pending_custom_command

        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        key = (-100123, 55)
        old_message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=-100123, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Owner"),
            text="ا",
        ).as_(bot)
        dispatch = AsyncMock(side_effect=lambda event, _data: event.text)
        with (
            patch.dict(pending_custom_command, {key: ("old", "", time.monotonic() + 300)}, clear=True),
            patch("zina.command_locks.power", new=AsyncMock(return_value=800)),
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks.execute", new=AsyncMock()) as execute,
            patch.object(Message, "reply", new=AsyncMock()),
        ):
            await CommandTextMiddleware()(dispatch, old_message, {})
            self.assertEqual(pending_custom_command[key][0:2], ("new", "ا"))
            dispatch.assert_not_awaited()
            self.assertFalse(any("INSERT INTO command_aliases" in call.args[0] for call in execute.await_args_list))

        alias_message = Message(
            message_id=2,
            date=datetime.now(UTC),
            chat=Chat(id=-100123, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Owner"),
            text="اوك",
        ).as_(bot)
        with (
            patch.dict(pending_custom_command, {key: ("new", "ا", time.monotonic() + 300)}, clear=True),
            patch("zina.command_locks.power", new=AsyncMock(return_value=800)),
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks.execute", new=AsyncMock()) as execute,
            patch("zina.owner_commands.show_updated_shortcuts", new=AsyncMock()) as refresh_shortcuts,
            patch.object(Message, "reply", new=AsyncMock()),
        ):
            await CommandTextMiddleware()(dispatch, alias_message, {})
            refresh_shortcuts.assert_awaited_once_with(alias_message)
            saved = next(
                call for call in execute.await_args_list
                if "INSERT INTO command_aliases" in call.args[0]
            )
            self.assertEqual(saved.args[1], (-100123, "اوك", "ا", 55))
            self.assertNotIn(key, pending_custom_command)

        dispatch.reset_mock()
        with (
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks.execute", new=AsyncMock()),
            patch("zina.command_locks.all_rows", new=AsyncMock(return_value=[("اوك", "ا")])),
        ):
            result = await CommandTextMiddleware()(dispatch, alias_message, {})
        self.assertEqual(result, ".ايدي")
        dispatch.assert_awaited_once()

    async def test_cancel_clears_input_wizards_but_leaves_security_setup(self):
        from zina.command_locks import CommandTextMiddleware
        from zina.handlers import (
            pending_custom_command,
            pending_lock_role,
            pending_panel_input,
        )
        from zina.member_replies import pending_replies
        from zina.owner_commands import pending_normal_replies

        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        key = (-100123, 55)
        message = Message(
            message_id=3,
            date=datetime.now(UTC),
            chat=Chat(id=-100123, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Owner"),
            text="الغاء",
        ).as_(bot)
        state_maps = (pending_custom_command, pending_panel_input, pending_replies, pending_normal_replies)
        patches = [patch.dict(mapping, {key: ("pending",)}, clear=True) for mapping in state_maps]
        with (
            patch.dict(pending_lock_role, {key: ("قفل امر", time.monotonic() + 300)}, clear=True),
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks.execute", new=AsyncMock()),
            patch.object(Message, "reply", new=AsyncMock()) as reply,
        ):
            for item in patches:
                item.start()
            try:
                result = await CommandTextMiddleware()(AsyncMock(), message, {})
                self.assertTrue(all(key not in mapping for mapping in state_maps))
                self.assertIn(key, pending_lock_role)
            finally:
                for item in patches:
                    item.stop()
        self.assertIsNone(result)
        self.assertIn("تم إلغاء", reply.await_args.args[0])

    async def test_unaccented_commands_alias_is_normalized_and_dispatched(self):
        from zina.command_locks import CommandTextMiddleware

        message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=-100123, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Tester"),
            text="الاوامر",
        )
        handler = AsyncMock(side_effect=lambda event, _data: event.text)
        with (
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks.execute", new=AsyncMock()),
            patch("zina.command_locks.all_rows", new=AsyncMock(return_value=[])),
        ):
            result = await CommandTextMiddleware()(handler, message, {})
        self.assertEqual(result, ".الاوامر")
        handler.assert_awaited_once()


class CommandLockAliasCoverageTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_lock_invalidates_per_group_cache_immediately(self):
        from aiogram.types import Chat, Message, User

        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=-100124, type="supergroup"),
            from_user=User(id=56, is_bot=False, first_name="Member"),
            text="sample command",
        ).as_(bot)
        handler = AsyncMock()
        middleware = CommandLockMiddleware()
        invalidate_command_lock_cache(message.chat.id)
        rows = AsyncMock(side_effect=[[], [("sample command", "مدير")]])
        try:
            with (
                patch("zina.command_locks.all_rows", new=rows),
                patch("zina.command_locks.power", new=AsyncMock(return_value=0)),
                patch("zina.command_locks.protection_is_enabled", new=AsyncMock(return_value=False)),
                patch.object(Message, "reply", new=AsyncMock()) as reply,
            ):
                await middleware(handler, message, {})
                self.assertEqual(handler.await_count, 1)
                invalidate_command_lock_cache(message.chat.id)
                await middleware(handler, message, {})
            self.assertEqual(rows.await_count, 2)
            self.assertEqual(handler.await_count, 1)
            reply.assert_awaited_once()
        finally:
            await bot.session.close()

    async def test_lock_matches_builtin_and_custom_aliases_after_text_rewrite(self):
        from aiogram.types import Chat, Message, User

        scenarios = (
            ("مت", [], ("مت", "مدير")),
            ("short alias", [("short alias", "المتفاعلين")], ("short alias", "مدير")),
        )
        for text, aliases, lock_row in scenarios:
            bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
            message = Message(
                message_id=1,
                date=datetime.now(UTC),
                chat=Chat(id=-100123, type="supergroup"),
                from_user=User(id=55, is_bot=False, first_name="Member"),
                text=text,
            ).as_(bot)
            dispatched = AsyncMock(return_value="ran")

            async def run_lock(event, data, final=dispatched):
                return await CommandLockMiddleware()(final, event, data)

            async def query_rows(query, _args=(), command_aliases=aliases, saved_lock=lock_row):
                if "SELECT alias,command FROM command_aliases" in query:
                    return command_aliases
                if "SELECT command,min_role FROM command_locks" in query:
                    return [saved_lock]
                return []

            try:
                with (
                    patch("zina.command_locks.record_group_message", new=AsyncMock()),
                    patch("zina.command_locks.all_rows", new=AsyncMock(side_effect=query_rows)),
                    patch("zina.command_locks.power", new=AsyncMock(return_value=0)),
                    patch.object(Message, "reply", new=AsyncMock()) as reply,
                ):
                    await CommandTextMiddleware()(run_lock, message, {})
                dispatched.assert_not_awaited()
                reply.assert_awaited_once()
                self.assertIn("يخص رتبة", reply.await_args.args[0])
            finally:
                await bot.session.close()


if __name__ == "__main__":
    unittest.main()
