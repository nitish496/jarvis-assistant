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


async def job_plan(steps: list | None = None, done: int | None = None) -> str:
    from jarvis import jobs
    jid = jobs.current_job()
    if steps and not jobs.plan_of(jobs.get_job(jid) or {}):
        try:
            jobs.set_plan(jid, steps if isinstance(steps, list) else [])
        except ValueError as e:
            raise ToolError(str(e))
    if done is not None:
        jobs.mark_plan(jid, done)
    plan = jobs.plan_of(jobs.get_job(jid) or {})
    if not plan:
        raise ToolError("There is no plan yet: send the steps first.")
    now = next(((n, s) for n, s in enumerate(plan, 1) if s["state"] == "now"), None)
    return f"The plan has {len(plan)} steps. Now step {now[0]}: {now[1]['text']}" if now else \
        "All steps are finished. Now write the report."


async def background_jobs() -> str:
    from jarvis import jobtalk
    return jobtalk.overview()


A = {"type": "array", "items": {"type": "string"}}
register(Tool("job_plan", "The plan of this background job, which the user watches. First call: steps, 2 to 6 short plain "
              "steps. Later: done, how many steps are finished so far. The steps cannot be changed afterwards.",
              schema({"steps": A, "done": {"type": "integer"}}), "System", 1, job_plan,
              lambda i: "Planned the job" if i.get("steps") else "Ticked off a step", job_only=True))
register(Tool("background_jobs", "What his background jobs are doing now and what they found today. Use when he asks "
              "about a job he gave you to do in the background.", schema(), "System", 1, background_jobs,
              lambda i: "Checked the background jobs"))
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
