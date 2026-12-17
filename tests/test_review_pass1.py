"""Tests for the bugs found by the first code-review pass (one test, or a few, per finding)."""
import asyncio
import datetime as dt

import pytest

from jarvis import agents, jobs, config
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


class _Spoken:
    """A stand-in for the brain in _fast_path tests: records what would be said."""
    quiet = False

    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)

    _stop_playing = B.Brain._stop_playing


@pytest.fixture
def ran(monkeypatch):
    calls = []

    async def execute(name, args):
        calls.append((name, args))
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    return calls


# 1. "create a task called ..." is a to-do, not a background job
def test_create_a_task_adds_a_todo_instead_of_starting_a_job(monkeypatch, ran):
    started = []
    monkeypatch.setattr(agents, "start", lambda goal, **kw: started.append(goal) or {"goal": goal, "id": "x"})
    for text in ("create a task called buy milk", "create task: buy milk"):
        assert asyncio.run(B.Brain._fast_path(_Spoken(), text)) is True
    assert started == []
    assert [c for c in ran if c[0] == "add_task"] == [("add_task", {"title": "buy milk"})] * 2
    assert asyncio.run(B.Brain._fast_path(_Spoken(), "create a background task to find my exam dates")) is True
    assert started == ["find my exam dates"]
    assert asyncio.run(B.Brain._fast_path(_Spoken(), "run a task to tidy my downloads")) is True
    assert started[-1] == "tidy my downloads"


# 2. "by tuesday" / "by thursday" get a due date
def test_tuesday_and_thursday_due_dates_are_understood():
    from jarvis import tasks
    for day in ("tuesday", "thursday", "tues", "thurs", "friday"):
        title, due = tasks.split_due(f"finish lab by {day}")
        assert title == "finish lab" and due, day
        assert dt.date.fromisoformat(due).strftime("%A").lower().startswith(day[:3])


# 3. closing Jarvis's tabs leaves the user's own tabs on the same site alone
def test_tab_cleanup_matches_the_exact_address_only(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs.record("https://mail.google.com/mail/")
    scripts = []

    async def sh(cmd, timeout=None):
        return 0, ""

    async def osa(script, timeout=None):
        scripts.append(script)
        return 0, "1"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    assert scripts and "contains" not in scripts[0]
    assert 'tabURL is "https://mail.google.com/mail/"' in scripts[0]


# 4. on the local model nothing goes to a cloud model
def test_local_mode_does_not_send_the_talk_to_the_cloud_for_learning(monkeypatch):
    from jarvis import conversation, learn
    sent = []
    monkeypatch.setattr(conversation, "load", lambda: [])
    monkeypatch.setattr(conversation, "save", lambda full: None)

    async def fake_learn(text, reply):
        sent.append(text)
    monkeypatch.setattr(learn, "learn", fake_learn)

    async def go(mode):
        h = B.BrainHost.__new__(B.BrainHost)
        h.mode = mode
        h._remember_talk("my sister Priya is moving to Pune", "Noted.")
        await asyncio.sleep(0)
    asyncio.run(go("local"))
    assert sent == []
    asyncio.run(go("cloud"))
    assert sent == ["my sister Priya is moving to Pune"]


def test_background_job_on_the_local_model_never_falls_back_to_the_cloud(monkeypatch):
    tried = []

    class Broken:
        _parts = []

        async def _chat(self, goal):
            raise RuntimeError("ollama is down")

    def spawn(note, name=None):
        tried.append(name)
        return Broken()
    monkeypatch.setattr(hub, "spawn_agent", spawn)
    monkeypatch.setattr(config, "cloud_chain", lambda: ["claude", "gemini"])
    monkeypatch.setattr(hub, "provider", "local")
    with pytest.raises(RuntimeError):
        asyncio.run(agents.run_on_any("", "draft it", 5))
    assert tried == [None]


# 5. a turn meant to call nothing gets no web search either
def test_no_tool_turns_get_no_web_search():
    b = B.Brain(speak=lambda s: None)
    assert any(t.get("name") == "web_search" or t.get("type", "").startswith("web_search") for t in b._tool_list())
    b._talk_only = True
    assert b._tool_list() == []
    b._talk_only, b._chat_only = False, True
    assert b._tool_list() == []


# 6. a request that failed partway is not saved as a learned routine
def test_a_failed_request_is_not_learned(monkeypatch):
    from jarvis import learned
    saved = []
    monkeypatch.setattr(learned, "learn", lambda text, steps: saved.append(text) or True)
    b = B.Brain(speak=lambda s: None)
    b.quiet = True

    async def no_fast(text):
        return False

    async def half_done(text):
        b._parts = ["Opening Spotify."]
        b._turn_steps = [("open_app", {"name": "Spotify"}, True)]
        b.failed = True                                        # the next model call failed
    b._fast_path, b._chat = no_fast, half_done
    asyncio.run(b.handle("open spotify and play jazz", "typed"))
    assert saved == []


# 7. a refused or cut-off sub-agent is a failure, not a report
def test_refused_sub_agent_does_not_become_a_report(monkeypatch):
    class Refused:
        _parts = []
        failed = False

        async def _chat(self, goal):
            self._parts = ["I can't help with that one."]
            self.failed = True
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name=None: Refused())
    monkeypatch.setattr(config, "cloud_chain", lambda: [])
    monkeypatch.setattr(hub, "provider", "cloud")
    with pytest.raises(RuntimeError):
        asyncio.run(agents.run_on_any("", "write the reply", 5, talk_only=True))

    from jarvis.tools import agent as delegate_tool
    out = asyncio.run(delegate_tool._one(1, "look it up"))
    assert out.startswith("(failed")


