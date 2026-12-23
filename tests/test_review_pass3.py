"""Tests for the bugs found by the third code-review pass."""
import asyncio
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


@pytest.fixture
def ran(monkeypatch):
    calls = []

    async def execute(name, args):
        calls.append((name, args))
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    return calls


# 1. the user's own "yes", added to the transcript by hub.submit, does not hide the job's question
def test_job_yes_counts_with_the_answer_already_in_the_transcript(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [])
    hub.transcript.append({"role": "jarvis", "text": agents.ASK_LINE})
    hub.transcript.append({"role": "user", "text": "yes"})
    assert B._job_just_asked() is True
    hub.transcript[:] = [{"role": "jarvis", "text": agents.ASK_LINE}, {"role": "user", "text": "play music"},
                         {"role": "jarvis", "text": "Playing."}, {"role": "user", "text": "yes"}]
    assert B._job_just_asked() is False


# 2. a yes or no followed by a real request is the request, not an answer
def test_commands_that_start_with_yes_or_no_words_are_not_answers():
    from jarvis.core import answer_of
    for text in ("ok open safari", "stop everything", "do it later", "no wait play the song"):
        assert answer_of(text) is None, text
    for text, value in (("Yes, go ahead please", True), ("ok, do it now", True), ("No thanks, not now", False),
                        ("yes send it", True)):
        assert answer_of(text) is value, text


# 3. a tab whose address has a #fragment is matched with it
def test_tab_keys_keep_the_fragment():
    from jarvis import tabs
    assert "https://mail.google.com/mail/u/0/#inbox" in tabs._match("https://mail.google.com/mail/u/0/#inbox")


# 4. the real address is learned only from the tab that was just opened, in the browser in front
@pytest.mark.parametrize("front, tab, learned", [
    ("Finder", "", None),                                                     # no browser in front
    ("Safari", "1|4|https://mail.google.com/mail/u/0/#inbox", None),         # an older tab of his own in front
    ("Google Chrome", "4|4|https://mail.google.com/mail/u/0/#inbox", "https://mail.google.com/mail/u/0/#inbox"),
    ("Safari", "2|2|https://accounts.google.com/x", "https://accounts.google.com/x"),   # same site, other host
    ("Safari", "2|2|https://example.com/", None),                            # another site
])
def test_address_is_learned_only_from_the_new_tab(tmp_path, monkeypatch, front, tab, learned):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    tabs.record("https://mail.google.com/mail/")

    async def osa(script, timeout=None):
        if "frontmost is true" in script:
            return 0, front
        return 0, tab
    monkeypatch.setattr(registry, "osa", osa)
    # Changed in pass 19: learned only against the look before the open (here: the same window, one tab fewer)
    n = int(tab.split("|")[1]) if tab else 1
    before = {"app": front, "index": n - 1, "count": n - 1, "url": "https://x.example/", "id": "", "win": ""}
    asyncio.run(tabs._learn_address("https://mail.google.com/mail/", before))
    assert tabs._load()[0].get("seen") == learned


# 5. "create a task to buy milk" is titled "buy milk"
def test_create_a_task_to_drops_the_to(monkeypatch, ran):
    started = []
    monkeypatch.setattr(agents, "start", lambda goal, **kw: started.append(goal) or {"goal": goal, "id": "x"})
    assert asyncio.run(B.Brain._fast_path(_Spoken(), "create a task to buy milk")) is True
    assert ran == [("add_task", {"title": "buy milk"})] and started == []


# 6. "send it" alone never sends a held mail draft
def test_send_it_does_not_send_a_held_draft(monkeypatch):
    from jarvis import prepared
    approved = []

    async def approve(item_id):
        approved.append(item_id)
        return "sent"
    monkeypatch.setattr(prepared, "approve", approve)
    prepared.add("mail_reply", "Reply to the dean", "Dear Dean", sender="Dean", subject="Fees")
    asyncio.run(B.Brain._fast_path(_Spoken(), "send it"))
    assert approved == []
    asyncio.run(B.Brain._fast_path(_Spoken(), "send the draft"))
    assert len(approved) == 1


# 7. a number and a plural noun are not a date
def test_numbers_and_nouns_are_not_dates():
    from jarvis import tasks
    for title in ("read 5 novels", "make 2 decks", "practise 3 junctions", "buy 4 marbles"):
        assert tasks.split_due(title) == (title, None), title
    assert tasks.split_due("pay rent by 5 september")[1] and tasks.split_due("pay rent by sept 5")[1]


