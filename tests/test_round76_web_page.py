"""R76: صفحة زينا على منفذ الاستضافة (WEB_PORT أو SERVER_PORT)."""
import os
import socket
import unittest
from unittest.mock import patch

import aiohttp

from zina import web_server


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WebPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await web_server.stop()

    def test_port_from_env(self):
        with patch.dict(os.environ, {"WEB_PORT": "", "SERVER_PORT": "2676"}):
            self.assertEqual(web_server.configured_port(), 2676)
        with patch.dict(os.environ, {"WEB_PORT": "8080", "SERVER_PORT": "2676"}):
            self.assertEqual(web_server.configured_port(), 8080)
        with patch.dict(os.environ, {"WEB_PORT": "0", "SERVER_PORT": "2676"}):
            self.assertEqual(web_server.configured_port(), 0)
        with patch.dict(os.environ, {"WEB_PORT": "", "SERVER_PORT": ""}):
            self.assertEqual(web_server.configured_port(), 0)

    async def test_disabled_without_port(self):
        self.assertFalse(await web_server.start(0))

    async def test_serves_page_and_health(self):
        port = free_port()
        self.assertTrue(await web_server.start(port))
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("زينا شغالة", await r.text())
            async with session.get(f"http://127.0.0.1:{port}/health") as r:
                self.assertTrue((await r.json())["ok"])

    async def test_busy_port_does_not_crash(self):
        with socket.socket() as s:
            s.bind(("0.0.0.0", 0))
            s.listen()
            self.assertFalse(await web_server.start(s.getsockname()[1]))
        self.assertTrue(web_server.STATE["error"])


if __name__ == "__main__":
    unittest.main()
