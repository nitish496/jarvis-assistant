"""Regression tests for the core review (C1 to C16, JSEC-9, JSEC-12, push-to-talk release, settings)."""
import asyncio
import json
import threading
import time
from types import SimpleNamespace as NS

import aiohttp
import aiohttp.web
import pytest

from jarvis import agents, brain as B, chatguard, config, jobs, memory, prepared, server, settings, usage
from jarvis.core import hub
from jarvis.tools import registry
from tests.test_brain import FakeClient, text_block, tool_block
from tests.test_server import free_port


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TASKS_FILE", tmp_path / "tasks.json")
    monkeypatch.setattr(config, "ACTION_LOG", tmp_path / "actions.jsonl")
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(prepared, "FILE", tmp_path / "prepared.json")
    monkeypatch.setenv("JARVIS_LOCAL_FALLBACK", "0")
    monkeypatch.delenv("JARVIS_FALLBACKS", raising=False)
    prepared._sending.clear()
    hub.loop, hub.state, hub._current = None, "idle", None
    hub._pending.clear()
    hub._pending_info.clear()
    hub.transcript.clear()
    before = hub.provider, hub._command_handler, hub.spawn_agent
    for g in list(hub.capabilities):
        hub.capabilities[g] = True
    yield
    hub.provider, hub._command_handler, hub.spawn_agent = before
    hub.state, hub._current = "idle", None


def fake_tools(monkeypatch, result=(True, "ok")):
    ran = []

    async def execute(name, args):
        ran.append((name, args))
        return result
    monkeypatch.setattr(registry, "execute", execute)
    return ran


def kinds(messages):
    return [b["type"] if isinstance(b, dict) else b.type for m in messages if isinstance(m["content"], list)
            for b in m["content"]]


HARD = "tell me something long and thoughtful about the sea"


class Server(B.Brain):
    """A brain whose model call is a function of the test's."""
    def __init__(self, name, act, **kw):
        super().__init__(**kw)
        self.name, self.act, self.asked = name, act, []

    async def _loop(self):
        self.asked.append(self.history[-1]["content"])
        await self.act(self)


async def answers(b):
    b._parts.append(f"{b.name} here.")
    b.history.append({"role": "assistant", "content": f"{b.name} here."})


def host(monkeypatch, acts, chain):
    monkeypatch.setattr(config, "cloud_chain", lambda: chain)
    made = {}
    monkeypatch.setattr(B, "make_brain", lambda name=None, **kw: made.setdefault(name, Server(name, acts[name], **kw)))
    h = B.BrainHost()
    h.mode, h.active = "cloud", chain[0]
    hub.provider = "cloud"
    return h, made


# ---------------------------------------------------------------- C1
def test_switch_to_local_during_a_failing_request_never_reaches_another_cloud_server(monkeypatch):
    async def fails_after_switch(b):
        h.switch("local", ready=(True, ""))
        raise RuntimeError("503 busy")
    h, made = host(monkeypatch, {"a": fails_after_switch, "b": answers, "local": answers}, ["a", "b"])
    asyncio.run(h.handle(HARD, "typed"))
    assert "b" not in made and made["local"].asked == [HARD]
    assert (h.mode, h.active) == ("local", "local")


def test_switch_during_an_answer_is_not_undone(monkeypatch):
    async def switches(b):
        h.switch("local", persist=False, ready=(True, ""))
        await answers(b)
    h, _ = host(monkeypatch, {"a": switches, "local": answers}, ["a"])
    asyncio.run(h.handle(HARD, "typed"))
    assert h.active == "local"


def test_job_stays_off_the_cloud_after_a_switch_to_local(monkeypatch):
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a", "b"])
    hub.provider, asked = "cloud", []

    def spawn(note, name=None):
        async def chat(goal):
            asked.append(name)
            hub.provider = "local"
            raise RuntimeError("503")
        return NS(_chat=chat, _parts=[], _turn_steps=[], failed=False, server="a")
    hub.spawn_agent = spawn
    with pytest.raises(RuntimeError):
        asyncio.run(agents.run_on_any("", "goal", None))
    assert asked == [None]


