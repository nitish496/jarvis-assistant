"""Tests for the bugs found by the fourth code-review pass. Each was written to fail before its fix."""
import asyncio
import datetime as dt
import time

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


# 1. a job waiting for his OK is not killed by its time limit
def test_pending_approval_does_not_use_up_the_job_time():
    j = jobs.create("waits long", max_seconds=60)
    jobs._update(j["id"], lambda x: x.__setitem__("started_at", time.time() - 500))
    aid = jobs.request_approval(j["id"], "send_mail", {}, "send")

    def asked_long_ago(x):
        x["approvals"][0]["asked_at"] = time.time() - 490        # waiting for 490 of the 500 seconds
    jobs._update(j["id"], asked_long_ago)
    assert jobs.active_seconds(jobs.get_job(j["id"])) < 60
    jobs.answer_approval(j["id"], aid, True)                     # answered, its wait not yet settled
    assert jobs.active_seconds(jobs.get_job(j["id"])) < 60
    jobs.settle_wait(j["id"], aid)                               # settled once: not counted twice
    jobs.settle_wait(j["id"], aid)
    assert 9 <= jobs.active_seconds(jobs.get_job(j["id"])) < 60


def test_within_budget_does_not_cancel_while_waiting(monkeypatch):
    from jarvis import autopilot
    monkeypatch.setattr(autopilot, "quiet_now", lambda now=None: False)   # (his time to answer starts once he is told)
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    j = jobs.create("asks", max_seconds=1)

    async def work():
        aid_holder = {}

        async def answer_later():
            await asyncio.sleep(2.5)
            jj = jobs.get_job(j["id"])
            jobs.answer_approval(j["id"], jj["approvals"][0]["id"], True)
        asyncio.ensure_future(answer_later())
        ok = await agents.await_approval(j["id"], "send_mail", {}, "send")
        aid_holder["ok"] = ok
        return "done" if ok else "refused"
    assert asyncio.run(agents._within_budget(j["id"], 1.5, work())) == "done"


# 2. a yes followed by a no is not a yes
def test_yes_then_no_is_not_an_approval():
    from jarvis.core import answer_of
    for text in ("okay, no thanks", "ok not now", "sure, not now", "yes, no", "जी नहीं"):
        assert answer_of(text) is not True, text
    assert answer_of("no thanks, not now") is False and answer_of("yes, go ahead please") is True


# 3. spoken answers follow the same rule as typed ones
def test_voice_answers_use_the_shared_rule():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "jarvis" / "voice" / "controller.py").read_text()
    assert "_answer(text, YES)" not in src and "_answer(text, NO)" not in src and "answer_of(text)" in src


# 4. a learned routine that failed partway is dropped, so the model handles it next time
def test_learned_routine_failing_partway_is_forgotten(monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "FILE", learned.FILE.parent / "learned-test4.json", raising=False)
    calls = {"n": 0}

    async def execute(name, args):
        calls["n"] += 1
        return (True, "Opened Notes.") if name == "open_app" else (False, "Not found.")
    monkeypatch.setattr(registry, "execute", execute)
    assert learned.learn("open notes and play focus music",
                         [("open_app", {"name": "Notes"}, True), ("set_volume", {"level": 20}, True)])
    out = asyncio.run(learned.replay("open notes and play focus music"))
    assert isinstance(out, learned.Partial) and "(Not found)." in out and "(Not found.)." not in out
    assert learned.lookup("open notes and play focus music") is None
    assert asyncio.run(learned.replay("open notes and play focus music")) is None


# 5. away mode replies to the exact mail
def test_away_reply_goes_to_the_exact_mail(monkeypatch):
    from jarvis import away
    from jarvis.tools import mail
    seen = {}

    async def send_reply(sender="", subject="", body="", message_id=""):
        seen["id"] = message_id
        return "sent"
    monkeypatch.setattr(mail, "send_reply", send_reply)
    asyncio.run(away._send({"source": "mail", "who": "Prof", "subject": "Lab", "draft": "Thanks", "id": "<2@example.edu>",
                            "address": "prof@example.edu"}, ""))
    assert seen["id"] == "<2@example.edu>"


