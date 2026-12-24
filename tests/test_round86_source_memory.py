"""R86: persistent source memory and persisted YouTube cooldown."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from zina.music import engine as E


class SourceMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "music_sources.json"
        self.memory = json.loads(json.dumps(E._SOURCE_MEMORY))
        self.state = dict(E.YT_STATE)
        E._SOURCE_MEMORY.clear()
        E._SOURCE_MEMORY.update({"sources": {}, "youtube_blocked_until": 0.0})
        E.YT_STATE["blocked_until"] = float("-inf")

    def tearDown(self):
        E._SOURCE_MEMORY.clear()
        E._SOURCE_MEMORY.update(self.memory)
        E.YT_STATE.clear()
        E.YT_STATE.update(self.state)
        self.temp.cleanup()

    def test_selected_source_survives_reload_and_never_stores_stream_url(self):
        info = {
            "webpage_url": "https://soundcloud.com/artist/song",
            "url": "https://cf-media.sndcdn.com/temporary-stream",
            "_source": "SoundCloud",
        }
        with patch.object(E, "SOURCE_MEMORY_FILE", self.path):
            E._remember_source("  Song   Name ", info)
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.assertEqual(saved["sources"]["song name"]["url"], info["webpage_url"])
            self.assertNotIn("temporary-stream", self.path.read_text(encoding="utf-8"))
            E._SOURCE_MEMORY["sources"].clear()
            E._load_source_memory()
            cached = E._cached_source("song name")
        self.assertEqual(cached["url"], info["webpage_url"])
        self.assertEqual(cached["source"], "SoundCloud")

    def test_youtube_block_cooldown_survives_process_restart(self):
        with patch.object(E, "SOURCE_MEMORY_FILE", self.path):
            E._mark_youtube_blocked()
            self.assertTrue(E.youtube_blocked())
            E.YT_STATE["blocked_until"] = float("-inf")
            E._SOURCE_MEMORY["youtube_blocked_until"] = 0.0
            E._load_source_memory()
            self.assertTrue(E.youtube_blocked())

    def test_expired_source_is_removed(self):
        with patch.object(E, "SOURCE_MEMORY_FILE", self.path):
            E._SOURCE_MEMORY["sources"]["old song"] = {
                "url": "https://soundcloud.com/a/old",
                "source": "SoundCloud",
                "saved_at": time.time() - E.SOURCE_CACHE_TTL - 1,
            }
            self.assertIsNone(E._cached_source("old song"))
            self.assertNotIn("old song", E._SOURCE_MEMORY["sources"])

    def test_cached_source_is_used_before_youtube_extraction(self):
        with patch.object(E, "SOURCE_MEMORY_FILE", self.path):
            E._remember_source("same song", {
                "webpage_url": "https://soundcloud.com/a/song",
                "_source": "SoundCloud",
            })
            calls = []

            def once(url, **kwargs):
                calls.append(url)
                return {"webpage_url": url, "url": "https://stream.invalid/audio", "_source": "SoundCloud"}

            result = E._source_chain(
                "ytsearch1:same song",
                "same song",
                once,
                lambda query: self.fail("A cached source must prevent another search"),
            )
        self.assertEqual(calls, ["https://soundcloud.com/a/song"])
        self.assertEqual(result["webpage_url"], "https://soundcloud.com/a/song")

    def test_http_403_and_age_gate_are_not_global_bot_blocks(self):
        self.assertFalse(E._is_global_youtube_block(RuntimeError("HTTP Error 403: Forbidden")))
        self.assertFalse(E._is_global_youtube_block(RuntimeError("Sign in to confirm your age")))
        self.assertTrue(E._is_global_youtube_block(RuntimeError("Sign in to confirm you're not a bot")))

    def test_explicit_youtube_bot_block_stops_client_fallbacks(self):
        with patch.object(E, "SOURCE_MEMORY_FILE", self.path), \
                patch.object(E, "fast_available", return_value=True):
            calls = []

            def once(url, **kwargs):
                calls.append(url)
                raise RuntimeError("Sign in to confirm you're not a bot")

            fallback = {"webpage_url": "https://soundcloud.com/a/song", "_source": "SoundCloud"}
            result = E._source_chain(
                "ytsearch1:song",
                "song",
                once,
                lambda query: fallback,
            )
        self.assertEqual(len(calls), 1)
        self.assertTrue(E.youtube_blocked())
        self.assertEqual(result["_source"], "SoundCloud")


if __name__ == "__main__":
    unittest.main()
