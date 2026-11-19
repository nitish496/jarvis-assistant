"""The phone link, tested against a local fake ntfy server (no real message leaves this Mac)."""
import asyncio
import json
import threading

import pytest
from aiohttp import web

from jarvis import phone


@pytest.fixture
def server(monkeypatch):
    import socket
    PORT = socket.socket()
    PORT.bind(("127.0.0.1", 0)); PORT = PORT.getsockname()[1]
    sent, pushes = [], []
    async def post(req):
        sent.append((req.match_info["topic"], (await req.read()).decode(), req.headers.get("Title")))
        return web.Response(text="{}")
    async def stream(req):
        r = web.StreamResponse(); await r.prepare(req)
        for m in pushes:
            await r.write((json.dumps({"event": "message", "message": m}) + "\n").encode())
        await asyncio.sleep(0.2)
        return r
    app = web.Application()
    app.router.add_post("/{topic}", post)
    app.router.add_get("/{topic}/json", stream)
    loop = asyncio.new_event_loop()
    runner = web.AppRunner(app)
    ready = threading.Event()
    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(runner.setup())
        loop.run_until_complete(web.TCPSite(runner, "127.0.0.1", PORT).start())
        ready.set(); loop.run_forever()
    threading.Thread(target=run, daemon=True).start(); ready.wait(5)
    monkeypatch.setattr(phone, "SERVER", f"http://127.0.0.1:{PORT}")
    monkeypatch.setattr(phone, "OUT", "jarvis-out-test")
    monkeypatch.setattr(phone, "IN", "jarvis-in-test")
    yield sent, pushes
    loop.call_soon_threadsafe(loop.stop)


def test_notify_reaches_the_outbox_topic(server):
    sent, _ = server
    assert asyncio.run(phone.notify("Mail from Dean needs you", title="Jarvis")) is True
    assert sent[-1][0] == "jarvis-out-test" and sent[-1][1].startswith("Mail from Dean") and sent[-1][2] == "Jarvis"


def test_question_is_answered_from_the_phone(server, monkeypatch):
    sent, pushes = server
    async def scenario():
        task = asyncio.ensure_future(phone.ask("Reply to Ravi?", wait=5))
        await asyncio.sleep(0.2)
        qid = sent[-1][1].split("(answer with: ")[1].split(" ")[0]
        phone._route(f"{qid} yes, tell him I am coming")
        return await task
    assert asyncio.run(scenario()) == "yes, tell him I am coming"


def test_unanswered_question_times_out_quietly(server):
    assert asyncio.run(phone.ask("Anyone there?", wait=0.3)) == ""


def test_news_from_the_phone_becomes_a_command(server, monkeypatch):
    got = []
    monkeypatch.setattr(phone._hub, "submit_threadsafe", lambda text, source: got.append((text, source)))
    monkeypatch.setattr(phone._hub, "say", lambda *a, **k: None)
    phone._route("what is on my calendar")
    assert got == [("what is on my calendar", "phone")]


def test_no_setup_means_no_send(monkeypatch):
    monkeypatch.setattr(phone, "OUT", "")
    assert asyncio.run(phone.notify("x")) is False
