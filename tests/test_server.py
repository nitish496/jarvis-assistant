"""Dashboard server tests. Run: .venv/bin/python -m unittest tests.test_server  (or pytest)"""
import asyncio
import json
import socket
import unittest

import aiohttp

from jarvis import config, server
from jarvis.core import hub


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.port = free_port()
        self._old_port = config.PORT
        config.PORT = self.port
        hub.bind_loop(asyncio.get_running_loop())
        hub.stop_event = asyncio.Event()
        hub._listeners.clear()
        hub._command_handler = None
        hub.activity_log.clear()
        hub.transcript.clear()
        hub.state, hub.state_detail = "idle", ""
        server._mem.items.clear()
        self._orig_tm = server._tasks_mod
        server._tasks_mod = lambda: server._mem      # never touch the real tasks file in tests
        self.runner = await server.start_server()
        self.base = f"http://127.0.0.1:{self.port}"
        self.http = aiohttp.ClientSession()

    async def asyncTearDown(self):
        await self.http.close()
        await server.stop_server(self.runner)
        config.PORT = self._old_port
        server._tasks_mod = self._orig_tm

    async def recv_until(self, ws, pred, timeout=3):
        async def go():
            while True:
                m = json.loads((await ws.receive()).data)
                if pred(m):
                    return m
        return await asyncio.wait_for(go(), timeout)

    async def connect(self):
        ws = await self.http.ws_connect(f"{self.base}/ws")
        snap = json.loads((await ws.receive()).data)
        return ws, snap

    async def test_static_and_health(self):
        for path, ctype in (("/", "text/html"), ("/app.js", "javascript"), ("/style.css", "text/css")):
            async with self.http.get(self.base + path) as r:
                self.assertEqual(r.status, 200, path)
                self.assertIn(ctype, r.headers["Content-Type"])
                self.assertEqual(r.headers["Cache-Control"], "no-store")
        async with self.http.get(self.base + "/api/health") as r:
            self.assertEqual(await r.json(), {"ok": True, "state": "idle"})
        async with self.http.get(self.base + "/../config.py") as r:
            self.assertEqual(r.status, 404)

    async def test_snapshot_on_connect(self):
        hub.activity("early", "info")
        ws, snap = await self.connect()
        self.assertEqual(snap["type"], "snapshot")
        for k in ("state", "activity", "transcript", "capabilities", "listening_paused", "permissions", "tasks", "stats"):
            self.assertIn(k, snap)
        self.assertEqual(snap["activity"][-1]["text"], "early")
        await ws.close()

    async def test_activity_forwarded(self):
        ws, _ = await self.connect()
        hub.activity("hello dash", "tool", 2)
        m = await self.recv_until(ws, lambda m: m["type"] == "activity")
        self.assertEqual((m["text"], m["kind"], m["level"]), ("hello dash", "tool", 2))
        hub.set_state("thinking", "x")
        m = await self.recv_until(ws, lambda m: m["type"] == "state")
        self.assertEqual(m["state"], "thinking")
        await ws.close()

    async def test_command_calls_handler(self):
        got = asyncio.Future()

        async def handler(text, source):
            got.set_result((text, source))
        hub.set_command_handler(handler)
        ws, _ = await self.connect()
        await ws.send_json({"type": "command", "text": "what time is it"})
        self.assertEqual(await asyncio.wait_for(got, 3), ("what time is it", "typed"))
        await ws.close()

    async def test_permission_round_trip(self):
        ws, _ = await self.connect()
        task = asyncio.ensure_future(hub.ask_permission("delete notes.txt", "delete_file", timeout=5))
        p = await self.recv_until(ws, lambda m: m["type"] == "permission" and m["status"] == "pending")
        await ws.send_json({"type": "permission", "id": p["id"], "allow": True})
        self.assertTrue(await asyncio.wait_for(task, 3))
        m = await self.recv_until(ws, lambda m: m["type"] == "permission" and m["status"] != "pending")
        self.assertEqual(m["status"], "allowed")
        # and a pending one shows up in the snapshot of a late joiner, deny works
        task = asyncio.ensure_future(hub.ask_permission("again", "t", timeout=5))
        await asyncio.sleep(0.05)
        ws2, snap = await self.connect()
        self.assertEqual(len(snap["permissions"]), 1)
        await ws2.send_json({"type": "permission", "id": snap["permissions"][0]["id"], "allow": False})
        self.assertFalse(await asyncio.wait_for(task, 3))
        await ws.close(); await ws2.close()

    async def test_capability_listening_stop_ptt(self):
        ws, _ = await self.connect()
        await ws.send_json({"type": "capability", "group": "Music", "on": False})
        m = await self.recv_until(ws, lambda m: m["type"] == "capabilities")
        self.assertFalse(m["groups"]["Music"])
        self.assertFalse(hub.capabilities["Music"])
        await ws.send_json({"type": "listening", "paused": True})
        m = await self.recv_until(ws, lambda m: m["type"] == "listening")
        self.assertTrue(m["paused"])
        await ws.send_json({"type": "ptt", "down": True})
        m = await self.recv_until(ws, lambda m: m["type"] == "ptt")
        self.assertTrue(m["down"])
        await ws.send_json({"type": "stop"})
        await self.recv_until(ws, lambda m: m["type"] == "stop")
        await ws.close()
        hub.capabilities["Music"] = True
        hub.listening_paused = False

    async def test_tasks(self):
        ws, _ = await self.connect()
        await ws.send_json({"type": "task_add", "title": "buy milk", "due": "2030-01-02"})
        m = await self.recv_until(ws, lambda m: m["type"] == "tasks")
        tid = m["tasks"][0]["id"]
        self.assertEqual(m["tasks"][0]["title"], "buy milk")
        await ws.send_json({"type": "task_done", "id": tid, "done": True})
        m = await self.recv_until(ws, lambda m: m["type"] == "tasks")
        self.assertTrue(m["tasks"][0]["done"])
        await ws.send_json({"type": "task_delete", "id": tid})
        m = await self.recv_until(ws, lambda m: m["type"] == "tasks")
        self.assertEqual(m["tasks"], [])
        await ws.close()

    async def test_stats_pushed(self):
        ws, snap = await self.connect()
        # New clients get the stats inside their first snapshot; later pushes arrive every few seconds.
        self.assertIn("cpu_percent", snap["stats"])
        m = await self.recv_until(ws, lambda m: m["type"] == "stats", timeout=12)
        self.assertIn("cpu_percent", m)
        await ws.close()

    async def test_bad_origin_rejected(self):
        with self.assertRaises(aiohttp.WSServerHandshakeError) as cm:
            await self.http.ws_connect(f"{self.base}/ws", headers={"Origin": "http://evil.example"})
        self.assertEqual(cm.exception.status, 403)
        ws = await self.http.ws_connect(f"{self.base}/ws", headers={"Origin": f"http://localhost:{self.port}"})
        await ws.close()
        ws = await self.http.ws_connect(f"{self.base}/ws", headers={"Origin": f"http://127.0.0.1:{self.port}"})
        await ws.close()


