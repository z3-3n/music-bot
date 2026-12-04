"""«استثناء» is a protection exemption, not a rank (item 5)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import db, handlers, roles


class ExemptionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ex.sqlite3"
        self.db_patch = patch.object(db, "DB_PATH", str(self.path))
        self.db_patch.start()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    async def test_legacy_exemption_rank_is_migrated_out_of_roles(self):
        await db.init_db()
        await db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(-1,5,'استثناء')")
        await db.execute("INSERT INTO command_locks(chat_id,command,min_role) VALUES(-1,'ايدي','استثناء')")
        await db.execute("DELETE FROM app_migrations WHERE name='exemptions_v1'")
        await db.init_db()
        self.assertTrue(await roles.is_exempt(-1, 5))
        self.assertIsNone(await roles.get_role(-1, 5))
        self.assertEqual(await db.one("SELECT min_role FROM command_locks WHERE chat_id=-1"), ("مميز",))
        bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member")))
        roles._MEMBER_STATUS_CACHE.clear()
        self.assertEqual(await roles.power(bot, -1, 5), 0)

    async def test_exempt_member_can_also_hold_a_real_rank(self):
        await db.init_db()
        await db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(-1,5,'مدير')")
        await db.execute("INSERT INTO exemptions(chat_id,user_id) VALUES(-1,5)")
        self.assertEqual(await roles.get_role(-1, 5), "مدير")
        self.assertTrue(await roles.is_exempt(-1, 5))

    async def _command(self, text, actor_power):
        await db.init_db()
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-1), from_user=SimpleNamespace(id=1),
            bot=SimpleNamespace(), reply=AsyncMock(),
        )
        target = SimpleNamespace(id=5, full_name="سارة")
        with patch.object(handlers, "power", new=AsyncMock(return_value=actor_power)), \
                patch.object(roles, "power", new=AsyncMock(return_value=actor_power)):
            await handlers._change_exemption(message, target, text == "رفع")
        return message

    async def test_owner_and_basic_grant_exemption_without_creating_a_rank(self):
        message = await self._command("رفع", roles.BASIC_POWER)
        self.assertTrue(await roles.is_exempt(-1, 5))
        self.assertIsNone(await roles.get_role(-1, 5))
        self.assertIn("ليس رتبة", message.reply.await_args.args[0])
        message = await self._command("تنزيل", roles.BASIC_POWER)
        self.assertFalse(await roles.is_exempt(-1, 5))

    async def test_owner_rank_below_basic_cannot_grant_exemption(self):
        message = await self._command("رفع", roles.ROLE_POWER["مالك اساسي"])
        self.assertFalse(await roles.is_exempt(-1, 5))
        self.assertIn("مالك المجموعة أو الأساسي", message.reply.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
