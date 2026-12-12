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
        photos = SimpleNamespace(total_count=6, photos=[[SimpleNamespace(file_id="profile-photo")]])
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=member),
            get_chat=AsyncMock(return_value=profile),
            get_user_profile_photos=AsyncMock(return_value=photos),
        )
        message = SimpleNamespace(
            text="ايدي", chat=SimpleNamespace(id=-100123, type="supergroup", title="الاختبار"),
            from_user=SimpleNamespace(id=55, full_name="اسم العضو", username="sample_user"),
            reply_to_message=None, bot=bot, answer=AsyncMock(), answer_photo=AsyncMock(),
            reply=AsyncMock(), reply_photo=AsyncMock(),
        )
        with patch.object(rank_commands, "one", new=AsyncMock(side_effect=rank_one)), \
             patch.object(rank_commands, "outgoing_photo_upload", new=AsyncMock(return_value="profile-photo")), \
             patch("zina.reply_templates.one", new=AsyncMock(side_effect=template_one)), \
             patch("zina.reply_templates.get_role", new=AsyncMock(return_value="مميز")):
            await rank_commands.text_id_command(message)
        message.reply_photo.assert_awaited_once()
        caption = message.reply_photo.await_args.kwargs["caption"]
        for label in ("𝙽𝙰𝙼𝙴 اسم العضو", "𝙺𝚂𝙴 @sample_user", "𝚂𝚃𝙰 مميز", "𝙼𝚂𝙶 24", "𝙸𝙳 55", "𝚃𝙸𝚃𝙻𝙴 لقب تجريبي", "𝙱𝙸𝙾 نبذة تجريبية ௸"):
            self.assertIn(label, caption)
        self.assertEqual(message.reply_photo.await_args.args[0], "profile-photo")
        self.assertIn("tg://user?id=55", caption)
        self.assertEqual(message.reply_photo.await_args.kwargs["reply_markup"].inline_keyboard[1][0].text, "🖤 إعجاب (0)")


    async def test_profile_likes_are_global_unique_and_shared_by_all_cards(self):
        profile_button = rank_commands._profile_keyboard(77, "اسم الهدف", "target_user", 3)
        query = SimpleNamespace(
            data="profile:like:77",
            from_user=SimpleNamespace(id=23),
            message=SimpleNamespace(
                reply_markup=profile_button,
                edit_reply_markup=AsyncMock(),
            ),
            answer=AsyncMock(),
        )
        with (
            patch.object(rank_commands, "execute", new=AsyncMock(side_effect=[
                SimpleNamespace(rowcount=1), SimpleNamespace(rowcount=0),
            ])) as insert,
            patch.object(rank_commands, "one", new=AsyncMock(return_value=(4,))) as count,
        ):
            await rank_commands.profile_like_callback(query)
            await rank_commands.profile_like_callback(query)

        self.assertEqual(insert.await_count, 2)
        self.assertEqual(insert.await_args.args[0], "INSERT OR IGNORE INTO profile_likes(target_user_id,liker_user_id) VALUES(?,?)")
        self.assertEqual(insert.await_args.args[1], (77, 23))
        self.assertEqual(count.await_count, 1)
        self.assertEqual(count.await_args.args[1], (77,))
        self.assertEqual(query.message.edit_reply_markup.await_count, 1)
        self.assertIn("🖤 إعجاب (4)", query.message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard[1][0].text)
        self.assertEqual(query.answer.await_args_list[0].args[0], "وصل إعجابك 🖤")
        self.assertEqual(query.answer.await_args_list[1].args[0], "إعجابك مسجل من قبل 🖤")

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
        with patch("zina.command_locks.record_group_message", new=AsyncMock()) as record:
            result = await CommandTextMiddleware()(handler, event, {})
        self.assertEqual(result, "handled")
        record.assert_awaited_once_with(
            -100123, 55, "sample_user", "sample", photo=True, comment=True
        )

    async def test_active_members_are_displayed_as_clickable_account_names(self):
        async def get_member(_chat_id, user_id):
            username = "alice_user" if user_id == 1 else None
            name = "Alice" if user_id == 1 else "Legacy Member"
            return SimpleNamespace(user=SimpleNamespace(full_name=name, username=username))

        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, type="supergroup"),
            bot=SimpleNamespace(get_chat_member=AsyncMock(side_effect=get_member)),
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
        # الاسم كرابط لحسابه — مش @يوزر ولا آيدي
        self.assertIn('<a href="tg://user?id=1">1. Alice &amp; &lt;Friends&gt;</a>', body)
        self.assertIn('<a href="tg://user?id=2">2. Legacy Member</a>', body)
        self.assertIn('<a href="tg://user?id=3">3. Legacy Member</a>', body)
        self.assertNotIn("@", body)
        self.assertNotIn("عضو 1", body)
        self.assertNotIn("عضو 2", body)
        self.assertNotIn("عضو 3", body)
        self.assertEqual(message.bot.get_chat_member.await_count, 2)

    async def test_linked_member_name_helper_uses_latest_display_name_never_username_or_id(self):
        from zina.member_names import linked_member_names

        with patch(
            "zina.member_names.all_rows",
            new=AsyncMock(return_value=[
                (7, "fresh_name", "Newest Name"),
                (7, "old_name", "Older Name"),
                (9, None, "Display Name"),
            ]),
        ):
            names = await linked_member_names([7, 9, 11])
        self.assertEqual(names[7], '<a href="tg://user?id=7">Newest Name</a>')
        self.assertEqual(names[9], '<a href="tg://user?id=9">Display Name</a>')
        self.assertEqual(names[11], '<a href="tg://user?id=11">عضو</a>')

    async def test_lock_rank_keyboard_routes_each_rank_to_an_indexed_callback(self):
        keyboard = _command_lock_keyboard(55, "session-token")
        values = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(len(values), 7)  # «استثناء» is not a rank any more
        self.assertEqual(values[0], "lockrole:55:session-token:0")
        self.assertEqual(values[-1], "lockrole:55:session-token:6")
        self.assertTrue(all(1 <= len(row) <= 2 for row in keyboard.inline_keyboard))


if __name__ == "__main__":
    unittest.main()
