"""R51: نايا بالمكالمة ترد بأول 3 ثواني، وما تنتظر أي خطوة أكثر من 5 ثواني (بعدها تنتقل للي بعده)."""
import unittest

from zina.social import ai, talk, tts


class CallTimingTests(unittest.TestCase):
    def test_backup_brain_joins_after_one_second(self):
        self.assertEqual(ai.CALL_HEDGE_AFTER, 1.0)

    def test_nothing_waits_more_than_five_seconds(self):
        self.assertEqual(talk.CALL_AI_TIMEOUT, 5.0)          # المخ: كل مزود 5 ثواني
        self.assertEqual(tts.CALL_STAGGER, 5.0)              # الصوت: مفتاح ما خلص بـ5 ثواني ← اللي بعده معه
        self.assertEqual(tts.CALL_TIMEOUT, 5.0)              # أول انتظار للصوت


if __name__ == "__main__":
    unittest.main()