# ---------------------------------------------------------------- C2
@pytest.mark.parametrize("stop_first", [True, False])
def test_new_request_waits_for_every_stopped_one(stop_first):
    log = []

    async def handler(text, source):
        log.append("start " + text)
        try:
            await asyncio.sleep(5 if text != "three" else 0)
        finally:
            if text == "one":
                await asyncio.sleep(0.05)         # slow to unwind
            log.append("end " + text)

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        hub.set_command_handler(handler)
        hub.submit("one", "typed")
        await asyncio.sleep(0.01)
        if stop_first:
            hub.interrupt()
        else:
            hub.submit("two", "typed")
        await hub.submit("three", "typed")
    asyncio.run(go())
    assert log[:3] == ["start one", "end one", "start three"]


def test_a_late_ending_turn_does_not_cut_the_new_one():
    async def go():
        async def slow(b):
            try:
                await asyncio.sleep(5)
            finally:
                await asyncio.sleep(0.05)
        b = Server("x", slow)
        old = asyncio.ensure_future(b._chat("old question"))
        await asyncio.sleep(0.01)
        old.cancel()
        await asyncio.sleep(0)
        b.act = answers
        await b._chat("new question")
        await asyncio.gather(old, return_exceptions=True)
        return b.history
    assert [m["content"] for m in asyncio.run(go())] == ["new question", "x here."]


# ---------------------------------------------------------------- C3, C7
def test_send_is_marked_even_when_the_caller_is_stopped(monkeypatch):
    from jarvis.tools import mail
    sent = []

    async def send_reply(**kw):
        await asyncio.sleep(0.03)
        sent.append(kw["subject"])
        return "Sent."
    monkeypatch.setattr(mail, "send_reply", send_reply)
    item = prepared.add("mail_reply", "x", "body", sender="A", subject="S")

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        t = asyncio.ensure_future(prepared.approve(item["id"]))
        await asyncio.sleep(0.005)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        again = await prepared.approve(item["id"])
        gone = prepared.dismiss(item["id"])
        await asyncio.sleep(0.06)
        return again, gone, await prepared.approve(item["id"])
    again, gone, later = asyncio.run(go())
    assert sent == ["S"] and "no longer" in again and "no longer" in later and gone is False
    assert prepared._load()[0]["state"] == "sent"


def test_quit_while_sending_warns_before_a_second_send(monkeypatch):
    from jarvis.tools import mail
    calls = []

    async def send_reply(**kw):
        calls.append(1)
        if len(calls) == 1:
            await asyncio.sleep(5)
        return "Sent."
    monkeypatch.setattr(mail, "send_reply", send_reply)
    item = prepared.add("mail_reply", "x", "body", sender="A", subject="S")

    async def quits():
        t = asyncio.ensure_future(prepared.approve(item["id"]))
        await asyncio.sleep(0.01)
        t.cancel()                                 # asyncio.run then cancels the send itself, as at a quit
    asyncio.run(quits())
    assert "Check Sent" in asyncio.run(prepared.approve(item["id"])) and len(calls) == 1
    assert asyncio.run(prepared.approve(item["id"])) == "Sent."


def test_send_the_draft_means_the_mail_not_a_later_report(monkeypatch):
    mail_item = prepared.add("mail_reply", "Reply", "body", sender="A", subject="S")
    prepared.add("report", "Report", "words")
    asked = []

    async def approve(i):
        asked.append(i)
        return "Sent."
    monkeypatch.setattr(prepared, "approve", approve)
    asyncio.run(B.Brain(speak=lambda s: None).handle("send the draft", "typed"))
    assert asked == [mail_item["id"]]


