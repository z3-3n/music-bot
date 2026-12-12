"""«شبيهي/شبيهتي»: صورة جاهزة فوراً، file_id ينحفظ ويعاد استخدامه، والكرتون من رابط مع رجوع للصور الجاهزة."""
import datetime
import unittest
from unittest.mock import patch

from aiogram import methods as M
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import FSInputFile, Message, PhotoSize, User

from dispatcher_harness import BOT_USER, GROUP, DispatcherHarness
from zina import lookalike


class LookalikeTests(DispatcherHarness):
    async def asyncSetUp(self):
        lookalike._file_ids.clear()
        lookalike._last_pick.clear()
        self.fail_urls = False
        await super().asyncSetUp()

    async def _fake(self, method, request_timeout=None):
        if isinstance(method, M.SendPhoto):
            self.calls.append(method)
            if self.fail_urls and isinstance(method.photo, str) and method.photo.startswith("https://"):
                raise TelegramNetworkError(method=method, message="url failed")
            return Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=BOT_USER,
                           photo=[PhotoSize(file_id=f"FID{next(self.ids)}", file_unique_id="u", width=1, height=1)]
                           ).as_(self.bot)
        return await super()._fake(method, request_timeout)

    def photos(self):
        return [c for c in self.calls if isinstance(c, M.SendPhoto)]

    def test_assets_present(self):
        self.assertGreaterEqual(len(lookalike.local_images("male")), 6)
        self.assertGreaterEqual(len(lookalike.local_images("female")), 4)

    async def test_local_image_then_cached_file_id(self):
        user = User(id=81, is_bot=False, first_name="Ali")
        with patch.object(lookalike, "CARTOON_CHANCE", 0.0), \
             patch.object(lookalike, "local_images", lambda kind: sorted((lookalike.ASSETS / kind).glob("*.jpg"))[:1]):
            self.calls.clear()
            await self.say(user, "شبيهي")
            first = self.photos()[-1]
            self.assertIsInstance(first.photo, FSInputFile)
            self.assertEqual(first.caption, '🪞 شبيهك يا <a href="tg://user?id=81">Ali</a>')
            self.calls.clear()
            await self.say(user, "شبيهي")
            self.assertTrue(str(self.photos()[-1].photo).startswith("FID"))  # بدون رفع ثاني

    async def test_cartoon_url_and_fallback(self):
        user = User(id=82, is_bot=False, first_name="Huda")
        with patch.object(lookalike, "CARTOON_CHANCE", 1.0):
            self.calls.clear()
            await self.say(user, "شبيهتي")
            sent = self.photos()
            self.assertEqual(len(sent), 1)
            self.assertIn("api.dicebear.com/9.x/avataaars/png", sent[0].photo)
            self.assertIn("facialHairProbability=0", sent[0].photo)
            self.assertEqual(sent[0].caption, '🪞 شبيهتك يا <a href="tg://user?id=82">Huda</a>')
            self.fail_urls = True
            self.calls.clear()
            await self.say(user, "شبيهتي")
            self.assertIsInstance(self.photos()[-1].photo, FSInputFile)
            self.assertIn("/female/", str(self.photos()[-1].photo.path))

    def test_no_repeat_for_same_user(self):
        picks = [lookalike._pick_local(5, "male").name for _ in range(30)]
        self.assertTrue(all(a != b for a, b in zip(picks, picks[1:])))


if __name__ == "__main__":
    unittest.main()
