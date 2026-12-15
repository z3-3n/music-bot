import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import User

from zina.member_targets import resolve_member_target, strip_target_reference


class MemberTargetResolutionTests(unittest.IsolatedAsyncioTestCase):
    def message(self, text="حظر @p5_9p", *, replied_user=None, chat_type="supergroup"):
        reply = SimpleNamespace(from_user=replied_user) if replied_user else None
        return SimpleNamespace(
            message_id=5,
            chat=SimpleNamespace(id=-10055, type=chat_type),
            text=text,
            caption=None,
            entities=[],
            caption_entities=[],
            reply_to_message=reply,
        )

    async def test_resolves_known_username_from_this_group_directory(self):
        message = self.message(".حظر @p5_9p")
        with patch(
            "zina.member_targets.one",
            new=AsyncMock(return_value=(987, "p5_9p", "Target Member")),
        ) as one:
            target = await resolve_member_target(message)
        one.assert_awaited_once_with(
            "SELECT user_id,username,display_name FROM user_group_directory "
            "WHERE chat_id=? AND username=? COLLATE NOCASE LIMIT 1",
            (-10055, "p5_9p"),
        )
        self.assertEqual(target.id, 987)
        self.assertEqual(target.username, "p5_9p")
        self.assertEqual(target.full_name, "Target Member")

    async def test_resolves_numeric_id_from_this_group_directory(self):
        message = self.message(".كتم 987654")
        with patch("zina.member_targets.one", new=AsyncMock(return_value=None)):
            target = await resolve_member_target(message)
        self.assertEqual(target.id, 987654)
        self.assertEqual(target.full_name, "عضو")                 # مش «ID 987654»
        with patch("zina.member_targets.one", new=AsyncMock(return_value=("sam_1", "سامي"))):
            target = await resolve_member_target(message)
        self.assertEqual((target.id, target.full_name, target.username), (987654, "سامي", "sam_1"))

    def test_strips_explicit_username_or_numeric_target_from_role_arguments(self):
        username_target = User(id=987654, is_bot=False, first_name="Target", username="known_user")
        numeric_target = User(id=987654, is_bot=False, first_name="Target")
        self.assertEqual(
            strip_target_reference("مدير @known_user", username_target), "مدير"
        )
        self.assertEqual(strip_target_reference("مدير 987654", numeric_target), "مدير")

    async def test_reply_target_takes_precedence_without_database_lookup(self):
        replied_user = User(id=77, is_bot=False, first_name="Reply Target")
        message = self.message("حظر @p5_9p", replied_user=replied_user)
        with patch("zina.member_targets.one", new=AsyncMock()) as one:
            target = await resolve_member_target(message)
        self.assertIs(target, replied_user)
        one.assert_not_awaited()

    async def test_unknown_username_is_not_guessed_or_resolved_in_private(self):
        import zina.member_targets as member_targets

        member_targets._REMOTE_CACHE.clear()
        with (
            patch("zina.member_targets.one", new=AsyncMock(return_value=None)) as one,
            patch("zina.member_targets._user_accounts", return_value=[]),
        ):
            target = await resolve_member_target(self.message("كتم @unknown"))
            awaited = one.await_count
            private_target = await resolve_member_target(
                self.message("كتم @p5_9p", chat_type="private")
            )
        self.assertIsNone(target)
        self.assertIsNone(private_target)
        self.assertGreaterEqual(awaited, 1)
        self.assertEqual(one.await_count, awaited)      # الخاص ما يدور أبداً


if __name__ == "__main__":
    unittest.main()
