"""Tests for the bugs found by the twelfth code-review pass. Each was written to fail before its fix."""
import asyncio

import pytest

from jarvis import agents, jobs
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


class _Spoken:
    quiet = False

    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)


def _safari(monkeypatch, tmp_path, entry, shown):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([entry])
    closed = []

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "return URL of tab 5 of window id 7" in script:
            return 0, shown
        if "close tab 5 of window id 7" in script:
            closed.append(1)
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    return closed


# 1. a Safari search tab whose address the site rewrote is still closed
def test_safari_search_tab_rewritten_by_the_site_is_closed(monkeypatch, tmp_path):
    entry = {"url": "https://www.google.com/search?q=python", "at": 0,
             "seen": "https://www.google.com/search?q=python&sca_esv=1",
             "tabs": [{"app": "Safari", "win": 7, "tab": 5}]}
    assert _safari(monkeypatch, tmp_path, entry, "https://www.google.com/search?q=python&sca_esv=1") == [1]


def test_safari_landing_page_is_still_not_closed_by_position(monkeypatch, tmp_path):
    entry = {"url": "https://mail.google.com/mail/", "at": 0, "seen": "https://mail.google.com/mail/u/0/#inbox",
             "tabs": [{"app": "Safari", "win": 7, "tab": 5}]}
    assert _safari(monkeypatch, tmp_path, entry, "https://mail.google.com/mail/u/0/#inbox") == []


# 2. a reminder that asks something, said after a job's question, takes the yes
def test_reminder_question_after_a_job_question_takes_the_yes(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [
        {"role": "jarvis", "text": agents.ASK_LINE},
        {"role": "jarvis", "text": "Sir, a reminder: Physics exam in three days. Shall I draft a study summary, sir?"},
        {"role": "user", "text": "yes"}])
    j = jobs.create("job R12")
    aid = jobs.request_approval(j["id"], "send_mail", {}, "R")
    asyncio.run(B.Brain._fast_path(_Spoken(), "yes"))
    assert jobs.get_job(j["id"])["approvals"][0]["state"] == "pending"
    jobs.answer_approval(j["id"], aid, False)


# 3. a job that just finished is not trimmed in the same save
def test_just_finished_job_is_kept(tmp_path, monkeypatch):
    from jarvis import config
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    monkeypatch.setattr(jobs, "KEEP_FINISHED", 3)
    first = jobs.create("long job")
    for i in range(4):
        j = jobs.create(f"quick {i}")
        jobs.finish(j["id"], "done", f"report {i}")
    jobs.finish(first["id"], "done", "the long report")
    assert jobs.get_job(first["id"]) is not None


# 4. recall: "-es" plurals match, and no match is said plainly
def test_es_plurals_match():
    from jarvis import memory
    assert memory._stem("classes") == "class" and memory._stem("boxes") == "box" and memory._stem("notes") == "note"


def test_recall_no_match_says_so(monkeypatch):
    from jarvis.tools import memory_recall
    monkeypatch.setattr(memory_recall.memory, "context", lambda *a, **k: [])
    out = asyncio.run(memory_recall.recall("my wife"))
    assert "list_facts" in out


def test_question_words_do_not_match(tmp_path, monkeypatch):
    from jarvis import memory
    from jarvis import config as _c
    monkeypatch.setattr(_c, "MEMORY_FILE", tmp_path / "memory.json")
    memory.add("His dog is called Max", "things")
    assert memory.context("what is my wife called", require_match=True) == []


# 5. a step that failed may still have done its work: the job is not started again elsewhere
def test_failed_step_that_changes_things_blocks_the_next_server(monkeypatch):
    from jarvis import config
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a", "b"])
    monkeypatch.setattr(hub, "provider", "cloud")

    class Agent:
        def __init__(self, name):
            self.server, self._parts, self.failed = name, [], False
            self._turn_steps = [("send_reply", {"body": "x"}, False)]

        async def _chat(self, goal):
            raise RuntimeError("overloaded")
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name="a": Agent(name))
    with pytest.raises(RuntimeError, match="stopped partway"):
        asyncio.run(agents.run_on_any("", "goal", None))


