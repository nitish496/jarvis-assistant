"""Tests for the bugs found by the seventeenth code-review pass. Each was written to fail before its fix."""
import asyncio

from jarvis import agents, jobs
from jarvis import brain as B
from jarvis.core import hub


class _Spoken:
    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)


def _asked_at(jid: str, when: float) -> None:
    def fn(j):
        for a in j["approvals"]:
            a["asked_at"] = when
    jobs._update(jid, fn)


# 1a. the job that asked last was stopped on the dashboard: a yes is not taken for an older job's question
def test_yes_after_the_asking_job_was_stopped_allows_nothing(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "jarvis", "text": "Sir, you have new mail from Ana."},
                                            {"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "yes"}])
    old = jobs.create("job B17")
    jobs.request_approval(old["id"], "send_mail", {}, "B")
    _asked_at(old["id"], 1000.0)
    new = jobs.create("job A17")
    jobs.request_approval(new["id"], "send_mail", {}, "A")
    _asked_at(new["id"], 2000.0)
    jobs.finish(new["id"], jobs.STOPPED, "Stopped by you.")
    asyncio.run(B.Brain._fast_path(_Spoken(), "yes"))
    assert jobs.get_job(old["id"])["approvals"][0]["state"] == "pending"


# 1b. a second "yes" after "Allowed, sir." is not taken for another question asked long before
def test_repeated_yes_does_not_reach_an_older_question(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "yes"},
                                            {"role": "jarvis", "text": B._JOB_ALLOWED},
                                            {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is False
    # two questions in a row still take two yeses
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "yes"},
                                            {"role": "jarvis", "text": B._JOB_ALLOWED},
                                            {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is True


# 2. an "okay" said after a reminder is not a job's approval
def test_ok_after_a_reminder_is_not_a_job_approval(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "jarvis", "text": "Sir, a reminder: take your medicine."},
                                            {"role": "user", "text": "okay"}])
    assert B._job_just_asked() is False


# 4. work that finished just as its time ran out keeps its report
def test_work_done_at_the_limit_keeps_its_report(monkeypatch):
    monkeypatch.setattr(jobs, "active_seconds", lambda job: 10_000)

    async def work():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            return "the report"            # (it was done: the cancel came too late to stop it)

    async def go():
        j = jobs.create("job T17")
        return await agents._within_budget(j["id"], 1, work())
    assert asyncio.run(go()) == "the report"


# 5. a switch that changed nothing (Ollama not ready) does not count as a switch
def test_failed_switch_is_not_counted(monkeypatch):
    before = hub.provider_switches
    monkeypatch.setattr(hub, "_provider_handler", lambda mode, **k: ("cloud", "m", "Ollama is not running."))
    monkeypatch.setattr(hub, "provider", "cloud")
    hub.set_provider("local", ready=(False, "Ollama is not running."))
    assert hub.provider_switches == before
    hub.set_provider("cloud")                 # his explicit choice of the model in use still counts
    assert hub.provider_switches == before + 1


# 6. a spoken "cancel" to a job's question is answered out loud
def test_cancel_to_a_job_question_is_heard(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "cancel"}])
    j = jobs.create("job C17")
    jobs.request_approval(j["id"], "send_mail", {}, "C")
    announced = []
    monkeypatch.setattr(hub, "interrupt", lambda *a, **k: None)
    real_emit = hub.emit
    monkeypatch.setattr(hub, "emit", lambda kind, **kw: announced.append(kw.get("text")) if kind == "announce"
                        else real_emit(kind, **kw))
    asyncio.run(B.Brain._fast_path(_Spoken(), "cancel"))
    assert B._JOB_REFUSED in announced


# 7. a history with tool calls always goes out with tools defined, even with every tool turned off
def test_tool_history_with_no_tools_left(monkeypatch):
    from jarvis.tools import registry
    b = B.Brain(client=object())
    b.history = [{"role": "user", "content": "hi"},
                 {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "x", "input": {}}]},
                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]},
                 {"role": "user", "content": "thanks"}]
    monkeypatch.setattr(registry, "tool_params", lambda *a, **k: [])
    monkeypatch.setattr(b, "_params", lambda: [], raising=False)
    monkeypatch.setitem(hub.capabilities, "Web", False)
    for chat in (True, False):
        monkeypatch.setattr(b, "_chat_only", chat, raising=False)
        kw = b._request()
        assert kw.get("tools") and kw.get("tool_choice") == {"type": "none"}
