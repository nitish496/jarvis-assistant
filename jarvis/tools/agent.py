"""Planning and sub-agents: how Jarvis takes on a big job.

make_plan writes the plan where the user can see it. delegate starts one or more silent
sub-agents (each a fresh brain with the same tools) that work at the same time and report back.
"""
from __future__ import annotations

import asyncio
import time

from jarvis.core import hub
from jarvis.tools.registry import Tool, ToolError, register, schema

MAX_AGENTS = 4
AGENT_SECONDS = 150.0
NOTE = """

You are now working as a sub-agent for the main assistant, not talking to the user. Nothing you write is spoken.
Do the job you are given completely, using tools as needed, then reply with a compact written report: the
findings or the result first, facts and figures exact, sources named in a few words, and anything you could not
do. No greeting, no "sir", no persona. Plain text, as long as the job needs and no longer."""


async def make_plan(goal: str, steps: list) -> str:
    steps = [str(s).strip() for s in (steps or []) if str(s).strip()][:12]
    if not steps:
        raise ToolError("A plan needs steps.")
    hub.activity(f"Plan: {goal}", "info")
    for n, s in enumerate(steps, 1):
        hub.activity(f"  {n}. {s}", "info")
    hub.emit("plan", goal=goal, steps=steps)
    return "Plan shown to the user. Now carry it out step by step. Do not read the plan aloud."


async def _one(n: int, job: str) -> str:
    if hub.spawn_agent is None:
        raise ToolError("Sub-agents are not available right now.")
    b = hub.spawn_agent(NOTE)
    t = time.time()
    hub.activity(f"Sub-agent {n} started: {job[:70]}", "info")
    try:
        await asyncio.wait_for(b._chat(job), AGENT_SECONDS)
        said = " ".join(p.strip() for p in b._parts if p.strip())
        out = f"(failed: {said[:120]})" if getattr(b, "failed", False) else (said or "(no report)")
        if getattr(b, "out_of_steps", False) and not getattr(b, "failed", False):    # what it has is only part of the job
            out = "(unfinished: it ran out of steps) " + out
    except asyncio.TimeoutError:
        out = "(ran out of time) " + " ".join(p.strip() for p in b._parts if p.strip())
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        out = f"(failed: {type(e).__name__}: {str(e)[:120]})"
    hub.activity(f"Sub-agent {n} finished in {time.time() - t:.0f}s", "info")
    return out[:3500]


async def delegate(jobs: list) -> str:
    jobs = [str(j).strip() for j in (jobs or []) if str(j).strip()]
    if not jobs:
        raise ToolError("Give at least one job.")
    if len(jobs) > MAX_AGENTS:
        raise ToolError(f"At most {MAX_AGENTS} sub-agents at once. Group the jobs.")
    reports = await asyncio.gather(*(_one(n, j) for n, j in enumerate(jobs, 1)))
    return "\n\n".join(f"REPORT {n} ({j[:60]}):\n{r}" for n, (j, r) in enumerate(zip(jobs, reports), 1))


_timers: set = set()


async def set_timer(minutes: float, message: str = "") -> str:
    secs = max(5.0, min(24 * 3600.0, float(minutes) * 60))
    shown = secs / 60
    say = message.strip() or "Your timer is up."

    async def ring() -> None:
        await asyncio.sleep(secs)
        hub.activity(f"Timer: {say}", "ask")
        line = say if say.lower().startswith("sir") else f"Sir, {say[0].lower() + say[1:]}"
        hub.say("jarvis", line)
        hub.emit("announce", text=line)

    task = asyncio.ensure_future(ring())
    _timers.add(task)
    task.add_done_callback(_timers.discard)
    return f"Timer set for {shown:g} minutes."


A = {"type": "array", "items": {"type": "string"}}
register(Tool("make_plan", "Before a big job (more than about three steps): write the plan. The user sees it on "
              "the dashboard. Then carry it out.", schema({"goal": {"type": "string"}, "steps": A}, ["goal", "steps"]),
              "System", 1, make_plan, lambda i: f"Planned: {i.get('goal', '')[:70]}"))
register(Tool("delegate", "Hand 1 to 4 self-contained jobs to sub-agents that work at the same time with your "
              "tools and report back in writing. Each job must be a complete brief: what to do or find, and "
              "what to report. Use for research on several things, reading several pages or files, comparing "
              "options, long drafts, or checking work.", schema({"jobs": A}, ["jobs"]), "System", 1, delegate,
              lambda i: f"Handed {len(i.get('jobs') or [])} job(s) to sub-agents"))
register(Tool("set_timer", "Start a timer. When it ends Jarvis says the message aloud.",
              schema({"minutes": {"type": "number"}, "message": {"type": "string"}}, ["minutes"]), "System", 1,
              set_timer, lambda i: f"Timer for {i.get('minutes', '')} minutes"))
