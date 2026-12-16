"""The structured memory: old files convert, repeats merge, a new fact on the same subject replaces the old."""
import json
import time

import pytest

from jarvis import config, memory


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_FILE", tmp_path / "memory.json")
    memory._focus = ""
    return tmp_path / "memory.json"


def test_old_list_file_is_converted_and_backed_up(mem):
    mem.write_text(json.dumps(["His name is Alex.", "He likes tea."]))
    assert memory.facts() == ["His name is Alex.", "He likes tea."] or set(memory.facts()) == {"His name is Alex.", "He likes tea."}
    assert json.loads(mem.read_text())["version"] == 2
    assert mem.with_name("memory.json.v1.bak").exists()
    kinds = {n["text"]: n["kind"] for n in memory._load()}
    assert kinds["His name is Alex."] == "identity" and kinds["He likes tea."] == "preference"


def test_same_thing_twice_is_one_note(mem):
    assert memory.add("He likes tea.") is True
    assert memory.add("he likes tea") is False
    assert len(memory._load()) == 1


def test_newer_fact_on_same_subject_replaces_and_keeps_history(mem):
    memory.add("He lives in Mumbai.")
    assert memory.add("He lives in Pune.") is True
    notes = memory._load()
    assert [n["text"] for n in notes] == ["He lives in Pune."]
    assert notes[0]["history"][0]["text"] == "He lives in Mumbai."


def test_pinned_note_is_never_replaced(mem):
    memory.add("He lives in Mumbai.")
    memory.pin("Mumbai")
    memory.add("He lives in Pune.")
    assert "He lives in Mumbai." in [n["text"] for n in memory._load()]


def test_context_picks_what_matters_now(mem):
    memory.add("He is a university student.")
    memory.add("His Mail app has two accounts: Google and iCloud.")
    memory.add("His mom is called Meera.")
    memory.add("He likes cricket.")
    got = memory.context("call my mom tonight")
    assert "His mom is called Meera." in got
    assert "He is a university student." in got                # identity is always there


def test_forget_and_prune(mem):
    memory.add("He likes tea.")
    memory.add("He is building a Jarvis app.")
    assert memory.forget("tea") == ["He likes tea."]
    notes = memory._load()
    notes[0]["last_used"] = notes[0]["updated"] = time.time() - 400 * 86400
    memory._write(notes)
    assert memory.prune() == 1 and memory.facts() == []


def test_forgetting_a_small_word_does_not_wipe_the_memory(mem):
    """'he' was found inside nearly every note ("He likes tea.", "the"), so one vague forget erased them all."""
    memory.add("He likes tea.")
    memory.add("His mom is called Meera.")
    memory.add("He is building a Jarvis app.")
    assert memory.forget("he") == [] and memory.forget("the") == [] and len(memory._load()) == 3
    assert memory.forget("app") == ["He is building a Jarvis app."]       # whole words still work
    assert memory.forget("mom") == ["His mom is called Meera."]
    assert memory.forget("te") == []                                      # not a word in any note
    assert memory.forget("Likes Tea") == ["He likes tea."]


def test_spacing_inside_a_note_never_stops_forget_or_pin(mem):
    """A note kept with a double space or a line break (an older file, a pasted note) is still found."""
    memory.add("His sister lives in Pune.")
    memory.add("He likes tea.")
    notes = memory._load()
    for n in notes:
        n["text"] = n["text"].replace("sister lives", "sister  lives").replace("likes tea", "likes\ntea")
    memory._write(notes)
    assert memory.pin("sister lives")
    assert memory.forget("likes tea") == ["He likes\ntea."]


def test_quotes_and_punctuation_around_what_to_forget_do_not_stop_it(mem):
    memory.add("He lives in Pune.")
    memory.add("His sister likes chess.")
    assert memory.forget("'he lives in Pune.'") == ["He lives in Pune."]
    assert memory.pin('"sister likes chess"')
    assert memory.forget("“chess!”") == ["His sister likes chess."]


def test_pinning_a_small_or_partial_word_pins_nothing(mem):
    memory.add("He likes the gym.")
    memory.add("He lives in Pune.")
    assert memory.pin("he") is False and memory.pin("the") is False and memory.pin("Pun") is False
    assert memory.pin("Pune") is True
    assert [n["text"] for n in memory._load() if n.get("pinned")] == ["He lives in Pune."]
