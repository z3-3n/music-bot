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

    async def test_photo_card_then_batches_of_five(self):
        m = _message()
        members = [7, 999] + list(range(10, 22))  # المنادي والبوت ما ينذكرون
        with self._rows(members):
            await call_all.call_everyone(m)
        m.answer_photo.assert_awaited_once()
        args, kwargs = m.answer_photo.await_args
        self.assertEqual(args[0], "big")
        caption = kwargs["caption"]
        self.assertTrue(caption.startswith("📣 <b>نداء للجميع</b>"))
        self.assertIn("CARD-TEXT", caption)
        self.assertEqual(kwargs["reply_markup"], "KEYBOARD")
        self.assertEqual(caption.count("tg://user?id="), 5)
        self.assertNotIn("tg://user?id=7\"", caption)
        self.card.assert_awaited_once_with(m.bot, -100, m.from_user)
        sent = m.bot.send_message.await_args_list
        self.assertEqual(len(sent), 2)  # 12 عضو = 5 بالصورة + 5 + 2
        mentioned = []
        for call in sent:
            text = call.args[1]
            self.assertTrue(text.startswith("📣"))
            self.assertTrue(text.endswith("⬆️"))
            self.assertEqual(call.kwargs["reply_to_message_id"], 50)
            mentioned += [int(part.split('"')[0]) for part in text.split("tg://user?id=")[1:]]
        self.assertEqual(mentioned, list(range(15, 22)))
        self.assertNotIn(999, mentioned)
        self.assertEqual(self.sleep.await_count, 2)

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

    def test_promotion_is_ignored(self):
        self.assertIsNone(owner_notify.build_notice(_event("supergroup", "member", "administrator")))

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
