import unittest

from zina.polls import parse_poll_payload, parse_quiz_payload


class PollPayloadTests(unittest.TestCase):
    def test_regular_poll_accepts_two_options(self):
        self.assertEqual(
            parse_poll_payload("أفضل لون؟ | أسود | أزرق"),
            ("أفضل لون؟", ["أسود", "أزرق"]),
        )

    def test_quiz_accepts_correct_answer_and_two_distractors(self):
        self.assertEqual(
            parse_quiz_payload("عاصمة اليمن؟ | صنعاء | عدن | تعز"),
            ("عاصمة اليمن؟", ["صنعاء", "عدن", "تعز"]),
        )

    def test_duplicate_options_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("اختر | نعم | نعم")

    def test_blank_option_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("اختر | نعم | ")

    def test_too_many_options_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("اختر | " + " | ".join(str(i) for i in range(11)))

    def test_long_question_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("س" * 301 + " | نعم | لا")


if __name__ == "__main__":
    unittest.main()
