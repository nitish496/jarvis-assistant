"""Agent jobs: storage, budgets, the kill switch, approvals and restart recovery."""
import pytest

from jarvis import config as _cfg
from jarvis import jobs


@pytest.fixture(autouse=True)
def _own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    jobs.resume_all()
    yield
    jobs.resume_all()


def test_job_is_saved_and_listed():
    j = jobs.create("summarise my inbox")
    assert jobs.get_job(j["id"])["goal"] == "summarise my inbox"
    assert [x["id"] for x in jobs.list_jobs(jobs.RUNNING)] == [j["id"]]


def test_empty_goal_is_refused():
    with pytest.raises(ValueError):
        jobs.create("   ")


def test_step_budget_stops_the_job():
    j = jobs.create("loop", max_steps=2)
    jobs.check_step(j["id"])
    jobs.check_step(j["id"])
    with pytest.raises(jobs.JobStopped):
        jobs.check_step(j["id"])
    assert jobs.get_job(j["id"])["status"] == jobs.FAILED


def test_time_budget_stops_the_job(monkeypatch):
    j = jobs.create("slow", max_seconds=5)
    monkeypatch.setattr(jobs.time, "time", lambda: jobs.get_job(j["id"])["started_at"] + 60)
    with pytest.raises(jobs.JobStopped):
        jobs.check_step(j["id"])
    assert jobs.get_job(j["id"])["status"] == jobs.FAILED


def test_kill_switch_stops_running_jobs_and_refuses_new_steps():
    a, b = jobs.create("one"), jobs.create("two")
    assert jobs.stop_all() == 2
    assert jobs.get_job(a["id"])["status"] == jobs.STOPPED
    with pytest.raises(jobs.JobStopped):
        jobs.check_step(b["id"])
    jobs.resume_all()
    c = jobs.create("three")
    jobs.check_step(c["id"])                      # runs again after resume
    assert jobs.get_job(c["id"])["steps"] == 1


def test_finished_job_is_not_reopened():
    j = jobs.create("done soon")
    jobs.finish(j["id"], jobs.DONE, "Summary sent.")
    jobs.finish(j["id"], jobs.FAILED, "late error")
    got = jobs.get_job(j["id"])
    assert got["status"] == jobs.DONE and got["log"][-1]["text"] == "Summary sent."


def test_risky_step_waits_for_approval_then_resumes():
    j = jobs.create("send the reply")
    aid = jobs.request_approval(j["id"], "send_message", {"to": "Sam"}, "sends a message")
    assert jobs.get_job(j["id"])["status"] == jobs.WAITING
    with pytest.raises(jobs.JobStopped):
        jobs.check_step(j["id"])                  # no steps while it waits
    jobs.answer_approval(j["id"], aid, allow=True)
    got = jobs.get_job(j["id"])
    assert got["status"] == jobs.RUNNING and got["approvals"][0]["state"] == "allowed"


def test_refused_approval_keeps_the_record():
    j = jobs.create("risky")
    aid = jobs.request_approval(j["id"], "press_keys", {"keys": "cmd+q"})
    jobs.answer_approval(j["id"], aid, allow=False)
    got = jobs.get_job(j["id"])
    assert got["approvals"][0]["state"] == "refused" and got["status"] == jobs.RUNNING


def test_restart_marks_unfinished_jobs_interrupted():
    j = jobs.create("long task")
    f = jobs.create("finished task")
    jobs.finish(f["id"], jobs.DONE)
    assert jobs.recover() == 1
    assert jobs.get_job(j["id"])["status"] == jobs.INTERRUPTED
    assert jobs.get_job(f["id"])["status"] == jobs.DONE


def test_registry_gate_counts_steps_and_queues_risky_ones(monkeypatch):
    import asyncio

    from jarvis.tools import registry
    calls = []

    async def handler(**kw):
        calls.append(kw)
        return "did it"
    t = registry.Tool("job_test_safe", "x", registry.schema({}, []), "Apps", 2, handler, lambda i: "safe")
    monkeypatch.setitem(registry.REGISTRY, "job_test_safe", t)
    j = jobs.create("do safe things", max_steps=5)
    tok = jobs.set_current(j["id"])
    try:
        ok, out = asyncio.run(registry._execute("job_test_safe", {}))
    finally:
        jobs.reset_current(tok)
    assert ok and out == "did it" and calls and jobs.get_job(j["id"])["steps"] == 1