# 9. typing "yes please" answers a waiting question instead of cancelling it
def test_typed_yes_please_approves_a_waiting_question(monkeypatch):
    monkeypatch.setattr(hub, "_listeners", [])                  # listeners other tests left subscribed
    async def go(answer):
        hub.bind_loop(asyncio.get_running_loop())
        hub._pending.clear()                                    # questions other tests left behind
        hub._pending_info.clear()
        ask = asyncio.ensure_future(hub.ask_permission("Send the mail", "send_mail", timeout=5))
        await asyncio.sleep(0.01)
        hub.submit(answer, "typed")
        return await ask
    assert asyncio.run(go("Yes please!")) is True
    assert asyncio.run(go("సరే")) is True
    assert asyncio.run(go("No thanks.")) is False


# 10. the dashboard's switch to local checks Ollama off the event loop
def test_dashboard_switch_to_local_checks_ollama_off_the_loop(monkeypatch):
    import threading

    from jarvis import ollama_brain, server
    where, got = [], []

    def ready(start=False):
        where.append(threading.current_thread() is threading.main_thread())
        return True, ""
    monkeypatch.setattr(ollama_brain, "ollama_ready", ready)
    monkeypatch.setattr(hub, "provider", "cloud")
    monkeypatch.setattr(hub, "set_provider", lambda mode, ready=None: got.append((mode, ready)) or "ok")
    asyncio.run(server._switch_provider("local"))
    assert where == [False] and got == [("local", (True, ""))]


def test_set_provider_hands_the_readiness_to_the_switch(monkeypatch):
    seen = []

    def handler(mode, ready=None):
        seen.append(ready)
        return "local", "llama", "Switched."
    monkeypatch.setattr(hub, "_provider_handler", handler)
    monkeypatch.setattr(hub, "provider", "cloud")
    hub.set_provider("local", ready=(True, ""))
    assert seen == [(True, "")]


# 11. replies are drafted only for mail the Mail app can answer
def test_drafts_only_for_mail_app_rows(monkeypatch):
    from jarvis import prepared
    drafted = []

    async def draft(row):
        drafted.append(row["sender"])
    monkeypatch.setattr(prepared, "_draft_mail_reply", draft)

    async def go():
        prepared.prepare_for([
            {"sender": "Dean", "address": "dean@example.edu", "subject": "Fees", "account": "University"},
            {"sender": "Sam", "address": "sam@example.com", "subject": "Hi", "account": "me@x.com"},
            {"sender": "Ana", "address": "ana@example.com", "subject": "Hello", "source": "mailapp"},
        ])
        await asyncio.sleep(0.01)
    asyncio.run(go())
    assert drafted == ["Ana"]


