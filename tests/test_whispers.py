import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import MessageEntity

from zina import db, whispers


class WhisperTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "whispers.sqlite3"
        self.db_patch = patch.object(db, "DB_PATH", str(self.db_path))
        self.db_patch.start()
        await db.init_db()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    async def make_whisper(self, *, state="draft_ready", content_type="text", content="secret", sender=11, recipient=22):
        cursor = await db.execute(
            "INSERT INTO whispers(group_id,group_name,sender_id,recipient_id,sender_name,"
            "recipient_name,state,content_type,text_content,media_file_id,caption) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (99, "اختبار", sender, recipient, "المرسل", "المستلم", state,
             content_type, content if content_type == "text" else "", "file-id" if content_type != "text" else None,
             "تعليق" if content_type != "text" else ""),
        )
        return cursor.lastrowid

    async def test_schema_has_persistent_whisper_state_and_delivery_fields(self):
        columns = {row[1] for row in await db.all_rows("PRAGMA table_info(whispers)")}
        self.assertTrue({"group_id", "sender_id", "recipient_id", "state", "content_type",
                         "pending_content_type", "entities_json", "pending_entities_json",
                         "notification_message_id", "group_notification_message_id",
                         "group_warning_sent", "private_started_at", "read_message_id",
                         "sent_at", "read_at"}.issubset(columns))

    async def test_group_type_selection_links_to_private_bot_chat(self):
        whisper_id = await self.make_whisper(state="choosing_type", content_type="text")
        query = SimpleNamespace(
            from_user=SimpleNamespace(id=11),
            data=f"wh:type:{whisper_id}:t",
            message=SimpleNamespace(
                chat=SimpleNamespace(id=99, type="supergroup"),
                edit_text=AsyncMock(),
            ),
            bot=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))),
            answer=AsyncMock(),
        )
        await whispers.whisper_callback(query)
        state = (await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0]
        self.assertEqual(state, "awaiting_text")
        session = await db.one("SELECT whisper_id FROM whisper_input_sessions WHERE user_id=11")
        self.assertEqual(session[0], whisper_id)
        self.assertIn("في الخاص فقط", query.message.edit_text.await_args.args[0])
        keyboard = query.message.edit_text.await_args.kwargs["reply_markup"]
        self.assertEqual(
            keyboard.inline_keyboard[0][0].url,
            f"https://t.me/zeena_bot?start=whisper_{whisper_id}",
        )

    async def test_private_start_payload_prompts_sender_for_content(self):
        whisper_id = await self.make_whisper(state="awaiting_text")
        await db.execute("UPDATE whispers SET expires_at=? WHERE id=?", (9999999999, whisper_id))
        message = SimpleNamespace(
            text=f"/start whisper_{whisper_id}",
            chat=SimpleNamespace(type="private", id=11),
            from_user=SimpleNamespace(id=11),
            answer=AsyncMock(),
        )
        await whispers.whisper_private_start(message)
        message.answer.assert_awaited_once()
        self.assertIn("أرسل نص الهمسة", message.answer.await_args.args[0])
        session = await db.one("SELECT whisper_id FROM whisper_input_sessions WHERE user_id=11")
        self.assertEqual(session[0], whisper_id)

    async def test_plain_start_resumes_whisper_input_without_contest_payload(self):
        whisper_id = await self.make_whisper(state="awaiting_text", content="")
        await db.execute("UPDATE whispers SET expires_at=? WHERE id=?", (9999999999, whisper_id))
        await whispers._set_input_session(11, whisper_id)
        message = SimpleNamespace(
            text="/start", chat=SimpleNamespace(type="private", id=11),
            from_user=SimpleNamespace(id=11), answer=AsyncMock(),
        )
        await whispers.resume_pending_whisper_start(message)
        self.assertIn("أرسل نص الهمسة", message.answer.await_args.args[0])
        self.assertEqual(
            message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,
            f"wh:cancel_input:{whisper_id}",
        )

    async def test_group_messages_are_not_swallowed_after_whisper_input_moves_to_private(self):
        whisper_id = await self.make_whisper(state="awaiting_text", content="")
        await db.execute(
            "UPDATE whispers SET expires_at=?,private_started_at=? WHERE id=?",
            (9999999999, 1234, whisper_id),
        )
        group_message = SimpleNamespace(
            text="نقاش عادي في المجموعة", chat=SimpleNamespace(id=99, type="supergroup"),
            from_user=SimpleNamespace(id=11, is_bot=False),
        )
        self.assertFalse(await whispers.PendingWhisperInputFilter()(group_message))

    async def test_group_content_is_deleted_and_never_saved(self):
        whisper_id = await self.make_whisper(state="awaiting_text", content="")
        await db.execute("UPDATE whispers SET expires_at=? WHERE id=?", (9999999999, whisper_id))
        bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="zeena_bot")))
        message = SimpleNamespace(
            text="هذه همسة خاصة",
            photo=None, video=None, video_note=None, audio=None, voice=None,
            document=None, animation=None, sticker=None, caption=None,
            entities=None, caption_entities=None,
            chat=SimpleNamespace(id=99, type="supergroup"),
            from_user=SimpleNamespace(id=11, is_bot=False),
            delete=AsyncMock(), answer=AsyncMock(), bot=bot,
        )
        await whispers.whisper_content_input(message)
        await whispers.whisper_content_input(message)
        self.assertEqual(message.delete.await_count, 2)
        self.assertEqual(message.answer.await_count, 1)
        state, text = await db.one(
            "SELECT state,text_content FROM whispers WHERE id=?", (whisper_id,)
        )
        self.assertEqual((state, text), ("awaiting_text", ""))
        self.assertIn("في الخاص", message.answer.await_args.args[0])
        self.assertIn(
            f"https://t.me/zeena_bot?start=whisper_{whisper_id}",
            message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url,
        )

    async def test_contest_private_wizard_yields_to_active_whisper_session(self):
        from zina.contests import PrivateWizardFilter

        whisper_id = await self.make_whisper(state="awaiting_text", content="")
        await db.execute("UPDATE whispers SET expires_at=? WHERE id=?", (9999999999, whisper_id))
        await whispers._set_input_session(11, whisper_id)
        message = SimpleNamespace(
            text="كيف حالك؟", chat=SimpleNamespace(type="private", id=11),
            from_user=SimpleNamespace(id=11), bot=SimpleNamespace(),
        )
        self.assertFalse(await PrivateWizardFilter()(message))

    async def test_group_cancel_removes_pending_whisper_and_input_session(self):
        whisper_id = await self.make_whisper(state="awaiting_text", content="")
        await whispers._set_input_session(11, whisper_id)
        query, _bot = self.callback_fixture(
            whisper_id, user_id=11, chat_id=99, action="cancel_input",
            chat_type="supergroup", message_id=900,
        )
        await whispers.whisper_callback(query)
        self.assertIsNone(await db.one("SELECT id FROM whispers WHERE id=?", (whisper_id,)))
        self.assertIsNone(await db.one(
            "SELECT whisper_id FROM whisper_input_sessions WHERE user_id=11"
        ))
        query.message.edit_text.assert_awaited_once_with("⏹ أُلغيت عملية الهمسة.", reply_markup=None)

    async def test_private_content_is_saved_and_sender_gets_approval_buttons(self):
        whisper_id = await self.make_whisper(state="awaiting_text")
        await db.execute("UPDATE whispers SET expires_at=? WHERE id=?", (9999999999, whisper_id))
        await whispers._set_input_session(11, whisper_id)
        message = self.input_message(text="هذه همسة خاصة")
        with patch.object(whispers, "_present_whisper", new=AsyncMock(return_value=True)) as preview:
            await whispers.whisper_content_input(message)
        preview.assert_awaited_once()
        state, text = await db.one(
            "SELECT state,text_content FROM whispers WHERE id=?", (whisper_id,)
        )
        self.assertEqual((state, text), ("draft_ready", "هذه همسة خاصة"))

    async def test_owner_confirmation_does_not_echo_whisper_content(self):
        whisper_id = await self.make_whisper(state="draft_ready", content="سر لا يجب تكراره")
        whisper = await whispers._get_whisper(whisper_id)
        bot = SimpleNamespace(send_message=AsyncMock())
        self.assertTrue(await whispers._present_whisper(bot, whisper))
        bot.send_message.assert_awaited_once()
        sent_text = bot.send_message.await_args.args[1]
        self.assertNotIn("سر لا يجب تكراره", sent_text)
        self.assertIn("تم حفظ همستك", sent_text)
        buttons = [button.callback_data for row in bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard for button in row]
        self.assertIn(f"wh:send:{whisper_id}", buttons)

    def test_private_whisper_link_has_one_button_with_requested_label(self):
        keyboard = whispers._private_whisper_keyboard("zeena_bot", 123)
        buttons = [button for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].text, "ارسل همستك هنا")
        self.assertEqual(buttons[0].url, "https://t.me/zeena_bot?start=whisper_123")

    async def test_private_preview_send_button_requires_sender_confirmation(self):
        whisper_id = await self.make_whisper(state="draft_ready", content="محتوى سري")
        await db.execute(
            "UPDATE whispers SET media_file_id=NULL,content_type='text',text_content=? WHERE id=?",
            ("محتوى سري", whisper_id),
        )
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="send")
        bot.get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
        bot.send_message = AsyncMock(side_effect=[
            SimpleNamespace(message_id=901), SimpleNamespace(message_id=902),
            SimpleNamespace(message_id=903),
        ])
        bot.delete_message = AsyncMock()
        await whispers.whisper_callback(query)
        self.assertEqual(bot.send_message.await_count, 3)
        self.assertEqual(bot.send_message.await_args_list[0].args[0], 99)
        self.assertEqual(bot.send_message.await_args_list[1].args[0], 22)
        state, notice_id, group_notice_id = await db.one(
            "SELECT state,notification_message_id,group_notification_message_id "
            "FROM whispers WHERE id=?", (whisper_id,)
        )
        self.assertEqual((state, notice_id, group_notice_id), ("sent", 902, 901))
        query.answer.assert_awaited_once_with("تم إرسال إشعار الهمسة للمستلم.")

    async def test_sending_from_private_preview_wipes_sender_copy_of_whisper(self):
        whisper_id = await self.make_whisper(state="draft_ready", content="محتوى سري")
        whispers._SENDER_TRAIL.pop(whisper_id, None)
        # Only the sender's input is tracked; confirmation no longer echoes a preview.
        whispers._remember_trail(whisper_id, 500, 501, 502)
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="send", message_id=502)
        bot.get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
        bot.send_message = AsyncMock(side_effect=[
            SimpleNamespace(message_id=901), SimpleNamespace(message_id=902),
            SimpleNamespace(message_id=903),
        ])
        bot.delete_message = AsyncMock()
        await whispers.whisper_callback(query)
        deleted = [c.args for c in bot.delete_message.await_args_list]
        self.assertEqual(deleted, [(11, 500), (11, 501), (11, 502)])
        confirmation = bot.send_message.await_args_list[2]
        self.assertEqual(confirmation.args[0], 11)
        self.assertIn("تم إرسال همستك", confirmation.args[1])
        self.assertNotIn("محتوى سري", confirmation.args[1])
        buttons = [b.callback_data for row in confirmation.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertIn(f"wh:edit:{whisper_id}", buttons)
        self.assertNotIn(whisper_id, whispers._SENDER_TRAIL)

    async def test_private_input_and_preview_are_tracked_for_later_wipe(self):
        whisper_id = await self.make_whisper(state="awaiting_text")
        whispers._SENDER_TRAIL.pop(whisper_id, None)
        await db.execute("UPDATE whispers SET expires_at=? WHERE id=?", (9999999999, whisper_id))
        await whispers._set_input_session(11, whisper_id)
        message = self.input_message(text="سر")
        message.message_id = 444
        message.bot.send_message = AsyncMock(side_effect=[
            SimpleNamespace(message_id=445),
            SimpleNamespace(message_id=446, edit_reply_markup=AsyncMock()),
        ])
        await whispers.whisper_content_input(message)
        self.assertEqual(whispers._SENDER_TRAIL[whisper_id], [444])

    async def test_whisper_command_accepts_known_username_and_removes_target_marker_from_text(self):
        from aiogram.types import User

        target = User(id=22, is_bot=False, first_name="Recipient", username="recipient")
        message = SimpleNamespace(
            text=".ه باليوزر @recipient مرحباً",
            chat=SimpleNamespace(id=-10099, type="supergroup", title="اختبار"),
            from_user=SimpleNamespace(id=11, is_bot=False),
            reply_to_message=None,
            delete=AsyncMock(),
            answer=AsyncMock(),
        )
        with (
            patch.object(whispers, "resolve_member_target", new=AsyncMock(return_value=target)),
            patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_create_whisper", new=AsyncMock()) as create,
        ):
            await whispers.whisper_start(message)
        message.delete.assert_not_awaited()
        create.assert_awaited_once_with(message, target, "مرحباً")

    async def test_numeric_target_id_is_not_included_in_whisper_payload(self):
        from aiogram.types import User

        target = User(id=987654, is_bot=False, first_name="Recipient", username="recipient")
        message = SimpleNamespace(
            text="همس 987654 رسالة خاصة",
            chat=SimpleNamespace(id=-10099, type="supergroup", title="اختبار"),
            from_user=SimpleNamespace(id=11, is_bot=False),
            reply_to_message=None,
            delete=AsyncMock(),
            answer=AsyncMock(),
        )
        with (
            patch.object(whispers, "resolve_member_target", new=AsyncMock(return_value=target)),
            patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_create_whisper", new=AsyncMock()) as create,
        ):
            await whispers.whisper_start(message)
        create.assert_awaited_once_with(message, target, "رسالة خاصة")

    async def test_group_notice_is_private_content_free_card_with_recipient_only_action(self):
        whisper_id = await self.make_whisper(state="sent")
        whisper = await whispers._get_whisper(whisper_id)
        bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=707)))
        await whispers._send_group_whisper_card(bot, whisper, "zeena_bot")
        bot.send_message.assert_awaited_once()
        args, kwargs = bot.send_message.await_args
        self.assertEqual(args[0], 99)
        self.assertIn("غير مقروءة", args[1])
        self.assertIn("المستلم", args[1])
        self.assertIn("المرسل", args[1])
        self.assertNotIn("secret", args[1])
        rows = kwargs["reply_markup"].inline_keyboard
        button = rows[0][0]
        self.assertEqual(button.text, "👁️ رؤية الهمسة")
        self.assertEqual(button.callback_data, f"wh:read:{whisper_id}")      # النصية: تنقرا بالقروب نفسه
        self.assertIsNone(button.url)
        self.assertEqual(rows[1][0].text, "💌 اهمس لـ المرسل")
        self.assertEqual(rows[1][0].url, f"https://t.me/zeena_bot?start=whisper_to_{whisper_id}")

    async def test_media_cards_still_open_in_private(self):
        for kind, content in (("photo", ""),):
            whisper_id = await self.make_whisper(state="sent", content_type=kind, content=content)
            whisper = await whispers._get_whisper(whisper_id)
            bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=707)))
            await whispers._send_group_whisper_card(bot, whisper, "zeena_bot")
            rows = bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard
            self.assertEqual(rows[0][0].url, f"https://t.me/zeena_bot?start=whisper_read_{whisper_id}", kind)
            self.assertIn("whisper_to_", rows[1][0].url)

    async def test_text_whisper_opens_in_group_popup_for_recipient_only(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute("UPDATE whispers SET group_notification_message_id=803,sent_at=1 WHERE id=?", (whisper_id,))
        get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
        # شخص ثاني: «لا تخصك» وينكشف — وما يشوف شي
        query, bot = self.callback_fixture(whisper_id, user_id=33, chat_id=99, action="read",
                                           chat_type="supergroup", message_id=803)
        bot.get_me = get_me
        await whispers.whisper_callback(query)
        query.answer.assert_awaited_once_with("الهمسة لا تخصك.", show_alert=True)
        self.assertTrue(any("وانكشف" in str(c.args) for c in bot.send_message.await_args_list))
        # المرسل نفسه: ما ينكشف
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=99, action="read",
                                           chat_type="supergroup", message_id=803)
        await whispers.whisper_callback(query)
        query.answer.assert_awaited_once_with("secret", show_alert=True)   # يشوف همسته عشان يتأكد
        bot.send_message.assert_not_awaited()
        self.assertIsNone((await db.one("SELECT read_at FROM whispers WHERE id=?", (whisper_id,)))[0])
        # المستلم: الصندوق فيه الهمسة، بدون أي رسالة بالخاص
        query, bot = self.callback_fixture(whisper_id, user_id=22, chat_id=99, action="read",
                                           chat_type="supergroup", message_id=803)
        bot.get_me = get_me
        with patch.object(whispers, "_send_content", new=AsyncMock()) as send_content:
            await whispers.whisper_callback(query)
        query.answer.assert_awaited_once_with("secret", show_alert=True)
        send_content.assert_not_awaited()
        self.assertIsNotNone((await db.one("SELECT read_at FROM whispers WHERE id=?", (whisper_id,)))[0])
        edit = bot.edit_message_text.await_args.kwargs
        self.assertEqual(edit["text"], "✅ تمت قراءة الهمسة الخاصة.")
        rows = edit["reply_markup"].inline_keyboard
        self.assertEqual(rows[0][0].callback_data, f"wh:read:{whisper_id}")    # يقدر يفتحها مرة ثانية
        self.assertIn("whisper_to_", rows[1][0].url)
        self.assertEqual(bot.send_message.await_args.args[0], 11)               # المرسل عرف إنها انقرت
        # يفتحها مرة ثانية: نفس الصندوق، بدون تنبيه ثاني للمرسل
        query, bot = self.callback_fixture(whisper_id, user_id=22, chat_id=99, action="read",
                                           chat_type="supergroup", message_id=803)
        await whispers.whisper_callback(query)
        query.answer.assert_awaited_once_with("secret", show_alert=True)
        bot.send_message.assert_not_awaited()

    async def test_sender_gets_a_private_copy_of_his_media_whisper_without_marking_it_read(self):
        whisper_id = await self.make_whisper(state="sent", content_type="photo")
        message = SimpleNamespace(text=f"/start whisper_read_{whisper_id}", chat=SimpleNamespace(type="private", id=11),
                                  from_user=SimpleNamespace(id=11), answer=AsyncMock(),
                                  bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(whispers, "_send_content", new=AsyncMock()) as send_content, \
                patch.object(whispers, "_notify_unauthorized", new=AsyncMock()) as unauthorized, \
                patch.object(whispers, "_expose_whisper_attempt", new=AsyncMock()) as expose:
            await whispers.whisper_read_private_start(message)
        send_content.assert_awaited_once()
        self.assertEqual(send_content.await_args.args[1], 11)
        unauthorized.assert_not_awaited()
        expose.assert_not_awaited()
        self.assertIn("نسختك", message.answer.await_args_list[0].args[0])
        row = await db.one("SELECT read_at,state FROM whispers WHERE id=?", (whisper_id,))
        self.assertEqual(row, (None, "sent"))

    async def test_sender_popup_on_media_card_points_to_private_copy(self):
        whisper_id = await self.make_whisper(state="sent", content_type="photo")
        whisper = await whispers._get_whisper(whisper_id)
        self.assertIn("رؤية الهمسة", whispers._sender_popup(whisper))
        long_id = await self.make_whisper(state="sent", content="ك" * 200)
        popup = whispers._sender_popup(await whispers._get_whisper(long_id))
        self.assertEqual(popup, "ك" * 200)
        self.assertLessEqual(len(popup), whispers.POPUP_MAX)

    async def test_back_button_uses_sender_name_not_username(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute("UPDATE whispers SET sender_username='ali_x' WHERE id=?", (whisper_id,))
        whisper = await whispers._get_whisper(whisper_id)
        self.assertEqual(whispers._whisper_back_button("zeena_bot", whisper).text, "💌 اهمس لـ المرسل")
        self.assertEqual(whispers._after_read_keyboard(whisper).inline_keyboard[0][0].text, "💌 اهمس لـ المرسل")

    def group_message(self, text, *, user_id=11, reply_to=None):
        return SimpleNamespace(
            text=text, chat=SimpleNamespace(id=99, type="supergroup"),
            from_user=SimpleNamespace(id=user_id, full_name="المدير"),
            reply_to_message=reply_to, entities=None, caption_entities=None,
            reply=AsyncMock(), answer=AsyncMock(), bot=SimpleNamespace(),
        )

    async def test_rate_limit_can_be_raised_by_managers_and_members_exempted(self):
        whispers._whisper_rate.clear()
        for _ in range(3):
            self.assertTrue(await whispers._rate_allowed(99, 44))
        self.assertFalse(await whispers._rate_allowed(99, 44))
        self.assertIn("3 همسات", await whispers._rate_text(99))
        # عضو عادي ما يقدر يغير الحد
        with patch.object(whispers, "power", new=AsyncMock(return_value=0)):
            message = self.group_message("حد الهمسات 10")
            await whispers.whisper_rate_command(message)
        self.assertEqual(await whispers._rate_limit(99), 3)
        with patch.object(whispers, "power", new=AsyncMock(return_value=whispers.ROLE_POWER["مدير"])):
            message = self.group_message("حد الهمسات ١٠")
            await whispers.whisper_rate_command(message)
            message.reply.assert_awaited_once_with("✅ تم تعديل حد الهمسات إلى 10 في الدقيقة")
            bad = self.group_message("حد الهمسات 500")
            await whispers.whisper_rate_command(bad)
            self.assertIn("⚠️", bad.reply.await_args.args[0])
            show = self.group_message("حد الهمسات")
            await whispers.whisper_rate_command(show)
            self.assertIn("10", show.reply.await_args.args[0])
        self.assertEqual(await whispers._rate_limit(99), 10)
        self.assertTrue(await whispers._rate_allowed(99, 44))
        self.assertIn("10 همسات", await whispers._rate_text(99))
        # استثناء عضو بالرد: ما يوقفه الحد أبداً
        target = SimpleNamespace(from_user=SimpleNamespace(id=55, full_name="سارة"))
        with patch.object(whispers, "power", new=AsyncMock(return_value=whispers.ROLE_POWER["مدير"])):
            message = self.group_message("استثناء همسات", reply_to=target)
            await whispers.whisper_exempt_command(message)
            message.reply.assert_awaited_once_with("✅ تم استثناء سارة من حد الهمسات")
            listing = self.group_message("المستثنين من الهمسات")
            await whispers.whisper_exempt_list(listing)
            self.assertIn("سارة", listing.reply.await_args.args[0])
        for _ in range(30):
            self.assertTrue(await whispers._rate_allowed(99, 55))
        with patch.object(whispers, "power", new=AsyncMock(return_value=whispers.ROLE_POWER["مدير"])):
            message = self.group_message("الغاء استثناء همسات", reply_to=target)
            await whispers.whisper_exempt_command(message)
            message.reply.assert_awaited_once_with("⛔ تم إلغاء استثناء سارة من حد الهمسات")
        self.assertFalse(await whispers._rate_exempt(99, 55))

    def test_rate_and_exempt_commands_match_their_texts_only(self):
        self.assertTrue(whispers._RATE_CMD.match("حد الهمسات 5"))
        self.assertTrue(whispers._RATE_CMD.match(".حد الهمسات"))
        self.assertFalse(whispers._RATE_CMD.match("حد الهمسات كثير جدا"))
        self.assertFalse(whispers._EXEMPT_CMD.match("استثناء"))
        self.assertTrue(whispers._EXEMPT_CMD.match("استثناء همسات @sara"))
        self.assertTrue(whispers._EXEMPT_CMD.match("الغاء استثناء همسات").group(1))

    def test_long_text_splits_into_popup_pages_without_changing_the_words(self):
        text = " ".join(f"كلمة{i}" for i in range(90))            # ~ 530 حرف
        pages = whispers._pages(text)
        self.assertGreater(len(pages), 2)
        self.assertTrue(all(whispers._utf16_len(p) <= whispers.POPUP_MAX for p in pages))
        self.assertEqual(" ".join(pages), text)
        self.assertEqual(whispers._pages("secret"), ["secret"])
        emoji = "😀" * 150                                           # كل وحدة = 2 بالحساب حق تلجرام
        self.assertTrue(all(whispers._utf16_len(p) <= 200 for p in whispers._pages(emoji)))
        self.assertEqual("".join(whispers._pages(emoji)), emoji)

    async def test_long_text_whisper_reads_in_group_page_by_page(self):
        text = " ".join(f"سطر{i}" for i in range(80))
        whisper_id = await self.make_whisper(state="sent", content=text)
        await db.execute("UPDATE whispers SET group_notification_message_id=803,sent_at=1 WHERE id=?", (whisper_id,))
        whisper = await whispers._get_whisper(whisper_id)
        pages = whispers._pages(text)
        markup = whispers._group_recipient_keyboard("zeena_bot", whisper_id, whisper)
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, f"wh:read:{whisper_id}")
        self.assertEqual(markup.inline_keyboard[0][0].text, f"👁️ رؤية الهمسة ({len(pages)} صفحات)")
        seen = []
        for _ in range(len(pages) + 1):
            query, bot = self.callback_fixture(whisper_id, user_id=22, chat_id=99, action="read",
                                               chat_type="supergroup", message_id=803)
            bot.get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
            with patch.object(whispers, "_send_content", new=AsyncMock()) as send_content:
                await whispers.whisper_callback(query)
            send_content.assert_not_awaited()
            seen.append(query.answer.await_args.args[0])
        self.assertEqual(seen, pages + [pages[0]])                  # بعد الأخيرة ترجع للأولى
        self.assertNotIn("همستك", "".join(seen))                     # النص مثل ما كتبه بالضبط

    async def test_bare_h_starts_a_whisper_for_everyone(self):
        message = SimpleNamespace(
            text="ه", chat=SimpleNamespace(id=99, type="supergroup", title="اختبار"),
            from_user=SimpleNamespace(id=11, is_bot=False, full_name="المرسل", username=None),
            reply_to_message=None, entities=None, caption_entities=None,
            delete=AsyncMock(), answer=AsyncMock(),
        )
        whispers._whisper_rate.clear()
        with patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)):
            await whispers.whisper_start(message)
        message.delete.assert_not_awaited()
        row = await db.one("SELECT id,recipient_id,recipient_name,state FROM whispers WHERE sender_id=11")
        self.assertEqual(row[1:], (0, "الجميع", "choosing_type"))
        self.assertEqual(await whispers._public_info(row[0]), (None, 0))
        self.assertIn("همسة للجميع", message.answer.await_args.args[0])
        self.assertEqual(message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,
                         f"wh:type:{row[0]}:t")

    async def make_public(self, *, content="للكل", content_type="text"):
        whisper_id = await self.make_whisper(state="draft_ready", content=content, content_type=content_type,
                                             recipient=0)
        await db.execute("UPDATE whispers SET recipient_name='الجميع' WHERE id=?", (whisper_id,))
        await db.execute("INSERT INTO whisper_public(whisper_id,max_viewers,chosen) VALUES(?,NULL,0)", (whisper_id,))
        return whisper_id

    def public_bot(self):
        return SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=803)),
            edit_message_text=AsyncMock(), delete_message=AsyncMock(),
            get_me=AsyncMock(return_value=SimpleNamespace(username="zeena_bot")),
        )

    async def test_public_whisper_asks_audience_then_posts_card_without_private_notice(self):
        whisper_id = await self.make_public()
        query, _ = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="send")
        bot = self.public_bot()
        query.bot = bot
        await whispers.whisper_callback(query)
        self.assertEqual(bot.send_message.await_args.args[1], "👥 مين يشوف الهمسة؟")
        self.assertEqual((await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0], "draft_ready")
        query, _ = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="aud")
        query.data += ":0"
        bot = self.public_bot()
        query.bot = bot
        await whispers.whisper_callback(query)
        chats = [c.args[0] for c in bot.send_message.await_args_list]
        self.assertEqual(chats, [99, 11])                                # البطاقة + تأكيد للمرسل، ولا شي لـ 0
        self.assertIn("همسة للجميع", bot.send_message.await_args_list[0].args[1])
        self.assertIn("للجميع", bot.send_message.await_args_list[1].args[1])
        self.assertEqual((await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0], "sent")
        # أي عضو يفتحها، وما أحد ينكشف
        for user in (33, 44, 55):
            query, bot = self.callback_fixture(whisper_id, user_id=user, chat_id=99, action="read",
                                               chat_type="supergroup", message_id=803)
            await whispers.whisper_callback(query)
            query.answer.assert_awaited_once_with("للكل", show_alert=True)
            bot.send_message.assert_not_awaited()

    async def test_public_whisper_for_first_n_people_only(self):
        whisper_id = await self.make_public()
        query, _ = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="aud")
        query.data += ":2"
        query.bot = self.public_bot()
        await whispers.whisper_callback(query)
        self.assertEqual(await whispers._public_info(whisper_id), (2, 1))
        card = query.bot.send_message.await_args_list[0].args[1]
        self.assertIn("لأول 2", card)

        async def press(user):
            q, bot = self.callback_fixture(whisper_id, user_id=user, chat_id=99, action="read",
                                           chat_type="supergroup", message_id=803)
            bot.get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
            await whispers.whisper_callback(q)
            return q.answer.await_args.args[0], bot
        self.assertEqual((await press(33))[0], "للكل")
        answer, bot = await press(44)
        self.assertEqual(answer, "للكل")
        self.assertIn("اكتمل العدد", bot.edit_message_text.await_args.kwargs["text"])
        self.assertIn("اكتمل عدد", (await press(55))[0])
        self.assertEqual((await press(33))[0], "للكل")                   # اللي شافها يرجع يفتحها
        self.assertEqual((await press(11))[0], "للكل")                   # المرسل ما ينحسب
        self.assertEqual(await whispers._public_views(whisper_id), 2)

    async def test_public_whisper_custom_count_typed_in_private(self):
        whisper_id = await self.make_public()
        query, _ = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="audn")
        query.bot = self.public_bot()
        await whispers.whisper_callback(query)
        self.assertIn("اكتب العدد", query.message.edit_text.await_args.args[0])
        message = SimpleNamespace(text="٧", chat=SimpleNamespace(id=11, type="private"),
                                  from_user=SimpleNamespace(id=11), answer=AsyncMock(), bot=self.public_bot())
        self.assertTrue(await whispers.AudienceNumberFilter()(message))
        await whispers.whisper_audience_number(message)
        self.assertEqual(await whispers._public_info(whisper_id), (7, 1))
        self.assertEqual((await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0], "sent")
        self.assertFalse(await whispers.AudienceNumberFilter()(message))

    async def test_public_media_whisper_opens_privately_for_anyone(self):
        whisper_id = await self.make_public(content_type="photo")
        await db.execute("UPDATE whispers SET state='sent' WHERE id=?", (whisper_id,))
        await db.execute("UPDATE whisper_public SET chosen=1 WHERE whisper_id=?", (whisper_id,))
        message = SimpleNamespace(text=f"/start whisper_read_{whisper_id}", chat=SimpleNamespace(type="private", id=33),
                                  from_user=SimpleNamespace(id=33), answer=AsyncMock(), bot=self.public_bot())
        with patch.object(whispers, "_send_content", new=AsyncMock()) as send_content, \
                patch.object(whispers, "_expose_whisper_attempt", new=AsyncMock()) as expose:
            await whispers.whisper_read_private_start(message)
        send_content.assert_awaited_once()
        self.assertEqual(send_content.await_args.args[1], 33)
        expose.assert_not_awaited()

    async def test_locked_text_whisper_popup_stays_closed(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute("UPDATE whispers SET group_notification_message_id=803,sent_at=1,locked=1 WHERE id=?",
                         (whisper_id,))
        query, _bot = self.callback_fixture(whisper_id, user_id=22, chat_id=99, action="read",
                                            chat_type="supergroup", message_id=803)
        await whispers.whisper_callback(query)
        query.answer.assert_awaited_once_with(whispers.LOCKED_TEXT, show_alert=True)

    async def test_whisper_back_button_starts_a_whisper_to_the_sender(self):
        whisper_id = await self.make_whisper(state="sent")
        message = SimpleNamespace(text=f"/start whisper_to_{whisper_id}", chat=SimpleNamespace(type="private", id=22),
                                  from_user=SimpleNamespace(id=22, full_name="المستلم", username=None),
                                  answer=AsyncMock())
        with patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)):
            await whispers.whisper_back_start(message)
        row = await db.one("SELECT sender_id,recipient_id,group_id,state FROM whispers ORDER BY id DESC LIMIT 1")
        self.assertEqual(row, (22, 11, 99, "choosing_type"))
        text = message.answer.await_args.args[0]
        self.assertIn("تم تحديد الهمسة لـ", text)
        self.assertIn("المرسل", text)
        self.assertIn("wh:type:", message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data)
        own = SimpleNamespace(text=f"/start whisper_to_{whisper_id}", chat=SimpleNamespace(type="private", id=11),
                              from_user=SimpleNamespace(id=11, full_name="المرسل", username=None), answer=AsyncMock())
        await whispers.whisper_back_start(own)
        self.assertIn("لنفسك", own.answer.await_args.args[0])

    async def test_type_prompt_does_not_scare_the_sender(self):
        target = SimpleNamespace(id=22, full_name="سارة", username=None)
        message = SimpleNamespace(chat=SimpleNamespace(id=99, title="اختبار"),
                                  from_user=SimpleNamespace(id=11, full_name="علي", username=None),
                                  answer=AsyncMock())
        await whispers._create_whisper(message, target)
        text = message.answer.await_args.args[0]
        self.assertEqual(text, '💌 تم تحديد الهمسة لـ <a href="tg://user?id=22">سارة</a>')
        self.assertNotIn("لن يظهر", text)

    async def test_delivery_is_owner_claimed_and_persists_private_and_group_notices(self):
        whisper_id = await self.make_whisper()
        private_notice = SimpleNamespace(message_id=700)
        group_card = SimpleNamespace(message_id=701)
        bot = AsyncMock()
        with (
            patch.object(whispers, "_send_whisper_notice", new=AsyncMock(return_value=private_notice)) as send_private,
            patch.object(whispers, "_send_group_whisper_card", new=AsyncMock(return_value=group_card)) as send_group,
        ):
            self.assertTrue(await whispers._deliver_whisper(bot, whisper_id, 11))
            self.assertFalse(await whispers._deliver_whisper(bot, whisper_id, 11))
        send_private.assert_awaited_once()
        send_group.assert_awaited_once()
        state, notice_id, group_notice_id, sent_at = await db.one(
            "SELECT state,notification_message_id,group_notification_message_id,sent_at "
            "FROM whispers WHERE id=?", (whisper_id,)
        )
        self.assertEqual((state, notice_id, group_notice_id), ("sent", 700, 701))
        self.assertIsNotNone(sent_at)

    async def test_only_recipient_can_open_and_read_event_notifies_sender(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute(
            "UPDATE whispers SET notification_message_id=701,sent_at=1 WHERE id=?", (whisper_id,)
        )
        query, bot = self.callback_fixture(whisper_id, user_id=22, chat_id=22, action="read")
        content = SimpleNamespace(message_id=702)
        with patch.object(whispers, "_send_content", new=AsyncMock(return_value=content)):
            await whispers.whisper_callback(query)
        state, read_message_id, read_at = await db.one(
            "SELECT state,read_message_id,read_at FROM whispers WHERE id=?", (whisper_id,)
        )
        self.assertEqual((state, read_message_id), ("sent", 702))
        self.assertIsNotNone(read_at)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 11)
        query.answer.assert_awaited_once()

    async def test_media_group_card_only_delivers_content_to_recipient_private_chat(self):
        whisper_id = await self.make_whisper(state="sent", content_type="photo")
        await db.execute(
            "UPDATE whispers SET notification_message_id=701,group_notification_message_id=803,sent_at=1 "
            "WHERE id=?", (whisper_id,),
        )
        query, bot = self.callback_fixture(
            whisper_id, user_id=22, chat_id=99, action="read",
            chat_type="supergroup", message_id=803,
        )
        bot.send_message = AsyncMock()
        bot.edit_message_text = AsyncMock()
        content = SimpleNamespace(message_id=902)
        with patch.object(whispers, "_send_content", new=AsyncMock(return_value=content)) as send_content:
            await whispers.whisper_callback(query)
        send_content.assert_awaited_once()
        self.assertEqual(send_content.await_args.args[1], 22)
        self.assertEqual(send_content.await_args.args[4], "file-id")
        query.message.edit_text.assert_awaited_once_with(
            "✅ تمت قراءة الهمسة الخاصة.", reply_markup=None
        )
        self.assertEqual((await db.one(
            "SELECT read_message_id FROM whispers WHERE id=?", (whisper_id,)
        ))[0], 902)

    async def test_group_card_deep_link_reveals_only_in_recipient_private_chat(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute(
            "UPDATE whispers SET group_notification_message_id=803,sent_at=1 WHERE id=?",
            (whisper_id,),
        )
        bot = SimpleNamespace(
            send_message=AsyncMock(), edit_message_text=AsyncMock(),
        )
        message = SimpleNamespace(
            text=f"/start whisper_read_{whisper_id}",
            chat=SimpleNamespace(type="private", id=22),
            from_user=SimpleNamespace(id=22),
            bot=bot,
            answer=AsyncMock(),
        )
        content = SimpleNamespace(message_id=902)
        with patch.object(whispers, "_send_content", new=AsyncMock(return_value=content)) as send_content:
            await whispers.whisper_read_private_start(message)
        send_content.assert_awaited_once()
        self.assertEqual(send_content.await_args.args[1], 22)
        self.assertEqual(send_content.await_args.args[3], "secret")
        bot.edit_message_text.assert_awaited_once_with(
            chat_id=99, message_id=803,
            text="✅ تمت قراءة الهمسة الخاصة.", reply_markup=None,
        )
        self.assertEqual(bot.send_message.await_args.args[0], 11)
        self.assertEqual((await db.one(
            "SELECT read_message_id FROM whispers WHERE id=?", (whisper_id,)
        ))[0], 902)

    async def test_confirmed_delete_retracts_only_selected_delivery_and_record(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute(
            "UPDATE whispers SET notification_message_id=801,read_message_id=802,"
            "group_notification_message_id=803 WHERE id=?",
            (whisper_id,),
        )
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="delete_yes")
        bot.delete_message = AsyncMock()
        await whispers.whisper_callback(query)
        self.assertIsNone(await db.one("SELECT id FROM whispers WHERE id=?", (whisper_id,)))
        self.assertEqual(bot.delete_message.await_count, 3)
        self.assertEqual(bot.delete_message.await_args_list[0].args, (22, 801))
        self.assertEqual(bot.delete_message.await_args_list[1].args, (22, 802))
        self.assertEqual(bot.delete_message.await_args_list[2].args, (99, 803))

    async def test_media_delivery_maps_each_supported_type_to_telegram_method(self):
        methods = {
            "photo": "send_photo", "video": "send_video", "video_note": "send_video_note",
            "audio": "send_audio", "voice": "send_voice", "document": "send_document",
            "animation": "send_animation", "sticker": "send_sticker",
        }
        bot = SimpleNamespace(**{name: AsyncMock() for name in methods.values()})
        for content_type, method_name in methods.items():
            with self.subTest(content_type=content_type):
                await whispers._send_content(bot, 22, content_type, "", "file-id", "caption")
                getattr(bot, method_name).assert_awaited()
                self.assertEqual(getattr(bot, method_name).await_args.kwargs[content_type], "file-id")

    async def test_non_recipient_gets_private_ownership_error_and_sender_alert(self):
        whisper_id = await self.make_whisper(state="sent")
        query, bot = self.callback_fixture(whisper_id, user_id=33, chat_id=33, action="read")
        await whispers.whisper_callback(query)
        query.answer.assert_awaited_once_with("الهمسة لا تخصك.", show_alert=True)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 11)
        self.assertEqual((await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0], "sent")

    async def test_private_deep_link_attempt_by_non_recipient_is_exposed(self):
        whisper_id = await self.make_whisper(state="sent")
        bot = SimpleNamespace(send_message=AsyncMock())
        message = SimpleNamespace(
            chat=SimpleNamespace(type="private"),
            from_user=SimpleNamespace(id=33, full_name="متطفل"),
            text=f"/start whisper_read_{whisper_id}",
            bot=bot,
            answer=AsyncMock(),
        )
        await whispers.whisper_read_private_start(message)
        message.answer.assert_awaited_once_with("رابط الهمسة غير صالح أو لا يخصك.")
        self.assertEqual(bot.send_message.await_count, 2)
        self.assertEqual(bot.send_message.await_args_list[0].args[0], 11)
        self.assertEqual(bot.send_message.await_args_list[1].args[0], 99)
        self.assertIn("انكشف", bot.send_message.await_args_list[1].args[1])
        self.assertNotIn("secret", bot.send_message.await_args_list[1].args[1])

    async def test_non_recipient_on_group_card_is_exposed_without_revealing_content(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute(
            "UPDATE whispers SET group_notification_message_id=701 WHERE id=?", (whisper_id,)
        )
        query, bot = self.callback_fixture(
            whisper_id, user_id=33, chat_id=99, action="read", chat_type="supergroup", message_id=701
        )
        query.from_user.full_name = "متطفل"
        await whispers.whisper_callback(query)
        self.assertEqual(bot.send_message.await_count, 2)
        self.assertEqual(bot.send_message.await_args_list[0].args[0], 11)
        exposed = bot.send_message.await_args_list[1]
        self.assertEqual(exposed.args[0], 99)
        self.assertIn("متطفل", exposed.args[1])
        self.assertIn("انكشف", exposed.args[1])
        self.assertNotIn("secret", exposed.args[1])
        self.assertEqual((await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0], "sent")

    async def test_text_input_and_confirmed_edit_update_persistent_content(self):
        whisper_id = await self.make_whisper(state="awaiting_text", content="old")
        await db.execute("UPDATE whispers SET expires_at=9999999999 WHERE id=?", (whisper_id,))
        await whispers._set_input_session(11, whisper_id)
        message = self.input_message(text="new private text")
        with patch.object(whispers, "_present_whisper", new=AsyncMock(return_value=True)):
            await whispers.whisper_content_input(message)
        state, content = await db.one("SELECT state,text_content FROM whispers WHERE id=?", (whisper_id,))
        self.assertEqual((state, content), ("draft_ready", "new private text"))

        await db.execute(
            "UPDATE whispers SET state='confirm_edit',pending_content_type='text',pending_text='replacement' WHERE id=?",
            (whisper_id,),
        )
        query, _bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="confirm_edit")
        with patch.object(whispers, "_present_whisper", new=AsyncMock(return_value=True)):
            await whispers.whisper_callback(query)
        state, content = await db.one("SELECT state,text_content FROM whispers WHERE id=?", (whisper_id,))
        self.assertEqual((state, content), ("draft_ready", "replacement"))

    async def test_edit_accepts_text_even_if_media_button_was_chosen(self):
        whisper_id = await self.make_whisper(state="editing_media", content="old")
        await db.execute("UPDATE whispers SET expires_at=9999999999,sent_at=1 WHERE id=?", (whisper_id,))
        await whispers._set_input_session(11, whisper_id)
        message = self.input_message(text="نص جديد")
        with patch.object(whispers, "_present_whisper", new=AsyncMock(return_value=True)):
            await whispers.whisper_content_input(message)
        row = await db.one("SELECT state,pending_content_type,pending_text FROM whispers WHERE id=?", (whisper_id,))
        self.assertEqual(row, ("confirm_edit", "text", "نص جديد"))
        for call in message.answer.await_args_list:
            self.assertNotIn("صورة", call.args[0])

    async def test_confirmed_edit_of_sent_whisper_edits_same_group_card(self):
        whisper_id = await self.make_whisper(state="confirm_edit", content="old")
        await db.execute(
            "UPDATE whispers SET pending_content_type='text',pending_text='الجديد',sent_at=5,read_at=6,"
            "group_notification_message_id=701,notification_message_id=801 WHERE id=?",
            (whisper_id,),
        )
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="confirm_edit")
        bot.get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
        bot.delete_message = AsyncMock()
        with patch.object(whispers, "_wipe_sender_trail", new=AsyncMock()), \
                patch.object(whispers, "_deliver_whisper", new=AsyncMock()) as deliver:
            await whispers.whisper_callback(query)
        deliver.assert_not_awaited()
        bot.delete_message.assert_not_awaited()                     # البطاقة ما تنحذف
        card = bot.edit_message_text.await_args_list[0].kwargs
        self.assertEqual((card["chat_id"], card["message_id"]), (99, 701))
        self.assertIn("غير مقروءة", card["text"])
        row = await db.one(
            "SELECT state,text_content,read_at,group_notification_message_id,sent_at FROM whispers WHERE id=?",
            (whisper_id,),
        )
        self.assertEqual(row, ("sent", "الجديد", None, 701, 5))
        self.assertIn("بنفس رسالتها", bot.send_message.await_args.args[1])

    async def test_confirmed_edit_falls_back_when_card_cannot_be_edited(self):
        from aiogram.exceptions import TelegramAPIError
        from aiogram.methods import EditMessageText

        whisper_id = await self.make_whisper(state="confirm_edit", content="old")
        await db.execute(
            "UPDATE whispers SET pending_content_type='text',pending_text='new',sent_at=5,"
            "group_notification_message_id=701 WHERE id=?",
            (whisper_id,),
        )
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="confirm_edit")
        bot.get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
        bot.edit_message_text.side_effect = TelegramAPIError(
            method=EditMessageText(text="x"), message="message to edit not found",
        )
        bot.delete_message = AsyncMock()
        with patch.object(whispers, "_wipe_sender_trail", new=AsyncMock()), \
                patch.object(whispers, "_deliver_whisper", new=AsyncMock(return_value=True)) as deliver:
            await whispers.whisper_callback(query)
        deliver.assert_awaited_once()

    async def test_sender_on_any_card_in_group_only_sees_popup(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute("UPDATE whispers SET group_notification_message_id=701 WHERE id=?", (whisper_id,))
        query, bot = self.callback_fixture(
            whisper_id, user_id=11, chat_id=99, action="read", chat_type="supergroup", message_id=650,
        )
        await whispers.whisper_callback(query)
        self.assertEqual(query.answer.await_args.args[0], "secret")
        bot.send_message.assert_not_awaited()                      # لا فضح ولا إشعار قراءة
        bot.edit_message_text.assert_not_awaited()
        self.assertIsNone((await db.one("SELECT read_at FROM whispers WHERE id=?", (whisper_id,)))[0])

    async def test_expired_input_is_not_saved_and_reopens_type_selection(self):
        whisper_id = await self.make_whisper(state="awaiting_text")
        await db.execute("UPDATE whispers SET expires_at=1 WHERE id=?", (whisper_id,))
        await whispers._set_input_session(11, whisper_id)
        message = self.input_message(text="late private text")
        accepted = await whispers.PendingWhisperInputFilter()(message)
        self.assertTrue(accepted)
        state = (await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0]
        self.assertEqual(state, "choosing_type")
        message.answer.assert_awaited_once()

    async def test_whispers_can_be_disabled_and_custom_emoji_entities_are_preserved(self):
        self.assertTrue(await whispers._whispers_enabled(99))
        await db.execute(
            "INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(99,'whispers',0)"
        )
        self.assertFalse(await whispers._whispers_enabled(99))
        source = MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id="emoji-file")
        raw = whispers._serialize_entities([source])
        restored = whispers._message_entities(raw)
        self.assertEqual(restored[0].type, "custom_emoji")
        self.assertEqual(restored[0].custom_emoji_id, "emoji-file")
        bot = SimpleNamespace(send_message=AsyncMock())
        await whispers._send_content(bot, 22, "text", "🙂", None, "", raw)
        self.assertEqual(bot.send_message.await_args.kwargs["entities"][0].custom_emoji_id, "emoji-file")
        self.assertIsNone(bot.send_message.await_args.kwargs["parse_mode"])

    async def test_media_selection_has_real_type_specific_callbacks(self):
        keyboard = whispers._type_keyboard(42)
        values = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(values, ["wh:type:42:t", "wh:type:42:m", "wh:delete:42"])
        self.assertEqual(len(keyboard.inline_keyboard[0]), 2)
        media = SimpleNamespace(
            photo=[SimpleNamespace(width=100, height=100, file_id="photo-id")], caption="صورة",
            caption_entities=None,
            video=None, video_note=None, audio=None, voice=None, document=None, animation=None,
            sticker=None, text=None,
        )
        self.assertEqual(whispers._extract_message_content(media), ("photo", "", "photo-id", "صورة", "[]"))
        sticker = SimpleNamespace(
            photo=None, video=None, video_note=None, audio=None, voice=None, document=None,
            animation=None, text=None, sticker=SimpleNamespace(file_id="animated-sticker"),
            caption=None, caption_entities=None,
        )
        self.assertEqual(
            whispers._extract_message_content(sticker),
            ("sticker", "", "animated-sticker", "", "[]"),
        )

    # ── حذف المحتوى عند المرسل + قفل/فتح/حذف همستي ──
    def group_command(self, text, *, user_id=11, chat_id=99):
        bot = SimpleNamespace(
            delete_message=AsyncMock(), edit_message_text=AsyncMock(), send_message=AsyncMock(),
            get_me=AsyncMock(return_value=SimpleNamespace(username="zeena_bot")),
        )
        return SimpleNamespace(
            text=text, chat=SimpleNamespace(id=chat_id, type="supergroup"),
            from_user=SimpleNamespace(id=user_id, is_bot=False),
            reply=AsyncMock(), answer=AsyncMock(), bot=bot,
        )

    async def test_trail_survives_restart_and_is_wiped_on_send(self):
        whisper_id = await self.make_whisper(state="draft_ready", content="سر")
        await whispers._persist_trail(whisper_id, 610, 611)
        whispers._SENDER_TRAIL.clear()                       # كأن البوت رجع اشتغل
        bot = SimpleNamespace(delete_message=AsyncMock())
        await whispers._wipe_sender_trail(bot, 11, whisper_id, 612)
        self.assertEqual([c.args for c in bot.delete_message.await_args_list], [(11, 610), (11, 611), (11, 612)])
        self.assertIsNone(await db.one("SELECT 1 FROM whisper_trail WHERE whisper_id=?", (whisper_id,)))

    async def test_manage_sent_whisper_does_not_show_content_again(self):
        whisper_id = await self.make_whisper(state="sent", content="محتوى سري")
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="manage")
        await whispers.whisper_callback(query)
        text = bot.send_message.await_args.args[1]
        self.assertNotIn("محتوى سري", text)
        self.assertIn("حُذف محتواها", text)

    async def test_lock_blocks_reading_until_unlocked(self):
        whisper_id = await self.make_whisper(state="sent", content="سر")
        await db.execute("UPDATE whispers SET group_notification_message_id=77 WHERE id=?", (whisper_id,))
        lock = self.group_command("قفل همستي")
        await whispers.my_whisper_command(lock)
        self.assertEqual(lock.reply.await_args.args[0], "🔒 تم قفل همستك")
        self.assertIn("🔒", lock.bot.edit_message_text.await_args.kwargs["text"])
        status, _w, _c = await whispers._reveal_whisper_content(SimpleNamespace(), whisper_id, 22)
        self.assertEqual(status, "locked")
        start = SimpleNamespace(chat=SimpleNamespace(type="private"), from_user=SimpleNamespace(id=22),
                                text=f"/start whisper_read_{whisper_id}", answer=AsyncMock(), bot=SimpleNamespace())
        await whispers.whisper_read_private_start(start)
        self.assertEqual(start.answer.await_args.args[0], whispers.LOCKED_TEXT)
        unlock = self.group_command(".فتح همستي")
        await whispers.my_whisper_command(unlock)
        self.assertEqual(unlock.reply.await_args.args[0], "🔓 تم فتح همستك")
        self.assertEqual((await db.one("SELECT locked FROM whispers WHERE id=?", (whisper_id,)))[0], 0)

    async def test_lock_targets_only_the_senders_last_whisper_in_this_group(self):
        first = await self.make_whisper(state="sent")
        last = await self.make_whisper(state="sent")
        other = await self.make_whisper(state="sent", sender=33)
        await whispers.my_whisper_command(self.group_command("قفل همستي"))
        rows = dict(await db.all_rows("SELECT id,locked FROM whispers"))
        self.assertEqual((rows[first], rows[last], rows[other]), (0, 1, 0))
        empty = self.group_command("قفل همستي", chat_id=12345)
        await whispers.my_whisper_command(empty)
        self.assertIn("ما عندك همسة", empty.reply.await_args.args[0])

    async def test_delete_my_whisper_removes_it_from_group_and_recipient(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute("UPDATE whispers SET notification_message_id=41,group_notification_message_id=42 WHERE id=?",
                         (whisper_id,))
        message = self.group_command("حذف همستي")
        await whispers.my_whisper_command(message)
        deleted = [c.args for c in message.bot.delete_message.await_args_list]
        self.assertIn((22, 41), deleted)
        self.assertIn((99, 42), deleted)
        self.assertIsNone(await db.one("SELECT 1 FROM whispers WHERE id=?", (whisper_id,)))
        self.assertEqual(message.reply.await_args.args[0], "🗑 تم حذف همستك")

    def test_my_whisper_commands_are_exact(self):
        self.assertEqual(whispers._my_whisper_command(".قفل همستي"), "قفل همستي")
        self.assertEqual(whispers._my_whisper_command("حذف  همستي"), "حذف همستي")
        self.assertEqual(whispers._my_whisper_command("قفل همستي يا ناس"), "")
        self.assertEqual(whispers._my_whisper_command("قفل الهمس"), "")

    @staticmethod
    def input_message(*, text):
        return SimpleNamespace(
            text=text,
            photo=None, video=None, video_note=None, audio=None, voice=None,
            document=None, animation=None, caption=None, entities=None, caption_entities=None,
            chat=SimpleNamespace(type="private", id=11),
            from_user=SimpleNamespace(id=11, is_bot=False),
            reply=AsyncMock(), answer=AsyncMock(), delete=AsyncMock(),
            bot=SimpleNamespace(),
        )

    @staticmethod
    def callback_fixture(whisper_id, *, user_id, chat_id, action, chat_type="private", message_id=701):
        query = SimpleNamespace(
            from_user=SimpleNamespace(id=user_id),
            data=f"wh:{action}:{whisper_id}",
            message=SimpleNamespace(
                chat=SimpleNamespace(id=chat_id, type=chat_type),
                message_id=message_id,
                edit_text=AsyncMock(), edit_reply_markup=AsyncMock(),
            ),
            answer=AsyncMock(),
        )
        bot = SimpleNamespace(
            send_message=AsyncMock(), edit_message_text=AsyncMock(),
        )
        query.bot = bot
        return query, bot


if __name__ == "__main__":
    unittest.main()
