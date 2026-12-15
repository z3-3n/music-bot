"""الإذاعة (خاص/قروبات/بالتثبيت/عام) + «تحديث البوت» + الرجوع من حيث وقف بعد الريستارت."""
import asyncio
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage

import zina.db as zina_db
from zina import broadcast, runtime_state, updater

OWNER = 55


def _patch_db(tmp):
    path = os.path.join(tmp, "z.sqlite3")
    return [patch.object(module, "DB_PATH", path) for name, module in list(sys.modules.items())
            if (name == "zina" or name.startswith("zina.")) and hasattr(module, "DB_PATH")]


class FakeBot:
    def __init__(self, blocked=()):
        self.blocked = set(blocked)
        self.copied, self.sent, self.pinned, self.edits = [], [], [], []
        self._ids = iter(range(1000, 100000))

    async def copy_message(self, chat_id, from_chat_id, message_id):
        if chat_id in self.blocked:
            raise TelegramForbiddenError(method=SendMessage(chat_id=chat_id, text="x"), message="blocked")
        self.copied.append((chat_id, from_chat_id, message_id))
        return SimpleNamespace(message_id=next(self._ids))

    async def send_message(self, chat_id, text, parse_mode=None, **kwargs):
        if chat_id in self.blocked:
            raise TelegramForbiddenError(method=SendMessage(chat_id=chat_id, text="x"), message="blocked")
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=next(self._ids))

    async def pin_chat_message(self, chat_id, message_id):
        self.pinned.append(chat_id)

    async def edit_message_text(self, text, chat_id=None, message_id=None):
        self.edits.append(text)


class ParseTests(unittest.TestCase):
    def test_commands(self):
        P = broadcast.parse
        self.assertEqual(P("اذاعة خاص"), (broadcast.PRIVATE, False, ""))
        self.assertEqual(P("اذاعه للمشتركين"), (broadcast.PRIVATE, False, ""))
        self.assertEqual(P("إذاعة قروبات"), (broadcast.GROUPS, False, ""))
        self.assertEqual(P("اذاعة قروبات بالتثبيت"), (broadcast.GROUPS, True, ""))
        self.assertEqual(P("اذاعة للقروبات والقنوات بالتثبيت"), (broadcast.GROUPS, True, ""))
        self.assertEqual(P("اذاعة عام"), (broadcast.ALL, False, ""))
        self.assertEqual(P("اذاعة للكل بالتثبيت"), (broadcast.ALL, True, ""))
        self.assertEqual(P(".اذاعة خاص هلا والله\nسطر ثاني"), (broadcast.PRIVATE, False, "هلا والله\nسطر ثاني"))
        self.assertEqual(P("اذاعة")[0], "")
        self.assertIsNone(P("الاذاعة حلوة"))
        self.assertTrue(broadcast._STOP.match("ايقاف الاذاعة"))


class BroadcastTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = _patch_db(self.tmp) + [patch.object(broadcast, "OWNER_IDS", {OWNER}),
                                              patch.object(broadcast, "SEND_GAP", 0)]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        await broadcast.init_broadcast_db()
        for chat_id in (-1001, -1002, -1003):
            await zina_db.execute("INSERT INTO groups_cfg(chat_id) VALUES(?)", (chat_id,))
        for user_id in (11, 12):
            await zina_db.execute("INSERT INTO bot_subscribers(user_id) VALUES(?)", (user_id,))
        broadcast.RUNNING.clear()
        broadcast.STOPPED.clear()

    async def asyncTearDown(self):
        for task in list(broadcast.RUNNING.values()):
            task.cancel()
        for p in reversed(self.patches):
            p.stop()

    async def _wait(self):
        for _ in range(200):
            if not broadcast.RUNNING:
                return
            await asyncio.sleep(0.01)
        self.fail("الإذاعة ما خلصت")

    def _msg(self, text, reply=None, user=OWNER, message_id=7, chat_id=OWNER):
        message = MagicMock()
        message.text = text
        message.from_user = SimpleNamespace(id=user)
        message.chat = SimpleNamespace(id=chat_id, type="private")
        message.message_id = message_id
        message.reply_to_message = reply
        message.reply = AsyncMock(return_value=SimpleNamespace(message_id=900))
        return message

    async def test_private_copies_to_subscribers_only(self):
        bot = FakeBot()
        message = self._msg("اذاعة خاص", reply=SimpleNamespace(message_id=42))
        message.bot = bot
        await broadcast.broadcast_command(message)
        await self._wait()
        self.assertEqual(sorted(chat for chat, _, _ in bot.copied), [11, 12])
        self.assertTrue(all((f, m) == (OWNER, 42) for _, f, m in bot.copied))
        self.assertEqual(bot.pinned, [])
        self.assertIn("انتهت الإذاعة", bot.edits[-1])

    async def test_groups_with_pin_and_blocked_counted(self):
        bot = FakeBot(blocked={-1002})
        message = self._msg("اذاعة قروبات بالتثبيت", reply=SimpleNamespace(message_id=42))
        message.bot = bot
        await broadcast.broadcast_command(message)
        await self._wait()
        self.assertEqual(sorted(chat for chat, _, _ in bot.copied), [-1003, -1001])
        self.assertEqual(sorted(bot.pinned), [-1003, -1001])
        final = bot.edits[-1]
        self.assertIn("وصلت: 2", final)
        self.assertIn("ما وصلت: 1", final)
        self.assertIn("تثبتت: 2", final)

    async def test_all_without_pin_with_written_text(self):
        bot = FakeBot()
        message = self._msg("اذاعة عام هلا بالجميع")
        message.bot = bot
        await broadcast.broadcast_command(message)
        await self._wait()
        self.assertEqual(sorted(chat for chat, _ in bot.sent), [-1003, -1002, -1001, 11, 12])
        self.assertTrue(all(text == "هلا بالجميع" for _, text in bot.sent))
        self.assertEqual(bot.pinned, [])

    async def test_channels_are_included(self):
        from zina import roles

        with patch.object(roles, "CHANNEL_IDS", {-1009}):
            targets = await broadcast.targets_for(FakeBot(), broadcast.GROUPS)
        self.assertIn(-1009, targets)
        self.assertNotIn(11, targets)

    async def test_non_owner_is_ignored_and_usage_for_owner(self):
        self.assertFalse(await broadcast._is_command(self._msg("اذاعة خاص", user=99)))
        message = self._msg("اذاعة خاص")
        message.bot = FakeBot()
        await broadcast.broadcast_command(message)
        self.assertIn("أوامر الإذاعة", message.reply.await_args.args[0])

    async def test_developer_and_secondary_developer_can_broadcast(self):
        from zina import roles

        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(-100,201,'مطور')")
        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(-100,202,'مطور ثانوي')")
        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(-100,203,'مالك اساسي')")
        roles.clear_developer_cache()
        self.assertTrue(await broadcast._is_command(self._msg("اذاعة خاص", user=201)))
        self.assertTrue(await broadcast._is_command(self._msg("اذاعة عام بالتثبيت", user=202)))
        self.assertTrue(await broadcast._is_command(self._msg("ايقاف الاذاعة", user=201)))
        self.assertFalse(await broadcast._is_command(self._msg("اذاعة خاص", user=203)))      # رتبة قروب عادية
        self.assertFalse(await broadcast._is_command(self._msg("مرحبا", user=201)))
        bot = FakeBot()
        message = self._msg("اذاعة خاص هلا من المطور", user=201)
        message.bot = bot
        await broadcast.broadcast_command(message)
        await self._wait()
        self.assertEqual(sorted(chat for chat, _ in bot.sent), [11, 12])
        roles.clear_developer_cache()

    async def test_developer_stops_only_own_broadcast(self):
        await zina_db.execute("INSERT INTO broadcast_jobs(id,kind,targets,started_by) VALUES(501,'all','[]',201)")
        await zina_db.execute("INSERT INTO broadcast_jobs(id,kind,targets,started_by) VALUES(502,'all','[]',?)", (OWNER,))
        broadcast.RUNNING.update({501: None, 502: None})
        try:
            await broadcast.broadcast_command(self._msg("ايقاف الاذاعة", user=201))
            self.assertEqual(broadcast.STOPPED, {501})
            broadcast.STOPPED.clear()
            await broadcast.broadcast_command(self._msg("ايقاف الاذاعة"))                # المالك يوقف الكل
            self.assertEqual(broadcast.STOPPED, {501, 502})
        finally:
            broadcast.RUNNING.pop(501, None)
            broadcast.RUNNING.pop(502, None)
            broadcast.STOPPED.clear()

    async def test_same_command_twice_is_not_repeated(self):
        bot = FakeBot()
        for _ in range(2):
            message = self._msg("اذاعة خاص", reply=SimpleNamespace(message_id=42))
            message.bot = bot
            await broadcast.broadcast_command(message)
            await self._wait()
        self.assertEqual(len(bot.copied), 2)

    async def test_resume_after_restart_continues_from_position(self):
        targets = [11, 12, -1001, -1002]
        await zina_db.execute(
            "INSERT INTO broadcast_jobs(kind,pin,text,targets,position,sent) VALUES('all',0,'هلا',?,2,2)",
            (json.dumps(targets),))
        bot = FakeBot()
        self.assertEqual(await broadcast.resume_jobs(bot), 1)
        await self._wait()
        self.assertEqual([chat for chat, _ in bot.sent], [-1001, -1002])
        row = await zina_db.one("SELECT done, sent FROM broadcast_jobs")
        self.assertEqual(tuple(row), (1, 4))

    async def test_stop_command(self):
        bot = FakeBot()

        async def slow_copy(*args):
            await asyncio.sleep(0.05)
            return SimpleNamespace(message_id=1)
        bot.copy_message = slow_copy
        message = self._msg("اذاعة عام", reply=SimpleNamespace(message_id=42))
        message.bot = bot
        await broadcast.broadcast_command(message)
        await asyncio.sleep(0.02)
        stop = self._msg("ايقاف الاذاعة", message_id=8)
        await broadcast.broadcast_command(stop)
        await self._wait()
        self.assertIn("توقفت الإذاعة", bot.edits[-1])