# 12. "mute the sound" mutes the Mac
def test_mute_the_sound_mutes_instead_of_stopping_music(ran):
    assert asyncio.run(B.Brain._fast_path(_Spoken(), "mute the sound")) is True
    assert ran == [("set_mute", {"muted": True})]
    ran.clear()
    assert asyncio.run(B.Brain._fast_path(_Spoken(), "stop the song")) is True
    assert ran == [("stop_media", {})]


# 13. "stop everything" cancels the running sub-agents
def test_stop_everything_cancels_running_jobs(monkeypatch):
    class Slow:
        _parts = []

        async def _chat(self, goal):
            await asyncio.sleep(30)
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name=None: Slow())
    monkeypatch.setattr(config, "cloud_chain", lambda: [])
    monkeypatch.setattr(agents, "_announce", lambda text: None)
    spoken = _Spoken()

    async def go():
        j = agents.start("research one")
        task = agents._tasks[j["id"]]
        await asyncio.sleep(0.05)
        assert await B.Brain._fast_path(spoken, "stop everything") is True
        await asyncio.sleep(0.05)
        return task
    try:
        task = asyncio.run(go())
        assert task.cancelled() or task.done()
        assert "ended 1 job" in spoken.said[-1]
    finally:
        jobs.resume_all()


# 14. urgent words are matched as whole words
def test_urgent_words_match_whole_words_only():
    from jarvis.tools.mail import judge
    assert judge("Ann", "ann@example.com", "Your feedback on the example") == (0, "")
    assert judge("Ann", "ann@example.com", "Coffee and bookmarks")[0] == 0
    score, why = judge("Ann", "ann@example.com", "Exam fees")
    assert score == 4 and why == "exam, fees"                   # "fees" is not counted again as "fee"
    assert judge("Ann", "ann@example.com", "Meeting rescheduled")[0] == 4
    assert judge("Ann", "ann@example.com", "An ideal plan")[0] == 0      # "deal" inside "ideal" is not noise either


# 15. recall says nothing is saved when nothing matches
def test_recall_answers_only_with_matching_notes(tmp_path, monkeypatch):
    from jarvis import memory
    from jarvis.tools import memory_recall
    from jarvis import config as _c; monkeypatch.setattr(_c, "MEMORY_FILE", tmp_path / "memory.json")
    memory.add("His sister is Priya", "people")
    memory.add("He studies computer science", "projects")
    assert asyncio.run(memory_recall.recall("dentist")).startswith("No saved note uses those words.")   # (pass 12 wording)
    assert "Priya" in asyncio.run(memory_recall.recall("sister"))


# 16. an exam on 29 February can be added without a year
def test_exam_on_29_february_without_a_year():
    from jarvis.tools.exams import _day
    d = _day("29 February")
    assert (d.month, d.day) == (2, 29) and d >= dt.date.today()
    assert _day("19 November") >= dt.date.today()


# 17. a page with a misspelled charset is still read
def test_misspelled_charset_is_read_as_utf8():
    from aiohttp import web as aweb

    from jarvis.tools import web

    async def page(request):
        return aweb.Response(body="héllo".encode(), headers={"Content-Type": "text/html; charset=utf8mb4"})

    async def go():
        app = aweb.Application()
        app.router.add_get("/", page)
        runner = aweb.AppRunner(app)
        await runner.setup()
        site = aweb.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            return await web._fetch(f"http://127.0.0.1:{port}/", 5, None, None)
        finally:
            await runner.cleanup()
    assert asyncio.run(go()) == "héllo"


# 18. a time already gone today means tomorrow
def test_a_time_already_past_today_is_tomorrow():
    from jarvis.tools.personal import _parse
    now = dt.datetime.now().replace(second=0, microsecond=0)
    gone = now - dt.timedelta(minutes=1)
    got = _parse(gone.strftime("%H:%M") if gone.date() == now.date() else "23:59")
    assert now < got <= now + dt.timedelta(days=1)
    assert _parse("today 00:00").date() == now.date()             # "today" said outright stays today
