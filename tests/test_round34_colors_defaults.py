"""الجولة 34: أقفال الحماية الضرورية مقفولة افتراضياً + ألوان الميوزك/المفضلة/نايا/كل الأزرار + إعلان مين تحكم بالميوزك."""
import asyncio
import datetime
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.methods import SendMessage
from aiogram.types import CallbackQuery, Chat, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from dispatcher_harness import GROUP, DispatcherHarness
from zina import command_locks as CL
from zina.button_colors import ButtonColorMiddleware, colorize_markup, guess_style
from zina.music import commands as R
from zina.music import engine as E


def _style(button):
    return getattr(button, "style", None)


def _all(markup):
    return [b for row in markup.inline_keyboard for b in row]


class DefaultLocksTests(unittest.TestCase):
    def test_swear_adult_blasphemy_locked_unless_group_opened_them(self):
        self.assertEqual(CL.effective_content_locks([]), {"insults", "adult", "blasphemy"})
        self.assertEqual(CL.effective_content_locks([("insults", 0), ("photos", 1)]), {"adult", "blasphemy", "photos"})
        self.assertTrue(CL.content_lock_state([])["adult"])


class DefaultLocksDispatchTests(DispatcherHarness):
    async def test_insult_is_deleted_in_a_fresh_group_without_any_setting(self):
        member = self.member()
        with patch("zina.command_locks.apply_protection_punishment", new=AsyncMock()) as punish:
            await self.say(member, "انت حمار والله")
        self.assertTrue(any(type(c).__name__ == "DeleteMessage" for c in self.calls))
        punish.assert_awaited()


class MusicColorTests(unittest.TestCase):
    def test_controls_green_and_red_never_blue_like_commands(self):
        st = E.ChatState(GROUP.id)
        markup = E.panel_markup(st)
        styles = {b.callback_data: _style(b) for b in _all(markup)}
        self.assertEqual(styles["mu:c:resume"], "success")
        self.assertEqual(styles["mu:c:pause"], "danger")
        self.assertEqual(styles["mu:c:stop"], "danger")
        self.assertEqual(styles["mu:c:skip"], "success")
        self.assertNotIn("primary", styles.values())
        self.assertNotIn(None, styles.values())

    def test_favorites_are_red_heart_with_green_add(self):
        with patch.object(E, "fav_lists", return_value=[{"id": 1, "name": "عود", "items": []}]):
            _text, markup = E.fav_menu(55, "U")
        styles = [(b.text, _style(b)) for b in _all(markup)]
        self.assertEqual(styles[0][1], "danger")                       # 📂 القائمة
        self.assertIn(("➕ إضافة مفضلة جديدة", "success"), styles)


class MusicAnnounceTests(unittest.IsolatedAsyncioTestCase):
    async def test_pause_resume_stop_buttons_tell_the_group_who_did_it(self):
        st = E.get_state(GROUP.id)
        st.current = E.Track(uid="u1", title="Paused Song", url="", duration=100, requester="R", requester_id=777)
        message = Message(message_id=1, date=datetime.datetime.now(), chat=Chat(id=GROUP.id, type="supergroup"), text="x")
        try:
            for action, word in (("pause", "الإيقاف المؤقت"), ("resume", "استئناف"), ("stop", "الإيقاف")):
                cq = CallbackQuery(id="1", from_user=User(id=55, is_bot=False, first_name="Ali"), chat_instance="c",
                                   data=f"mu:c:{action}", message=message)
                with patch.object(R, "power", new=AsyncMock(return_value=300)), \
                     patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True)), \
                     patch.object(R, "answer", new=AsyncMock()), \
                     patch.object(E, "control", new=AsyncMock(return_value=(f"تم {word}.", False))), \
                     patch.object(E, "send", new=AsyncMock()) as send:
                    await R.music_callback(cq, bot=None)
                send.assert_awaited_once()
                text = send.await_args.args[1]
                self.assertIn(word, text)
                self.assertIn("Paused Song", text)
                self.assertIn("👤 بواسطة:", text)
                self.assertIn("tg://user?id=55", text)
            # «متوقف أصلاً» ما يحتاج إعلان
            with patch.object(R, "power", new=AsyncMock(return_value=300)), \
                 patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True)), \
                 patch.object(R, "answer", new=AsyncMock()), \
                 patch.object(E, "control", new=AsyncMock(return_value=("⏸ متوقف مؤقتاً أصلاً.", False))), \
                 patch.object(E, "send", new=AsyncMock()) as send:
                await R.music_callback(cq.model_copy(update={"data": "mu:c:pause"}), bot=None)
            send.assert_not_awaited()
        finally:
            E.STATES.pop(GROUP.id, None)


class NayaPanelColorTests(unittest.TestCase):
    def test_naya_panel_colored_by_state(self):
        from zina.social import panel, settings

        on = panel.panel_markup(settings.GroupSettings(-1001, True, memory=False), 55)
        off = panel.panel_markup(settings.GroupSettings(-1001, False), 55)
        self.assertEqual(_style(on.inline_keyboard[0][0]), "success")
        self.assertEqual(_style(off.inline_keyboard[0][0]), "danger")
        self.assertTrue(all(_style(b) for b in _all(on)))


class GlobalColorTests(unittest.TestCase):
    def test_uncolored_keyboards_get_colors_by_meaning(self):
        self.assertEqual(guess_style("❌ إغلاق"), "danger")
        self.assertEqual(guess_style("🎮 ادخل اللعبة"), "success")
        self.assertEqual(guess_style("✅ معطّل"), "danger")             # الحالة أهم من العلامة
        self.assertEqual(guess_style("التالي ➡️"), "primary")

    def test_designed_keyboards_are_left_alone(self):
        designed = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔒 قفل", callback_data="a", style="danger"),
            InlineKeyboardButton(text="🔓 فتح", callback_data="b"),
        ]])
        self.assertIs(colorize_markup(designed), designed)

    def test_middleware_colors_outgoing_message(self):
        plain = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ إغلاق", callback_data="x")]])

        async def make_request(bot, method):
            return method

        method = asyncio.run(ButtonColorMiddleware()(make_request, None, SendMessage(chat_id=1, text="t", reply_markup=plain)))
        self.assertEqual(_style(method.reply_markup.inline_keyboard[0][0]), "danger")
