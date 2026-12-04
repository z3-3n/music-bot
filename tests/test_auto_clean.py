import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import auto_clean as ac
from zina import db

GROUP = -100777


def msg(message_id=1, user_id=10, **fields):
    base = dict(
        message_id=message_id, chat=SimpleNamespace(id=GROUP, type="supergroup"),
        from_user=SimpleNamespace(id=user_id, is_bot=False), text=None, caption=None,
        entities=None, caption_entities=None, sender_chat=None, is_automatic_forward=None,
        reply=AsyncMock(), answer=AsyncMock(), delete=AsyncMock(), edit_date=None,
    )
    base.update(fields)
    return SimpleNamespace(**base)


def bot():
    return SimpleNamespace(
        delete_messages=AsyncMock(), delete_message=AsyncMock(),
        send_message=AsyncMock(return_value=SimpleNamespace(message_id=999)),
    )


class ClassifierTests(unittest.TestCase):
    def test_types(self):
        self.assertEqual(ac.clean_types(msg(photo=[1])), {"photos"})
        self.assertEqual(ac.clean_types(msg(animation=1, document=1)), {"animations"})
        self.assertEqual(ac.clean_types(msg(document=1)), {"documents"})
        self.assertEqual(
            ac.clean_types(msg(sticker=SimpleNamespace(premium_animation=1, custom_emoji_id=None))),
            {"stickers", "premium_stickers"},
        )
        self.assertEqual(ac.clean_types(msg(text="شوف https://x.com")), {"links"})
        self.assertEqual(ac.clean_types(msg(text="كلم @someone")), {"usernames"})
        self.assertIn("spoiler", ac.clean_types(msg(photo=[1], has_media_spoiler=True)))
        self.assertIn("forwards", ac.clean_types(msg(text="x", forward_origin=1)))
        self.assertIn("quotes", ac.clean_types(msg(text="x", reply_to_message=1)))
        self.assertEqual(ac.clean_types(msg(text="عدلت", edit_date=5)), {"edited"})
        self.assertEqual(ac.clean_types(msg(voice=1)), {"voice"})
        self.assertEqual(ac.clean_types(msg(audio=1)), {"audios"})
        self.assertEqual(ac.clean_types(msg(video=1)), {"videos"})
        self.assertEqual(ac.clean_types(msg(text="سلام")), set())

    def test_every_type_the_user_listed_has_a_button(self):
        labels = set(ac.TYPE_LABELS.values())
        for wanted in ("الفيديو", "الملصقات", "الملصقات المميزة", "المتحركة", "البصمات", "الصوت", "الملفات",
                       "الصور", "الروابط", "المعرفات", "التشويش", "الاقتباس", "التوجيه", "الرسائل المعدلة"):
            self.assertIn(wanted, labels)


class AutoCleanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "clean.sqlite3"))
        self.patch.start()
        await db.init_db()
        await ac.init_auto_clean_db()
        ac._SETTINGS_CACHE.clear()
        ac._TRACK.clear()
        self.power = patch.object(ac, "power", new=AsyncMock(return_value=0))
        self.power_mock = self.power.start()
        self.spawn = patch.object(ac, "_spawn", side_effect=lambda coro: coro.close())
        self.spawn.start()
        self.managers = patch.object(ac, "can_manage_exemptions", new=AsyncMock(return_value=False))
        self.managers.start()

    async def asyncTearDown(self):
        self.managers.stop()
        self.spawn.stop()
        self.power.stop()
        self.patch.stop()
        self.tmp.cleanup()

    async def test_defaults_are_all_off_and_nothing_is_deleted(self):
        settings = await ac.get_settings(GROUP)
        self.assertFalse(settings["auto_enabled"] or settings["smart_enabled"] or settings["channels"] or settings["hide_command"])
        self.assertEqual(settings["auto_types"] | settings["smart_types"], set())
        b = bot()
        await ac.process_message(b, msg(photo=[1]))
        self.assertIsNone(await db.one("SELECT 1 FROM clean_queue"))
        self.assertIsNone(await db.one("SELECT 1 FROM clean_smart_buffer"))

    async def test_auto_clean_deletes_selected_types_after_delay_and_spares_exempt(self):
        await ac.update_settings(GROUP, auto_enabled=True, auto_types={"photos"}, delay_seconds=60)
        b = bot()
        await ac.process_message(b, msg(1, photo=[1]))
        await ac.process_message(b, msg(2, text="نص عادي"))
        await ac.process_message(b, msg(3, video=1))
        await db.execute("INSERT INTO exemptions(chat_id,user_id,granted_by) VALUES(?,?,1)", (GROUP, 20))
        await ac.process_message(b, msg(4, user_id=20, photo=[1]))
        rows = await db.all_rows("SELECT message_id,due_at FROM clean_queue")
        self.assertEqual([r[0] for r in rows], [1])
        self.assertAlmostEqual(rows[0][1], time.time() + 60, delta=5)

        await ac.run_due(b, now=time.time() + 10)
        b.delete_messages.assert_not_awaited()
        await ac.run_due(b, now=time.time() + 61)
        b.delete_messages.assert_awaited_once_with(GROUP, [1])
        self.assertIsNone(await db.one("SELECT 1 FROM clean_queue"))

    async def test_smart_clean_flushes_on_count_with_cleaning_message(self):
        await ac.update_settings(GROUP, smart_enabled=True, smart_types={"stickers"}, smart_count=3,
                                 clean_message="تم تنظيف {العدد} رسالة")
        b = bot()
        for message_id in (1, 2):
            await ac.process_message(b, msg(message_id, sticker=SimpleNamespace(premium_animation=None, custom_emoji_id=None)))
        b.delete_messages.assert_not_awaited()
        await ac.process_message(b, msg(3, sticker=SimpleNamespace(premium_animation=None, custom_emoji_id=None)))
        self.assertEqual(sorted(b.delete_messages.await_args.args[1]), [1, 2, 3])
        self.assertEqual(b.send_message.await_args.args[1], "تم تنظيف 3 رسالة")
        self.assertIsNone(await db.one("SELECT 1 FROM clean_smart_buffer"))

    async def test_smart_clean_flushes_on_time_when_count_not_reached(self):
        await ac.update_settings(GROUP, smart_enabled=True, smart_types={"links"}, smart_count=100, delay_seconds=120)
        b = bot()
        await ac.process_message(b, msg(5, text="https://a.b"))
        await ac.run_due(b, now=time.time() + 60)
        b.delete_messages.assert_not_awaited()
        await ac.run_due(b, now=time.time() + 121)
        b.delete_messages.assert_awaited_once_with(GROUP, [5])

    async def test_channel_cleaning_deletes_messages_sent_as_channel_only(self):
        await ac.update_settings(GROUP, channels=True)
        b = bot()
        await ac.process_message(b, msg(7, text="x", sender_chat=SimpleNamespace(id=-1005, type="channel")))
        b.delete_messages.assert_awaited_once_with(GROUP, [7])
        b.delete_messages.reset_mock()
        await ac.process_message(b, msg(8, text="x", sender_chat=SimpleNamespace(id=-1005, type="channel"), is_automatic_forward=True))
        await ac.process_message(b, msg(9, text="x", sender_chat=SimpleNamespace(id=GROUP, type="supergroup")))
        b.delete_messages.assert_not_awaited()

    async def test_panel_opens_only_for_owner_level_and_buttons_toggle(self):
        message = msg(text="التنظيف", bot=bot())
        self.power_mock.return_value = 500  # مالك
        await ac.open_panel(message)
        message.reply.assert_awaited_once()
        message.answer.assert_not_awaited()
        self.power_mock.return_value = 800  # اساسي / صاحب القروب
        await ac.open_panel(message)
        markup = message.answer.await_args.kwargs["reply_markup"]
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn(f"acl:10:{GROUP}:t:auto_enabled", datas)
        self.assertIn(f"acl:10:{GROUP}:types:smart", datas)

        def query(data, user_id=10):
            return SimpleNamespace(data=data, from_user=SimpleNamespace(id=user_id), bot=bot(), answer=AsyncMock(),
                                   message=SimpleNamespace(edit_text=AsyncMock(), delete=AsyncMock()))
        await ac.panel_callbacks(query(f"acl:10:{GROUP}:t:auto_enabled"))
        self.assertTrue((await ac.get_settings(GROUP))["auto_enabled"])
        q = query(f"acl:10:{GROUP}:ty:auto:photos")
        await ac.panel_callbacks(q)
        self.assertEqual((await ac.get_settings(GROUP))["auto_types"], {"photos"})
        self.assertIn("الصور: نعم", [b.text for row in q.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard for b in row])
        await ac.panel_callbacks(query(f"acl:10:{GROUP}:set:delay:900"))
        self.assertEqual((await ac.get_settings(GROUP))["delay_seconds"], 900)
        stranger = query(f"acl:10:{GROUP}:t:channels", user_id=11)
        await ac.panel_callbacks(stranger)
        stranger.answer.assert_awaited_with("هذه اللوحة تخص من فتحها.", show_alert=True)
        self.assertFalse((await ac.get_settings(GROUP))["channels"])

    async def test_text_commands_need_owner_rank_and_parse_values(self):
        self.power_mock.return_value = 100  # مميز: مو صاحب رتبة إدارية
        denied = msg(text="تفعيل التنظيف الذكي", bot=bot())
        await ac.toggle_command(denied)
        self.assertIn("لأصحاب الرتب", denied.reply.await_args.args[0])
        self.assertFalse((await ac.get_settings(GROUP))["smart_enabled"])
        self.power_mock.return_value = 200  # ادمن يقدر يفعّل ويعطّل
        await ac.toggle_command(msg(text=".تفعيل التنظيف الذكي", bot=bot()))
        self.assertTrue((await ac.get_settings(GROUP))["smart_enabled"])
        await ac.toggle_command(msg(text="تعطيل التنظيف الذكي", bot=bot()))
        self.assertFalse((await ac.get_settings(GROUP))["smart_enabled"])
        denied_delay = msg(text="ضع وقت التنظيف 5 دقائق", bot=bot())
        await ac.delay_command(denied_delay)  # الإعدادات تبقى للمالك فما فوق
        self.assertIn("للمالك", denied_delay.reply.await_args.args[0])
        self.power_mock.return_value = 500
        await ac.toggle_command(msg(text=".تفعيل التنظيف الذكي", bot=bot()))
        self.assertTrue((await ac.get_settings(GROUP))["smart_enabled"])
        await ac.toggle_command(msg(text="تفعيل إخفاء الأمر", bot=bot()))
        self.assertTrue((await ac.get_settings(GROUP))["hide_command"])
        for text, seconds in (("ضع وقت التنظيف 5 دقائق", 300), ("ضع وقت التنظيف 30 ثانية", 30),
                              ("ضع وقت التنظيف ٢ ساعة", 7200), ("ضع وقت التنظيف 3", 180)):
            self.assertTrue(ac.DELAY_RE.match(text), text)
            await ac.delay_command(msg(text=text, bot=bot()))
            self.assertEqual((await ac.get_settings(GROUP))["delay_seconds"], seconds, text)
        await ac.count_command(msg(text="ضع عدد التنظيف 30", bot=bot()))
        self.assertEqual((await ac.get_settings(GROUP))["smart_count"], 30)
        await ac.message_command(msg(text="ضع رسالة التنظيف نظفنا {العدد}", bot=bot()))
        self.assertEqual((await ac.get_settings(GROUP))["clean_message"], "نظفنا {العدد}")

    async def test_wipe_type_command_deletes_recent_messages_of_that_type_and_hides_command(self):
        b = bot()
        await db.execute("INSERT INTO exemptions(chat_id,user_id,granted_by) VALUES(?,?,1)", (GROUP, 20))
        for message_id, user_id, fields in ((1, 10, {"photo": [1]}), (2, 10, {"text": "x"}), (3, 11, {"photo": [1]}),
                                            (4, 20, {"photo": [1]})):
            await ac.process_message(b, msg(message_id, user_id=user_id, **fields))
        self.power_mock.return_value = 500
        await ac.update_settings(GROUP, hide_command=True)
        self.assertEqual(ac._wipe_type(".مسح الصور"), "photos")
        self.assertIsNone(ac._wipe_type("مسح الميديا"))
        self.assertIsNone(ac._wipe_type("مسح 10"))
        command = msg(50, text=".مسح الصور", bot=b)
        await ac.wipe_type_command(command)
        self.assertEqual(sorted(b.delete_messages.await_args.args[1]), [1, 3])
        command.delete.assert_awaited_once()
        self.assertIn("تم مسح 2 من الصور", b.send_message.await_args.args[1])


    async def test_dispatcher_routes_wipe_commands_before_the_old_named_list_clear(self):
        from datetime import UTC, datetime

        from aiogram import Bot, Dispatcher
        from aiogram.types import Chat, Message, Update, User

        from zina.command_locks import CommandTextMiddleware
        from zina.owner_commands import router as owner_router

        dispatcher = Dispatcher()
        dispatcher.message.outer_middleware(CommandTextMiddleware())
        dispatcher.message.outer_middleware(ac.AutoCleanMiddleware())
        ac.router._parent_router = None
        owner_router._parent_router = None
        dispatcher.include_router(ac.router)
        dispatcher.include_router(owner_router)
        replies = []

        async def fake_reply(message, text, **k):
            replies.append(text)

        telegram_bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        self.power_mock.return_value = 500
        try:
            with patch("zina.command_locks.record_group_message", new=AsyncMock()), \
                 patch("zina.command_locks._cached_rows", new=AsyncMock(return_value=[])), \
                 patch.object(Message, "reply", new=fake_reply):
                update = Update(update_id=1, message=Message(
                    message_id=5, date=datetime.now(UTC), chat=Chat(id=GROUP, type="supergroup", title="G"),
                    from_user=User(id=10, is_bot=False, first_name="a"), text="مسح الصور",
                ))
                await dispatcher.feed_update(telegram_bot, update)
        finally:
            ac.router._parent_router = None
            owner_router._parent_router = None
            await telegram_bot.session.close()
        self.assertEqual(len(replies), 1)
        self.assertIn("الصور", replies[0])
        self.assertNotIn("غير قابلة للمسح", replies[0])


if __name__ == "__main__":
    unittest.main()
