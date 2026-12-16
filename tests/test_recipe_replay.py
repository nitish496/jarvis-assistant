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


def test_loading_a_skill_while_saving_does_not_hide_the_job_just_done():
    _run_in_turn("open_app", "set_volume")
    _run_in_turn("use_skill", "remember_fact")              # "save that as a recipe", with some bookkeeping
    assert registry.recorded_actions() == [("open_app", {}), ("set_volume", {})]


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
    monkeypatch.setattr(recipes, "BUILT_IN", tmp_path)
    skill = "# research: look into a question properly\n1. make_plan\n"
    (tmp_path / "research.md").write_text(skill)
    slug = recipes.save("Research", "Open my research apps.", ["open Notes", "open Safari"])
    assert slug != "research" and (tmp_path / "research.md").read_text() == skill
    assert recipes.save("Research", "Open my research apps.", ["open Notes"]) == slug       # same recipe, updated
    assert recipes.save("My study set", "d", ["open Notes"]) == "my-study-set"
    assert recipes.save("My study set", "d", ["open Calendar"]) == "my-study-set"            # resaving keeps its name


def test_an_old_calls_file_with_blind_steps_is_left_to_the_model(tmp_path, monkeypatch):
    """Recipes saved before the replay check: their calls are checked before they run."""
    import jarvis.tools  # noqa: F401
    from jarvis.brain import Brain
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Post my status", "d", ["open notes", "type the status"])
    (tmp_path / f"{slug}.calls.json").write_text(
        '[{"tool":"open_app","input":{"name":"Notes"}},{"tool":"type_text","input":{"text":"hi"}}]')
    ran, chats = [], []

    async def fake_execute(name, inp=None):
        ran.append(name)
        return True, "ok"

    async def chat(text):
        chats.append(text)
    monkeypatch.setattr(registry, "execute", fake_execute)
    b = Brain(speak=lambda s: None)
    b._chat = chat
    assert asyncio.run(b._fast_path("post my status")) is False      # not replayed: the model follows the steps
    assert ran == [] and chats == []


