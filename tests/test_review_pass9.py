"""Tests for the bugs found by the ninth code-review pass. Each was written to fail before its fix."""
import asyncio
import datetime as dt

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


# 1. a yes with a few more words is a yes, or at worst asked again: never refused
@pytest.mark.parametrize("text", ["sure thing", "yes, that's fine", "हाँ सर", "అవును సర్"])
def test_yes_with_more_words_is_yes(text):
    from jarvis.core import answer_of
    assert answer_of(text) is True


def test_yes_about_the_thing_asked_is_never_refused(monkeypatch):
    # Changed in pass 10: "yes send the email" is a plain yes. A yes followed by a new request ("ok send it to
    # ana", "ok open safari") is a request again, as on main: asking again swallowed his requests.
    said = []
    monkeypatch.setattr(hub, "_listeners", [])
    monkeypatch.setattr(hub, "_pending", {"r1": object()})
    monkeypatch.setattr(hub, "say", lambda role, t, *a, **k: said.append((role, t)))
    monkeypatch.setattr(hub, "interrupt", lambda *a, **k: said.append(("interrupt", "")))
    monkeypatch.setattr(hub, "resolve_permission", lambda *a: said.append(("resolved", a[-1])))
    hub.submit("yes send the email")
    assert ("resolved", True) in said and ("interrupt", "") not in said


# 2. "add a task for tomorrow" has no title: ask for one
def test_task_with_only_a_date_asks_for_a_title(monkeypatch):
    ran = []

    async def execute(name, args):
        ran.append(args)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    s = _Spoken()
    asyncio.run(B.Brain._fast_path(s, "add a task for tomorrow"))
    assert ran == [] and s.said and "?" in s.said[0]


# 3. "no, do it" is mixed, not a refusal
def test_no_do_it_is_not_a_refusal():
    from jarvis.core import answer_of
    assert answer_of("no, do it") is None and answer_of("no, don't do it") is False


# 4. a reply whose message id is missing or not found falls back to sender and subject
# (Changed in pass 11: an id Mail no longer knows is not replaced by sender and subject, which could pick another
# mail; only a missing id falls back. See test_review_pass11.)
@pytest.mark.parametrize("mid", ["missing value", ""])
def test_reply_falls_back_to_sender_and_subject(monkeypatch, mid):
    from jarvis.tools import mail
    scripts = []

    async def osa(script, timeout=None):
        scripts.append(script)
        if "message id is" in script:
            return 0, "NONE"
        return 0, "Hi" + mail.MARK + "Ana"
    monkeypatch.setattr(registry, "osa", osa)
    out = asyncio.run(mail.send_reply("Ana", "Hi", "thanks", message_id=mid))
    assert out.startswith("Reply sent") and 'message id is "missing value"' not in "".join(scripts)
    assert any("sender contains" in s for s in scripts)


# 5. a yes after the newest job question was answered on the dashboard does not approve an older one
def test_yes_does_not_approve_an_older_job_when_the_newest_was_answered(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "yes"}])
    a = jobs.create("job A9")
    aid = jobs.request_approval(a["id"], "send_mail", {}, "A")
    b = jobs.create("job B9")
    bid = jobs.request_approval(b["id"], "send_mail", {}, "B")
    jobs.answer_approval(b["id"], bid, True)              # on the dashboard: no transcript line
    s = _Spoken()
    asyncio.run(B.Brain._fast_path(s, "yes"))
    assert jobs.get_job(a["id"])["approvals"][0]["state"] == "pending"
    jobs.answer_approval(a["id"], aid, False)


# 6. the key migration does not swallow a new mail with the same sender and subject
def test_migration_does_not_swallow_a_second_mail(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    old = {"source": "mail", "who": "Uni", "texts": ["Fee reminder"], "subject": "Fee reminder"}
    away._save({"away": True, "drafts": [], "seen": [away.old_key(old)]})
    rows = [{**old, "id": "<1@example.com>"}, {**old, "id": "<2@example.com>"}]
    drafted = []

    async def write_draft(r):
        drafted.append(r["id"])
        return "ok"
    monkeypatch.setattr(away, "write_draft", write_draft)
    asyncio.run(away.check(hub, rows=rows))
    assert drafted                                     # not both silently marked handled


# 7. an address search never closes one of his tabs by prefix
def test_no_prefix_search(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://www.google.com/search?q=python", "at": 0}])
    scripts = []

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        scripts.append(script)
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    assert not any("starts with" in s for s in scripts)


# 8. "before friday" said on a Friday is not today
def test_before_friday_on_friday_is_not_today():
    from jarvis import tasks
    assert tasks.parse_due("before friday", dt.date(2026, 12, 18)) != "2026-12-18"


# 9. a routine whose tool group is switched off is not run, and not forgotten
def test_routine_with_a_group_off_is_kept(monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "lookup", lambda text: [("get_time", {}), ("check_mail", {})])
    group = registry.REGISTRY["check_mail"].group
    monkeypatch.setitem(hub.capabilities, group, False)
    ran = []

    async def execute(name, args):
        ran.append(name)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    assert asyncio.run(learned.replay("time and mail")) is None and ran == []