# ═══════════════════════════ حالة التشغيل ═══════════════════════════
class RuntimeStateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.file = Path(self.tmp) / "state.json"
        self.patches = [patch.object(runtime_state, "STATE_FILE", self.file)]
        for p in self.patches:
            p.start()
        runtime_state.FROZEN["on"] = False
        from zina.music import engine
        self.engine = engine
        engine.STATES.clear()

    async def asyncTearDown(self):
        self.engine.STATES.clear()
        runtime_state.FROZEN["on"] = False
        for p in reversed(self.patches):
            p.stop()

    def _playing(self, chat_id=-500):
        E = self.engine
        st = E.get_state(chat_id)
        st.current = E.register(E.Track(title="اغنية", url="https://youtu.be/x", duration=300, requester="بدر",
                                        requester_id=8))
        st.queue = [E.register(E.Track(title="الثانية", url="https://youtu.be/y"))]
        st.loop_mode = 2
        st.mark_started(95)
        return st

    async def test_snapshot_and_restore_from_same_second(self):
        self._playing()
        runtime_state.save_now()
        saved = runtime_state.load()
        self.assertEqual(saved["music"][0]["position"], 95)
        self.engine.STATES.clear()
        E = self.engine
        stream = AsyncMock()
        with patch.object(E, "ensure_assistant", new=AsyncMock()), patch.object(E, "stream", new=stream), \
                patch.object(E, "show_panel", new=AsyncMock()), patch.object(E, "send", new=AsyncMock()) as send:
            self.assertEqual(await runtime_state.restore_music(), 1)
        self.assertEqual(stream.await_args.kwargs["seek"], 95)
        st = E.STATES[-500]
        self.assertEqual(st.current.title, "اغنية")
        self.assertEqual([t.title for t in st.queue], ["الثانية"])
        self.assertEqual(st.loop_mode, 2)
        self.assertGreaterEqual(st.position(), 95)
        self.assertIn("تكمل من حيث وقفت", send.await_args.args[1])

    async def test_old_state_is_ignored(self):
        self._playing()
        runtime_state.save_now()
        runtime_state.update(saved_at=time.time() - 3 * 3600)
        self.engine.STATES.clear()
        with patch.object(self.engine, "stream", new=AsyncMock()) as stream:
            self.assertEqual(await runtime_state.restore_music(), 0)
        stream.assert_not_awaited()

    async def test_freeze_keeps_state_after_leaving_calls(self):
        self._playing()
        runtime_state.freeze()
        self.engine.STATES.clear()                     # المساعد طلع من المكالمات وقت الإطفاء
        runtime_state.save_now()
        self.assertEqual(len(runtime_state.load()["music"]), 1)

    async def test_downloads_of_saved_songs_are_kept(self):
        E = self.engine
        downloads = Path(self.tmp) / "downloads"
        downloads.mkdir()
        keep, drop = downloads / "keep.m4a", downloads / "drop.m4a"
        keep.write_bytes(b"x")
        drop.write_bytes(b"x")
        with patch.object(E, "DOWNLOADS_DIR", downloads):
            E.clear_downloads({str(keep)})
        self.assertTrue(keep.exists())
        self.assertFalse(drop.exists())


