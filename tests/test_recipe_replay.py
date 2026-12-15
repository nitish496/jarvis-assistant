"""A recipe that worked is replayed directly, with no model call; a failed step hands over to the model."""
import asyncio

from jarvis import recipes
from jarvis.tools import registry


def test_recipe_saves_and_finds_its_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Open my study set", "Open the study apps.", ["open Notes", "open Calendar"])
    recipes.save_calls(slug, [("open_app", {"name": "Notes"}), ("open_app", {"name": "Calendar"})])
    assert recipes.find_by_name("Open my study set please") == slug
    assert recipes.find_by_name("open my study set") == slug
    assert recipes.find_by_name("something else") is None
    assert recipes.calls_for(slug)[0] == {"tool": "open_app", "input": {"name": "Notes"}}


def test_replay_runs_every_call_then_no_model(tmp_path, monkeypatch):
    from jarvis.brain import Brain
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Two apps", "d", ["open a", "open b"])
    recipes.save_calls(slug, [("open_app", {"name": "A"}), ("open_app", {"name": "B"})])
    ran, said = [], []

    async def fake_execute(name, inp=None):
        ran.append((name, inp))
        return True, "ok"
    monkeypatch.setattr(registry, "execute", fake_execute)
    b = Brain(speak=lambda s: None)
    b._reply_short = lambda text: asyncio.sleep(0, said.append(text))
    ok = asyncio.run(b._replay(slug, recipes.calls_for(slug)))
    assert ok and ran == [("open_app", {"name": "A"}), ("open_app", {"name": "B"})]
    assert recipes.times_run(slug) == 1 and said == ["Done, sir."]


def test_failed_step_gives_the_request_to_the_model(tmp_path, monkeypatch):
    from jarvis.brain import Brain
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Broken", "d", ["open a"])
    recipes.save_calls(slug, [("open_app", {"name": "A"}), ("open_app", {"name": "B"})])

    async def failing(name, inp=None):
        return (inp or {}).get("name") == "A", "x"
    monkeypatch.setattr(registry, "execute", failing)
    b = Brain(speak=lambda s: None)
    finished, note = asyncio.run(b._replay(slug, recipes.calls_for(slug)))
    assert finished is False
    # the model is told what already ran, so it does not open A a second time
    assert '"A"' in note and "Do not repeat" in note


def test_first_step_failing_hands_over_with_no_note(tmp_path, monkeypatch):
    from jarvis.brain import Brain
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Broken2", "d", ["open a"])
    recipes.save_calls(slug, [("open_app", {"name": "A"})])

    async def failing(name, inp=None):
        return False, "x"
    monkeypatch.setattr(registry, "execute", failing)
    b = Brain(speak=lambda s: None)
    assert asyncio.run(b._replay(slug, recipes.calls_for(slug))) == (False, "")


def test_resaving_with_no_actions_drops_old_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Again", "d", ["open app"])
    recipes.save_calls(slug, [("open_app", {"name": "A"})])
    recipes.save_calls(slug, [])
    assert not recipes.calls_for(slug)


def test_easy_requests_use_the_fast_model_hard_ones_the_main_one():
    from jarvis import config
    from jarvis.brain import Brain
    assert Brain.is_easy("open calculator")
    assert Brain.is_easy("how are you")
    assert not Brain.is_easy("open notes and type a plan for my week")
    assert not Brain.is_easy("explain why the sky is blue to me in detail please")
    b = Brain(speak=lambda s: None)
    b._easy = True
    assert b._model_for() == config.FAST_MODEL
    b._easy = False
    assert b._model_for() == config.MODEL


def test_empty_recipe_file_does_not_break_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    (tmp_path / "foo.md").write_text("", encoding="utf-8")
    (tmp_path / "foo.calls.json").write_text('[{"tool":"open_app","input":{}}]', encoding="utf-8")
    assert recipes.find_by_name("anything at all") is None
    assert recipes.find_by_name("foo please") == "foo"