def test_long_names_that_share_their_start_do_not_overwrite_each_other(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    a = "open my study set for the physics exam on monday morning"
    b = "open my study set for the physics exam on friday evening"
    sa, sb = recipes.save(a, "d", ["open notes"]), recipes.save(b, "d", ["open calendar"])
    assert sa != sb
    assert recipes.save(a, "d", ["open notes again"]) == sa          # the same recipe keeps its slug
    assert "Name: " + a in (tmp_path / f"{sa}.md").read_text() and "Name: " + b in (tmp_path / f"{sb}.md").read_text()


def test_recipes_are_kept_in_the_data_folder_not_the_app(tmp_path, monkeypatch):
    from jarvis import config, skills
    assert recipes.DIR.parent == config.DATA_DIR and recipes.DIR != recipes.BUILT_IN
    built = tmp_path / "skills"
    built.mkdir()
    (built / "research.md").write_text("# research: look into a question\n1. read\n")
    (built / "old-one.md").write_text("# old-one: saved\nName: Old one\n\nSteps:\n1. open notes\n")
    (built / "old-one.calls.json").write_text('[{"tool":"open_app","input":{"name":"Notes"}}]')
    monkeypatch.setattr(recipes, "BUILT_IN", built)
    monkeypatch.setattr(recipes, "DIR", tmp_path / "data" / "recipes")
    monkeypatch.setattr(skills, "DIR", built)
    assert recipes.move_old() == 1
    assert sorted(p.name for p in built.iterdir()) == ["research.md"]
    assert (recipes.DIR / "old-one.calls.json").exists()
    slug = recipes.save("Morning set", "d", ["open notes"])
    assert not (built / f"{slug}.md").exists() and (recipes.DIR / f"{slug}.md").exists()
    assert {"research", "old-one", slug} <= set(skills.all_skills())


def test_an_old_copy_never_hides_the_recipe_already_in_the_data_folder(tmp_path, monkeypatch):
    """Both folders hold the same recipe (an older version ran after a newer one): the newer copy is kept and the app
    folder is left with built-in skills only, so the skills list does not show the stale steps."""
    import os
    from jarvis import skills
    built, data = tmp_path / "skills", tmp_path / "data" / "recipes"
    built.mkdir()
    data.mkdir(parents=True)
    (data / "tea.md").write_text("# tea: make tea\nName: Tea\n\nSteps:\n1. new steps\n")
    (built / "tea.md").write_text("# tea: make tea\nName: Tea\n\nSteps:\n1. old steps\n")
    os.utime(built / "tea.md", (1, 1))                    # the app folder copy is the old one
    monkeypatch.setattr(recipes, "BUILT_IN", built)
    monkeypatch.setattr(recipes, "DIR", data)
    monkeypatch.setattr(skills, "DIR", built)
    recipes.move_old()
    assert not (built / "tea.md").exists()
    assert "new steps" in skills.all_skills()["tea"][1]


def test_recipes_saved_by_the_old_version_move_and_still_replay(tmp_path, monkeypatch):
    """The old save() wrote no 'Name:' line: those recipes are moved all the same (with their actions and count),
    still found by name, and saving the same name again replaces them instead of making a copy."""
    from jarvis import skills
    built, data = tmp_path / "skills", tmp_path / "data" / "recipes"
    built.mkdir()
    (built / "research.md").write_text("# research: look into a question\n\n1. read\n")
    (built / "my-own.md").write_text("# my-own: a skill he wrote\n\n1. do it\n")
    (built / "open-my-work-apps.md").write_text(
        "# open-my-work-apps: opens work apps\n\nSteps (do them in order; check the screen after each one):\n1. open Notes\n")
    (built / "open-my-work-apps.calls.json").write_text('[{"tool":"open_app","input":{"name":"Notes"}}]')
    (built / "open-my-work-apps.count").write_text("4")
    (built / "tidy-up.md").write_text(
        "# tidy-up: saved from a routine\n\nSteps (do them in order; check the screen after each one):\n1. close apps\n")
    monkeypatch.setattr(recipes, "BUILT_IN", built)
    monkeypatch.setattr(recipes, "DIR", data)
    monkeypatch.setattr(skills, "DIR", built)
    assert recipes.move_old() == 2
    assert sorted(p.name for p in built.iterdir()) == ["my-own.md", "research.md"]
    assert recipes.find_by_name("open my work apps") == "open-my-work-apps"
    assert recipes.calls_for("open-my-work-apps") and recipes.times_run("open-my-work-apps") == 4
    assert recipes.save("Open my work apps", "d", ["open Notes", "open Mail"]) == "open-my-work-apps"
    assert recipes.save("research", "d", ["read a lot"]) == "research-recipe"     # a built-in keeps its name


def test_a_look_up_in_the_save_turn_does_not_hide_the_job_before_it():
    """'Save that': the model may first read something (list_tasks, recall) before saving; the job is still the one before."""
    _run_in_turn("open_app", "set_volume")
    _run_in_turn("list_tasks")                                # the save turn: one read, then save_recipe
    assert registry.recorded_actions() == [("open_app", {}), ("set_volume", {})]


def test_a_step_with_a_date_is_never_replayed_blind():
    """'Remind me to call mom tomorrow' saved with due=2026-12-16: replayed a week later it would be in the past."""
    import jarvis.tools  # noqa: F401
    from jarvis.tools.recipe_tools import replayable
    plain = [("add_reminder", {"text": "call mom"})]
    assert replayable(plain) == plain
    assert replayable([("add_reminder", {"text": "call mom", "due": "2026-12-16 09:00"})]) == []
    assert replayable([("add_reminder", {"text": "call mom", "due": "16/12/2026"})]) == []


def test_a_damaged_recipe_file_does_not_stop_jarvis(tmp_path, monkeypatch):
    """Bytes that are not text (a half-written file, another program's file) are skipped, not a crash."""
    old, new = tmp_path / "skills", tmp_path / "recipes"
    old.mkdir()
    new.mkdir()
    monkeypatch.setattr(recipes, "BUILT_IN", old)
    monkeypatch.setattr(recipes, "DIR", new)
    (old / "junk.md").write_bytes(b"\xff\xfe\x00bad")
    (new / "broken.md").write_bytes(b"\xff\xfe\x00bad")
    (new / "broken.calls.json").write_text("[]")
    assert recipes.move_old() == 0
    assert (old / "junk.md").exists()
    assert recipes.find_by_name("tea time") is None
    assert recipes._name_of("broken") == recipes.DAMAGED
    assert recipes._free_slug("broken") == "broken-2"   # a new recipe of that name must not overwrite it


def test_the_skills_list_skips_a_damaged_file(tmp_path, monkeypatch):
    from jarvis import skills
    monkeypatch.setattr(skills, "DIR", tmp_path / "skills")
    monkeypatch.setattr(recipes, "DIR", tmp_path / "recipes")
    (tmp_path / "skills").mkdir()
    (tmp_path / "recipes").mkdir()
    (tmp_path / "skills" / "good.md").write_text("# good: works\n")
    (tmp_path / "recipes" / "bad.md").write_bytes(b"\xff\xfe\x00")
    assert set(skills.all_skills()) == {"good"}


def test_a_damaged_recipe_with_saved_actions_keeps_its_slug(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "BUILT_IN", tmp_path / "skills")
    monkeypatch.setattr(recipes, "DIR", tmp_path / "recipes")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "tea.md").write_bytes(b"\xff\xfe\x00bad")
    (tmp_path / "skills" / "tea.calls.json").write_text("[]")
    assert recipes._is_recipe(tmp_path / "skills" / "tea.md")


