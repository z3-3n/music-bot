"""«تغير يوزر المطور» — مالك البوت بس، و«المطور» يعرض صاحب اليوزر بكل القروبات."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import methods as M
from aiogram.types import User

import zina.db as zina_db
from dispatcher_harness import OWNER_ID, DispatcherHarness
from zina import developer_alerts, developer_profile

NEW_DEV = User(id=777001, is_bot=False, first_name="Saif", username="saif_dev")


class DeveloperProfileTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for module in (developer_profile, developer_alerts):
            p = patch.object(module, "OWNER_IDS", {OWNER_ID})
            p.start()
            self.patches.append(p)
        developer_profile.pending.clear()
        self.owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        await self.say(NEW_DEV, "هلا")                  # البوت شاف صاحب اليوزر
        self.calls.clear()

    def captions(self):
        return [c.caption if isinstance(c, M.SendPhoto) else c.text
                for c in self.calls if isinstance(c, (M.SendMessage, M.SendPhoto))]

    async def test_owner_changes_developer_in_one_message(self):
        await self.say(self.owner, "تغير يوزر المطور @saif_dev")
        self.assertIn("صار مطور البوت", self.replies()[-1])
        self.assertIn(f"tg://user?id={NEW_DEV.id}", self.replies()[-1])
        self.assertEqual((await developer_profile.shown_developer())[0], NEW_DEV.id)
        self.calls.clear()
        await self.say(self.member(), "المطور")
        shown = self.captions()[-1]
        self.assertIn("مطور زينا", shown)
        self.assertIn(f"tg://user?id={NEW_DEV.id}", shown)
        chat_calls = [c for c in self.calls if isinstance(c, M.GetChat)]
        self.assertEqual(chat_calls[-1].chat_id, NEW_DEV.id)

    async def test_ask_then_username_and_private_chat(self):
        await self.say_private(self.owner, "تغير يوزر المطور")
        self.assertIn("ارسل يوزر المطور الجديد", self.replies()[-1])
        await self.say_private(self.owner, "@saif_dev")
        self.assertIn("صار مطور البوت", self.replies()[-1])
        self.assertEqual((await developer_profile.shown_developer())[0], NEW_DEV.id)

    async def test_only_bot_owner(self):
        group_creator_or_anyone = self.member()
        await self.say(group_creator_or_anyone, "تغير يوزر المطور @saif_dev")
        self.assertIn("لمطور البوت الأساسي بس", self.replies()[-1])
        self.assertIsNone(await developer_profile.shown_developer())

    async def test_unknown_username_uses_assistant_account(self):
        from zina.music import engine

        found = SimpleNamespace(id=888002, first_name="Far", last_name="Away", username="far_dev", is_bot=False)
        assistant = SimpleNamespace(get_users=AsyncMock(return_value=found))
        with patch.object(engine, "ASSISTANT", assistant), patch.object(engine, "ENABLED", True):
            await self.say(self.owner, "تغير يوزر المطور @far_dev")
        self.assertEqual(await developer_profile.shown_developer(), (888002, "far_dev", "Far Away"))

    async def test_unknown_username_is_reported(self):
        await self.say(self.owner, "تغير يوزر المطور @nobody_here")
        self.assertIn("ما لقيت صاحب اليوزر", self.replies()[-1])

    async def test_default_is_still_the_owner(self):
        await self.say(self.member(), "المطور")
        chat_calls = [c for c in self.calls if isinstance(c, M.GetChat)]
        self.assertEqual(chat_calls[-1].chat_id, OWNER_ID)

    async def test_saved_name_when_profile_cannot_be_opened(self):
        await zina_db.execute("DELETE FROM user_group_directory")
        await developer_profile._table()
        await zina_db.execute("INSERT INTO bot_developer_profile(id,user_id,username,display_name) "
                              "VALUES(1,555,'x_dev','سيف')")
        from aiogram.exceptions import TelegramBadRequest

        original = self._fake

        async def fake(_bot, method, request_timeout=None):
            if isinstance(method, (M.GetChat, M.GetUserProfilePhotos)):
                self.calls.append(method)
                raise TelegramBadRequest(method=method, message="chat not found")
            return await original(method, request_timeout)
        with patch.object(type(self.bot), "__call__", new=fake):
            await self.say(self.member(), "المطور")
        self.assertIn("سيف", self.captions()[-1])


if __name__ == "__main__":
    unittest.main()