def test_screen_steps_or_steps_needing_an_ok_are_never_replayed_blind():
    import jarvis.tools  # noqa: F401
    from jarvis.tools.recipe_tools import replayable
    assert replayable([("open_app", {"name": "Notes"})]) == [("open_app", {"name": "Notes"})]
    assert replayable([("open_app", {"name": "Notes"}), ("type_text", {"text": "plan"})]) == []
    assert replayable([("open_app", {"name": "Mail"}), ("send_mail", {"to": "a@b.c"})]) == []


def test_long_recipe_names_still_match(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    name = "open my study set with notes calendar and music"
    slug = recipes.save(name, "d", ["open notes"])
    recipes.save_calls(slug, [("open_app", {"name": "Notes"})])
    assert recipes.find_by_name(name) == slug and recipes.find_by_name("Please " + name) == slug


def test_steps_that_read_something_out_are_left_to_the_model():
    import jarvis.tools  # noqa: F401
    from jarvis.tools.recipe_tools import replayable
    assert replayable([("open_app", {"name": "Mail"}), ("check_mail", {})]) == []
    assert replayable([("open_app", {"name": "Mail"})]) == [("open_app", {"name": "Mail"})]


def _run_in_turn(*names):
    """Run tool calls as one request does: a new turn, then the calls, all in the request's own context."""
    async def go():
        registry.new_turn()
        for n in names:
            registry._record(n, {})
    asyncio.run(go())


def test_a_job_longer_than_the_record_saves_no_calls():
    _run_in_turn(*["open_app"] * (registry.RECENT_MAX + 5))
    assert registry.recorded_actions() == []
    _run_in_turn()                                            # "save that as a recipe" said next
    assert registry.recorded_actions() == []


def test_save_that_never_reaches_back_past_a_turn_with_no_actions():
    _run_in_turn("open_app")
    _run_in_turn()                                            # a plain question
    _run_in_turn()                                            # "save that"
    assert registry.recorded_actions() == []
    _run_in_turn("open_app")
    _run_in_turn()
    assert registry.recorded_actions() == [("open_app", {})]


def test_background_jobs_and_old_tasks_are_not_recorded():
    async def go():
        registry.new_turn()
        registry._record("open_app", {})
        late = asyncio.create_task(asyncio.sleep(0))          # a task the first request left running
        await late
        registry.new_turn()                                   # the next request starts
    asyncio.run(go())
    registry._record("play_song", {})                         # outside any request: a background job
    assert registry.RECENT_OK == []


def test_a_background_job_started_in_a_request_is_not_recorded():
    """'Start a job to ...' inside a request: the job inherits the request's context, but its steps are its own,
    so 'save that as a recipe' must not replay them."""
    from jarvis import jobs

    async def go():
        registry.new_turn()
        registry._record("open_app", {"name": "Notes"})

        async def job_step():
            token = jobs.set_current("job1")
            try:
                registry._record("send_draft", {})
            finally:
                jobs.reset_current(token)
        await asyncio.create_task(job_step())
    asyncio.run(go())
    assert registry.recorded_actions() == [("open_app", {"name": "Notes"})]


def test_a_recipe_never_overwrites_a_built_in_skill(tmp_path, monkeypatch):
    """A recipe called 'Research' is saved beside the research skill, not over it; saving it again updates the recipe."""
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    skill = "# research: look into a question properly\n1. make_plan\n"
    (tmp_path / "research.md").write_text(skill)
    slug = recipes.save("Research", "Open my research apps.", ["open Notes", "open Safari"])
    assert slug != "research" and (tmp_path / "research.md").read_text() == skill
    assert recipes.save("Research", "Open my research apps.", ["open Notes"]) == slug       # same recipe, updated
    assert recipes.save("My study set", "d", ["open Notes"]) == "my-study-set"
    assert recipes.save("My study set", "d", ["open Calendar"]) == "my-study-set"            # resaving keeps its name