# 6. a yes after "a draft is ready for your approval" is not a job's yes
def test_draft_ready_line_takes_the_yes_from_an_older_job(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [
        {"role": "jarvis", "text": agents.ASK_LINE},
        {"role": "jarvis", "text": "Sir, I have a draft reply to Alice ready for your approval."},
        {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is False


# 7. and 8. the yes answers the job that asked last, and may have a few more words
def test_yes_answers_the_job_that_asked_last(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE}])
    a = jobs.create("job A")
    b = jobs.create("job B")
    bid = jobs.request_approval(b["id"], "send_mail", {}, "B sends")
    jobs._update(b["id"], lambda x: x["approvals"][0].__setitem__("asked_at", time.time() - 600))
    aid = jobs.request_approval(a["id"], "send_mail", {}, "A sends")       # asked just now
    assert asyncio.run(B.Brain._fast_path(_Spoken(), "yes, go ahead please")) is True
    assert jobs.get_job(a["id"])["approvals"][0]["state"] == "allowed"
    assert jobs.get_job(b["id"])["approvals"][0]["state"] == "pending"
    for j, x in ((a, aid), (b, bid)):
        jobs.answer_approval(j["id"], x, False)


# 9. jobs.json keeps only the newest finished jobs
def test_finished_jobs_are_trimmed():
    for i in range(jobs.KEEP_FINISHED + 10):
        j = jobs.create(f"old {i}")
        jobs.finish(j["id"], jobs.DONE, "ok")
    live = jobs.create("still running")
    all_jobs = jobs.list_jobs()
    assert sum(x["status"] in jobs.FINISHED for x in all_jobs) <= jobs.KEEP_FINISHED
    assert any(x["id"] == live["id"] for x in all_jobs)                 # unfinished jobs are never dropped
    jobs.finish(live["id"], jobs.DONE, "ok")


# 10. a routine that failed partway is not logged as done
def test_partial_routine_is_not_logged_as_done(monkeypatch):
    from jarvis import learned
    acts = []
    monkeypatch.setattr(hub, "activity", lambda text, kind="info", *a: acts.append((text, kind)))

    async def replay(text):
        return learned.Partial("Opened Notes. But this step did not work: play song (Not found).")
    monkeypatch.setattr(learned, "replay", replay)
    monkeypatch.setattr(learned, "forget", lambda text: False)
    s = _Spoken()
    asyncio.run(B.Brain._fast_path(s, "open notes and play my focus song"))
    assert s.said and "did not work" in s.said[-1]
    assert not any("Done from a routine" in t for t, _ in acts)


# 11. sites under a shared suffix are not one site
def test_site_check_does_not_join_unrelated_hosts():
    from jarvis import tabs
    assert not tabs._same_site("https://news.bbc.co.uk/a", "https://shop.example.co.uk/b")
    assert not tabs._same_site("https://a.github.io/", "https://b.github.io/")
    assert tabs._same_site("https://mail.google.com/mail/", "https://accounts.google.com/x")
    assert tabs._same_site("https://www.bbc.co.uk/news", "https://bbc.co.uk/news/1")


# 12. list words are not part of a task's title
@pytest.mark.parametrize("text, title, has_due", [
    ("add a task to my list: buy milk", "buy milk", False),
    ("add a task to the to-do list: call the bank", "call the bank", False),
    ("create a task for tomorrow: call mom", "call mom", True),
    ("create a task to buy milk", "buy milk", False),
])
def test_task_titles_drop_list_words(monkeypatch, text, title, has_due):
    ran = []

    async def execute(name, args):
        ran.append(args)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    assert asyncio.run(B.Brain._fast_path(_Spoken(), text)) is True
    assert ran[-1]["title"] == title and ("due" in ran[-1]) is has_due


# 13. "stop everything" says how to resume
def test_stop_everything_says_how_to_resume():
    s = _Spoken()
    try:
        asyncio.run(B.Brain._fast_path(s, "stop everything"))
        assert "Everything is stopped" in s.said[-1] and "resume everything" in s.said[-1]
    finally:
        jobs.resume_all()


# 14. mail already handled before the key change is not drafted again
def test_mail_handled_under_the_old_key_is_not_drafted_again(monkeypatch):
    import hashlib

    from jarvis import away
    row = {"source": "mail", "who": "Prof", "texts": ["Lab"], "id": "<1@example.edu>", "subject": "Lab"}
    old = hashlib.sha1(f"mail|Prof|Lab".encode()).hexdigest()[:16]
    monkeypatch.setattr(away, "_load", lambda: {"away": True, "drafts": [], "seen": [old]})
    monkeypatch.setattr(away, "_save", lambda d: None)
    written = []

    async def write_draft(r):
        written.append(r)
        return "draft"
    monkeypatch.setattr(away, "write_draft", write_draft)
    assert asyncio.run(away.check(hub, rows=[row])) == 0 and written == []


# 15. "by friday" said on a Friday means today; "next friday" means a week on.
# Changed in pass 8: a bare "friday" said on a Friday means next week, as reminders and calendar events read it.
def test_same_weekday_means_today_unless_next():
    from jarvis import tasks
    friday = dt.date(2026, 12, 18)
    assert tasks.parse_due("friday", friday) == "2026-12-25"
    assert tasks.parse_due("by friday", friday) == "2026-12-18"
    assert tasks.parse_due("next friday", friday) == "2026-12-25"
    assert tasks.parse_due("friday", dt.date(2026, 12, 16)) == "2026-12-18"


def test_bare_stop_after_a_job_question_is_still_a_stop(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE}])
    j = jobs.create("job C")
    aid = jobs.request_approval(j["id"], "send_mail", {}, "C sends")
    stopped = []
    monkeypatch.setattr(hub, "interrupt", lambda *a, **k: stopped.append(1))
    assert asyncio.run(B.Brain._fast_path(_Spoken(), "stop")) is True
    assert stopped and jobs.get_job(j["id"])["approvals"][0]["state"] == "pending"
    jobs.answer_approval(j["id"], aid, False)
