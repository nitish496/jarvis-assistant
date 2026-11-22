import asyncio

from jarvis import chatguard, fastinfo
from jarvis import brain as brain_mod
from jarvis.core import Hub


def test_go_ahead_keeps_tools():
    for t in ("great, do it", "awesome, go ahead", "thanks, yes do that", "great do it again"):
        assert not chatguard.is_chat(t), t
    assert chatguard.is_chat("I feel nervous about my exam")
    assert chatguard.is_chat("thanks")


def test_fastinfo_still_matches():
    assert fastinfo.tool_for("what's my plan for today") == "plan_today" or fastinfo.tool_for("list my ideas") == "list_ideas"
    assert fastinfo._kind("What time is it?") == ("time", "en")
    assert fastinfo._kind("blah blah") is None


def _brain():
    b = brain_mod.Brain.__new__(brain_mod.Brain)
    b.__dict__.update(history=[], quiet=True, _parts=[], skip_tools=(), role_note="", _lang_note="", _chat_only=False,
                      _talk_only=False)
    return b


def test_talk_only_sends_no_tools():
    b = _brain()
    assert b._params() != []
    b._talk_only = True
    assert b._params() == []


def test_system_prompt_built_once_per_turn(monkeypatch):
    n = []
    monkeypatch.setattr(brain_mod, "system_prompt", lambda: n.append(1) or "SYS")
    b = _brain()
    b._sys_base = None
    assert b._system() == "SYS" and b._system() == "SYS"
    assert len(n) == 1


def test_stop_music_vs_play_quiet_music(monkeypatch):
    b = _brain()
    stopped = []

    async def stop():
        stopped.append(1)
        return "Stopped."

    async def reply(t):
        pass

    async def no_direct(t):
        return None

    b._stop_playing, b._reply_short = stop, reply
    monkeypatch.setattr(brain_mod.music, "try_direct", no_direct)
    monkeypatch.setattr(brain_mod.hub, "_pending", {}, raising=False)
    asyncio.run(b._fast_path("stop the music"))
    assert stopped == [1]
    asyncio.run(b._fast_path("play some quiet music"))
    assert stopped == [1]


def test_honest_skips_check_when_router_said_talk():
    from jarvis.ollama_brain import Honest

    class H(Honest):
        history = []
        _act = False
        calls = 0

        def _state(self, *a): pass
        def _partial(self): pass
        def _say_chunk(self, s): pass
        _parts, _said = [], ""

        async def _raw_stream(self):
            H.calls += 1
            return "The canal was opened in 1869.", []

    text, calls = asyncio.run(H()._stream_once())
    assert H.calls == 1 and text == "The canal was opened in 1869."


def test_failover_catches_up_returning_brain(monkeypatch):
    class B:
        def __init__(self, fail=False):
            self.history, self._parts, self.failover, self.fail = [], [], False, fail

        async def handle(self, text, source):
            if self.fail:
                raise brain_mod._Failover("x")
            self._parts = ["reply " + text]
            self.history.append({"role": "user", "content": text})

    host = brain_mod.BrainHost.__new__(brain_mod.BrainHost)
    a, b = B(), B()
    host._brains, host._cool, host._turns, host._last_by = {"x": a, "y": b}, {}, [], None
    host.mode, host.active, host.brain = "cloud", "x", a
    order = ["x", "y"]
    monkeypatch.setattr(host, "_order", lambda: order, raising=False)
    monkeypatch.setattr(host, "_get", lambda n: host._brains[n], raising=False)
    monkeypatch.setattr(host, "label", lambda: "l", raising=False)
    monkeypatch.setattr(brain_mod.hub, "emit", lambda *a, **k: {})
    monkeypatch.setattr(brain_mod.hub, "activity", lambda *a, **k: {})
    asyncio.run(host.handle("one", "t"))
    a.fail = True
    asyncio.run(host.handle("two", "t"))                  # a fails, b answers
    a.fail = False
    a.history.clear()
    a.history.append({"role": "user", "content": "stale"})
    asyncio.run(host.handle("three", "t"))
    texts = [m["content"] for m in a.history]
    assert "reply two" in texts


def test_submit_waits_for_cancelled_turn():
    async def go():
        hub = Hub()
        hub.loop = asyncio.get_running_loop()
        order = []

        async def handler(text, source):
            order.append("start " + text)
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                await asyncio.sleep(0.05)               # slow unwinding, like closing a stream
                order.append("unwound " + text)
                raise

        async def quick(text, source):
            order.append("start " + text)

        hub.set_command_handler(handler)
        hub.submit("a")
        await asyncio.sleep(0.01)
        hub.set_command_handler(quick)
        hub.submit("b")
        await asyncio.sleep(0.3)
        return order

    assert asyncio.run(go()) == ["start a", "unwound a", "start b"]