# 7. a task named after a day keeps its name; "to my list to buy milk" is "buy milk"
@pytest.mark.parametrize("text,title", [("add a task called Friday", "Friday"),
                                        ("add a task to my list to buy milk", "buy milk")])
def test_task_titles(monkeypatch, text, title):
    ran = []

    async def execute(name, args):
        ran.append(args["title"])
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(B.Brain._fast_path(_Spoken(), text))
    assert ran == [title]


# 8. a refusal by "never mind" leaves a "Refused" line, so a second job's question can still be answered
def test_never_mind_leaves_a_refused_line(monkeypatch):
    lines = []
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "never mind"}])
    monkeypatch.setattr(hub, "say", lambda role, text, *a, **k: lines.append((role, text)))
    monkeypatch.setattr(hub, "interrupt", lambda *a, **k: None)
    j = jobs.create("job N12")
    jobs.request_approval(j["id"], "send_mail", {}, "N")
    asyncio.run(B.Brain._fast_path(_Spoken(), "never mind"))
    assert ("jarvis", B._JOB_REFUSED) in lines


def test_spoken_cancel_after_a_job_question_reaches_the_brain(monkeypatch):
    from jarvis.voice.controller import VoiceController
    monkeypatch.setattr(B, "_job_just_asked", lambda **k: True)
    vc = object.__new__(VoiceController)
    sent = []

    class Speaker:
        def stop(self):
            pass

    class Hub:
        has_pending_permission = False
        loop = None

        def submit_threadsafe(self, text, source):
            sent.append(text)

        def interrupt_threadsafe(self, *a, **k):
            sent.append("interrupt")
    vc.hub, vc.speaker, vc.events, vc.on_decision = Hub(), Speaker(), [], None
    vc._clock, vc.stats = 0.0, {"submitted": 0}
    vc._act("cancel", via="voice")
    assert sent == ["cancel"]


# 9. Chrome: the one-new-tab check compares the same window
def test_chrome_window_is_compared(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    tabs.record("https://example.com/a")
    answers = iter(["6|6|https://example.com/a|99|2"])           # window 2, but window 1 was in front before

    async def osa(script, timeout=None):
        if "frontmost is true" in script:
            return 0, "Google Chrome"
        return 0, next(answers)
    monkeypatch.setattr(registry, "osa", osa)
    before = {"app": "Google Chrome", "index": 5, "count": 5, "url": "https://x.example/", "id": "11", "win": "1"}
    asyncio.run(tabs._learn_address("https://example.com/a", before))
    # Changed in pass 19: another window with 6 tabs may be his own (he switched windows): nothing is learned.
    # Only a new window holding just the page is.
    assert not tabs._load()[0].get("tabs")
    answers = iter(["1|1|https://example.com/a|99|2"])
    asyncio.run(tabs._learn_address("https://example.com/a", before))
    assert tabs._load()[0].get("tabs") == [{"app": "Google Chrome", "tabid": 99}]


# 10. a voice switch to cloud made while the dashboard's Local check runs wins
def test_voice_switch_during_dashboard_check_wins(monkeypatch):
    from jarvis import server, ollama_brain
    import threading
    gate = threading.Event()
    monkeypatch.setattr(ollama_brain, "ollama_ready", lambda start=False: (gate.wait(2), (True, ""))[1])
    switched = []
    monkeypatch.setattr(hub, "provider", "cloud")
    monkeypatch.setattr(hub, "_provider_handler", lambda mode, ready=None: (mode, "m", "ok"))
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    monkeypatch.setattr(hub, "emit", lambda *a, **k: switched.append(k.get("mode")) if a[0] == "provider" else None)
    monkeypatch.setattr(hub, "activity", lambda *a, **k: None)

    async def go():
        first = asyncio.create_task(server._switch_provider("local"))
        await asyncio.sleep(0.05)
        hub.set_provider("cloud")                      # he said "switch to the cloud model"
        gate.set()
        await first
    asyncio.run(go())
    assert switched == ["cloud"]