# ---------------------------------------------------------------- C4
def test_failover_goes_on_from_the_gathered_morning(monkeypatch):
    from jarvis.tools import briefing
    gathered = []

    async def daily_briefing():
        gathered.append(1)
        return "WEATHER\nsunny"
    monkeypatch.setattr(briefing, "daily_briefing", daily_briefing)

    async def fails(b):
        raise RuntimeError("503 busy")
    talk = []

    async def tells(b):
        talk.append(b._talk_only)
        await answers(b)
    h, made = host(monkeypatch, {"a": fails, "b": tells}, ["a", "b"])
    asyncio.run(h.handle("good morning", "typed"))
    assert gathered == [1] and talk == [True]
    assert made["b"].asked == made["a"].asked and "sunny" in made["b"].asked[0]
    assert made["b"].history[0]["content"] == B.MORNING_NOTE and made["b"].resume is None


# ---------------------------------------------------------------- C5
def think(n):
    return NS(type="thinking", thinking="", signature=f"sig{n}")


def test_thinking_stays_inside_its_own_turn(monkeypatch):
    fake_tools(monkeypatch)
    c = FakeClient([
        {"content": [think(1), tool_block("t1", "get_time", {})], "stop": "tool_use"},
        {"content": [think(2), text_block("Done one.")]},
        {"content": [think(3), tool_block("t2", "get_time", {})], "stop": "tool_use"},
        {"content": [text_block("Done two.")]}])
    b = B.Brain(client=c, speak=lambda s: None)

    async def go():
        await b._chat(HARD)
        await b._chat(HARD)
    asyncio.run(go())
    r = [kinds(q["messages"]) for q in c.requests]
    assert r[1] == ["thinking", "tool_use", "tool_result"]                      # its own loop: sent back whole
    assert r[2] == ["tool_use", "tool_result", "text"]                          # the next turn: none of the old
    assert r[3] == ["tool_use", "tool_result", "text", "thinking", "tool_use", "tool_result"]
    assert c.requests[3]["messages"][5]["content"][0].signature == "sig3"


def test_thinking_goes_when_the_tools_change_in_the_middle(monkeypatch):
    async def execute(name, args):
        hub.capabilities["Web"] = False
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    c = FakeClient([{"content": [think(1), tool_block("t1", "get_time", {})], "stop": "tool_use"},
                    {"content": [text_block("Done.")]}])
    b = B.Brain(client=c, speak=lambda s: None)
    asyncio.run(b._chat(HARD))
    assert kinds(c.requests[1]["messages"]) == ["tool_use", "tool_result"]


def test_reply_finished_by_another_model_is_sent_back_as_asked(monkeypatch):
    ran = fake_tools(monkeypatch)
    c = FakeClient([{"content": [think(1), tool_block("old", "get_time", {}), NS(type="fallback"), think(2),
                                 tool_block("new", "get_time", {})], "stop": "tool_use"},
                    {"content": [text_block("Done.")]}])
    asyncio.run(B.Brain(client=c, speak=lambda s: None)._chat(HARD))
    sent = c.requests[1]["messages"]
    assert kinds(sent) == ["fallback", "thinking", "tool_use", "tool_result"] and len(ran) == 1


# ---------------------------------------------------------------- C6
def test_new_keys_are_used_without_a_restart(monkeypatch):
    import anthropic
    from jarvis.gemini_brain import GeminiBrain
    from jarvis.openai_brain import OpenAIBrain
    monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda: object())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "one")
    b = B.Brain()
    first = b._get_client()
    assert b._get_client() is first
    monkeypatch.setenv("ANTHROPIC_API_KEY", "two")
    assert b._get_client() is not first
    given = object()
    assert B.Brain(client=given)._get_client() is given

    keys = ["k1"]
    monkeypatch.setattr(config, "keys", lambda p: list(keys))
    g, o = GeminiBrain(), OpenAIBrain(provider="groq")
    first = g._get_client()
    keys[:] = ["k2"]
    assert g._get_client() is not first
    o._refresh_keys()
    assert o.key == "k2"
    own = OpenAIBrain(provider="groq", key="local")
    own._refresh_keys()
    assert own.key == "local"


