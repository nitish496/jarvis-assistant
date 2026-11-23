"""Background agents: a job runs a goal to the end, on its own, while you keep talking to Jarvis.

start(goal) records a job and runs it as a silent sub-agent under the job gate (budgets, kill switch, approvals).
When a risky step is reached, the job waits here until you answer on the dashboard or by voice, then carries on.
When it finishes, Jarvis says so and the report is kept in the job log.
"""
from __future__ import annotations

import asyncio
import time

from jarvis import jobs
from jarvis.core import hub

APPROVAL_SECONDS = 900          # a waiting approval is refused after this long
_tasks: dict[str, asyncio.Task] = {}
NOTE = ("\n\nYou are a background agent working on one job for the user. Work on it with tools, step by step, "
        "without asking questions. When the job is done, reply with a short report of what you did and what you "
        "found, in plain sentences. If a step is refused, go around it or say what you could not do.")


def _spawn_brain():
    if hub.spawn_agent is None:
        raise RuntimeError("Background agents are not available right now.")
    return hub.spawn_agent(NOTE)


async def await_approval(job_id: str, tool: str, args: dict, summary: str) -> bool:
    """Called by the tool gate when a job reaches a risky step. Returns True if the user allowed it."""
    aid = jobs.request_approval(job_id, tool, args, summary)
    hub.activity(f"A job needs your OK: {summary}", "ask")
    hub.emit("job_approval", job=job_id, approval=aid, tool=tool, summary=summary)
    hub.say("jarvis", "Sir, one of my jobs needs your OK before it goes on.")
    hub.emit("announce", text="Sir, one of my jobs needs your OK before it goes on.")
    deadline = time.time() + APPROVAL_SECONDS
    while time.time() < deadline:
        j = jobs.get_job(job_id)
        if j is None or j["status"] in jobs.FINISHED:
            return False                                 # stopped while waiting
        a = next((x for x in j["approvals"] if x["id"] == aid), None)
        if a and a["state"] != "pending":
            return a["state"] == "allowed"
        await asyncio.sleep(0.5)
    jobs.answer_approval(job_id, aid, False)
    return False


async def _run(job_id: str, goal: str) -> None:
    max_s = (jobs.get_job(job_id) or {}).get("max_seconds", jobs.DEFAULT_MAX_SECONDS)
    b = _spawn_brain()
    token = jobs.set_current(job_id)
    try:
        await asyncio.wait_for(b._chat(goal), max_s + 30)
        report = " ".join(p.strip() for p in b._parts if p.strip())
        j = jobs.get_job(job_id)
        if j and j["status"] == jobs.RUNNING:
            jobs.finish(job_id, jobs.DONE, "Report: " + (report or "(no report)")[:1500])
            _announce(f"Sir, a job is finished: {goal[:80]}.")
    except asyncio.TimeoutError:
        jobs.finish(job_id, jobs.FAILED, "Stopped: ran out of time.")
        _announce(f"Sir, a job ran out of time: {goal[:80]}.")
    except asyncio.CancelledError:
        jobs.finish(job_id, jobs.STOPPED, "Stopped.")
        raise
    except Exception as e:  # noqa: BLE001
        jobs.finish(job_id, jobs.FAILED, f"Failed: {type(e).__name__}: {str(e)[:160]}")
        _announce(f"Sir, a job failed: {goal[:80]}.")
    finally:
        jobs.reset_current(token)
        _tasks.pop(job_id, None)


def _announce(text: str) -> None:
    hub.say("jarvis", text)
    hub.emit("announce", text=text)


def start(goal: str, max_steps: int = jobs.DEFAULT_MAX_STEPS, max_seconds: int = jobs.DEFAULT_MAX_SECONDS) -> dict:
    """Record a job and start it. Returns the job. Must be called on the hub's event loop."""
    if jobs.is_stopped():
        raise RuntimeError("Everything is stopped. Say 'resume everything' first.")
    job = jobs.create(goal, max_steps=max_steps, max_seconds=max_seconds)
    task = asyncio.get_running_loop().create_task(_run(job["id"], goal))
    _tasks[job["id"]] = task
    return job


def stop(job_id: str) -> bool:
    ok = jobs.stop_one(job_id)
    task = _tasks.pop(job_id, None)
    if task is not None and not task.done():
        task.cancel()
    return ok
