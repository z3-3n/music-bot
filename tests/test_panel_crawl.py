"""يضغط كل أزرار لوحة الإعدادات بنفس المستخدم ويتأكد أنه لا يوجد زر ميت أو مرفوض."""
import os
import tempfile
from collections import deque
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import unittest
from aiogram import Bot, Dispatcher
from aiogram.types import CallbackQuery, Chat, Message, Update, User

import zina.db as db
import zina.handlers as handlers
import zina.owner_commands as owner_commands

OWNER = 55
CHAT = -10055
BOT_ID = 999

REJECTIONS = ("تخص صاحب", "لا يخصك", "انتهت صلاحية", "غير متاح حالياً", "غير معروف", "غير صالح")


def _labels(markup):
    return [b for row in (markup.inline_keyboard if markup else []) for b in row]


async def _press(dispatcher, bot, data, update_id):
    edits, answers, sent = [], [], []

    async def edit_text(self, text, **kwargs):
        edits.append((text, kwargs.get("reply_markup")))

    async def edit_markup(self, reply_markup=None, **kwargs):
        edits.append(("", reply_markup))

    async def message_answer(self, text, **kwargs):
        sent.append((text, kwargs.get("reply_markup")))

    async def query_answer(self, text=None, show_alert=None, **kwargs):
        answers.append(text or "")

    message = Message(
        message_id=7, date=datetime.now(UTC),
        chat=Chat(id=CHAT, type="supergroup", title="g"),
        from_user=User(id=BOT_ID, is_bot=True, first_name="Zeena"),
        text="panel",
    )
    update = Update(update_id=update_id, callback_query=CallbackQuery(
        id=str(update_id), chat_instance="1", data=data, message=message,
        from_user=User(id=OWNER, is_bot=False, first_name="Owner"),
    ))
    with (
        patch.object(Message, "edit_text", edit_text),
        patch.object(Message, "edit_reply_markup", edit_markup),
        patch.object(Message, "answer", message_answer),
        patch.object(Message, "reply", message_answer),
        patch.object(CallbackQuery, "answer", query_answer),
        patch("zina.roles._get_member_status", new=AsyncMock(return_value="creator")),
        patch.object(Bot, "get_me", new=AsyncMock(return_value=User(id=BOT_ID, is_bot=True, first_name="Z"))),
        patch.object(Bot, "get_chat_member", new=AsyncMock(side_effect=Exception("skip"))),
    ):
        try:
            await dispatcher.feed_update(bot, update)
        except Exception as error:  # noqa: BLE001 - reported below
            if "skip" not in str(error):
                raise
    return edits, answers, sent



class PanelCrawlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.mkdtemp()
        self._db_patch = patch.object(db, "DB_PATH", os.path.join(tmp, "z.sqlite3"))
        self._db_patch.start()
        await db.init_db()
        for router in (handlers.router, owner_commands.router):
            router._parent_router = None
        self._clear_state()
        self.dispatcher = Dispatcher()
        self.dispatcher.include_router(owner_commands.router)
        self.dispatcher.include_router(handlers.router)
        self.bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        self.env = (self.dispatcher, self.bot)

    @staticmethod
    def _clear_state():
        for name in ("command_menu_sessions", "command_role_sessions", "pending_panel_input", "pending_lock_role"):
            getattr(handlers, name).clear()

    async def asyncTearDown(self):
        self._clear_state()
        await self.bot.session.close()
        self._db_patch.stop()
        for router in (handlers.router, owner_commands.router):
            router._parent_router = None

    async def test_every_panel_button_works_for_the_same_owner(self):
        dispatcher, bot = self.env
        start = handlers.settings_keyboard((1, 1, 0), OWNER)
        queue = deque(b.callback_data for b in _labels(start))
        seen, presses, problems = set(), 0, []
        reached_back = 0
        while queue and presses < 600:
            data = queue.popleft()
            if not data or data in seen or data.endswith("bot_permissions"):
                continue
            if not data.startswith(("zina:", "cmdctl:", "cmdmenu:")):
                continue
            seen.add(data)
            presses += 1
            if data.startswith("zina:"):
                assert data.startswith(f"zina:{OWNER}:"), f"زر غير مربوط بصاحب اللوحة: {data}"
            edits, answers, sent = await _press(dispatcher, bot, data, presses)
            for text in answers:
                if any(word in text for word in REJECTIONS):
                    problems.append((data, text))
            for _text, markup in edits:
                for button in _labels(markup):
                    if button.text.startswith("⬅️ رجوع"):
                        reached_back += 1
                    # لا نكرر صفحات قوائم الأوامر الطويلة كلها، يكفي أول صفحة وأول أمر.
                    cb = button.callback_data or ""
                    if cb.startswith("cmdctl:pick:") and not cb.endswith(":0"):
                        continue
                    if cb.startswith("cmdctl:page:"):
                        continue
                    queue.append(cb)
        problems = [p for p in problems if not (p[0].startswith("cmdctl:") and "انتهت صلاحية" in p[1])]
        assert not problems, problems
        assert presses > 60
        assert reached_back > 10
        # كل الأقسام وصلنا لها
        for section in ("features", "locks", "security", "content_locks", "ai", "alerts"):
            assert f"zina:{OWNER}:{section}" in seen
        # التبديل ثم الرجوع ثم الضغط مرة ثانية كله مر
        assert any(s.startswith(f"zina:{OWNER}:feature_set:") for s in seen)
        assert any(s.startswith("cmdctl:pick:") for s in seen)
        assert any(s.startswith("cmdctl:role:") for s in seen)


    async def test_feature_toggle_keeps_owner_and_checkmark(self):
        dispatcher, bot = self.env
        edits, answers, _ = await _press(dispatcher, bot, f"zina:{OWNER}:feature_set:whispers:0", 1)
        markup = edits[-1][1]
        buttons = _labels(markup)
        assert all(b.callback_data.startswith(f"zina:{OWNER}:") for b in buttons)
        row = next(r for r in markup.inline_keyboard if r[0].callback_data.endswith("whispers:1"))
        assert "✅" not in row[0].text and "✅" in row[1].text
        assert buttons[-1].text == "⬅️ رجوع للإعدادات"
        edits, answers, _ = await _press(dispatcher, bot, buttons[-1].callback_data, 2)
        assert not any("تخص" in a for a in answers)
        assert "لوحة إعدادات المجموعة" in edits[-1][0]


    async def test_command_lock_menu_has_back_to_settings_and_finishes_with_back(self):
        dispatcher, bot = self.env
        edits, _a, _s = await _press(dispatcher, bot, f"zina:{OWNER}:lock_command", 1)
        buttons = _labels(edits[-1][1])
        back = [b for b in buttons if b.text == "⬅️ رجوع للإعدادات"]
        assert back and back[0].callback_data == f"zina:{OWNER}:locks"
        pick = next(b for b in buttons if b.callback_data.startswith("cmdctl:pick:"))
        edits, _a, _s = await _press(dispatcher, bot, pick.callback_data, 2)
        role = next(b for b in _labels(edits[-1][1]) if b.callback_data.startswith("cmdctl:role:"))
        edits, answers, _s = await _press(dispatcher, bot, role.callback_data, 3)
        assert "تم حفظ قفل الأمر." in answers
        done = _labels(edits[-1][1])
        assert any(b.callback_data == f"zina:{OWNER}:locks" for b in done)
        rows = await db.all_rows("SELECT command FROM command_locks WHERE chat_id=?", (CHAT,))
        assert len(rows) == 1
        # فتح الأمر من اللوحة
        edits, _a, _s = await _press(dispatcher, bot, f"zina:{OWNER}:unlock_command", 4)
        pick = next(b for b in _labels(edits[-1][1]) if b.callback_data.startswith("cmdctl:pick:"))
        edits, answers, _s = await _press(dispatcher, bot, pick.callback_data, 5)
        assert "تم فتح الأمر." in answers
        assert await db.all_rows("SELECT command FROM command_locks WHERE chat_id=?", (CHAT,)) == []
        # لا توجد أوامر مقفلة: رسالة مع زر رجوع بدل لوحة ميتة
        edits, _a, _s = await _press(dispatcher, bot, f"zina:{OWNER}:unlock_command", 6)
        assert "لا توجد أوامر مقفلة" in edits[-1][0]
        assert any(b.callback_data == f"zina:{OWNER}:locks" for b in _labels(edits[-1][1]))


if __name__ == "__main__":
    unittest.main()