if __name__ == "__main__":
    unittest.main()


class HostCheckTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.port = free_port()
        self._old_port = config.PORT
        config.PORT = self.port
        hub.bind_loop(asyncio.get_running_loop())
        self.runner = await server.start_server()
        self.http = aiohttp.ClientSession()

    async def asyncTearDown(self):
        await self.http.close()
        await server.stop_server(self.runner)
        config.PORT = self._old_port

    async def test_rebound_host_is_refused_everywhere(self):
        """A page on evil.test re-pointed at 127.0.0.1 sends its own Host and Origin; nothing answers it."""
        bad = {"Host": f"evil.test:{self.port}", "Origin": f"http://evil.test:{self.port}"}
        base = f"http://127.0.0.1:{self.port}"
        for path in ("/api/settings", "/api/memory-graph", "/api/health"):
            async with self.http.get(base + path, headers=bad) as r:
                self.assertEqual(r.status, 403, path)
        async with self.http.post(base + "/api/settings", headers=bad, json={"what": "ollama", "url": "http://x"}) as r:
            self.assertEqual(r.status, 403)

    async def test_right_host_but_foreign_origin_cannot_change_settings(self):
        base = f"http://127.0.0.1:{self.port}"
        async with self.http.post(base + "/api/settings", headers={"Origin": "http://evil.test"},
                                  json={"what": "ollama", "url": "http://x"}) as r:
            self.assertEqual(r.status, 403)
        async with self.http.get(base + "/api/health") as r:
            self.assertEqual(r.status, 200)



def test_approving_a_draft_from_the_dashboard_keeps_the_send_running(monkeypatch):
    """The send started by the dashboard's Approve is held until it ends: an unheld task can be dropped mid-send."""
    import asyncio

    from jarvis import core, prepared
    from jarvis import server as srv
    started = []

    async def fake_approve(item):
        started.append(item)
        await asyncio.sleep(0)
        return "Sent."
    monkeypatch.setattr(prepared, "approve", fake_approve)

    async def go():
        before = set(core._jobs)
        srv._handle({"type": "prepared_answer", "id": "abc", "allow": True})
        held = set(core._jobs) - before
        assert len(held) == 1
        await asyncio.gather(*held)
    asyncio.run(go())
    assert started == ["abc"]
