"""مسودة مسابقة واقفة على «أرسل الإجابات» ما تعلّق خاص البوت: «الغاء» يوقفها، وبعد 30 دقيقة تنفك لحالها."""
import time
import unittest

from aiogram import methods as M
from aiogram.types import User

import zina.db as zina_db
from dispatcher_harness import GROUP, DispatcherHarness
from zina import contests

USER = User(id=4242, is_bot=False, first_name="Owner")
STUCK = "أحتاج أربع إجابات مختلفة"


class ContestWizardReleaseTests(DispatcherHarness):
    async def draft(self, state="options", with_question=False):
        cur = await zina_db.execute(
            "INSERT INTO contest_drafts(chat_id,creator_id,mode,answer_mode,state,pending_json) VALUES(?,?,?,?,?,?)",
            (GROUP.id, USER.id, "manual", "buttons", state, '{"question":"عاصمة اليمن؟"}'),
        )
        draft_id = cur.lastrowid
        if with_question:
            await zina_db.execute(
                "INSERT INTO contest_questions(draft_id,question_no,question,options_json,correct_index) VALUES(?,?,?,?,?)",
                (draft_id, 1, "س؟", '["a","b","c","d"]', 0),
            )
        return draft_id

    async def private(self, text):
        self.calls.clear()
        await self.say_private(USER, text)
        return [c.text for c in self.calls if isinstance(c, M.SendMessage)]

    async def state(self, draft_id):
        return (await zina_db.one("SELECT state FROM contest_drafts WHERE id=?", (draft_id,)))[0]

    async def test_cancel_releases_private_chat(self):
        draft_id = await self.draft()
        out = await self.private("مرحبا")
        self.assertTrue(out[0].startswith(STUCK))
        self.assertIn("اكتب: الغاء", out[0])
        self.assertEqual(await self.private("الغاء"), ["تم إلغاء العملية الجارية."])
        self.assertEqual(await self.state(draft_id), "cancelled")
        self.assertFalse([t for t in await self.private("مرحبا") if STUCK in t])

    async def test_cancel_keeps_saved_questions(self):
        draft_id = await self.draft(with_question=True)
        await self.private("إلغاء")
        self.assertEqual(await self.state(draft_id), "ready")

    async def test_idle_wizard_releases_itself(self):
        draft_id = await self.draft(with_question=True)
        self.assertTrue((await self.private("مرحبا"))[0].startswith(STUCK))
        contests._WIZARD_SEEN[draft_id] = ("options", time.monotonic() - contests.WIZARD_IDLE_SECONDS - 1)
        self.assertFalse([t for t in await self.private("مرحبا") if STUCK in t])
        self.assertEqual(await self.state(draft_id), "ready")

    async def test_valid_answers_still_work(self):
        draft_id = await self.draft()
        out = await self.private("1. صنعاء\n2. عدن\n3. تعز\n4. إب")
        self.assertEqual(out, ["اختر الإجابة الصحيحة:"])
        self.assertEqual(await self.state(draft_id), "correct")


if __name__ == "__main__":
    unittest.main()