# ═══════════════════════════ التحديث ═══════════════════════════
def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


class UpdaterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.origin = self.tmp / "origin.git"
        self.work = self.tmp / "work"
        self.server = self.tmp / "server"
        _git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        _git(self.tmp, "clone", "-q", str(self.origin), str(self.work))
        _git(self.work, "checkout", "-q", "-b", "main")
        (self.work / "main.py").write_text("x = 1\n")
        (self.work / "favorites.json").write_text("{}")
        _git(self.work, "add", ".")
        _git(self.work, "commit", "-q", "-m", "first")
        _git(self.work, "push", "-q", "origin", "main")
        _git(self.tmp, "clone", "-q", str(self.origin), str(self.server))
        (self.server / "favorites.json").write_text('{"member": 1}')     # بيانات السيرفر (تعديل محلي)
        self.base = patch.object(updater, "BASE_DIR", self.server)
        self.base.start()

    def tearDown(self):
        self.base.stop()

    def _push(self, text, message="second"):
        (self.work / "main.py").write_text(text)
        _git(self.work, "commit", "-qam", message)
        _git(self.work, "push", "-q", "origin", "main")

    async def test_nothing_new(self):
        result = await updater.pull()
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 0)

    async def test_pull_keeps_server_data_and_rollback(self):
        self._push("x = 2\n", "تحديث جديد")
        result = await updater.pull()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["count"], 1)
        self.assertIn("تحديث جديد", result["log"])
        self.assertEqual((self.server / "main.py").read_text(), "x = 2\n")
        self.assertEqual((self.server / "favorites.json").read_text(), '{"member": 1}')
        await updater.rollback(result["old"])
        self.assertEqual((self.server / "main.py").read_text(), "x = 1\n")
        self.assertEqual((self.server / "favorites.json").read_text(), '{"member": 1}')

    async def test_broken_code_is_detected(self):
        self._push("def broken(:\n")
        await updater.pull()
        ok, out = await updater.check_new_code()
        self.assertFalse(ok)
        self.assertIn("SyntaxError", out)

    def test_redact_hides_tokens(self):
        text = updater.redact("fatal: https://user:ghp_abcdefghijklmnop1234@github.com/z/r.git")
        self.assertNotIn("ghp_", text)
        self.assertNotIn("user:", text)


class UpdateCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [patch.object(runtime_state, "STATE_FILE", self.tmp / "s.json"),
                        patch.object(updater, "OWNER_IDS", {OWNER})]
        for p in self.patches:
            p.start()
        runtime_state.FROZEN["on"] = False
        updater.RESTART["requested"] = False

    async def asyncTearDown(self):
        runtime_state.FROZEN["on"] = False
        updater.RESTART["requested"] = False
        for p in reversed(self.patches):
            p.stop()

    def _msg(self, text, user=OWNER, age=0):
        message = MagicMock()
        message.text = text
        message.from_user = SimpleNamespace(id=user)
        message.chat = SimpleNamespace(id=OWNER)
        message.message_id = 5
        message.date = datetime.datetime.fromtimestamp(time.time() - age, tz=datetime.timezone.utc)
        status = MagicMock(message_id=6)
        status.edit_text = AsyncMock()
        message.reply = AsyncMock(return_value=status)
        message.bot = SimpleNamespace(send_message=AsyncMock())
        return message, status

    def test_filter(self):
        self.assertTrue(updater._is_owner_command(self._msg("تحديث البوت")[0]))
        self.assertTrue(updater._is_owner_command(self._msg("تحديث")[0]))
        self.assertFalse(updater._is_owner_command(self._msg("تحديث البوت", user=9)[0]))
        self.assertFalse(updater._is_owner_command(self._msg("تحديث البوت", age=600)[0]))  # من قبل الريستارت

    async def test_update_flow_restarts_and_saves_notice(self):
        message, status = self._msg("تحديث البوت")
        result = {"ok": True, "old": "a", "new": "b", "count": 2, "log": "• شي جديد", "files": ["zina/x.py"],
                  "error": ""}
        with patch.object(updater, "pull", new=AsyncMock(return_value=result)), \
                patch.object(updater, "check_new_code", new=AsyncMock(return_value=(True, ""))), \
                patch.object(updater, "install_requirements", new=AsyncMock()) as pip, \
                patch.object(updater, "request_restart", new=AsyncMock()) as restart, \
                patch.object(updater, "_music_chats", return_value=[-77]):
            await updater.update_command(message)
        restart.assert_awaited_once()
        pip.assert_not_awaited()
        texts = [call.args[0] for call in status.edit_text.await_args_list]
        self.assertTrue(any("انتظروا دقيقة" in text for text in texts))
        message.bot.send_message.assert_awaited_once_with(-77, updater.WAIT_TEXT)
        notice = runtime_state.load()["update_notice"]
        self.assertEqual(notice["message_id"], 6)
        self.assertIn("تم التحديث (2)", notice["done_text"])

    async def test_broken_update_rolls_back_without_restart(self):
        message, status = self._msg("تحديث البوت")
        result = {"ok": True, "old": "a", "new": "b", "count": 1, "log": "", "files": ["requirements.txt"],
                  "error": ""}
        with patch.object(updater, "pull", new=AsyncMock(return_value=result)), \
                patch.object(updater, "install_requirements", new=AsyncMock(return_value=(True, ""))) as pip, \
                patch.object(updater, "check_new_code", new=AsyncMock(return_value=(False, "SyntaxError"))), \
                patch.object(updater, "rollback", new=AsyncMock()) as rollback, \
                patch.object(updater, "request_restart", new=AsyncMock()) as restart:
            await updater.update_command(message)
        pip.assert_awaited_once()
        rollback.assert_awaited_once_with("a")
        restart.assert_not_awaited()
        self.assertIn("رجّعت النسخة القديمة", status.edit_text.await_args.args[0])

    async def test_no_updates(self):
        message, status = self._msg("تحديث")
        result = {"ok": True, "old": "a", "new": "a", "count": 0, "log": "", "files": [], "error": ""}
        with patch.object(updater, "pull", new=AsyncMock(return_value=result)), \
                patch.object(updater, "request_restart", new=AsyncMock()) as restart:
            await updater.update_command(message)
        restart.assert_not_awaited()
        self.assertIn("ما فيه تحديثات", status.edit_text.await_args.args[0])

    async def test_after_restart_edits_the_wait_message(self):
        runtime_state.update(update_notice={"chat_id": OWNER, "message_id": 6, "done_text": "✅ تم", "at": time.time()})
        bot = SimpleNamespace(edit_message_text=AsyncMock())
        await updater.after_restart(bot)
        bot.edit_message_text.assert_awaited_once_with("✅ تم", chat_id=OWNER, message_id=6)
        self.assertNotIn("update_notice", runtime_state.load())

    async def test_request_restart_confirms_last_update(self):
        dp = SimpleNamespace(stop_polling=AsyncMock())
        bot = SimpleNamespace(get_updates=AsyncMock())
        with patch.object(updater, "DISPATCHER", dp), patch.dict(updater.LAST_UPDATE, {"id": 41}):
            await updater.request_restart(bot)
        dp.stop_polling.assert_awaited_once()
        bot.get_updates.assert_awaited_once_with(offset=42, limit=1, timeout=0)
        self.assertTrue(updater.RESTART["requested"])
        self.assertTrue(runtime_state.FROZEN["on"])


if __name__ == "__main__":
    unittest.main()
