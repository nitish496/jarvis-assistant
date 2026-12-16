"""Brain tests with a fake streaming client (no network, no API key, nothing real is touched)."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from jarvis import brain as brain_mod
from jarvis import config, tasks
from jarvis.brain import Brain, SentenceChunker
from jarvis.core import hub
from jarvis.tools import registry


# ---------------------------------------------------------------- fake client
def text_block(t):
    return NS(type="text", text=t)


def tool_block(id, name, inp):
    return NS(type="tool_use", id=id, name=name, input=inp)


class FakeStream:
    def __init__(self, turn, hang=False):
        self.turn, self.hang = turn, hang

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for chunk in self.turn.get("chunks", []):
            await asyncio.sleep(0)
            yield NS(type="text", text=chunk)
        if self.turn.get("hang"):
            await asyncio.sleep(60)

    async def get_final_message(self):
        return NS(content=self.turn["content"], stop_reason=self.turn.get("stop", "end_turn"))


class FakeClient:
    def __init__(self, turns):
        self.turns, self.requests = list(turns), []
        outer = self
        self.messages = NS(stream=lambda **kw: outer._next(False, kw))
        self.beta = NS(messages=NS(stream=lambda **kw: outer._next(True, kw)))

    def _next(self, beta, kw):
        self.requests.append({"beta": beta, **kw})
        return FakeStream(self.turns.pop(0))


class ExplodingClient:
    def __getattr__(self, name):
        raise AssertionError("client must not be used on the fast path")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TASKS_FILE", tmp_path / "tasks.json")
    monkeypatch.setattr(config, "ACTION_LOG", tmp_path / "actions.jsonl")
    monkeypatch.delenv("JARVIS_FALLBACKS", raising=False)
    hub.loop = None
    hub.state = "idle"
    hub._pending.clear()
    hub._pending_info.clear()
    hub._current = None
    for g in list(hub.capabilities):
        hub.capabilities[g] = True
    events = []
    unsub = hub.subscribe(events.append)

    async def osa(script, timeout=10.0):
        events.append({"type": "_osa", "script": script})
        return 0, "true" if "contains \"Music\"" in script else "ok"

    async def sh(args, timeout=10.0):
        events.append({"type": "_sh", "args": args})
        return 0, "ok"

    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(registry, "sh", sh)
    yield events
    unsub()


def make(turns, spoken=None):
    spoken = [] if spoken is None else spoken
    return Brain(client=FakeClient(turns), speak=spoken.append), spoken


def go(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- chunker
def test_sentence_chunker():
    c = SentenceChunker()
    out = []
    for piece in ["Hello the", "re. It is 3.5 deg", "rees! Dr. Smith is here", ". Bye"]:
        out += c.feed(piece)
    out += c.flush()
    assert out == ["Hello there.", "It is 3.5 degrees!", "Dr. Smith is here.", "Bye"]


# ---------------------------------------------------------------- text-only reply
def test_text_reply_speaks_sentence_chunks(isolated):
    b, spoken = make([{"chunks": ["Sure. The cap", "ital of France is Paris. ", "Anything else"],
                       "content": [text_block("Sure. The capital of France is Paris. Anything else")]}])
    go(b.handle("what is the capital of France", "typed"))
    assert spoken == ["Sure.", "The capital of France is Paris.", "Anything else"]
    tr = [e for e in isolated if e["type"] == "transcript" and e["role"] == "jarvis"]
    assert tr[-1]["final"] is True and tr[-1]["text"] == "Sure. The capital of France is Paris. Anything else"
    assert any(not e["final"] for e in tr)
    states = [e["state"] for e in isolated if e["type"] == "state"]
    assert states[0] == "thinking" and "speaking" in states and states[-1] == "idle"
    assert b.history[0] == {"role": "user", "content": "what is the capital of France"}
    assert b.history[-1]["role"] == "assistant"


def test_request_shape(isolated):
    b, _ = make([{"chunks": ["Hi."], "content": [text_block("Hi.")]}])
    go(b.handle("hello", "typed"))
    req = b._client.requests[0]
    assert req["model"] == config.FAST_MODEL and req["output_config"] == {"effort": config.EFFORT}   # "hello" is easy
    for forbidden in ("temperature", "top_p", "tool_choice", "thinking"):
        assert forbidden not in req
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert req["tools"][-1]["name"] == "web_search" and req["tools"][-1]["type"] == "web_search_20260209"
    assert req["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    # the fast model (Haiku) has no server-side fallback, so none is asked for
    assert req["beta"] is False and "fallbacks" not in req and "betas" not in req


def test_hard_request_on_main_model_gets_fallbacks(isolated):
    b, _ = make([{"chunks": ["Ok."], "content": [text_block("Ok.")]}])
    go(b.handle("explain how the moon makes tides and then plan my week", "typed"))
    req = b._client.requests[0]
    assert req["model"] == config.MODEL
    assert req["beta"] is True and req["fallbacks"] == "default"
    assert req["betas"] == ["server-side-fallback-2026-07-01"]


def test_fallback_switch_and_web_capability(isolated, monkeypatch):
    monkeypatch.setenv("JARVIS_FALLBACKS", "0")
    hub.capabilities["Web"] = False
    b, _ = make([{"chunks": ["Hi."], "content": [text_block("Hi.")]}])
    go(b.handle("hello", "typed"))
    req = b._client.requests[0]
    assert req["beta"] is False and "fallbacks" not in req and "betas" not in req
    assert all(t.get("name") != "web_search" for t in req["tools"])


# ---------------------------------------------------------------- tool use
def test_tool_use_round_trip(isolated):
    turns = [
        {"chunks": ["Let me check."],
         "content": [text_block("Let me check."), tool_block("tu_1", "get_time", {}),
                     tool_block("tu_2", "add_task", {"title": "x", "due": "garbage"})],
         "stop": "tool_use"},
        {"chunks": ["It is late."], "content": [text_block("It is late.")]},
    ]
    b, spoken = make(turns)
    go(b.handle("what time is it and add task x", "typed"))
    assert spoken == ["Let me check.", "It is late."]
    # second request carries assistant turn + ONE user message holding both tool_results
    msgs = b._client.requests[1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    results = msgs[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["tu_1", "tu_2"]
    assert all(r["type"] == "tool_result" for r in results)
    assert "is_error" not in results[0] and results[1].get("is_error") is True
    assert msgs[1]["content"][1].id == "tu_1"          # full content appended back
    assert [m["role"] for m in b.history] == ["user", "assistant", "user", "assistant"]


def test_level3_tool_denied_goes_back_as_error(isolated):
    async def scenario():
        hub.bind_loop(asyncio.get_running_loop())
        hub.subscribe(lambda ev: hub.loop.call_soon(hub.resolve_permission, ev["id"], False)
                      if ev["type"] == "permission" and ev["status"] == "pending" else None)
        turns = [{"chunks": [], "content": [tool_block("t1", "run_command", {"command": "rm x"})], "stop": "tool_use"},
                 {"chunks": ["Okay, I will not."], "content": [text_block("Okay, I will not.")]}]
        b, spoken = make(turns)
        await b.handle("run ls", "typed")
        return b, spoken
    b, spoken = go(scenario())
    res = b._client.requests[1]["messages"][2]["content"][0]
    assert res["is_error"] is True and res["content"] == "The user said no."
    assert spoken == ["Okay, I will not."]


def test_refusal_and_max_tokens(isolated):
    b, spoken = make([{"chunks": [], "content": [], "stop": "refusal"}])
    go(b.handle("something bad", "typed"))
    assert b.history == [] and spoken == ["I can't help with that one."]
    b, spoken = make([{"chunks": [], "content": [tool_block("t", "get_time", {})], "stop": "max_tokens"}])
    go(b.handle("time", "typed"))
    assert b.history == [] and "cut off" in spoken[0]


def test_pause_turn_continues(isolated):
    turns = [{"chunks": [], "content": [NS(type="server_tool_use", id="s", name="web_search", input={})],
              "stop": "pause_turn"},
             {"chunks": ["Done."], "content": [text_block("Done.")]}]
    b, spoken = make(turns)
    go(b.handle("search something", "typed"))
    assert spoken == ["Done."] and len(b._client.requests) == 2
    assert [m["role"] for m in b.history] == ["user", "assistant", "assistant"]


# ---------------------------------------------------------------- errors
def test_missing_key_message(isolated):
    import anthropic

    class BadClient:
        def __init__(self):
            def boom(**kw):
                raise anthropic.AuthenticationError(
                    "bad key", response=NS(status_code=401, headers={}, request=None), body=None)
            self.messages = NS(stream=boom)
            self.beta = NS(messages=NS(stream=boom))
    spoken = []
    b = Brain(client=BadClient(), speak=spoken.append)
    go(b.handle("hello", "typed"))
    assert spoken == [brain_mod.MISSING_KEY] and b.history == []
    assert b.failed                                   # the start-up briefing uses the short one after this


# ---------------------------------------------------------------- fast path
@pytest.mark.parametrize("text,expect", [
    ("play Blinding Lights", "Playing blinding lights."),
    ("Pause.", "Paused."),
    ("skip", "Skipped."),
    ("volume down", "Quieter."),
    ("set volume to 40", "Volume 40."),
])
def test_music_fast_path_never_calls_client(isolated, text, expect):
    spoken = []
    b = Brain(client=ExplodingClient(), speak=spoken.append)
    go(b.handle(text, "voice"))
    assert spoken == [expect]
    assert b.history == []


def test_add_task_fast_path(isolated):
    spoken = []
    b = Brain(client=ExplodingClient(), speak=spoken.append)
    go(b.handle("add task: finish Prolog lab", "typed"))
    go(b.handle("Add task buy milk by friday", "typed"))
    got = tasks.list_tasks()
    assert [t["title"] for t in got] == ["finish Prolog lab", "buy milk"]
    assert got[0]["due"] is None and got[1]["due"] is not None
    assert spoken == ["Added.", "Added."]
    assert any(e["type"] == "tasks" for e in isolated)


def test_stop_fast_path_interrupts(isolated):
    b = Brain(client=ExplodingClient())
    go(b.handle("stop", "voice"))
    assert any(e["type"] == "stop" for e in isolated)
    assert hub.stop_event.is_set()
    hub.stop_event.clear()


def test_yes_no_resolve_pending_permission(isolated):
    async def scenario():
        hub.bind_loop(asyncio.get_running_loop())
        b = Brain(client=ExplodingClient())
        fut = asyncio.ensure_future(hub.ask_permission("do a thing", tool="x"))
        await asyncio.sleep(0)
        await b.handle("yes", "voice")
        return await fut
    assert go(scenario()) is True

    async def scenario2():
        hub.bind_loop(asyncio.get_running_loop())
        b = Brain(client=ExplodingClient())
        fut = asyncio.ensure_future(hub.ask_permission("do a thing", tool="x"))
        await asyncio.sleep(0)
        await b.handle("don't", "voice")
        return await fut
    assert go(scenario2()) is False


def test_yes_without_pending_goes_to_model(isolated):
    b, spoken = make([{"chunks": ["Yes to what?"], "content": [text_block("Yes to what?")]}])
    go(b.handle("yes", "typed"))
    assert spoken == ["Yes to what?"]


# ---------------------------------------------------------------- cancellation
def assert_valid_history(h):
    """Every tool_use has its tool_result in the very next user message; first message is user text."""
    assert not h or (h[0]["role"] == "user" and isinstance(h[0]["content"], str))
    for i, m in enumerate(h):
        if m["role"] == "assistant":
            ids = [b.id for b in m["content"] if b.type == "tool_use"]
            if ids:
                nxt = h[i + 1]["content"]
                assert [r["tool_use_id"] for r in nxt] == ids


def test_cancel_mid_stream_keeps_history_valid(isolated):
    async def scenario():
        b, spoken = make([{"chunks": ["Starting to talk. "], "content": [text_block("Starting to talk.")],
                           "hang": True}])
        b.history = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": [text_block("ok")]}]
        t = asyncio.ensure_future(b.handle("tell me a story", "typed"))
        await asyncio.sleep(0.05)
        assert hub.state == "speaking"
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return b, spoken
    b, spoken = go(scenario())
    assert len(b.history) == 2 and spoken == ["Starting to talk."]
    assert_valid_history(b.history)


def test_cancel_during_tool_run_drops_unfinished_turn(isolated):
    async def slow(**kw):
        await asyncio.sleep(60)
        return "never"
    registry.register(registry.Tool("slow_test", "x", registry.schema(), "System", 1, slow, lambda i: "Slow"))

    async def scenario():
        turns = [{"chunks": [], "content": [tool_block("t9", "slow_test", {})], "stop": "tool_use"}]
        b, _ = make(turns)
        t = asyncio.ensure_future(b.handle("do the slow thing", "typed"))
        await asyncio.sleep(0.05)
        assert len(b.history) == 2          # user + assistant tool_use, result still pending
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return b
    try:
        b = go(scenario())
    finally:
        registry.REGISTRY.pop("slow_test", None)
    assert b.history == []
    assert_valid_history(b.history)
    # next command works on the clean history
    b._client = FakeClient([{"chunks": ["Hi."], "content": [text_block("Hi.")]}])
    go(b.handle("hello", "typed"))
    assert_valid_history(b.history) and len(b.history) == 2


def test_cancel_after_complete_tool_round_keeps_that_round(isolated):
    async def scenario():
        turns = [{"chunks": [], "content": [tool_block("t1", "get_time", {})], "stop": "tool_use"},
                 {"chunks": ["It is"], "content": [text_block("It is")], "hang": True}]
        b, _ = make(turns)
        t = asyncio.ensure_future(b.handle("time?", "typed"))
        await asyncio.sleep(0.05)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return b
    b = go(scenario())
    assert [m["role"] for m in b.history] == ["user", "assistant", "user"]
    assert_valid_history(b.history)


# ---------------------------------------------------------------- history trimming
def test_history_trim_cuts_at_user_text(isolated):
    b, _ = make([])
    for i in range(20):
        b.history.append({"role": "user", "content": f"q{i}"})
        b.history.append({"role": "assistant", "content": [text_block(f"a{i}")]})
    b._trim()
    assert len(b.history) <= 30 and b.history[0]["role"] == "user" and isinstance(b.history[0]["content"], str)


def test_attach_registers_handler(isolated):
    b = Brain(client=ExplodingClient())
    b.attach()
    assert hub._command_handler == b.handle


def test_morning_briefing_keeps_its_description():
    from jarvis.brain import Brain
    assert (Brain._morning.__doc__ or "").startswith("He said good morning")


def test_a_question_asked_when_nothing_runs_leaves_jarvis_idle(isolated):
    """A standing job's question, once answered, must not leave the hub 'thinking' with no request (it would
    keep the start-up briefing waiting for ever)."""
    async def scenario():
        hub.bind_loop(asyncio.get_running_loop())
        hub.set_state("idle")
        b = Brain(client=ExplodingClient())
        fut = asyncio.ensure_future(hub.ask_permission("do a thing", tool="x"))
        await asyncio.sleep(0)
        hub.resolve_permission(None, True)
        await fut
        return hub.state
    assert go(scenario()) == "idle"