def test_new_steps_start_the_count_over_but_the_same_steps_keep_it(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Morning set", "d", ["open Notes"])
    recipes.bump(slug), recipes.bump(slug)
    recipes.save("Morning set", "d", ["open Notes"])
    assert recipes.times_run(slug) == 2
    recipes.save("Morning set", "d", ["open Notes", "open Mail"])
    assert recipes.times_run(slug) == 0


def test_the_replay_check_runs_off_the_event_loop(tmp_path, monkeypatch):
    import threading
    from jarvis.tools import recipe_tools
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    where = []
    monkeypatch.setattr(recipe_tools, "replayable", lambda calls: where.append(threading.current_thread()) or [])
    monkeypatch.setattr(registry, "recorded_actions", lambda: [])
    asyncio.run(recipe_tools.save_recipe("Tea", "make tea", ["boil water"]))
    assert where and where[0] is not threading.main_thread()


def test_a_damaged_steps_file_is_not_replayed(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    for bad in ('[{"tool": "open_app", "input": {"name": "Safari"}}, "junk"]',
                '[{"tool": "open_app", "input": "Safari"}]', '[{"input": {}}]', '{"tool": "x"}'):
        (tmp_path / "x.calls.json").write_text(bad)
        assert recipes.calls_for("x") is None, bad
    (tmp_path / "x.calls.json").write_text('[{"tool": "open_app", "input": {"name": "Safari"}}]')
    assert recipes.calls_for("x") == [{"tool": "open_app", "input": {"name": "Safari"}}]


def test_a_request_that_fails_early_does_not_look_part_answered():
    from jarvis.brain import Brain
    b = Brain(speak=lambda s: None)
    b._said, b._parts = "the last answer", ["the last answer"]

    async def boom(text):
        raise RuntimeError("failed before any answer")
    b._fast_path = boom
    try:
        asyncio.run(b.handle("good morning", "voice"))
    except RuntimeError:
        pass
    assert b._said == "" and b._parts == []


def test_tools_that_answer_with_information_are_never_replayed_blind():
    """A replay only says "Done, sir.", so a recipe of "how much have I spent?" must go to the model to read out."""
    from jarvis.tools.recipe_tools import READS, replayable
    for name in ("usage_report", "browser_page", "calendar_events", "plan_my_day", "week_recap", "whats_coming",
                 "pick_idea", "good_night", "script_length", "browser_controls"):
        assert READS.search(name), name
    assert replayable([("usage_report", {})]) == []


def test_a_recipe_that_fails_part_way_is_finished_by_the_main_model(tmp_path, monkeypatch):
    from jarvis.brain import Brain
    from jarvis.core import hub
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Study setup", "d", ["open a", "open b"])
    recipes.save_calls(slug, [("open_app", {"name": "A"}), ("open_app", {"name": "B"})])

    async def failing(name, inp=None):
        return (inp or {}).get("name") == "A", "x"
    monkeypatch.setattr(registry, "execute", failing)
    monkeypatch.setattr(hub, "activity", lambda *a, **k: None)
    b = Brain(speak=lambda s: None)
    b._easy = True                                  # a short recipe name looks like an easy request
    seen = []

    async def chat(text):
        seen.append(b._easy)
    b._chat = chat
    assert asyncio.run(b._fast_path("study setup")) is True
    assert seen == [False]
