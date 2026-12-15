"""الجولة 33: أزرار الحماية الملونة (أخضر شغال/مفتوح، أحمر واقف/مقفول) + «حذف ردي» للمالك وفوق."""
import datetime
import unittest

from aiogram.types import Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina.handlers import FEATURE_PANEL_SETTINGS, submenu_keyboard


def _style(button):
    return getattr(button, "style", None)                 # زر بدون لون ما فيه الحقل أصلاً


def _buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


class ColorTests(unittest.TestCase):
    def test_content_locks_red_when_locked_green_when_open(self):
        markup = submenu_keyboard("content_locks", (1, 1, 0), content_lock_state={"photos": True}, owner_id=55)
        photos = next(r for r in markup.inline_keyboard if r[0].callback_data.endswith("photos:1"))
        self.assertEqual((_style(photos[0]), _style(photos[1])), ("danger", None))          # مقفول ← أحمر
        videos = next(r for r in markup.inline_keyboard if r[0].callback_data.endswith("videos:1"))
        self.assertEqual((_style(videos[0]), _style(videos[1])), (None, "success"))         # مفتوح ← أخضر

    def test_features_green_when_enabled_red_when_disabled(self):
        state = {key: default for key, _l, default in FEATURE_PANEL_SETTINGS}
        state["whispers"], state["self_kick"] = True, False
        markup = submenu_keyboard("features", (1, 1, 0), feature_state=state, owner_id=55)
        rows = {r[0].callback_data.split(":")[3]: r for r in markup.inline_keyboard if "feature_set" in r[0].callback_data}
        self.assertEqual((_style(rows["whispers"][0]), _style(rows["whispers"][1])), ("success", None))
        self.assertEqual((_style(rows["self_kick"][0]), _style(rows["self_kick"][1])), (None, "danger"))
        self.assertEqual(len(rows), len(FEATURE_PANEL_SETTINGS))

    def test_security_switches_are_colored_and_keep_owner_binding(self):
        markup = submenu_keyboard("security", (1, 1, 0), feature_state={"protection_master": False}, owner_id=55)
        styles = {b.callback_data: _style(b) for b in _buttons(markup)}
        self.assertEqual(styles["zina:55:toggle:antiflood"], "success")                # شغال
        self.assertEqual(styles["zina:55:toggle:anti_links"], "danger")                # واقف
        self.assertEqual(styles["zina:55:protection_set:0"], "danger")                 # الحماية معطّلة
        self.assertIsNone(styles["zina:55:protection_set:1"])


class DeleteMemberReplyTests(DispatcherHarness):
    async def reply_say(self, user, text, to):
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP, from_user=to, text="x")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text, reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))

    async def test_manager_cannot_delete_others_reply_but_owner_rank_can(self):
        from zina.db import execute, one

        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        manager, malik, member = self.member(), self.member(), self.member()
        await self.reply_say(owner, "رفع مدير", manager)
        await self.reply_say(owner, "رفع مالك", malik)
        await execute("INSERT INTO member_replies(chat_id,user_id,keyword,content_type,content) "
                      "VALUES(?,?,'هلا','text','مرحبا')", (GROUP.id, member.id))
        self.calls.clear()
        await self.reply_say(manager, "حذف ردي", member)
        self.assertTrue(any("للمالك والمالك الأساسي" in (t or "") for t in self.replies()), self.replies())
        self.assertTrue(await one("SELECT 1 FROM member_replies WHERE user_id=?", (member.id,)))
        self.calls.clear()
        await self.reply_say(malik, "حذف ردي", member)
        self.assertIn("تم حذف الرد بنجاح.", self.replies())
        self.assertIsNone(await one("SELECT 1 FROM member_replies WHERE user_id=?", (member.id,)))
        # العضو يحذف ردّه هو عادي
        await execute("INSERT INTO member_replies(chat_id,user_id,keyword,content_type,content) "
                      "VALUES(?,?,'هاي','text','اهلين')", (GROUP.id, member.id))
        self.calls.clear()
        await self.say(member, "حذف ردي")
        self.assertIn("تم حذف الرد بنجاح.", self.replies())
