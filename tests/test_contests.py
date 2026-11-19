import unittest

from zina.contests import map_numeric_answer, normalize_question


class ContestAnswerMappingTests(unittest.TestCase):
    def test_number_maps_to_shuffled_original_index(self):
        order = [2, 0, 3, 1]
        self.assertEqual(map_numeric_answer(1, order), 2)
        self.assertEqual(map_numeric_answer(2, order), 0)
        self.assertEqual(map_numeric_answer(3, order), 3)
        self.assertEqual(map_numeric_answer(4, order), 1)

    def test_invalid_number_is_rejected(self):
        order = [2, 0, 3, 1]
        self.assertIsNone(map_numeric_answer(0, order))
        self.assertIsNone(map_numeric_answer(5, order))

    def test_invalid_order_is_rejected(self):
        self.assertIsNone(map_numeric_answer(1, [0, 1, 2]))
        self.assertIsNone(map_numeric_answer(1, [0, 1, 2, 4]))

    def test_question_normalization_ignores_case_and_spacing(self):
        self.assertEqual(normalize_question("  كم   عدد الكواكب؟ "), normalize_question("كم عدد الكواكب؟"))
        self.assertNotEqual(normalize_question("سؤال أول"), normalize_question("سؤال ثان"))


if __name__ == "__main__":
    unittest.main()
