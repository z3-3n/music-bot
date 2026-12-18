"""حماية دردشة المكالمة (رسائل داخل المكالمة الصوتية)."""
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from pyrogram.raw import types

import zina.db as db
from zina.music import call_chat_guard as G
from zina.music import engine as E
from zina.music import voice_guard as V

CHAT = -100555
CALL = types.InputGroupCall(id=4242, access_hash=1)


def call_message(text, user_id=77, from_admin=None, message_id=9):
    return types.GroupCallMessage(
        id=message_id, from_id=types.PeerUser(user_id=user_id), date=0,
        message=types.TextWithEntities(text=text, entities=[]), from_admin=from_admin,
    )


class DetectionTests(unittest.TestCase):
    def test_detects_zeena_and_strong_lists(self):
        self.assertTrue(G.contains_insult("يا حمار"))
        self.assertFalse(G.contains_insult("السلام عليكم"))
        self.assertFalse(G.contains_insult(""))


class CallChatGuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._db = patch.object(db, "DB_PATH", os.path.join(tempfile.mkdtemp(), "z.sqlite3"))
        self._db.start()
        await db.init_db()
        await db.ensure_group(CHAT)
        G.CALL_CHATS.clear()
        G._LOOKUP_AT.clear()
        G.invalidate()
        V.LAST_PUNISH.clear()
        self.assistant = AsyncMock()
        self.sent = []
        self.patches = [
            patch.object(E, "ASSISTANT", self.assistant),
            patch.object(E, "ASSISTANT_ID", 6718096038),
            patch.object(E, "BOT", AsyncMock()),
            patch.object(E, "send", new=AsyncMock(side_effect=lambda chat, text, *a, **k: self.sent.append(text))),
            patch("zina.music.voice_guard._input_call", new=AsyncMock(return_value=CALL)),
            patch("zina.music.voice_guard.mute_in_call", new=AsyncMock(return_value=False)),
            patch("zina.protection.apply_protection_punishment", new=AsyncMock()),
            patch("zina.roles._get_member_status", new=AsyncMock(return_value="member")),
        ]
        for p in self.patches:
            p.start()
        self.st = E.get_state(CHAT)
        self.st.current = E.Track(title="x")       # المساعد داخل المكالمة (أغاني شغالة)

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self._db.stop()
        E.STATES.pop(CHAT, None)
        G.CALL_CHATS.clear()
        G.invalidate()

    async def _enable(self, how):
        if how == "call":
            from zina.group_controls import set_feature_enabled
            await set_feature_enabled(CHAT, "call_swear_monitor", True, 1)
        else:
            await db.execute(
                "INSERT INTO content_locks(chat_id,content_type,enabled,updated_by) VALUES(?,?,1,1)",
                (CHAT, "insults"),
            )
            from zina.command_locks import invalidate_content_lock_cache
            invalidate_content_lock_cache(CHAT)

    def _deleted_ids(self):
        from pyrogram.raw import functions
        return [c.args[0].messages for c in self.assistant.invoke.await_args_list
                if isinstance(c.args[0], functions.phone.DeleteGroupCallMessages)]

    async def test_on_by_default_because_swear_lock_is_default(self):
        # الجولة 34: «قفل السب» مقفول من البداية، فدردشة المكالمة محمية افتراضياً
        self.assertTrue(await G.protection_enabled(CHAT))

    async def test_off_when_swear_lock_opened(self):
        await db.execute("INSERT INTO content_locks(chat_id,content_type,enabled,updated_by) VALUES(?,?,0,1)",
                         (CHAT, "insults"))
        G.invalidate()
        self.assertFalse(await G.handle_call_message(CALL, call_message("يا حمار")))
        self.assertEqual(self._deleted_ids(), [])

    async def test_swear_in_call_chat_is_deleted_and_punished_with_call_monitor(self):
        await self._enable("call")
        self.assertTrue(await G.handle_call_message(CALL, call_message("يا حمار")))
        self.assertEqual(self._deleted_ids(), [[9]])
        import zina.protection as P
        P.apply_protection_punishment.assert_awaited_once()
        self.assertIn("دردشة المكالمة", self.sent[-1])
        self.assertIn("انحذفت رسالته", self.sent[-1])

    async def test_insult_lock_also_covers_call_chat(self):
        await self._enable("lock")
        self.assertTrue(await G.handle_call_message(CALL, call_message("يا حمار", message_id=11)))
        self.assertEqual(self._deleted_ids(), [[11]])

    async def test_clean_messages_admins_and_ranks_are_left_alone(self):
        await self._enable("call")
        self.assertFalse(await G.handle_call_message(CALL, call_message("هلا والله")))
        self.assertFalse(await G.handle_call_message(CALL, call_message("يا حمار", from_admin=True)))
        await db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (CHAT, 77, "مميز"))
        self.assertFalse(await G.handle_call_message(CALL, call_message("يا حمار")))
        self.assertEqual(self._deleted_ids(), [])

    async def test_repeated_swears_are_all_deleted_but_punished_once_a_minute(self):
        await self._enable("call")
        await G.handle_call_message(CALL, call_message("يا حمار", message_id=1))
        await G.handle_call_message(CALL, call_message("يا حمار", message_id=2))
        self.assertEqual(self._deleted_ids(), [[1], [2]])
        import zina.protection as P
        self.assertEqual(P.apply_protection_punishment.await_count, 1)

    async def test_unknown_call_is_ignored(self):
        await self._enable("call")
        other = types.InputGroupCall(id=999, access_hash=1)
        self.assertFalse(await G.handle_call_message(other, call_message("يا حمار")))

    async def test_raw_update_dispatch_and_registration(self):
        await self._enable("call")
        update = types.UpdateGroupCallMessage(call=CALL, message=call_message("يا حمار", message_id=5))
        await G.on_raw_update(None, update, {}, {})
        for task in list(G._BACKGROUND):
            await task
        self.assertEqual(self._deleted_ids(), [[5]])
        client = unittest.mock.MagicMock()
        self.assertTrue(G.register(client))
        client.add_handler.assert_called_once()


if __name__ == "__main__":
    unittest.main()
