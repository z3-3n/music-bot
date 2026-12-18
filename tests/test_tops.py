"""«توب»: لوحات صدارة عامة لكل القروبات."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import db, tops
from zina.music import engine as E


def track(title="Song"):
    return E.register(E.Track(title=title, url=f"https://youtu.be/{title}", requester="T", requester_id=55))


def text_msg(text, user_id=55):
    return SimpleNamespace(
        text=text, chat=SimpleNamespace(id=-100777, type="supergroup"),
        from_user=SimpleNamespace(id=user_id, full_name="خالد", username=None, is_bot=False),
        reply=AsyncMock(return_value=SimpleNamespace(message_id=500)),
    )


def datas(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


class TopTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "t.sqlite3")
        self.patches = [
            patch.object(db, "DB_PATH", self.db_path),
            patch.object(E, "FAVORITES", E.JsonStore(Path(self.tmp.name) / "fav.json")),
            patch.object(E, "PLAYS", E.JsonStore(Path(self.tmp.name) / "plays.json")),
        ]
        for p in self.patches:
            p.start()
        await db.init_db()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_parse_top_command(self):
        self.assertEqual(tops.parse_top("توب"), (True, None))
        self.assertEqual(tops.parse_top(".توب"), (True, None))
        self.assertEqual(tops.parse_top("توب البنك"), (True, "bank"))
        self.assertEqual(tops.parse_top("توب المتفاعلين"), (True, "active"))
        self.assertEqual(tops.parse_top("توب والله"), (False, None))
        self.assertEqual(tops.parse_top("التوب"), (True, None))
        self.assertEqual(tops.parse_top("هلا"), (False, None))

    async def test_top_menu_has_the_five_sections(self):
        message = text_msg("توب")
        await tops.top_command(message)
        self.assertIn("كل القروبات", message.reply.await_args.args[0])
        self.assertEqual(datas(message.reply.await_args.kwargs["reply_markup"]),
                         ["top:fav", "top:plays", "top:likes", "top:active", "top:bank", "top:games"])  # R66

    async def test_song_tops_are_global(self):
        a, b = track("أغنية أ"), track("أغنية ب")
        for user in (1, 2, 3):
            E.fav_add(user, a)
        E.fav_add(1, b)
        _s, second = E.fav_create_list(1, "ثانية")
        E.fav_add(1, a, second["id"])  # نفس العضو بقائمة ثانية ما ينحسب مرتين
        self.assertEqual(E.fav_global_top(), [("أغنية أ", 3), ("أغنية ب", 1)])
        for _ in range(4):
            E.record_play(b)
        E.record_play(a)
        self.assertEqual(E.plays_top(), [("أغنية ب", 4), ("أغنية أ", 1)])
        text = await tops.section_text("fav")
        self.assertIn("أغنية أ — 3 عضو حفظها", text)
        self.assertIn("🥇", text)
        self.assertIn("أغنية ب — 4 مرة", await tops.section_text("plays"))

    async def test_member_tops_sum_every_group(self):
        for chat, user, count in ((-1, 10, 5), (-2, 10, 7), (-1, 11, 9)):
            await db.execute("INSERT INTO stats(chat_id,user_id,messages) VALUES(?,?,?)", (chat, user, count))
        await db.execute("INSERT INTO points(chat_id,user_id,points) VALUES(0,11,500),(0,10,40),(-1,12,99999)")
        await db.execute("INSERT INTO profile_likes(target_user_id,liker_user_id) VALUES(10,1),(10,2),(11,1)")
        active = await tops.section_text("active")
        self.assertLess(active.index("tg://user?id=10"), active.index("tg://user?id=11"))  # 12 رسالة قبل 9
        self.assertIn("12 رسالة", active)
        bank = await tops.section_text("bank")
        self.assertIn("500 نقطة", bank)
        self.assertNotIn("99,999", bank)   # رصيد القروب القديم مو البنك العالمي
        likes = await tops.section_text("likes")
        self.assertIn("2 إعجاب", likes)

    async def test_buttons_switch_sections_and_back(self):
        query = SimpleNamespace(data="top:bank", answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock()))
        await tops.top_callback(query)
        self.assertIn("توب أصحاب النقاط", query.message.edit_text.await_args.args[0])
        self.assertEqual(datas(query.message.edit_text.await_args.kwargs["reply_markup"]), ["top:menu"])
        query.data = "top:menu"
        await tops.top_callback(query)
        self.assertIn("اختر القائمة", query.message.edit_text.await_args.args[0])