# ---------------------------------------------------------------- C8
def run_job(monkeypatch, tmp_path, brain):
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    said = []
    monkeypatch.setattr(agents, "_announce", said.append)
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a", "b"])
    hub.provider, spawned = "cloud", []

    def spawn(note, name=None):
        spawned.append(name)
        brain.quiet = True
        return brain
    hub.spawn_agent = spawn

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        job = jobs.create("count the waves")
        await agents._run(job["id"], "count the waves")
        return jobs.get_job(job["id"])
    return asyncio.run(go()), said, spawned


def test_a_job_that_hits_the_step_limit_is_not_reported_as_done(monkeypatch, tmp_path):
    async def endless(b):
        b._parts.append("Looking at the first page.")
        b._too_many_steps()
    job, said, spawned = run_job(monkeypatch, tmp_path, Server("a", endless))
    assert job["status"] == jobs.FAILED and "limit" in said[0] and spawned == [None]


def test_a_job_ended_by_its_budget_is_announced(monkeypatch, tmp_path):
    async def over(b):
        for j in jobs.list_jobs(jobs.RUNNING):
            jobs.finish(j["id"], jobs.FAILED, "Stopped: step limit.")
        b._parts.append("Half a report.")
    job, said, _ = run_job(monkeypatch, tmp_path, Server("a", over))
    assert job["status"] == jobs.FAILED and len(said) == 1 and "limit" in said[0]


# ---------------------------------------------------------------- C9
def test_empty_answer_is_asked_again():
    c = FakeClient([{"content": [think(1)]}, {"chunks": ["Hello."], "content": [text_block("Hello.")]}])
    b = B.Brain(client=c, speak=lambda s: None)
    asyncio.run(b._chat(HARD))
    assert b._parts == ["Hello."] and len(b.history) == 2 and kinds(c.requests[1]["messages"]) == []


@pytest.mark.parametrize("ok,line", [(True, "Done"), (False, "could not finish")])
def test_silence_after_a_tool_ends_in_a_word(monkeypatch, ok, line):
    fake_tools(monkeypatch, (ok, "x"))
    spoken = []
    c = FakeClient([{"content": [tool_block("t", "get_time", {})], "stop": "tool_use"}, {"content": []}, {"content": []}])
    b = B.Brain(client=c, speak=spoken.append)
    asyncio.run(b._chat(HARD))
    assert line in spoken[0] and b.history[-1]["role"] == "assistant" and not b.failed


def test_two_empty_answers_hand_over_or_fail():
    b = B.Brain(client=FakeClient([{"content": []}, {"content": []}]), speak=lambda s: None)
    b.failover = True
    with pytest.raises(B._Failover):
        asyncio.run(b._chat(HARD))
    spoken = []
    b = B.Brain(client=FakeClient([{"content": [think(1)], "stop": "max_tokens"}]), speak=spoken.append)
    asyncio.run(b._chat(HARD))
    assert "cut off" in spoken[0] and b.history == []


def test_gemini_thoughts_only_is_an_empty_answer(monkeypatch):
    from google.genai import types
    from jarvis.gemini_brain import GeminiBrain
    b = GeminiBrain(client=object(), speak=lambda s: None)
    rounds = [([types.Part(text="hmm", thought=True)], "STOP"), ([types.Part(text="Hello.")], "STOP")]

    async def once(client):
        return rounds.pop(0)
    b._stream_once = once
    asyncio.run(b._chat(HARD))
    assert rounds == [] and len(b.history) == 2


# ---------------------------------------------------------------- C10, C11
@pytest.fixture
def notes(monkeypatch, tmp_path):
    kept = []
    monkeypatch.setattr(memory, "_load", lambda: kept)
    monkeypatch.setattr(memory, "_write", lambda n: kept.__setitem__(slice(None), list(n)))
    return kept


