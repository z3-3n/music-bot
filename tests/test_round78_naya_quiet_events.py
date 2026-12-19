"""R78 (طلب المالك): نايا ما تحكي مع الفعاليات — لا تعليقات ولا سوالف وفيه فعالية شغالة."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina.social import conversation, talk
from zina.social.events import core

CHAT = -100991
EV = SimpleNamespace(kind="proverb", stage="open", card_id=1, data={})


class QuietTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        talk._BUSY.clear()
        talk._LAST_USER.clear()
        talk._HOURLY.clear()

    def test_comments_off_by_default(self):
        with patch.dict(os.environ, {"SOCIAL_EVENT_COMMENTS": ""}), patch.object(core, "spawn") as spawn:
            core.comment(CHAT, "x")
        spawn.assert_not_called()
        with patch.dict(os.environ, {"SOCIAL_EVENT_COMMENTS": "1"}), \
             patch.object(core, "naya_says", new=AsyncMock()), patch.object(core, "spawn") as spawn:
            core.comment(CHAT, "x")
        spawn.assert_called_once()

    def test_no_replies_while_event_runs(self):
        self.assertTrue(talk.should_reply(CHAT, 5, "medium", 1000.0))
        talk._LAST_USER.clear()
        talk._HOURLY.clear()
        with patch.object(core, "running", return_value=EV):
            self.assertTrue(core.quiet(CHAT))
            self.assertFalse(talk.should_reply(CHAT, 5, "medium", 1000.0))
            self.assertTrue(talk.should_reply(CHAT, 5, "medium", 1000.0, voice="call"))   # المكالمة شي ثاني
        self.assertFalse(core.quiet(CHAT))

    async def test_conversation_silent_while_event_runs(self):
        message = SimpleNamespace(chat=SimpleNamespace(id=CHAT), from_user=SimpleNamespace(id=5), message_id=9,
                                  text="تكلميني؟")
        send = AsyncMock()
        with patch.object(core, "running", return_value=EV), patch("zina.social.service.send", new=send), \
             patch.object(talk, "spawn_reply") as spawn_reply:
            for action in ("ask", "no", "yes", "reply"):
                await conversation.act(message, action)
        send.assert_not_awaited()
        spawn_reply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
