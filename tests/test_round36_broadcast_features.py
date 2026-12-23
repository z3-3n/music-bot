"""الجولة 36: الإذاعة بالأزرار من خاص البوت + «ازالة ميزات زينا» + «إهداء الإعجابات» بالميزات + اسم المطور برابط."""
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import methods as M
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina import broadcast
from zina import command_menu as cm
from zina import developer_blocks


def _buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


class Base(DispatcherHarness):
    async def asyncSetUp(self):
        self._p = [patch.object(broadcast, "OWNER_IDS", {OWNER_ID}), patch.object(cm, "OWNER_IDS", {OWNER_ID})]
        for p in self._p:
            p.start()
        broadcast.DRAFTS.clear()
        await super().asyncSetUp()
        await broadcast.init_broadcast_db()
        self.owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")

    async def asyncTearDown(self):
        await super().asyncTearDown()
        for p in reversed(self._p):
            p.stop()
        broadcast.DRAFTS.clear()

    def private(self, user):
        return Chat(id=user.id, type="private", first_name=user.first_name)

    async def press(self, user, data, chat=None):
        self.calls.clear()
        msg = Message(message_id=7, date=datetime.datetime.now(), chat=chat or self.private(user), text="x")
        query = CallbackQuery(id=str(next(self.ids)), from_user=user, chat_instance="ci", message=msg, data=data)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), callback_query=query))

    def last(self):
        return [c for c in self.calls if isinstance(c, (M.SendMessage, M.EditMessageText))][-1]

    def alerts(self):
        return [c.text for c in self.calls if isinstance(c, M.AnswerCallbackQuery) and c.text]


class BroadcastWizardTests(Base):
    async def test_private_flow_kinds_then_message_then_confirm(self):
        await self.say_private(self.owner, "اذاعة")
        sent = self.last()
        self.assertIn("اختر لمين", sent.text)
        data = [b.callback_data for b in _buttons(sent.reply_markup)]
        self.assertIn(f"bc:{OWNER_ID}:k:groups:1", data)
        await self.press(self.owner, f"bc:{OWNER_ID}:k:groups:1")
        self.assertIn("أرسل الحين الرسالة", self.last().text)
        self.calls.clear()
        await self.say_private(self.owner, "هلا بالجميع 🌸 هذي إذاعة")            # المحتوى
        confirm = self.last()
        self.assertIn("أكيد ترسلها؟", confirm.text)
        self.assertIn("مع التثبيت", confirm.text)
        self.assertIn(f"bc:{OWNER_ID}:ok", [b.callback_data for b in _buttons(confirm.reply_markup)])
        with patch.object(broadcast, "start_job", new=AsyncMock(return_value=1)) as start:
            await self.press(self.owner, f"bc:{OWNER_ID}:ok")
        start.assert_awaited_once()
        kwargs = start.await_args.kwargs
        self.assertEqual((kwargs["kind"], kwargs["pin"], kwargs["from_chat_id"]), ("groups", True, OWNER_ID))
        self.assertTrue(kwargs["message_id"])
        self.assertIn("بدأت الإذاعة", self.last().text)
        with patch.object(broadcast, "start_job", new=AsyncMock()) as again:      # ضغطة ثانية ما تكرر
            await self.press(self.owner, f"bc:{OWNER_ID}:ok")
        again.assert_not_awaited()

    async def test_cancel_and_nothing_is_sent_without_confirm(self):
        await self.say_private(self.owner, "اذاعة")
        await self.press(self.owner, f"bc:{OWNER_ID}:k:all:0")
        await self.say_private(self.owner, "كلام")
        with patch.object(broadcast, "start_job", new=AsyncMock()) as start:
            await self.press(self.owner, f"bc:{OWNER_ID}:x")
            await self.press(self.owner, f"bc:{OWNER_ID}:ok")
        start.assert_not_awaited()
        self.assertFalse(broadcast.DRAFTS)

    async def test_member_cannot_use_buttons_and_dev_menu_has_start_button(self):
        member = self.member()
        await self.press(member, f"bc:{member.id}:start")
        self.assertIn(broadcast.NOT_ALLOWED, self.alerts())
        _text, markup = await cm.node_view("d_bcast", OWNER_ID, 0, GROUP.id)
        self.assertIn(f"bc:{OWNER_ID}:start", [b.callback_data for b in _buttons(markup)])
        await self.press(self.owner, f"bc:{OWNER_ID}:start", chat=GROUP)        # من القروب ← يرسلها بالخاص
        self.assertTrue([c for c in self.calls if isinstance(c, M.SendMessage) and c.chat_id == OWNER_ID])


class FeatureRemovalTests(Base):
    async def test_likes_gift_is_a_feature_and_builtins_can_be_removed_and_restored(self):
        self.assertIn("f_likes", await cm.current_features())
        await self.say(self.owner, "ازالة ميزات زينا")
        sent = self.last()
        self.assertIn("ازالة ميزات زينا", sent.text)
        self.assertIn(f"cmdmenu:{OWNER_ID}:rm:naya:0", [b.callback_data for b in _buttons(sent.reply_markup)])
        await self.press(self.owner, f"cmdmenu:{OWNER_ID}:rm:naya:0", chat=GROUP)
        self.assertIn("🗑 انشالت من ميزات زينا", self.alerts())
        self.assertNotIn("naya", await cm.current_features())
        _t, markup = await cm.node_view("feat", OWNER_ID, 0, GROUP.id)
        self.assertNotIn(cm.NODES["fc_naya"].label, [b.text for b in _buttons(markup)])   # قسم نايا اختفى
        await self.press(self.owner, f"cmdmenu:{OWNER_ID}:pt:naya:0", chat=GROUP)  # يرجعها من «اختيار ميزات زينا»
        self.assertIn("naya", await cm.current_features())
        member = self.member()
        self.calls.clear()
        await self.say(member, "ازالة ميزات زينا")
        self.assertIn("⛔ «ازالة ميزات زينا» لمطور البوت الأساسي بس.", self.replies())


class OwnerLinkTests(Base):
    async def test_block_message_uses_the_real_owner_name_with_profile_link(self):
        bot = SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(full_name="عبدالله", username="real_me")))
        with patch.object(developer_blocks, "OWNER_IDS", {OWNER_ID}):
            text = await developer_blocks.apology_text(bot, -100123456)
        self.assertIn('<a href="https://t.me/real_me">عبدالله</a>', text)
        bot.get_chat.assert_awaited_with(OWNER_ID)