def test_a_relatives_fact_does_not_replace_his(notes):
    for f in ("He lives in Pune.", "His sister lives in Delhi.", "His brother lives in Delhi."):
        memory.add(f)
    assert [n["text"] for n in notes] == ["He lives in Pune.", "His sister lives in Delhi.", "His brother lives in Delhi."]
    memory.add("He now lives in Mumbai.")
    assert sorted(n["text"] for n in notes) == ["He now lives in Mumbai.", "His brother lives in Delhi.",
                                                "His sister lives in Delhi."]


@pytest.mark.parametrize("old,new", [
    ("His final maths exam for the second year is on 12 Dec 2026.", "His final maths exam for the second year is on 14 Dec 2026."),
    ("The project review with the external examiner happens Monday morning.",
     "The project review with the external examiner happens Friday morning."),
    ("He is a student at the Engineering College in Warangal.", "He is not a student at the Engineering College in Warangal."),
])
def test_a_correction_replaces_the_old_note(notes, old, new):
    memory.add(old)
    assert memory.add(new) is True
    assert [n["text"] for n in notes] == [new] and notes[0]["history"][-1]["text"] == old
    assert memory.add(new) is False


# ---------------------------------------------------------------- C12
@pytest.mark.parametrize("text", ["great, close it", "thanks, now close all the tabs", "thanks, now move it left",
                                  "I am tired, dim the lights", "awesome, now quit Spotify"])
def test_an_order_with_a_feeling_keeps_its_tools(text):
    assert not chatguard.is_chat(text)


# ---------------------------------------------------------------- C13, JSEC-12, push-to-talk
def with_server(monkeypatch, work):
    async def go():
        monkeypatch.setattr(config, "PORT", free_port())
        hub.bind_loop(asyncio.get_running_loop())
        runner = await server.start_server()
        try:
            async with aiohttp.ClientSession() as http:
                return await work(http, f"http://127.0.0.1:{config.PORT}")
        finally:
            await server.stop_server(runner)
    return asyncio.run(go())


async def until(ws, kind):
    async def go():
        while True:
            m = json.loads((await ws.receive()).data)
            if m["type"] == kind:
                return m
    return await asyncio.wait_for(go(), 2)


def test_a_question_asked_while_a_page_connects_reaches_it(monkeypatch):
    real = server._send

    async def slow(ws, data):
        if data.get("type") == "snapshot":
            hub.emit("permission", id="p1", summary="Send it?", tool="t", status="pending", detail="all")
            await asyncio.sleep(0.02)
        await real(ws, data)
    monkeypatch.setattr(server, "_send", slow)

    async def work(http, base):
        ws = await http.ws_connect(base + "/ws")
        first = json.loads((await ws.receive()).data)
        return first["type"], (await until(ws, "permission"))["id"]
    assert with_server(monkeypatch, work) == ("snapshot", "p1")


def test_no_page_can_be_framed(monkeypatch):
    async def work(http, base):
        out = []
        for path in ("/", "/notch.html", "/app.js", "/api/health", "/nope.html"):
            async with http.get(base + path) as r:
                out.append((r.headers.get("X-Frame-Options"), r.headers.get("Content-Security-Policy")))
        return out
    assert set(with_server(monkeypatch, work)) == {("DENY", "frame-ancestors 'none'")}


def test_push_to_talk_ends_when_its_page_goes_away(monkeypatch):
    async def work(http, base):
        seen, change = [], asyncio.Event()

        def on(ev):
            if ev["type"] == "ptt":
                seen.append(ev["down"])
                change.set()
        stop = hub.subscribe(on)
        try:
            a, b = await http.ws_connect(base + "/ws"), await http.ws_connect(base + "/ws")
            await a.send_json({"type": "ptt", "down": True})
            await asyncio.wait_for(change.wait(), 2)
            await b.close()                         # another page closing changes nothing
            await asyncio.sleep(0.05)
            before = list(seen)
            change.clear()
            await a.close()
            await asyncio.wait_for(change.wait(), 2)
            return before, seen
        finally:
            stop()
    assert with_server(monkeypatch, work) == ([True], [True, False])