def test_registry_gate_stops_after_kill_switch(monkeypatch):
    import asyncio

    from jarvis.tools import registry

    async def handler(**kw):
        return "did it"
    monkeypatch.setitem(registry.REGISTRY, "job_test_kill", registry.Tool(
        "job_test_kill", "x", registry.schema({}, []), "Apps", 2, handler, lambda i: "k"))
    j = jobs.create("stopped soon")
    jobs.stop_all()
    tok = jobs.set_current(j["id"])
    try:
        ok, out = asyncio.run(registry._execute("job_test_kill", {}))
    finally:
        jobs.reset_current(tok)
    assert not ok and "stopped" in out.lower()


def _risky_tool(registry, monkeypatch, ran):
    async def handler(**kw):
        ran.append(1)
        return "sent"
    monkeypatch.setitem(registry.REGISTRY, "job_test_risky", registry.Tool(
        "job_test_risky", "x", registry.schema({}, []), "Apps", 3, handler, lambda i: "risky", ask=lambda i: True))


def test_risky_step_waits_for_the_users_answer(monkeypatch):
    import asyncio

    from jarvis import agents
    from jarvis.tools import registry
    ran, asked = [], []

    async def refuse(job_id, tool, args, summary):
        asked.append(tool)
        return False
    monkeypatch.setattr(agents, "await_approval", refuse)
    _risky_tool(registry, monkeypatch, ran)
    j = jobs.create("send it")
    tok = jobs.set_current(j["id"])
    try:
        ok, out = asyncio.run(registry._execute("job_test_risky", {}))
    finally:
        jobs.reset_current(tok)
    assert not ok and not ran and asked == ["job_test_risky"] and "did not allow" in out


def test_allowed_risky_step_runs_once_without_a_second_question(monkeypatch):
    import asyncio

    from jarvis import agents
    from jarvis.tools import registry
    ran = []

    async def allow(job_id, tool, args, summary):
        return True
    monkeypatch.setattr(agents, "await_approval", allow)
    _risky_tool(registry, monkeypatch, ran)
    j = jobs.create("send it")
    tok = jobs.set_current(j["id"])
    try:
        ok, out = asyncio.run(registry._execute("job_test_risky", {}))
    finally:
        jobs.reset_current(tok)
    assert ok and ran == [1] and out == "sent"


def test_background_job_runs_its_goal_and_reports(monkeypatch):
    import asyncio

    from jarvis import agents

    class Agent:
        _parts = []

        async def _chat(self, goal):
            self._parts = [f"Done: {goal}."]
            jobs.check_step(jobs.current_job())

    monkeypatch.setattr(agents.hub, "spawn_agent", lambda note, name=None: Agent())
    monkeypatch.setattr(_cfg, "cloud_chain", lambda: [])
    monkeypatch.setattr(agents, "_announce", lambda text: None)

    async def go():
        j = agents.start("tidy the notes")
        await agents._tasks[j["id"]]
        return j["id"]
    jid = asyncio.run(go())
    got = jobs.get_job(jid)
    assert got["status"] == jobs.DONE and got["steps"] == 1 and "Done: tidy the notes." in got["log"][-1]["text"]


def test_stop_cancels_a_running_job(monkeypatch):
    import asyncio

    from jarvis import agents

    class Slow:
        _parts = []

        async def _chat(self, goal):
            await asyncio.sleep(30)

    monkeypatch.setattr(agents.hub, "spawn_agent", lambda note, name=None: Slow())
    monkeypatch.setattr(_cfg, "cloud_chain", lambda: [])
    monkeypatch.setattr(agents, "_announce", lambda text: None)

    async def go():
        j = agents.start("long one")
        await asyncio.sleep(0.05)
        agents.stop(j["id"])
        await asyncio.sleep(0.05)
        return j["id"]
    jid = asyncio.run(go())
    assert jobs.get_job(jid)["status"] == jobs.STOPPED



def test_stop_everything_phrase_is_fast_and_resumable(monkeypatch):
    import asyncio

    from jarvis import brain as B
    spoken = []
    h = B.BrainHost.__new__(B.BrainHost)

    async def reply(text):
        spoken.append(text)
    h._reply_short = reply
    j = jobs.create("long job")
    assert asyncio.run(B.Brain._fast_path(h, "stop everything")) is True
    assert jobs.get_job(j["id"])["status"] == jobs.STOPPED and "Everything is stopped" in spoken[-1]
    assert asyncio.run(B.Brain._fast_path(h, "resume everything")) is True and not jobs.is_stopped()


