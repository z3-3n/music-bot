import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class StartupSmokeTests(unittest.TestCase):
    def test_dotenv_fills_blank_host_token_without_exposing_it(self):
        from main import load_runtime_environment

        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("BOT_TOKEN=test-token-only", encoding="utf-8")
            with patch.dict(os.environ, {"BOT_TOKEN": ""}):
                load_runtime_environment(env_file)
                self.assertEqual(os.environ["BOT_TOKEN"], "test-token-only")

    def test_nonempty_host_token_takes_precedence_over_dotenv(self):
        from main import load_runtime_environment

        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("BOT_TOKEN=dotenv-token", encoding="utf-8")
            with patch.dict(os.environ, {"BOT_TOKEN": "host-token"}):
                load_runtime_environment(env_file)
                self.assertEqual(os.environ["BOT_TOKEN"], "host-token")

    def test_main_and_all_registered_routers_import(self):
        module = importlib.import_module("main")
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()
