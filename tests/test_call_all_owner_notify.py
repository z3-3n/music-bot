import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramAPIError
from aiogram.methods import SendPhoto

import zina.call_all as call_all
import zina.owner_notify as owner_notify


def _user(uid=7, name="أحمد", username="ahmed"):
    return SimpleNamespace(id=uid, full_name=name, first_name=name, username=username, is_bot=False)


def _message(text="نادهم", chat_type="supergroup", photos=True):
    bot = SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(id=999)),
        get_user_profile_photos=AsyncMock(return_value=SimpleNamespace(
            photos=[[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="big")]] if photos else [],
        )),
        send_message=AsyncMock(),
    )
    return SimpleNamespace(
        text=text,
        chat=SimpleNamespace(id=-100, type=chat_type),
        from_user=_user(),
        bot=bot,
        reply=AsyncMock(),
        answer=AsyncMock(return_value=SimpleNamespace(message_id=55)),
        answer_photo=AsyncMock(return_value=SimpleNamespace(message_id=50)),
    )


class CallAllTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        call_all._running.clear()
        call_all._last_call.clear()
        self.sleep = patch.object(call_all, "_sleep", new=AsyncMock()).start()
        self.card = patch.object(
            call_all, "identity_card",
            new=AsyncMock(return_value=("CARD-TEXT", "KEYBOARD")),
        ).start()
        self.addCleanup(patch.stopall)

    def _rows(self, ids):
        return patch.object(call_all, "all_rows", new=AsyncMock(return_value=[(uid,) for uid in ids]))

    def test_pattern_is_exact(self):
        for text in ("نادهم", "ناديهم", ".نادهم", ".ناديهم"):
            self.assertRegex(text, call_all.CALL_ALL_PATTERN)
        for text in ("نادهم يا", "نادي", "قال نادهم"):
            self.assertNotRegex(text, call_all.CALL_ALL_PATTERN)

    def test_hidden_mentions_show_nothing_visible(self):
        text = call_all.hidden_mentions([1, 2])
        self.assertEqual(text, '<a href="tg://user?id=1">\u200c</a><a href="tg://user?id=2">\u200c</a>')

    async def test_three_messages_at_most_and_not_empty(self):
        m = _message()
        members = [7, 999] + list(range(10, 22))  # المنادي والبوت ما ينذكرون (12 عضو)
        with self._rows(members):
            await call_all.call_everyone(m)
        m.answer_photo.assert_awaited_once()
        args, kwargs = m.answer_photo.await_args
        self.assertEqual(args[0], "big")
        caption = kwargs["caption"]
        self.assertTrue(caption.startswith("📣 <b>نداء للجميع</b>"))
        self.assertIn("CARD-TEXT", caption)
        self.assertEqual(kwargs["reply_markup"], "KEYBOARD")
        mentioned = [int(part.split('"')[0]) for part in caption.split("tg://user?id=")[1:]]
        self.card.assert_awaited_once_with(m.bot, -100, m.from_user)
        sent = m.bot.send_message.await_args_list
        self.assertEqual(len(sent), 2)                 # R65: 3 رسائل بالكثير (البطاقة + 2)
        for number, call in enumerate(sent, 2):
            text = call.args[1]
            self.assertTrue(text.startswith(f"📣 تكملة النداء ({number}/3) ⬆️"))   # مكتوب فيها شي
            self.assertEqual(call.kwargs["reply_to_message_id"], 50)
            mentioned += [int(part.split('"')[0]) for part in text.split("tg://user?id=")[1:]]
        self.assertEqual(mentioned, list(range(10, 22)))
        self.assertEqual(self.sleep.await_count, 2)

    async def test_many_members_still_three_messages(self):
        m = _message()
        with self._rows(list(range(1000, 1150))):
            await call_all.call_everyone(m)
        self.assertEqual(m.bot.send_message.await_count, 2)
        caption = m.answer_photo.await_args.kwargs["caption"]
        total = caption.count("tg://user?id=") + sum(c.args[1].count("tg://user?id=")
                                                     for c in m.bot.send_message.await_args_list)
        self.assertEqual(total, 150)

    def test_split_parts(self):
        self.assertEqual(call_all.split_parts([]), [])
        self.assertEqual(call_all.split_parts([1, 2, 3]), [[1, 2, 3]])
        self.assertEqual(len(call_all.split_parts(list(range(8)))), 2)
        self.assertEqual(len(call_all.split_parts(list(range(400)))), 3)

    async def test_cooldown_blocks_second_call(self):
        m = _message()
        with self._rows([1, 2]):
            await call_all.call_everyone(m)
            second = _message()
            await call_all.call_everyone(second)
        second.reply.assert_awaited_once()
        self.assertIn("⏳", second.reply.await_args.args[0])
        second.answer_photo.assert_not_awaited()

    async def test_without_photo_sends_text_card(self):
        m = _message(photos=False)
        with self._rows([1, 2, 3]):
            await call_all.call_everyone(m)
        m.answer_photo.assert_not_awaited()
        text = m.answer.await_args.args[0]
        self.assertIn("CARD-TEXT", text)
        self.assertEqual(text.count("tg://user?id="), 3)
        m.bot.send_message.assert_not_awaited()

    async def test_long_caption_falls_back_to_text(self):
        m = _message()
        m.answer_photo.side_effect = TelegramAPIError(
            method=SendPhoto(chat_id=-100, photo="big"), message="caption is too long",
        )
        with self._rows([1]):
            await call_all.call_everyone(m)
        m.answer.assert_awaited_once()
        self.assertEqual(m.answer.await_args.kwargs["reply_markup"], "KEYBOARD")

    async def test_private_chat_refused(self):
        m = _message(chat_type="private")
        await call_all.call_everyone(m)
        m.reply.assert_awaited_once()
        m.answer_photo.assert_not_awaited()