# ---------------------------------------------------------------- C14, contracts 1 and 2
def test_two_questions_with_nothing_running_end_idle():
    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        one = asyncio.ensure_future(hub.ask_permission("one", "t", detail="to: a@example.com"))
        two = asyncio.ensure_future(hub.ask_permission("two", "t"))
        await asyncio.sleep(0)
        shown = [p["detail"] for p in hub._pending_info.values()]
        hub.resolve_permission(None, True)
        await one
        hub.resolve_permission(None, True)
        await two
        return shown
    assert asyncio.run(go()) == ["to: a@example.com", ""]
    assert hub.state == "idle" and hub.user_speaking is False


def test_job_approval_keeps_the_detail(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    job = jobs.create("goal")
    jobs.request_approval(job["id"], "send_mail", {}, "Send a mail", detail="body: hello")
    assert jobs.get_job(job["id"])["approvals"][-1]["detail"] == "body: hello"


# ---------------------------------------------------------------- C15
def test_new_models_are_priced_and_fall_back():
    assert usage.PRICES["claude-opus-5-6"] == (4.0, 20.0, 0.20)
    assert usage.PRICES["claude-sonnet-5-6"] == (2.0, 10.0, 0.10)
    assert B.Brain._fallbacks_on("claude-sonnet-5-6") and B.Brain._fallbacks_on("claude-opus-5-6")
    assert not B.Brain._fallbacks_on("claude-haiku-5-5")


# ---------------------------------------------------------------- C16
def test_a_broken_tool_call_is_not_run(monkeypatch):
    from jarvis.openai_brain import OpenAIBrain, read_args
    ran = fake_tools(monkeypatch)
    b = OpenAIBrain(provider="groq", key="k", speak=lambda s: None)
    call = {"id": "c1", "type": "function", "function": {"name": "add_task", "arguments": '{"title": "buy mi'}}
    rounds = [("", [call]), ("Sorry.", [])]

    async def once():
        return rounds.pop(0)
    b._stream_once = once
    asyncio.run(b._chat(HARD))
    assert ran == [] and b.history[1]["tool_calls"][0]["function"]["arguments"] == "{}"
    assert b.history[2]["content"].startswith("Error:")
    assert read_args({"arguments": ""}) == {} and read_args({"arguments": "[1]"}) is None


def test_a_tool_call_cut_off_by_length_is_not_run(monkeypatch):
    from jarvis.openai_brain import OpenAIBrain
    ran, spoken = fake_tools(monkeypatch), []
    lines = [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c", "function": {"name": "x", "arguments": "{}"}}]}}]},
             {"choices": [{"delta": {}, "finish_reason": "length"}]}]

    async def work():
        async def chat(request):
            return aiohttp.web.Response(text="".join(f"data: {json.dumps(x)}\n\n" for x in lines))
        app = aiohttp.web.Application()
        app.router.add_post("/chat/completions", chat)
        runner = aiohttp.web.AppRunner(app)
        await runner.setup()
        port = free_port()
        await aiohttp.web.TCPSite(runner, "127.0.0.1", port).start()
        b = OpenAIBrain(provider="groq", key="k", speak=spoken.append)
        b.base = f"http://127.0.0.1:{port}"
        await b._chat(HARD)
        await runner.cleanup()
    asyncio.run(work())
    assert ran == [] and "cut off" in spoken[0]


# ---------------------------------------------------------------- settings
def test_two_settings_saved_at_once_are_both_kept(monkeypatch):
    real = config.save_text

    def slow(path, text):
        time.sleep(0.02)
        real(path, text)
    monkeypatch.setattr(config, "save_text", slow)
    ts = [threading.Thread(target=settings.put, args=(f"k{n}", n)) for n in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert json.loads(config.SETTINGS_FILE.read_text()) == {f"k{n}": n for n in range(5)}
