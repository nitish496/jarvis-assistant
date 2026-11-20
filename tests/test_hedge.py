"""Slow main model: the backup is asked early and the first one to start answering wins."""
import asyncio
import time

from jarvis import config
from jarvis.gemini_brain import GeminiBrain


class Stream:
    def __init__(self, delay, tag):
        self.delay, self.tag = delay, tag

    def __aiter__(self):
        async def gen():
            await asyncio.sleep(self.delay)
            yield self.tag
        return gen()


class Models:
    def __init__(self, delays):
        self.delays, self.calls = delays, []

    async def generate_content_stream(self, model, contents, config):
        self.calls.append(model)
        return Stream(self.delays[model], model)


class Client:
    def __init__(self, delays):
        self.aio = type("A", (), {})()
        self.aio.models = Models(delays)


def test_default_hedge_is_quick():
    assert GeminiBrain.HEDGE_AFTER <= 2.5


def test_backup_wins_when_main_is_slow(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_MODEL", "main")
    monkeypatch.setattr(config, "GEMINI_BACKUPS", ["backup"])
    c = Client({"main": 3.0, "backup": 0.05})
    b = GeminiBrain(client=c)
    b.HEDGE_AFTER = 0.1
    t = time.time()
    it, first = asyncio.run(b._hedged())
    assert first == "backup" and time.time() - t < 1.0
    assert c.aio.models.calls == ["main", "backup"]


def test_backup_not_asked_when_main_is_fast(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_MODEL", "main")
    monkeypatch.setattr(config, "GEMINI_BACKUPS", ["backup"])
    c = Client({"main": 0.02, "backup": 0.02})
    b = GeminiBrain(client=c)
    b.HEDGE_AFTER = 0.5
    it, first = asyncio.run(b._hedged())
    assert first == "main" and c.aio.models.calls == ["main"]
