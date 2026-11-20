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


class KeyClient:
    """One Gemini key: its own delay and failure per model."""
    def __init__(self, delays, fail=()):
        self.aio = type("A", (), {})()
        self.aio.models = Models(delays)
        self.fail = fail
        orig = self.aio.models.generate_content_stream

        async def gen(model, contents, config):
            if model in self.fail:
                raise RuntimeError("503")
            return await orig(model, contents, config)
        self.aio.models.generate_content_stream = gen


def _brain(monkeypatch, a, b=None):
    monkeypatch.setattr(config, "GEMINI_MODEL", "main")
    monkeypatch.setattr(config, "GEMINI_BACKUPS", ["backup"])
    br = GeminiBrain(client=a)
    br.HEDGE_AFTER = 0.1
    if b is not None:
        br._injected = False
        br._other_client = lambda offset=1: b if offset == 1 else None
    return br


def test_same_model_is_asked_again_on_another_key_before_the_backup(monkeypatch):
    a = KeyClient({"main": 3.0, "backup": 5.0})
    b = KeyClient({"main": 0.05, "backup": 5.0})
    br = _brain(monkeypatch, a, b)
    t = time.time()
    it, first = asyncio.run(br._hedged())
    assert first == "main" and time.time() - t < 1.0
    assert a.aio.models.calls == ["main"] and b.aio.models.calls == ["main"]      # the backup model was never asked


def test_backup_joins_after_a_second_wait_when_both_keys_are_slow(monkeypatch):
    a = KeyClient({"main": 3.0, "backup": 0.05})
    b = KeyClient({"main": 3.0, "backup": 5.0})
    br = _brain(monkeypatch, a, b)
    t = time.time()
    it, first = asyncio.run(br._hedged())
    assert first == "backup" and 0.15 < time.time() - t < 1.0


def test_a_failed_first_request_starts_the_next_helper_at_once(monkeypatch):
    a = KeyClient({"main": 0.0, "backup": 5.0}, fail=("main",))
    b = KeyClient({"main": 0.05, "backup": 5.0})
    br = _brain(monkeypatch, a, b)
    br.HEDGE_AFTER = 5.0                       # the failure, not the clock, must start the helper
    t = time.time()
    it, first = asyncio.run(br._hedged())
    assert first == "main" and time.time() - t < 1.0


def test_everything_failing_returns_none_for_the_ordinary_path(monkeypatch):
    a = KeyClient({"main": 0.0, "backup": 0.0}, fail=("main", "backup"))
    b = KeyClient({"main": 0.0, "backup": 0.0}, fail=("main", "backup"))
    assert asyncio.run(_brain(monkeypatch, a, b)._hedged()) is None


def test_default_hedge_time_is_short():
    assert GeminiBrain.HEDGE_AFTER <= 2.0


def test_third_key_is_the_last_racer(monkeypatch):
    a = KeyClient({"main": 3.0, "backup": 3.0})
    b = KeyClient({"main": 3.0, "backup": 3.0})
    c = KeyClient({"main": 0.05, "backup": 3.0})
    br = _brain(monkeypatch, a, b)
    br._other_client = lambda offset=1: {1: b, 2: c}.get(offset)
    t = time.time()
    it, first = asyncio.run(br._hedged())
    assert first == "main" and 0.25 < time.time() - t < 1.5          # started after the second wait, answered at once
    assert c.aio.models.calls == ["main"] and a.aio.models.calls == ["main", "backup"]   # order: other key, backup, third key
