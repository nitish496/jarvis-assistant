import asyncio

import pytest

from jarvis.tools import ideas


@pytest.fixture(autouse=True)
def _file(tmp_path, monkeypatch):
    monkeypatch.setattr(ideas, "FILE", tmp_path / "i.json")


def run(c):
    return asyncio.run(c)


def test_save_list_pick_and_done_flow():
    assert "Saved. 1 idea waiting" in run(ideas.save_idea("The bridge that sang"))
    assert "Saved. 2 ideas waiting" in run(ideas.save_idea("అమ్మ కథ: ఒక రాజు"))
    out = run(ideas.list_ideas())
    assert out.index("అమ్మ కథ") < out.index("bridge")           # newest first
    assert "Oldest idea waiting: The bridge that sang" in run(ideas.pick_idea())
    assert "Marked done: The bridge that sang" in run(ideas.idea_done("bridge sang"))
    assert "Oldest idea waiting: అమ్మ కథ" in run(ideas.pick_idea())


def test_same_idea_is_not_stored_twice_even_with_other_case_or_punctuation():
    run(ideas.save_idea("Poison king story"))
    assert "already have" in run(ideas.save_idea("poison KING story!"))
    assert len(ideas.waiting()) == 1


def test_empty_box_and_bad_input():
    assert "No ideas waiting" in run(ideas.list_ideas()) and "No ideas waiting" in run(ideas.pick_idea())
    with pytest.raises(Exception):
        run(ideas.save_idea("   "))
    with pytest.raises(Exception):
        run(ideas.idea_done("nothing like it"))


def test_offline_brain_is_offered_the_idea_tools():
    from jarvis import tools  # noqa: F401
    from jarvis.ollama_brain import pick_tools
    from jarvis.tools import registry
    all_tools = [{"name": t.name, "description": t.description} for t in registry.REGISTRY.values()]
    assert "save_idea" in [t["name"] for t in pick_tools("save this idea for a video", all_tools)]
    assert "pick_idea" in [t["name"] for t in pick_tools("what should i make next, pick an idea", all_tools)]


def test_card_line_and_morning_rows():
    assert ideas.card_line() is None
    run(ideas.save_idea("The bridge that sang"))
    assert ideas.card_line() == "The bridge that sang"
    run(ideas.save_idea("Poison king"))
    assert ideas.card_line() == "The bridge that sang (+1 more)"
    from jarvis import brain
    rows = brain.briefing_rows("## Open tasks\n(not available)\n")
    assert {"label": "MAKE NEXT", "value": "The bridge that sang (+1 more)"} in rows


def test_a_full_idea_box_drops_made_ideas_not_waiting_ones():
    from jarvis.tools import ideas as box
    first = box.add("The very first idea, still waiting")
    for i in range(box.MAX):
        box.add(f"idea number {i}")
        box.mark_used(f"idea number {i}")
    box.add("one more")
    left = box._load()
    assert len(left) <= box.MAX
    assert box.waiting()[0]["id"] == first["id"]
