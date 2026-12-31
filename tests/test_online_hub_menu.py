"""«العاب اونلاين» = الألعاب الأونلاين الحقيقية (مملكة زينا + ZEENA PLAY)، و«ارسم وخمن» صارت ضمن ألعاب القروب.

بالقروب: زر يفتح خاص زينا (start=zgames). بالخاص: أزرار Mini App مباشرة. الألعاب المتوقفة بالقروب ← رفض.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import InlineKeyboardButton, WebAppInfo

from zina import command_menu, online_hub
from zina.command_locks import KNOWN_COMMANDS
from zina.web_games import router as wg_router


def message(text, chat_type="supergroup"):
    return SimpleNamespace(text=text, from_user=SimpleNamespace(id=5, full_name="علي"),
                           chat=SimpleNamespace(id=-100, type=chat_type), reply=AsyncMock(), answer=AsyncMock())


KINGDOM = InlineKeyboardButton(text="🏰 مملكة زينا", web_app=WebAppInfo(url="https://h.ts.net/zk/"))
PLAY = InlineKeyboardButton(text="🎮 ألعاب أونلاين", web_app=WebAppInfo(url="https://h.ts.net/play/"))


class OnlineHubTests(unittest.IsolatedAsyncioTestCase):
    def test_commands_match_exactly_and_are_known(self):
        for cmd in online_hub.MENU_COMMANDS:
            self.assertRegex(cmd, online_hub._CMD)
            self.assertRegex("." + cmd, online_hub._CMD)
            self.assertIn(cmd, KNOWN_COMMANDS)
            self.assertIsNone(wg_router._CMD.match(cmd))                  # ما يمسكها راوتر «ارسم وخمن»
        for other in ("العاب اونلاين حلوة", "ارسم وخمن", "الالعاب"):
            self.assertIsNone(online_hub._CMD.match(other))
        self.assertIsNotNone(wg_router._CMD.match("ارسم وخمن"))         # «ارسم وخمن» تشتغل مثل قبل

    def test_menu_lists_real_online_games_not_draw(self):
        text = online_hub.menu_text(False)
        self.assertIn("مملكة زينا", text)
        self.assertIn("ZEENA PLAY", text)
        for title in ("كونكت فور", "سكوير", "XO"):
            self.assertIn(title, text)
        self.assertNotIn("<code>ارسم وخمن</code> —", text)                # بس تلميح إنها بقائمة الالعاب
        self.assertIn("بالخاص", text)

    def test_command_guide_moved_draw_to_games(self):
        source = open(command_menu.__file__, encoding="utf-8").read()
        start = source.index('"g_online": Node(')
        g_online = source[start:source.index('"g_games": Node(')]
        g_games = source[source.index('"g_games": Node('):source.index('"g_games": Node(') + 2500]
        self.assertNotIn("ارسم وخمن", g_online)
        self.assertIn("مملكة زينا", g_online)
        self.assertIn("<code>ارسم وخمن</code>", g_games)

    async def test_group_gets_private_link_button(self):
        msg = message("العاب اونلاين")
        with patch.object(online_hub, "_games_on", AsyncMock(return_value=True)), \
                patch("zina.gamehub.play.links.bot_username", AsyncMock(return_value="ZeenaBot")):
            await online_hub.online_menu_command(msg)
        markup = msg.reply.await_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].url, "https://t.me/ZeenaBot?start=zgames")
        self.assertIn("مملكة زينا", msg.reply.await_args.args[0])

    async def test_group_with_games_off_is_refused(self):
        msg = message(".الالعاب الاونلاين")
        with patch.object(online_hub, "_games_on", AsyncMock(return_value=False)):
            await online_hub.online_menu_command(msg)
        self.assertIn("متوقفة", msg.reply.await_args.args[0])

    async def test_private_gets_mini_app_buttons_or_down_notice(self):
        msg = message("العاب اونلاين", chat_type="private")
        with patch("zina.kingdom.router.kingdom_button", return_value=KINGDOM), \
                patch("zina.gamehub.play.router.play_button", return_value=PLAY):
            await online_hub.online_menu_command(msg)
        rows = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([r[0].text for r in rows], ["🏰 مملكة زينا", "🎮 ألعاب أونلاين"])   # كل زر بسطر
        msg = message("العاب اونلاين", chat_type="private")
        with patch("zina.kingdom.router.kingdom_button", return_value=None), \
                patch("zina.gamehub.play.router.play_button", return_value=None):
            await online_hub.online_menu_command(msg)
        self.assertEqual(msg.answer.await_args.args[0], online_hub.DOWN)

    async def test_start_payload_opens_menu_in_private(self):
        from zina import competition_hub

        msg = SimpleNamespace(text="/start zgames", from_user=SimpleNamespace(id=5, full_name="علي"),
                              chat=SimpleNamespace(id=5, type="private"), answer=AsyncMock(), bot=None)
        with patch.object(competition_hub, "one", AsyncMock(return_value=(1,))), \
                patch.object(competition_hub, "remember_bot_starter", AsyncMock()), \
                patch.object(competition_hub, "count_pending_start_votes", AsyncMock(return_value=[])), \
                patch.object(online_hub, "send_private", AsyncMock()) as sent:
            await competition_hub.competition_private_start(msg)
        sent.assert_awaited_once_with(msg)


if __name__ == "__main__":
    unittest.main()