def _event(chat_type, old, new, actor=None, title="قروب الشلة", username="shella"):
    chat = SimpleNamespace(id=-100 if chat_type != "private" else 7, type=chat_type,
                           title=title if chat_type != "private" else None, username=username)
    return SimpleNamespace(
        chat=chat,
        from_user=actor or _user(),
        old_chat_member=SimpleNamespace(status=old, is_member=False),
        new_chat_member=SimpleNamespace(status=new, is_member=False),
    )


class OwnerNotifyTests(unittest.IsolatedAsyncioTestCase):
    def test_added_to_group(self):
        text = owner_notify.build_notice(_event("supergroup", "left", "administrator"))
        self.assertIn("➕", text)
        self.assertIn("قروب الشلة", text)
        self.assertIn("<code>-100</code>", text)
        self.assertIn("مشرف", text)
        self.assertIn("@ahmed", text)

    def test_added_to_channel(self):
        text = owner_notify.build_notice(_event("channel", "left", "administrator"))
        self.assertIn("قناة", text)

    def test_removed_and_banned(self):
        self.assertIn("➖", owner_notify.build_notice(_event("supergroup", "member", "left")))
        self.assertIn("⛔", owner_notify.build_notice(_event("supergroup", "administrator", "kicked")))

    def test_private_block_only(self):
        self.assertIn("🚫", owner_notify.build_notice(_event("private", "member", "kicked")))
        self.assertIsNone(owner_notify.build_notice(_event("private", "kicked", "member")))

    def test_demotion_is_ignored(self):
        self.assertIsNone(owner_notify.build_notice(_event("supergroup", "administrator", "member")))

    async def test_sends_dm_to_owners(self):
        bot = SimpleNamespace(send_message=AsyncMock(), get_chat_member_count=AsyncMock(return_value=42))
        with patch.object(owner_notify, "OWNER_IDS", {111}):
            self.assertTrue(await owner_notify.notify_owner_membership(
                _event("supergroup", "left", "member"), bot,
            ))
        args = bot.send_message.await_args.args
        self.assertEqual(args[0], 111)
        self.assertIn("عدد الأعضاء: 42", args[1])

    async def test_bot_added_handler_still_registers_group(self):
        import zina.handlers as handlers

        event = _event("supergroup", "left", "member")
        with patch.object(handlers, "ensure_group", new=AsyncMock()) as ensure, \
                patch.object(owner_notify, "notify_owner_membership", new=AsyncMock(side_effect=RuntimeError)):
            await handlers.bot_added(event, SimpleNamespace())
        ensure.assert_awaited_once_with(-100)


if __name__ == "__main__":
    unittest.main()


