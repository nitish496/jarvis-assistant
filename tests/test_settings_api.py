"""Settings endpoints: keys masked, writes refused from another site, order and voice saved."""
import asyncio
import os
import socket
import unittest

import aiohttp

from jarvis import config, keystore, server, settings, voices
from jarvis.core import hub


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class SettingsApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile, pathlib
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self._env, self._sf = keystore.ENV, config.SETTINGS_FILE
        keystore.ENV = self.tmp / ".env"
        config.SETTINGS_FILE = self.tmp / "s.json"
        self.port = free_port(); self._port = config.PORT; config.PORT = self.port
        hub.bind_loop(asyncio.get_running_loop()); hub.stop_event = asyncio.Event(); hub._listeners.clear()
        self.runner = await server.start_server()
        self.base = f"http://127.0.0.1:{self.port}"
        self.http = aiohttp.ClientSession()

    async def asyncTearDown(self):
        await self.http.close(); await self.runner.cleanup()
        keystore.ENV, config.SETTINGS_FILE, config.PORT = self._env, self._sf, self._port
        for k in ("NVIDIA_API_KEY", "JARVIS_CHAIN"):
            os.environ.pop(k, None)

    async def test_light_mode_is_saved_checked_and_told_to_the_pages(self):
        from unittest import mock
        with mock.patch.dict(os.environ):
            os.environ.pop("JARVIS_LIGHT", None)
            seen = []
            hub.subscribe(lambda e: seen.append(e) if e.get("type") == "light" else None)
            r = await self.http.post(self.base + "/api/settings", json={"what": "light", "value": "on"})
            self.assertEqual(r.status, 200)
            self.assertEqual([e["on"] for e in seen], [True])
            g = await (await self.http.get(self.base + "/api/settings")).json()
            self.assertEqual((g["light"], g["light_on"]), ("on", True))
            async with self.http.ws_connect(self.base + "/ws") as ws:
                self.assertIs((await ws.receive_json(timeout=5))["light"], True)
            r = await self.http.post(self.base + "/api/settings", json={"what": "light", "value": "fast"})
            self.assertEqual((r.status, settings.get("light")), (400, "on"))

    async def test_key_saved_and_masked(self):
        r = await self.http.post(self.base + "/api/settings", json={"what": "key", "provider": "nvidia", "value": "nvapi-secret7777"})
        j = await r.json()
        self.assertTrue(j["ok"])
        row = next(p for p in j["providers"] if p["id"] == "nvidia")
        self.assertEqual(row["hint"], "…7777")
        self.assertNotIn("secret", str(j))
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertNotIn("secret", str(g))

    async def test_other_site_refused(self):
        r = await self.http.post(self.base + "/api/settings", json={"what": "key", "provider": "nvidia", "value": "x"},
                                 headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status, 403)
        self.assertFalse((self.tmp / ".env").exists())

    async def test_bad_request(self):
        r = await self.http.post(self.base + "/api/settings", json={"what": "key", "provider": "nope", "value": "x"})
        self.assertEqual(r.status, 400)

    async def test_voice_pick_and_listing(self):
        r = await self.http.post(self.base + "/api/voice", json={"name": "kore"})
        self.assertEqual((await r.json())["voice"], "Kore")
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertEqual([v["name"] for v in g["voices"] if v["current"]], ["Kore"])
        bad = await self.http.post(self.base + "/api/voice", json={"name": "zzz"})
        self.assertEqual(bad.status, 400)
        evil = await self.http.post(self.base + "/api/voice", json={"name": "Puck"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(evil.status, 403)

    async def test_mail_account_api(self):
        import imaplib
        from jarvis import emailaccounts
        class Fake:
            def __init__(self, *a, **k): pass
            def login(self, u, p):
                if p != "okpassword": raise imaplib.IMAP4.error("no")
            def logout(self): pass
        old = imaplib.IMAP4_SSL; imaplib.IMAP4_SSL = Fake
        try:
            bad = await self.http.post(self.base + "/api/mail-account", json={"email": "a@gmail.com", "password": "nope"})
            self.assertEqual(bad.status, 400)
            evil = await self.http.post(self.base + "/api/mail-account", json={"email": "a@gmail.com", "password": "okpassword"},
                                        headers={"Origin": "https://evil.example"})
            self.assertEqual(evil.status, 403)
            ok = await (await self.http.post(self.base + "/api/mail-account", json={"email": "a@gmail.com", "password": "okpassword"})).json()
            self.assertEqual(ok["mail"][0]["email"], "a@gmail.com")
            self.assertNotIn("okpassword", str(ok))
            g = await (await self.http.get(self.base + "/api/settings")).json()
            self.assertEqual(len(g["mail"]), 1)
            gone = await (await self.http.post(self.base + "/api/mail-account", json={"remove": True, "email": "a@gmail.com"})).json()
            self.assertEqual(gone["mail"], [])
        finally:
            imaplib.IMAP4_SSL = old
            os.environ.pop("JARVIS_MAIL_PW_A_GMAIL_COM", None)

    async def test_accent_api(self):
        r = await self.http.post(self.base + "/api/settings", json={"what": "accent", "value": "#ff8800"})
        self.assertEqual(r.status, 200)
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertEqual(g["accent"], "#ff8800")
        self.assertIn("Violet", g["presets"])
        bad = await self.http.post(self.base + "/api/settings", json={"what": "accent", "value": "url(x)"})
        self.assertEqual(bad.status, 400)

    async def test_cloud_ears_switch(self):
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertTrue(g["cloud_ears"])
        await self.http.post(self.base + "/api/settings", json={"what": "cloud_ears", "value": False})
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertFalse(g["cloud_ears"])
        self.assertEqual(settings.get("cloud_ears"), "off")
        from jarvis.voice import geminiears
        self.assertFalse(geminiears.enabled())

    async def test_quiet_hours_setting(self):
        import datetime as dt
        from jarvis import autopilot
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertEqual(g["quiet"], "23-7")
        r = await self.http.post(self.base + "/api/settings", json={"what": "quiet", "value": "0-8"})
        self.assertEqual(r.status, 200)
        self.assertTrue(autopilot.quiet_now(dt.datetime(2026, 1, 1, 7, 30)))
        self.assertFalse(autopilot.quiet_now(dt.datetime(2026, 1, 1, 23, 30)))
        await self.http.post(self.base + "/api/settings", json={"what": "quiet", "value": "off"})
        self.assertFalse(autopilot.quiet_now(dt.datetime(2026, 1, 1, 3, 0)))
        bad = await self.http.post(self.base + "/api/settings", json={"what": "quiet", "value": "late"})
        self.assertEqual(bad.status, 400)
        for v in ("7-7", "22-24", "07-7"):              # hours quiet_window would ignore are refused, not saved
            bad = await self.http.post(self.base + "/api/settings", json={"what": "quiet", "value": v})
            self.assertEqual(bad.status, 400, v)

    async def test_conversation_switch(self):
        from jarvis.voice import controller
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertTrue(g["conversation"] and controller.conversation_on())
        await self.http.post(self.base + "/api/settings", json={"what": "conversation", "value": False})
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertFalse(g["conversation"])
        self.assertFalse(controller.conversation_on())

    async def test_diagnostics_shows_whether_jarvis_is_holding_its_tongue(self):
        from jarvis import autopilot
        d = await (await self.http.get(self.base + "/api/diagnostics")).json()
        self.assertIn("focus", d); self.assertIn("quiet_now", d)
        try:
            autopilot.focus(15)
            d = await (await self.http.get(self.base + "/api/diagnostics")).json()
            self.assertTrue(d["focus"] and d["quiet_now"])
        finally:
            autopilot.focus(0)

    async def test_indic_voice_switch(self):
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertEqual(g["indic_voice"], "natural")
        r = await self.http.post(self.base + "/api/settings", json={"what": "indic_voice", "value": "quick"})
        self.assertEqual(r.status, 200)
        g = await (await self.http.get(self.base + "/api/settings")).json()
        self.assertEqual(g["indic_voice"], "quick")
        bad = await self.http.post(self.base + "/api/settings", json={"what": "indic_voice", "value": "loud"})
        self.assertEqual(bad.status, 400)

    async def test_order_saved(self):
        os.environ["NVIDIA_API_KEY"] = "x"
        r = await self.http.post(self.base + "/api/settings", json={"what": "order", "order": ["nvidia", "groq"]})
        self.assertEqual((await r.json())["order"][0], "nvidia")


if __name__ == "__main__":
    unittest.main()
