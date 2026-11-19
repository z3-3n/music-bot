import importlib
import unittest


class StartupSmokeTests(unittest.TestCase):
    def test_main_and_all_registered_routers_import(self):
        module = importlib.import_module("main")
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()
