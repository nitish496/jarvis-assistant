"""Tests for the bugs found by the nineteenth code-review pass. Each was written to fail before its fix."""
import asyncio
import datetime as dt
from pathlib import Path

from jarvis import agents
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry

ROOT = Path(__file__).resolve().parent.parent


class _Spoken:
    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)


def _browser_osa(front: str, running: str, chrome: str, scripts: list, waits: list | None = None):
    async def osa(script, timeout=None):
        scripts.append(script)
        if waits is not None:
            waits.append(timeout)
        if "frontmost is true" in script:
            return 0, f"{front}|{running}"
        if 'application "Google Chrome"' in script:
            return 0, chrome
        return 1, "not asked for"
    return osa


# 1. with another app in front, the browser's window is still looked at before the open, so one of his own tabs
#    shown afterwards (no new tab in that window) is not taken for Jarvis's
def test_look_before_open_reads_the_browser_behind(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    scripts = []
    monkeypatch.setattr(registry, "osa", _browser_osa("Terminal", "false|true", "5|5|https://x.example/|11|1", scripts))
    before = asyncio.run(tabs.front_tab(quick=True))
    assert before["app"] == "Terminal" and before["others"]["Google Chrome"]["count"] == 5
    assert not any('application "Safari"' in s for s in scripts)          # Safari is not running: never started
    url = "https://www.google.com/search?q=python"
    tabs.record(url)
    # 3 seconds later his own Gmail tab, the last one in that window, is in front: no new tab came in that window
    monkeypatch.setattr(registry, "osa", _browser_osa("Google Chrome", "false|true",
                                                      "5|5|https://mail.google.com/mail/u/0/#inbox|12|1", []))
    asyncio.run(tabs._learn_address(url, before))
    assert not tabs._load()[0].get("tabs") and not tabs._load()[0].get("seen")
    # the new tab really came: learned
    monkeypatch.setattr(registry, "osa", _browser_osa("Google Chrome", "false|true",
                                                      f"6|6|{url}&sca=1|12|1", []))
    asyncio.run(tabs._learn_address(url, before))
    assert tabs._load()[0].get("tabs") == [{"app": "Google Chrome", "tabid": 12}]


def test_learn_nothing_without_a_look_before(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    tabs.record("https://example.com/a")
    monkeypatch.setattr(registry, "osa", _browser_osa("Google Chrome", "false|true", "6|6|https://example.com/a|9|1", []))
    asyncio.run(tabs._learn_address("https://example.com/a"))
    assert not tabs._load()[0].get("tabs")


# 2. "close the tabs" that finds none of its tabs does not say none are open
def test_close_tabs_says_when_it_could_not_find_them(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://youtube.com/", "at": 0}])

    async def sh(cmd, timeout=None):
        return 1, ""
    monkeypatch.setattr(registry, "sh", sh)
    out = asyncio.run(tabs.close_tabs())
    assert "no tabs of mine open" not in out and "left" in out


# 3. the look before an open allows a cold browser 2 seconds, and asks the browsers at the same time
def test_quick_look_waits_two_seconds(monkeypatch):
    from jarvis import tabs
    waits = []
    monkeypatch.setattr(registry, "osa", _browser_osa("Terminal", "false|true", "5|5|https://x.example/|11|1", [], waits))
    asyncio.run(tabs.front_tab(quick=True))
    assert waits and set(waits) == {2}


# 4. a routine kept after the repeat guard is not reported as forgotten
def test_partial_routine_kept_is_not_called_forgotten(monkeypatch):
    from jarvis import learned
    acts = []
    monkeypatch.setattr(hub, "activity", lambda text, *a, **k: acts.append(text))
    kept = learned.Partial("Done. But this step did not work: open app.")
    kept.forgotten = False

    async def replay(text):
        return kept
    monkeypatch.setattr(learned, "replay", replay)
    monkeypatch.setattr(B, "_job_just_asked", lambda **k: False)
    asyncio.run(B.Brain._fast_path(_Spoken(), "get my study corner ready"))
    assert acts and not any("forgot" in a for a in acts)


# 5. the menu bar's Resume is said aloud, as Stop All is
def test_resume_is_announced(monkeypatch):
    from jarvis import jobs
    said = []
    monkeypatch.setattr(hub, "emit", lambda event, **kw: said.append((event, kw.get("text"))))
    agents.resume_all_and_say()
    assert not jobs.is_stopped() and any(k == "announce" and t for k, t in said)
    assert "resume_all_and_say" in (ROOT / "jarvis" / "menubar.py").read_text()


# 6. "add a task for tomorrow to call mom" is "call mom", due tomorrow
def test_task_for_a_date_to_do_something(monkeypatch):
    from jarvis import tasks
    ran = []

    async def execute(name, args):
        ran.append(args)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(B.Brain._fast_path(_Spoken(), "add a task for tomorrow to call mom"))
    assert ran == [{"title": "call mom", "due": tasks.parse_due("tomorrow")}]
    ran.clear()
    asyncio.run(B.Brain._fast_path(_Spoken(), "add a task for John to review the PR"))
    assert ran == [{"title": "for John to review the PR"}]


# 7. two mails without a Message-ID, same sender and subject, are two messages
def test_mails_without_message_id_are_told_apart():
    from jarvis import away
    a = {"source": "mail", "who": "Prof", "texts": ["Lab"], "id": "missing value", "subject": "Lab",
         "date": "Monday, 14 December 2026 at 09:00:00"}
    b = dict(a, date="Wednesday, 16 December 2026 at 10:00:00")
    assert away.key(a) != away.key(b)
