import unittest

from zina.command_locks import BUILTIN_ALIASES, KNOWN_COMMANDS, normalize_command
from zina.games import GAME_ALIASES, GAME_PACK, SAFE_ENTERTAINMENT
from zina.media_commands import FUN_RANKS


class EntertainmentCatalogTests(unittest.TestCase):
    def test_fun_rank_catalog_contains_all_requested_categories(self):
        expected = {
            "دين", "عامة", "المختلف", "أمثلة", "العكس", "حزورة", "معاني",
            "بات", "خمن", "الأسرع", "إيموجي", "أسئلة", "اسألني", "لغز",
            "روليت", "رياضيات", "إنجليزي", "كت تويت", "حروف", "أحكام",
            "عقاب", "زووم", "كتابة", "كلمات", "ترتيب", "عواصم", "تفكيك", "أعلام",
        }
        self.assertTrue(expected.issubset(set(FUN_RANKS)))

    def test_all_game_commands_are_recognized_without_dot(self):
        commands = {
            "دين", "عامة", "المختلف", "أمثلة", "العكس", "حزورة", "معاني",
            "بات", "خمن", "الأسرع", "إيموجي", "أسئلة", "اسألني", "لغز",
            "رياضيات", "إنجليزي", "حروف", "كتابة", "كلمات", "ترتيب",
            "عواصم", "تفكيك", "أعلام",
        }
        self.assertTrue(commands.issubset(set(KNOWN_COMMANDS)))

    def test_aliases_route_to_the_intended_entertainment_commands(self):
        self.assertEqual(GAME_ALIASES["بات"], "الأسرع")
        self.assertEqual(GAME_ALIASES["حزورة"], "لغز")
        self.assertEqual(GAME_ALIASES["خمن"], "إيموجي")
        self.assertEqual(GAME_ALIASES["معاني"], "إنجليزي")
        self.assertEqual(BUILTIN_ALIASES["كت"], "كت تويت")
        self.assertEqual(normalize_command(".كت تويت"), "كت تويت")

    def test_command_list_and_custom_alias_commands_are_recognized(self):
        self.assertIn("الأوامر", KNOWN_COMMANDS)
        self.assertIn("الأوامر المضافة", KNOWN_COMMANDS)
        self.assertIn("اضف امر", KNOWN_COMMANDS)

    def test_safe_entertainment_catalog_is_populated(self):
        expected = {".روليت", ".أحكام", ".عقاب", ".كت تويت", ".زووم"}
        self.assertTrue(expected.issubset(SAFE_ENTERTAINMENT))
        self.assertTrue(all(items for items in SAFE_ENTERTAINMENT.values()))

    def test_entertainment_games_have_question_packs(self):
        expected = {"دين", "عامة", "المختلف", "العكس", "أمثلة", "الأسرع",
                    "رياضيات", "عواصم", "أعلام", "إنجليزي", "إيموجي"}
        self.assertTrue(expected.issubset(GAME_PACK))


if __name__ == "__main__":
    unittest.main()
