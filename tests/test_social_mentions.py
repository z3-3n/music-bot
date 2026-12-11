import unittest
from types import SimpleNamespace

from zina.social import context, mentions


def _msg(user_id, first_name, username, text="هلا", chat_id=-5):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id, first_name=first_name, full_name=first_name,
                                  username=username, is_bot=False),
        chat=SimpleNamespace(id=chat_id), text=text, caption=None, reply_to_message=None, message_id=1,
    )


class NayaMentionTests(unittest.TestCase):
    def setUp(self):
        context.forget(-5)
        context._USERNAMES.clear()
        self.addCleanup(context.forget, -5)

    def test_active_member_name_becomes_username(self):
        context.add_message(_msg(1, "Ahmed", "ahmed_99"))
        context.add_message(_msg(2, "سارة", "sara_x"))
        out = mentions.apply(-5, "والله يا سارة كلامك صح، و Ahmed وينه؟")
        self.assertEqual(out, "والله يا @sara_x كلامك صح، و @ahmed_99 وينه؟")

    def test_only_first_occurrence_and_no_username_stays(self):
        context.add_message(_msg(1, "خالد", "khaled1"))
        context.add_message(_msg(3, "منى", None))
        context.add_message(_msg(4, "فيصل", None))
        out = mentions.apply(-5, "خالد وفيصل… خالد بالذات")
        self.assertEqual(out, "@khaled1 وفيصل… خالد بالذات")

    def test_whole_words_only_and_longest_name_first(self):
        context.add_message(_msg(1, "علي", "ali_one"))
        context.add_message(_msg(2, "محمد علي", "mo_ali"))
        self.assertEqual(mentions.apply(-5, "عليك بالصبر"), "عليك بالصبر")
        self.assertEqual(mentions.apply(-5, "يا محمد علي تعال"), "يا @mo_ali تعال")

    def test_inactive_people_and_other_chats_untouched(self):
        context.add_message(_msg(1, "نورة", "noura", chat_id=-9))
        self.assertEqual(mentions.apply(-5, "نورة وينك"), "نورة وينك")
        context.forget(-9)

    def test_naya_context_keeps_names_not_mentions(self):
        context.add_message(_msg(1, "Ahmed", "ahmed_99"))
        self.assertIn("Ahmed", context.transcript(context.recent(-5)))


class NayaSendUsesMentionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_send_replaces_name_and_context_keeps_original(self):
        from unittest.mock import AsyncMock, patch

        from zina.social import service

        context.forget(-5)
        context._USERNAMES.clear()
        context.add_message(_msg(1, "سارة", "sara_x"))
        client = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(id=77)))
        with patch.object(service, "READY", True), patch.object(service, "CLIENT", client), \
                patch.object(service, "PAUSED_UNTIL", 0.0), \
                patch.object(service.config, "MIN_GAP_PER_CHAT_SECONDS", 0):
            self.assertEqual(await service.send(-5, "سارة نورتي"), 77)
        self.assertEqual(client.send_message.await_args.args[1], "@sara_x نورتي")
        self.assertEqual(context.naya_recent_texts(-5)[-1], "سارة نورتي")
        context.forget(-5)


if __name__ == "__main__":
    unittest.main()
