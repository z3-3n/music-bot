import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import rank_commands
from zina.handlers import _command_lock_keyboard
from zina.rank_commands import active_members_list


class IdentityAndControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_id_card_uses_requested_layout_and_optional_profile_photo(self):
        async def rank_one(query, args=()):
            return (1,) if "feature='id_with_photo'" in query else None

        async def template_one(query, args=()):
            if "SELECT messages,photos,comments" in query:
                return (24, 3, 2)
            if "SUM(messages)" in query:
                return (100,)
            if "FROM points" in query:
                return (7,)
            if "FROM audit" in query:
                return (4,)
            if "FROM contact_additions" in query:
                return (5,)
            return None

        member = SimpleNamespace(status="member", custom_title="لقب تجريبي")
        profile = SimpleNamespace(bio="نبذة تجريبية", username="sample_user")
        photos = SimpleNamespace(photos=[[SimpleNamespace(file_id="profile-photo")]])
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=member),
            get_chat=AsyncMock(return_value=profile),
            get_user_profile_photos=AsyncMock(return_value=photos),
        )
        message = SimpleNamespace(
            text="ايدي", chat=SimpleNamespace(id=-100123, type="supergroup", title="الاختبار"),
            from_user=SimpleNamespace(id=55, full_name="اسم العضو", username="sample_user"),
            reply_to_message=None, bot=bot, answer=AsyncMock(), answer_photo=AsyncMock(),
        )
        with patch.object(rank_commands, "one", new=AsyncMock(side_effect=rank_one)), \
             patch("zina.reply_templates.one", new=AsyncMock(side_effect=template_one)), \
             patch("zina.reply_templates.get_role", new=AsyncMock(return_value="مميز")):
            await rank_commands.text_id_command(message)
        message.answer_photo.assert_awaited_once()
        caption = message.answer_photo.await_args.kwargs["caption"]
        for label in ("𝙽𝙰𝙼𝙴 اسم العضو", "𝙺𝚂𝙴 @sample_user", "𝚂𝚃𝙰 مميز", "𝙼𝚂𝙶 24", "𝙸𝙳 55", "𝚃𝙸𝚃𝙻𝙴 لقب تجريبي", "𝙱𝙸𝙾 نبذة تجريبية ௸"):
            self.assertIn(label, caption)
        self.assertEqual(message.answer_photo.await_args.args[0], "profile-photo")
        self.assertTrue(message.answer_photo.await_args.kwargs["reply_markup"].inline_keyboard)

    async def test_reply_template_expands_all_requested_profile_and_stat_placeholders(self):
        from zina.reply_templates import render_reply_template

        async def fake_one(query, args=()):
            if "SELECT messages,photos,comments" in query:
                return (24, 3, 2)
            if "SUM(messages)" in query:
                return (100,)
            if "FROM points" in query:
                return (7,)
            if "FROM audit" in query:
                return (4,)
            if "FROM contact_additions" in query:
                return (5,)
            return None

        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member", custom_title="لقب")),
            get_chat=AsyncMock(return_value=SimpleNamespace(bio="بايو")),
        )
        user = SimpleNamespace(id=55, full_name="اسم", first_name="اسم", username="sample_user")
        template = "#الاسم|#اليوزر\\_نيم|#اليوزر|#الايدي|#الرتبه|#الرسائل|#التعديل|#النقاط|#الصور|#التفاعل|#البايو|#اللقب|#الجهات|#التعليقات"
        with patch("zina.reply_templates.one", new=AsyncMock(side_effect=fake_one)), \
             patch("zina.reply_templates.get_role", new=AsyncMock(return_value="مميز")):
            rendered = await render_reply_template(bot, -100123, user, template)
        for expected in ("اسم", "@sample_user", "55", "مميز", "24", "4", "7", "3", "24.0%", "بايو", "لقب", "5", "2", "tg://user?id=55"):
            self.assertIn(expected, rendered)

    async def test_photo_and_photo_reply_stats_are_counted_by_message_middleware(self):
        from aiogram.types import Chat, Message, PhotoSize, User

        from zina.command_locks import CommandTextMiddleware

        user = User(id=55, is_bot=False, first_name="sample", username="sample_user")
        event = Message.model_construct(
            from_user=user,
            chat=Chat.model_construct(id=-100123, type="supergroup"),
            photo=[PhotoSize.model_construct(file_id="photo", file_unique_id="photo", width=10, height=10)],
            text=None, caption="تعليق",
            reply_to_message=Message.model_construct(photo=[PhotoSize.model_construct(file_id="reply", file_unique_id="reply", width=10, height=10)]),
        )
        handler = AsyncMock(return_value="handled")
        with patch("zina.command_locks.execute", new=AsyncMock()) as execute:
            result = await CommandTextMiddleware()(handler, event, {})
        self.assertEqual(result, "handled")
        queries = [call.args[0] for call in execute.await_args_list]
        self.assertTrue(any("photos=photos+1" in query for query in queries))
        self.assertTrue(any("comments=comments+1" in query for query in queries))
        directory_call = next(
            call for call in execute.await_args_list
            if "INSERT INTO user_group_directory" in call.args[0]
        )
        self.assertEqual(directory_call.args[1], (-100123, 55, "sample_user", "sample"))

    async def test_active_members_are_displayed_as_clickable_account_names(self):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, type="supergroup"),
            bot=SimpleNamespace(
                get_chat_member=AsyncMock(
                    return_value=SimpleNamespace(
                        user=SimpleNamespace(full_name="Legacy Member")
                    )
                )
            ),
            reply=AsyncMock(),
            answer=AsyncMock(),
        )
        rows = [
            (1, 42, "Alice & <Friends>", None),
            (2, 35, None, "sample_user"),
            (3, 20, None, None),
        ]
        with (
            patch("zina.rank_commands.one", new=AsyncMock(return_value=None)),
            patch("zina.rank_commands.all_rows", new=AsyncMock(return_value=rows)),
        ):
            await active_members_list(message)

        body = message.reply.await_args.args[0]
        self.assertIn('<a href="tg://user?id=1">1. Alice &amp; &lt;Friends&gt;</a>', body)
        self.assertIn('<a href="tg://user?id=2">2. @sample_user</a>', body)
        self.assertIn('<a href="tg://user?id=3">3. Legacy Member</a>', body)
        message.bot.get_chat_member.assert_awaited_once_with(-100123, 3)

    async def test_lock_rank_keyboard_routes_each_rank_to_an_indexed_callback(self):
        keyboard = _command_lock_keyboard(55, "session-token")
        values = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(len(values), 8)
        self.assertEqual(values[0], "lockrole:55:session-token:0")
        self.assertEqual(values[-1], "lockrole:55:session-token:7")
        self.assertTrue(all(len(row) == 2 for row in keyboard.inline_keyboard))


if __name__ == "__main__":
    unittest.main()
