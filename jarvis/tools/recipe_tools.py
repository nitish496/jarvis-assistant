"""Save a job that worked as a recipe, and say the steps the first times."""
from __future__ import annotations

import re

from jarvis import recipes
from jarvis.tools.registry import Tool, register, schema

S = {"type": "string"}


# Steps that depend on what is on the screen at the time, or that hand work to another model, cannot be replayed
# blind: the recipe says "check the screen after each one". Neither can steps that need the user's OK.
SCREEN_OR_MODEL = {"click_on_screen", "type_text", "type_into_box", "press_keys", "click_menu", "point_at",
                   "browser_click", "browser_type", "phone_type", "phone_key", "ask_claude_app", "run_steps", "delegate"}


# Steps whose result is something to tell the user (mail, news, a file, the screen). A replay only says "Done",
# so a recipe with one of these is left to the model, which reads the result out.
READS = re.compile(r"^(check_|read_|list_|search_|find_|get_|look_|phone_look|phone_status|view_|recall$|news$|weather$|"
                   r"now_playing$|current_page$|system_stats$|daily_briefing$|mail_attention$|claude_task_status$|"
                   r"what_can_you_do$|study_plan$|make_plan$|phone_ask$|usage_report$|browser_page$|browser_controls$|"
                   r"calendar_events$|plan_my_day$|script_length$|week_recap$|whats_coming$|pick_idea$|good_night$)"
                   r"|_unread$")


def replayable(calls: list) -> list:
    """The calls to replay without the model, or none at all when any step must not be done blind (half a recipe
    replayed and then 'Done' would be worse than letting the model follow the written steps). A step with a date
    in it is one: 'tomorrow' was worked out on the day it was saved, and replayed a week later it is in the past."""
    import json
    from jarvis.learned import DATED
    from jarvis.tools import registry
    for name, inp in calls:
        t = registry.REGISTRY.get(name)
        if (t is None or name in SCREEN_OR_MODEL or READS.search(name) or name in registry.ALWAYS_ASK
                or t.must_ask(dict(inp))
                or DATED.search(json.dumps(inp, ensure_ascii=False, default=str))):   # "tomorrow", worked out that day
            return []
    return list(calls)


async def save_recipe(name: str, description: str, steps: list[str]) -> str:
    try:
        slug = recipes.save(name, description, steps)
        from jarvis.tools import registry
        import asyncio                       # must_ask can read files or run a check: not on the event loop
        recipes.save_calls(slug, await asyncio.to_thread(replayable, registry.recorded_actions()))  # exact actions, for replay
    except ValueError:
        from jarvis.tools.registry import ToolError
        raise ToolError("I need the actual steps, in words, to save a recipe.")
    return f"Saved as {slug}. Next time I will already know the way."


register(Tool("save_recipe", "Remember a multi-step job that just worked, as a recipe for next time. Call it only when he "
              "says yes to 'remember this for next time', or asks you to. steps: the short actions in order.",
              schema({"name": S, "description": S, "steps": {"type": "array", "items": S}}, ["name", "description", "steps"]),
              "System", 2, save_recipe, lambda i: f"Saving recipe {i.get('name', '')}"))


async def _save_routine(name: str = "") -> str:
    from jarvis import routines
    steps = routines.last_offered()
    if not steps:
        return "There is no routine I offered recently, sir."
    slug = recipes.save(name or " then ".join(s.replace("_", " ") for s in steps),
                        "Saved from a routine I noticed you repeat.", list(steps))
    recipes.save_calls(slug, [])                     # new steps: never replay actions saved under this name before
    return f"Saved as {slug}. I will know that routine next time."


register(Tool("save_routine", "Save the routine Jarvis offered most recently (the one he said yes to) as a recipe. "
              "Call it only after he says yes to 'save that as a routine'.",
              schema({"name": S}, []), "System", 2, _save_routine, lambda i: "Saving the routine"))
