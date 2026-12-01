"""Memory and time: the conversation survives a restart, the brain knows the date and time,
and facts said in ordinary talk are learned in the background."""
import asyncio
import datetime as dt

import pytest

from jarvis import brain as B
from jarvis import config, conversation, learn, memory


@pytest.fixture(autouse=True)
def _own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(conversation, "FILE", tmp_path / "conversation.json")
    monkeypatch.setattr(config, "MEMORY_FILE", tmp_path / "memory.json")
    yield


def test_conversation_survives_a_restart():
    conversation.save([("hi jarvis", "Hello, sir."), ("what is my city", "Warangal, sir.")])
    assert conversation.load() == [("hi jarvis", "Hello, sir."), ("what is my city", "Warangal, sir.")]
    h = B.BrainHost(restore=True)
    assert h._turns == conversation.load()


def test_plain_host_does_not_read_or_write_the_saved_talk():
    conversation.save([("old", "old reply")])
    h = B.BrainHost()
    assert h._turns == [] and h._persist is False


def test_time_line_has_date_clock_and_gap():
    now = dt.datetime(2026, 11, 23, 16, 5)
    same_day = conversation.time_sense(now, last=(now - dt.timedelta(hours=2)).timestamp())
    assert "Monday, 23 November 2026, 16:05" in same_day and "2 hours ago, earlier today" in same_day
    earlier = conversation.time_sense(now, last=(now - dt.timedelta(days=3)).timestamp())
    assert "Friday, 20 November" in earlier and "3 days ago" in earlier
    assert "first time" in conversation.time_sense(now, last=0)


def test_system_prompt_has_the_real_date():
    text = B.system_prompt()
    assert "Right now it is" in text and str(dt.datetime.now().year) in text


def test_parse_facts_reads_a_model_reply():
    raw = '```json\n["He lives in Warangal.", "He lives in Warangal.", "x", "His mom is called Lakshmi."]\n```'
    assert learn.parse_facts(raw) == ["He lives in Warangal.", "His mom is called Lakshmi."]
    assert learn.parse_facts("no list here") == [] and learn.parse_facts("[oops") == []


def test_learn_saves_facts_from_ordinary_talk(monkeypatch):
    async def fake_extract(said, reply):
        return ["He studies computer science.", "His brother is called Ravi."]
    monkeypatch.setattr(learn, "extract", fake_extract)
    assert asyncio.run(learn.learn("I study computer science and my brother is Ravi", "Noted, sir.")) == 2
    assert "He studies computer science." in memory.facts()


def test_short_commands_teach_nothing(monkeypatch):
    called = []

    async def fake_extract(said, reply):
        called.append(said)
        return ["x fact one"]
    monkeypatch.setattr(learn, "extract", fake_extract)
    assert asyncio.run(learn.learn("open safari", "Opened.")) == 0 and called == []


def test_learning_failure_is_silent(monkeypatch):
    async def boom(said, reply):
        raise RuntimeError("network down")
    monkeypatch.setattr(learn, "extract", boom)
    assert asyncio.run(learn.learn("I moved to Hyderabad last week", "Noted.")) == 0


def test_memory_graph_links_kinds_and_shared_words():
    memory.add("He studies computer science at university.")
    memory.add("He likes tea.")
    memory.add("He studies computer science and maths.")
    g = memory.graph()
    ids = {n["id"] for n in g["nodes"]}
    assert g["count"] == 3 and any(n["kind_node"] for n in g["nodes"])
    assert all(l["source"] in ids and l["target"] in ids for l in g["links"])
    shared = [l for l in g["links"] if l["why"] != "kind"]
    assert shared and shared[0]["why"] in ("computer", "science", "studies")


def test_memory_tab_is_wired_into_the_page():
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "jarvis" / "web"
    page = (web / "index.html").read_text()
    assert 'data-tab="memory"' in page and 'id="pane-memory"' in page and 'src="memory.js"' in page
    assert "JarvisMemory" in (web / "app.js").read_text()
    assert "getElementById(\"memcanvas\")" in (web / "memory.js").read_text() or "memcanvas" in (web / "memory.js").read_text()


def test_memory_graph_controls_are_in_the_page():
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "jarvis" / "web"
    page, js = (web / "index.html").read_text(), (web / "memory.js").read_text()
    assert 'id="memSearch"' in page and 'id="memLegend"' in page and 'id="memInfo"' in page
    for needle in ("wheel", "neighbourhood", "/api/memory-graph", "JarvisMemory"):
        assert needle in js, needle


def test_prompt_guards_dates_greetings_and_corrections():
    text = B.SYSTEM_PROMPT
    assert "is not the event" in text and "Right now it is" in text          # dates of events, not arrival
    assert "never mention a past session" in text.lower() or "Never mention a past session" in text
    assert "name the exact mistake" in text                                 # corrections name the mistake


def test_restart_brings_the_saved_chat_back_to_the_screen_and_the_model(tmp_path, monkeypatch):
    from jarvis.core import hub as H
    monkeypatch.setattr(conversation, "FILE", tmp_path / "conversation.json")
    conversation.save([("what time is it", "It is 2 pm, sir."), ("and tomorrow?", "Tuesday, sir.")])
    monkeypatch.setattr(H, "transcript", [])
    h = B.BrainHost(restore=True)
    assert len(h._turns) == 2 and h._turns[-1] == ("and tomorrow?", "Tuesday, sir.")
    texts = [t["text"] for t in H.transcript]
    assert texts == ["what time is it", "It is 2 pm, sir.", "and tomorrow?", "Tuesday, sir."]
