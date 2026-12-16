"""R48: «بث» و«فيد»/اختيار صوت-فيديو بالبحث صاروا بـ«ميزات زينا»."""
import unittest

from unittest.mock import AsyncMock, patch

from zina import command_menu as cm


class VideoFeaturesListedTests(unittest.IsolatedAsyncioTestCase):
    def test_builtin_features(self):
        self.assertIn("f_vstream", cm.NODES["feat"].children)
        self.assertIn("f_video", cm.NODES["feat"].children)
        self.assertIn("<code>بث</code>", cm.NODES["f_vstream"].text)
        text = cm.NODES["f_video"].text
        for word in ("<code>فيد</code>", "<code>بحث</code>", "10 دقايق", "50 ميجا", "صوت", "فيديو"):
            self.assertIn(word, text)

    async def test_shown_in_current_features(self):
        with patch.object(cm, "hidden_builtin", new=AsyncMock(return_value=set())), \
                patch.object(cm, "featured_nodes", new=AsyncMock(return_value=[])):
            features = await cm.current_features()
        self.assertIn("f_vstream", features)
        self.assertIn("f_video", features)


if __name__ == "__main__":
    unittest.main()