# 8. waiting for an approval does not use up the job's time
def test_approval_wait_does_not_count_against_the_job():
    j = jobs.create("slow approval", max_seconds=60)

    def fn(x):
        x["started_at"] = time.time() - 600              # ten minutes ago...
    jobs._update(j["id"], fn)
    aid = jobs.request_approval(j["id"], "send_mail", {}, "send")
    jobs._update(j["id"], lambda x: x["approvals"][0].__setitem__("asked_at", time.time() - 590))
    jobs.answer_approval(j["id"], aid, True)             # ...nearly all of it spent waiting for his OK
    jobs.settle_wait(j["id"], aid)
    assert jobs.active_seconds(jobs.get_job(j["id"])) < 60
    jobs.check_step(j["id"])                             # not over the budget

    async def forever():
        await asyncio.sleep(30)
        return "never"
    assert 589 <= jobs.get_job(j["id"])["waited"] <= 591
    j2 = jobs.create("over time", max_seconds=1)
    jobs._update(j2["id"], lambda x: x.__setitem__("started_at", time.time() - 100))
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(agents._within_budget(j2["id"], 31, forever()))


def test_approval_wait_is_added_to_the_job(monkeypatch):
    monkeypatch.setattr(agents, "APPROVAL_SECONDS", 0.6)
    from jarvis import autopilot
    monkeypatch.setattr(autopilot, "quiet_now", lambda now=None: False)   # (his time to answer starts once he is told)
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    j = jobs.create("needs ok")
    asyncio.run(agents.await_approval(j["id"], "send_mail", {}, "send a mail"))
    assert jobs.get_job(j["id"]).get("waited", 0) >= 0.5


# 9. a learned routine that fails partway does not hand the request to the model
def test_learned_routine_failing_partway_says_what_happened(monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "lookup", lambda text: [("add_task", {"title": "buy milk"}),
                                                         ("play_song", {"name": "lofi"})])

    async def execute(name, args):
        return (True, "Added.") if name == "add_task" else (False, "Music is busy")
    monkeypatch.setattr(registry, "execute", execute)
    out = asyncio.run(learned.replay("add buy milk and play lofi"))
    assert out is not None and "Added." in out and "play song" in out


# 10. an approved draft replies to the exact mail it was written for
def test_approved_draft_replies_to_its_own_mail(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail
    scripts = []

    async def osa(script, timeout=None):
        scripts.append(script)
        return 0, f"Re: Project{mail.MARK}Ravi"
    monkeypatch.setattr(registry, "osa", osa)
    item = prepared.add("mail_reply", "Reply to Ravi", "Here it is.", sender="Ravi", subject="Project",
                        message_id="<p2@example.com>")
    asyncio.run(prepared.approve(item["id"]))
    assert 'message id is "<p2@example.com>"' in scripts[-1] and "sender contains" not in scripts[-1]


# 11. after "stop everything" new mail starts no drafting
def test_no_drafting_after_stop_everything(monkeypatch):
    from jarvis import prepared
    started = []
    monkeypatch.setattr(prepared, "_draft_mail_reply", lambda row: started.append(row))
    jobs.stop_all()
    try:
        async def go():
            prepared.prepare_for([{"sender": "Ana", "subject": "Hi", "source": "mailapp", "address": "a@example.com"}])
        asyncio.run(go())
        assert started == []
    finally:
        jobs.resume_all()


# 12. the menu bar's Stop All says the jobs stay stopped and how to resume
def test_menu_stop_all_says_how_to_resume(monkeypatch):
    said = []
    monkeypatch.setattr(hub, "say", lambda role, text, *a, **k: said.append(text))
    try:
        agents.stop_all_and_say()
        assert said == [agents.STOPPED_LINE] and "resume everything" in said[0]
    finally:
        jobs.resume_all()


# 13. voice and typing share one yes/no list
def test_voice_uses_the_shared_yes_no_lists():
    from jarvis import core
    from jarvis.voice import controller
    assert controller.YES is core.YES_WORDS and controller.NO is core.NO_WORDS
    assert {"yup", "approved", "proceed", "जी"} <= core.YES_WORDS


# 15. a reminder ending in "?" is not read with an extra full stop
def test_reminder_question_keeps_its_question_mark():
    from jarvis import reminders
    assert reminders.spoken_line("Shall I draft a study summary, sir?") == \
        "Sir, a reminder: Shall I draft a study summary, sir?"
    assert reminders.spoken_line("Call mom") == "Sir, a reminder: Call mom."


# 16. two mails with the same sender and subject are two messages in away mode
def test_away_keys_tell_two_mails_apart():
    from jarvis import away
    a = {"source": "mail", "who": "Prof", "texts": ["Assignment 3"], "id": "<1@example.edu>"}
    b = dict(a, id="<2@example.edu>")
    assert away.key(a) != away.key(b)
    chat = {"source": "whatsapp", "who": "Ana", "texts": ["hi"]}
    assert away.key(chat) == away.key(dict(chat))