class OwnerNotifyRound8Tests(unittest.IsolatedAsyncioTestCase):
    def _bot(self, invite=None, public=None):
        return SimpleNamespace(
            send_message=AsyncMock(),
            get_chat_member_count=AsyncMock(return_value=10),
            get_chat=AsyncMock(return_value=SimpleNamespace(invite_link=invite)),
            create_chat_invite_link=AsyncMock(return_value=SimpleNamespace(invite_link="https://t.me/+NEW")),
        )

    async def test_private_group_gets_invite_link(self):
        bot = self._bot(invite="https://t.me/+ABC")
        event = _event("supergroup", "left", "administrator", username=None)
        with patch.object(owner_notify, "OWNER_IDS", {111}):
            await owner_notify.notify_owner_membership(event, bot)
        self.assertIn("الرابط: https://t.me/+ABC", bot.send_message.await_args.args[1])

    async def test_creates_link_when_none_and_public_uses_username(self):
        bot = self._bot(invite=None)
        with patch.object(owner_notify, "OWNER_IDS", {111}):
            await owner_notify.notify_owner_membership(_event("channel", "left", "administrator", username=None), bot)
            self.assertIn("https://t.me/+NEW", bot.send_message.await_args.args[1])
            await owner_notify.notify_owner_membership(_event("channel", "left", "administrator"), bot)
            self.assertIn("https://t.me/shella", bot.send_message.await_args.args[1])

    async def test_member_without_rights_explains_link(self):
        bot = self._bot()
        bot.get_chat.side_effect = TelegramAPIError(method=SendPhoto(chat_id=1, photo="x"), message="no")
        bot.create_chat_invite_link.side_effect = TelegramAPIError(method=SendPhoto(chat_id=1, photo="x"), message="no")
        with patch.object(owner_notify, "OWNER_IDS", {111}):
            await owner_notify.notify_owner_membership(_event("supergroup", "left", "member", username=None), bot)
        self.assertIn("الرابط: خاص", bot.send_message.await_args.args[1])

    def test_promotion_to_admin_notifies(self):
        self.assertIn("⬆️", owner_notify.build_notice(_event("supergroup", "member", "administrator")))
        self.assertIsNone(owner_notify.build_notice(_event("supergroup", "administrator", "administrator")))

    async def test_new_subscriber_once(self):
        import tempfile

        import aiosqlite
        import zina.db as db_module

        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/s.sqlite3"
            async with aiosqlite.connect(path) as conn:
                await conn.executescript(db_module.SCHEMA)
            bot = self._bot()
            user = _user(55, "سارة", "sara")
            with patch.object(db_module, "DB_PATH", path), patch.object(owner_notify, "OWNER_IDS", {111}):
                self.assertTrue(await owner_notify.register_subscriber(bot, user))
                self.assertFalse(await owner_notify.register_subscriber(bot, user))
            bot.send_message.assert_awaited_once()
            text = bot.send_message.await_args.args[1]
            self.assertIn("مشترك جديد", text)
            self.assertIn("@sara", text)
            self.assertIn("عدد المشتركين: 1", text)

    async def test_owner_start_not_reported(self):
        bot = self._bot()
        with patch.object(owner_notify, "one", new=AsyncMock(return_value=None)), \
                patch.object(owner_notify, "execute", new=AsyncMock()), \
                patch.object(owner_notify, "OWNER_IDS", {55}):
            self.assertTrue(await owner_notify.register_subscriber(bot, _user(55)))
        bot.send_message.assert_not_awaited()


class FootballPinTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import zina.football as football

        self.football = football
        football.LAST_PIN.clear()
        football.PIN_DENIED.clear()

    async def test_pins_new_and_unpins_previous(self):
        f = self.football
        bot = SimpleNamespace(
            send_message=AsyncMock(side_effect=[SimpleNamespace(message_id=10), SimpleNamespace(message_id=11)]),
            pin_chat_message=AsyncMock(),
            unpin_chat_message=AsyncMock(),
        )
        await f._send(bot, -5, "⚽ هدف")
        await f._send(bot, -5, "⚽ هدف 2")
        self.assertEqual(bot.pin_chat_message.await_args_list[0].args, (-5, 10))
        self.assertTrue(bot.pin_chat_message.await_args.kwargs["disable_notification"])
        bot.unpin_chat_message.assert_awaited_once_with(-5, message_id=10)
        self.assertEqual(f.LAST_PIN[-5], 11)

    async def test_no_pin_rights_waits_before_retry(self):
        f = self.football
        bot = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=10)),
            pin_chat_message=AsyncMock(side_effect=RuntimeError("not enough rights")),
            unpin_chat_message=AsyncMock(),
        )
        await f._send(bot, -6, "a")
        await f._send(bot, -6, "b")
        self.assertEqual(bot.send_message.await_count, 2)
        bot.pin_chat_message.assert_awaited_once()