def test_voice_starts_a_job_and_yes_answers_its_approval(monkeypatch):
    import asyncio

    from jarvis import agents
    from jarvis import brain as B
    started, spoken = [], []
    monkeypatch.setattr(agents, "start", lambda goal, **kw: started.append(goal) or {"goal": goal, "id": "x"})

    class H:
        async def _reply(self, text):
            spoken.append(text)
        _reply_short = _reply

    h = H()
    assert asyncio.run(B.Brain._fast_path(h, "start a background job to find my exam dates")) is True
    assert started == ["find my exam dates"]

    j = jobs.create("send the reply")
    aid = jobs.request_approval(j["id"], "send_message", {}, "send a message")
    from jarvis.core import hub
    hub.say("jarvis", agents.ASK_LINE)                  # the yes answers the job's question Jarvis just asked
    assert asyncio.run(B.Brain._fast_path(h, "yes")) is True
    got = jobs.get_job(j["id"])
    assert got["approvals"][0]["state"] == "allowed" and got["status"] == jobs.RUNNING


def test_a_yes_to_jarvis_own_question_does_not_approve_a_waiting_job(monkeypatch):
    import asyncio

    from jarvis import agents
    from jarvis import brain as B
    from jarvis.core import hub

    class H:
        async def _reply_short(self, text):
            pass

    j = jobs.create("mail the landlord")
    jobs.request_approval(j["id"], "send_mail", {}, "send a mail")
    hub.say("jarvis", agents.ASK_LINE)
    hub.say("jarvis", "Shall I set that up as a daily task?")   # a later question of his own
    assert asyncio.run(B.Brain._fast_path(H(), "yes")) is False
    assert jobs.get_job(j["id"])["approvals"][0]["state"] == "pending"


def test_live_thinking_is_kept_and_action_is_logged(monkeypatch):
    import asyncio

    from jarvis.tools import registry

    async def handler(**kw):
        return "found 3 mails"
    monkeypatch.setitem(registry.REGISTRY, "job_test_visible", registry.Tool(
        "job_test_visible", "x", registry.schema({}, []), "Apps", 2, handler, lambda i: "check the inbox"))
    j = jobs.create("see what it does")
    jobs.set_live(j["id"], "I will check the inbox first.")
    tok = jobs.set_current(j["id"])
    try:
        asyncio.run(registry._execute("job_test_visible", {}))
    finally:
        jobs.reset_current(tok)
    got = jobs.get_job(j["id"])
    assert got["live"] == "I will check the inbox first."
    texts = [x["text"] for x in got["log"]]
    assert any(t.startswith("Doing: check the inbox") for t in texts)
    assert any(t.startswith("Done: check the inbox") and "found 3 mails" in t for t in texts)


def test_a_failing_server_hands_the_job_to_the_next_one(monkeypatch):
    import asyncio

    from jarvis import agents

    class Broken:
        _parts = []

        async def _chat(self, goal):
            raise RuntimeError("410 model retired")

    class Works:
        _parts = []

        async def _chat(self, goal):
            self._parts = ["Done on the second server."]

    def spawn(note, name=None):
        return Broken() if name is None else Works()
    monkeypatch.setattr(agents.hub, "spawn_agent", spawn)
    monkeypatch.setattr(_cfg, "cloud_chain", lambda: ["gemini"])
    monkeypatch.setattr(agents, "_announce", lambda text: None)

    async def go():
        j = agents.start("check something")
        await agents._tasks[j["id"]]
        return j["id"]
    got = jobs.get_job(asyncio.run(go()))
    assert got["status"] == jobs.DONE and "Done on the second server." in got["log"][-1]["text"]


def test_a_job_whose_every_server_fails_is_failed_not_done(monkeypatch):
    import asyncio

    from jarvis import agents

    class Broken:
        _parts = []

        async def _chat(self, goal):
            raise RuntimeError("410 model retired")

    monkeypatch.setattr(agents.hub, "spawn_agent", lambda note, name=None: Broken())
    monkeypatch.setattr(_cfg, "cloud_chain", lambda: ["gemini"])
    monkeypatch.setattr(agents, "_announce", lambda text: None)

    async def go():
        j = agents.start("check something")
        await agents._tasks[j["id"]]
        return j["id"]
    got = jobs.get_job(asyncio.run(go()))
    assert got["status"] == jobs.FAILED and "no server could do the job" in got["log"][-1]["text"]
    assert "410 model retired" not in [x["text"] for x in got["log"] if x["text"].startswith("Report")]
