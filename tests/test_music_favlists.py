"""قوائم المفضلة المتعددة."""
import json
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import CallbackQuery, Chat, Message, User

from zina.music import commands as R
from zina.music import engine as E

GROUP = Chat(id=-100777, type="supergroup", title="G")


def track(title="Song"):
    return E.register(E.Track(title=title, url=f"https://youtu.be/{title}", requester="T", requester_id=55))


def cq(data, user_id=55, message_id=9):
    message = Message(message_id=message_id, date=datetime.now(UTC), chat=GROUP,
                      from_user=User(id=1, is_bot=True, first_name="Bot"), text="x")
    return CallbackQuery(id="1", from_user=User(id=user_id, is_bot=False, first_name="خالد"),
                         chat_instance="c", data=data, message=message)


def text_msg(text, user_id=55):
    return SimpleNamespace(
        text=text, chat=SimpleNamespace(id=GROUP.id, type="supergroup"),
        from_user=SimpleNamespace(id=user_id, full_name="خالد", username=None, is_bot=False),
        reply=AsyncMock(return_value=SimpleNamespace(message_id=500)),
    )


def datas(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


class FavListsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "fav.json"
        self.store = E.JsonStore(self.path)
        self.patches = [
            patch.object(E, "FAVORITES", self.store),
            patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True)),
            patch.object(R, "music_allowed", new=AsyncMock(return_value=True)),
            patch.object(R, "answer", new=AsyncMock()),
            patch.object(E, "edit", new=AsyncMock(return_value=True)),
            patch.object(E, "send", new=AsyncMock(return_value=SimpleNamespace(message_id=321))),
            patch.object(E, "delete", new=AsyncMock()),
            patch.object(R, "spawn", new=lambda c: c.close()),
        ]
        for p in self.patches:
            p.start()
        R.FAV_NAME_PENDING.clear()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        R.FAV_NAME_PENDING.clear()
        self.tmp.cleanup()

    async def send_name(self, text, user_id=55):
        message = text_msg(text, user_id)
        self.assertTrue(await R.FavNameInput()(message))
        await R.fav_list_name_input(message)
        return message

    async def test_first_mufaddalati_asks_for_a_list_name_then_shows_lists_with_add_button(self):
        message = text_msg("مفضلاتي")
        await R.music_favorites(message)
        self.assertIn("أرسل اسم قائمة المفضلة", message.reply.await_args.args[0])
        self.assertIn((GROUP.id, 55), R.FAV_NAME_PENDING)

        reply = await self.send_name("عود")
        self.assertEqual([f["name"] for f in E.fav_lists(55)], ["عود"])
        self.assertNotIn((GROUP.id, 55), R.FAV_NAME_PENDING)
        text = reply.reply.await_args.args[0]
        self.assertIn("انشأت قائمة", text)
        buttons = datas(reply.reply.await_args.kwargs["reply_markup"])
        self.assertIn("mu:fo:55:1:0:0", buttons)   # زر القائمة
        self.assertIn("mu:fn:55", buttons)         # ➕ إضافة مفضلة جديدة
        # أي رسالة بعدها ما تنحسب اسم قائمة
        self.assertFalse(await R.FavNameInput()(text_msg("هلا")))

    async def test_add_new_list_button_creates_a_second_list(self):
        E.fav_create_list(55, "عود")
        await R.music_callback(cq("mu:fn:55"), bot=None)
        self.assertIn("أرسل اسم قائمة", E.edit.await_args.args[2])
        await self.send_name("جلسات يمني")
        await self.send_name_after_button("قرآن")
        self.assertEqual([f["name"] for f in E.fav_lists(55)], ["عود", "جلسات يمني", "قرآن"])
        _text, markup = E.fav_menu(55, "خالد")
        buttons = datas(markup)
        self.assertEqual(buttons[:3], ["mu:fo:55:1:0:0", "mu:fo:55:2:0:0", "mu:fo:55:3:0:0"])
        self.assertEqual(buttons[3], "mu:fn:55")

    async def send_name_after_button(self, name):
        await R.music_callback(cq("mu:fn:55"), bot=None)
        return await self.send_name(name)

    async def test_heart_without_lists_asks_name_and_saves_the_song_in_it(self):
        t = track("ياسر")
        await R.music_callback(cq(f"mu:fv:{t.uid}"), bot=None)
        self.assertIn("أرسل اسم قائمة المفضلة", E.send.await_args.args[1])
        reply = await self.send_name("خليجي")
        fav = E.fav_lists(55)[0]
        self.assertEqual((fav["name"], [i["title"] for i in fav["items"]]), ("خليجي", ["ياسر"]))
        self.assertIn("وحفظت فيها", reply.reply.await_args.args[0])

    async def test_heart_with_lists_asks_which_list_and_saves_there(self):
        _s, oud = E.fav_create_list(55, "عود")
        _s, quran = E.fav_create_list(55, "قرآن")
        t = track("سورة الكهف")
        await R.music_callback(cq(f"mu:fv:{t.uid}"), bot=None)
        text, markup = E.send.await_args.args[1], E.send.await_args.args[2]
        self.assertIn("وين تبي تحفظ", text)
        buttons = datas(markup)
        self.assertIn(f"mu:fs:55:{t.uid}:{oud['id']}", buttons)
        self.assertIn(f"mu:fs:55:{t.uid}:{quran['id']}", buttons)
        self.assertIn(f"mu:fw:55:{t.uid}", buttons)    # ➕ قائمة جديدة
        await R.music_callback(cq(f"mu:fs:55:{t.uid}:{quran['id']}"), bot=None)
        self.assertEqual([i["title"] for i in E.fav_list(55, quran["id"])], ["سورة الكهف"])
        self.assertEqual(E.fav_list(55, oud["id"]), [])
        self.assertIn("انحفظت في", E.edit.await_args.args[2])
        # «➕ قائمة جديدة» من نفس الاختيار
        t2 = track("زامل")
        await R.music_callback(cq(f"mu:fw:55:{t2.uid}"), bot=None)
        await self.send_name("زوامل")
        self.assertEqual([i["title"] for i in E.fav_list(55, E.fav_lists(55)[-1]["id"])], ["زامل"])

    async def test_list_page_has_songs_then_delete_and_play_all_and_back(self):
        _s, oud = E.fav_create_list(55, "عود")
        for i in range(3):
            E.fav_add(55, track(f"S{i}"), oud["id"])
        await R.music_callback(cq(f"mu:fo:55:{oud['id']}:0:0"), bot=None)
        text, markup = E.edit.await_args.args[2], E.edit.await_args.args[3]
        self.assertIn("عود", text)
        buttons = datas(markup)
        self.assertEqual(buttons[:3], [f"mu:fq:55:{oud['id']}:{i}" for i in range(3)])
        self.assertEqual(buttons[3:6], [f"mu:fo:55:{oud['id']}:0:1", f"mu:fz:55:{oud['id']}", "mu:fm:55"])
        await R.music_callback(cq(f"mu:fx:55:{oud['id']}:1:0"), bot=None)
        self.assertEqual([i["title"] for i in E.fav_list(55, oud["id"])], ["S0", "S2"])

    async def test_play_one_and_play_all_from_a_list(self):
        _s, oud = E.fav_create_list(55, "عود")
        E.fav_add(55, track("A"), oud["id"])
        spawned = []
        with patch.object(E, "ENABLED", True), \
             patch.object(R, "spawn", new=lambda c: (spawned.append(c.cr_code.co_name), c.close())):
            await R.music_callback(cq(f"mu:fq:55:{oud['id']}:0"), bot=None)
            await R.music_callback(cq(f"mu:fz:55:{oud['id']}"), bot=None)
        self.assertEqual(spawned, ["enqueue", "enqueue_many"])

    async def test_delete_list_asks_confirmation(self):
        _s, oud = E.fav_create_list(55, "عود")
        await R.music_callback(cq(f"mu:fr:55:{oud['id']}:0"), bot=None)
        self.assertIn("متأكد", E.edit.await_args.args[2])
        self.assertTrue(E.fav_lists(55))
        await R.music_callback(cq(f"mu:fr:55:{oud['id']}:1"), bot=None)
        self.assertEqual(E.fav_lists(55), [])

    async def test_favorite_lists_are_independent_per_member(self):
        _s, oud = E.fav_create_list(55, "عود")
        _s, quran = E.fav_create_list(66, "قرآن")
        E.fav_add(55, track("عود 1"), oud["id"])
        E.fav_add(66, track("آية"), quran["id"])
        self.assertEqual([x["name"] for x in E.fav_lists(55)], ["عود"])
        self.assertEqual([x["name"] for x in E.fav_lists(66)], ["قرآن"])
        self.assertEqual([x["title"] for x in E.fav_list(55, oud["id"])], ["عود 1"])
        self.assertEqual([x["title"] for x in E.fav_list(66, quran["id"])], ["آية"])
        self.assertEqual(E.fav_list(55, quran["id"]), [])
        self.assertEqual(E.fav_list(66, oud["id"]), [])

    async def test_other_members_cannot_use_my_lists(self):
        _s, oud = E.fav_create_list(55, "عود")
        await R.music_callback(cq(f"mu:fr:55:{oud['id']}:1", user_id=66), bot=None)
        self.assertTrue(E.fav_lists(55))
        self.assertIn("🔒", R.answer.await_args.args[1])

    async def test_cancel_and_invalid_names(self):
        R.ask_list_name(GROUP.id, 55)
        too_long = await self.send_name("ا" * 40)
        self.assertIn("اسم قصير", too_long.reply.await_args.args[0])
        self.assertIn((GROUP.id, 55), R.FAV_NAME_PENDING)
        await self.send_name("الغاء")
        self.assertNotIn((GROUP.id, 55), R.FAV_NAME_PENDING)
        self.assertEqual(E.fav_lists(55), [])
        # expired prompt is ignored
        R.ask_list_name(GROUP.id, 55)
        R.FAV_NAME_PENDING[(GROUP.id, 55)]["expires"] = time.monotonic() - 1
        self.assertFalse(await R.FavNameInput()(text_msg("عود")))
        # slash commands are never eaten
        R.ask_list_name(GROUP.id, 55)
        self.assertFalse(await R.FavNameInput()(text_msg("/play x")))
        self.assertFalse(await R.FavNameInput()(text_msg("مفضلاتي")))
        self.assertFalse(await R.FavNameInput()(text_msg("شغل فيروز")))
        self.assertTrue(await R.FavNameInput()(text_msg("فيروز")))

    def test_old_single_list_favorites_become_a_list_named_mufaddalati(self):
        self.path.write_text(json.dumps({"55": [{"title": "قديمة", "url": "https://youtu.be/old"}]}), encoding="utf-8")
        store = E.JsonStore(self.path)
        with patch.object(E, "FAVORITES", store):
            lists = E.fav_lists(55)
            self.assertEqual((lists[0]["name"], lists[0]["items"][0]["title"]), ("مفضلتي", "قديمة"))
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.assertEqual(saved["55"]["lists"][0]["name"], "مفضلتي")
            _s, new = E.fav_create_list(55, "عود")
            self.assertEqual(new["id"], 2)

    def test_duplicate_list_names_reuse_the_same_list_and_limit_is_enforced(self):
        _s, first = E.fav_create_list(55, "عود")
        status, again = E.fav_create_list(55, " عود ")
        self.assertEqual((status, again["id"]), ("exists", first["id"]))
        for i in range(E.MAX_FAV_LISTS - 1):
            E.fav_create_list(55, f"L{i}")
        self.assertEqual(E.fav_create_list(55, "زيادة")[0], "full")
        self.assertNotIn("mu:fn:55", datas(E.fav_menu(55, "خالد")[1]))
