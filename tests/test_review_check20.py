"""Tests for the bugs found by the check round after PR #6 was merged. Each was written to fail before its fix."""
import asyncio
import hashlib

from jarvis import agents
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


class _Spoken:
    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)


# 1. a mail without a Message-ID handled before the key change is not drafted again
def test_mail_without_id_handled_before_is_not_drafted_again(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    row = {"source": "mail", "who": "Prof", "texts": ["Lab"], "id": "missing value", "subject": "Lab",
           "date": "Monday, 14 December 2026 at 09:00:00"}
    legacy = hashlib.sha1("mail|Prof|Lab|missing value".encode()).hexdigest()[:16]
    away._save({"away": True, "key_version": 2,
                "drafts": [{"key": legacy, "status": "sent", "who": "Prof", "source": "mail"}], "seen": []})
    drafted = []

    async def write_draft(r):
        drafted.append(r)
        return "draft"
    monkeypatch.setattr(away, "write_draft", write_draft)
    assert asyncio.run(away.check(hub, rows=[row])) == 0 and drafted == []
    # a later mail from them without an id is a new message
    later = dict(row, date="Wednesday, 16 December 2026 at 10:00:00")
    assert asyncio.run(away.check(hub, rows=[row, later])) == 1


# 2. "add a task for sat to book the test": the SAT, not Saturday
def test_for_sat_to_keeps_the_sat(monkeypatch):
    ran = []

    async def execute(name, args):
        ran.append(args)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(B.Brain._fast_path(_Spoken(), "add a task for sat to book the test"))
    assert ran == [{"title": "for sat to book the test"}]


# 3. a server's own timeout moves the job on to the next server
def test_server_timeout_tries_the_next_server(monkeypatch):
    from jarvis import config
    tried = []

    class Brain:
        def __init__(self, name):
            self.server, self._parts, self.failed, self._turn_steps = name, [], False, []

        async def _chat(self, goal):
            tried.append(self.server)
            if self.server == "groq":
                raise asyncio.TimeoutError("the model went silent")
            self._parts = ["report"]
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name="groq": Brain(name))
    monkeypatch.setattr(hub, "provider", "cloud")
    monkeypatch.setattr(config, "cloud_chain", lambda: ["groq", "gemini"])
    assert asyncio.run(agents.run_on_any("", "goal", 60)) == "report" and tried == ["groq", "gemini"]


def test_the_jobs_own_time_limit_still_stops_it(monkeypatch):
    from jarvis import config

    class Brain:
        server, _parts, failed, _turn_steps = "groq", [], False, []

        async def _chat(self, goal):
            await asyncio.sleep(5)
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name="groq": Brain())
    monkeypatch.setattr(hub, "provider", "cloud")
    monkeypatch.setattr(config, "cloud_chain", lambda: ["groq", "gemini"])

    async def go():
        try:
            await agents.run_on_any("", "goal", 0.05)
        except asyncio.TimeoutError:
            return "timeout"
    assert asyncio.run(go()) == "timeout"


# 4. a mail without a Message-ID does not hide every later one
def test_mails_without_id_are_announced_apart(tmp_path, monkeypatch):
    from jarvis import mailwatch
    monkeypatch.setattr(mailwatch, "SEEN", tmp_path / "seen.json")
    monkeypatch.setattr(hub, "_current", None)
    monkeypatch.setattr(hub, "state", "idle")
    said = []
    monkeypatch.setattr(hub, "say", lambda who, text: said.append(text))
    monkeypatch.setattr(hub, "emit", lambda *a, **k: None)
    first = {"id": "missing value", "source": "mailapp", "sender": "Uni", "subject": "Notice", "date": "Mon",
             "score": 3, "why": "university", "uni": True}
    later = dict(first, subject="Urgent: fee due", date="Wed")
    mailwatch._save([])
    asyncio.run(mailwatch.check(hub, rows=[first]))
    asyncio.run(mailwatch.check(hub, rows=[first, later]))
    assert len(said) == 2 and "fee" in said[1]


def test_old_shared_missing_value_key_is_learned_quietly(tmp_path, monkeypatch):
    from jarvis import mailwatch
    monkeypatch.setattr(mailwatch, "SEEN", tmp_path / "seen.json")
    monkeypatch.setattr(hub, "_current", None)
    monkeypatch.setattr(hub, "state", "idle")
    said = []
    monkeypatch.setattr(hub, "say", lambda who, text: said.append(text))
    monkeypatch.setattr(hub, "emit", lambda *a, **k: None)
    old = {"id": "missing value", "source": "mailapp", "sender": "Uni", "subject": "Notice", "date": "Mon",
           "score": 3, "why": "university", "uni": True}
    mailwatch._save(["missing value"])                 # announced before the change
    asyncio.run(mailwatch.check(hub, rows=[old]))
    assert said == []


# 5. reading a page by screen closes the tab it opened, not his own on the same site
def test_screen_read_closes_its_own_tab(monkeypatch):
    from jarvis.tools import livepage, screen
    scripts = []

    async def osa(script, timeout=None):
        scripts.append(script)
        if "make new tab" in script:
            return 0, "77|4"
        if "get URL of current tab" in script:
            return 0, "https://youtube.com/watch?v=1"
        if "frontmost" in script:
            return 0, "Safari"
        return 0, ""

    async def look(q):
        return "prices"
    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(screen, "look_at_screen", look)

    async def nosleep(s):
        return None
    monkeypatch.setattr(asyncio, "sleep", nosleep)
    asyncio.run(livepage._read_by_eye("https://youtube.com/watch?v=1", ""))
    close = scripts[-1]
    assert "tab 4 of window id 77" in close and "repeat with t in tabs" not in close
