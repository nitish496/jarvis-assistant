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

ASK_LINE = "Sir, one of my jobs needs your OK before it goes on."
APPROVAL_SECONDS = 900          # a waiting approval is refused after this long
_tasks: dict[str, asyncio.Task] = {}
NOTE = ("\n\nYou are a background agent working on one job for the user. Work on it with tools, step by step, "
        "without asking questions. When the job is done, reply with a short report of what you did and what you "
        "found, in plain sentences. If a step is refused, go around it or say what you could not do.")


class TooManySteps(Exception):
    """A silent agent used up its model rounds without finishing. Its text is what it had written so far."""


class _OutOfTime(Exception):
    """run_on_any's own time limit ran out (a server's timeout is a server error, and the next server is tried)."""


async def run_on_any(note: str, goal: str, seconds: float, talk_only: bool = False, on_brain=None) -> str:
    """Run one silent sub-agent on the first server that answers: the one in use first, then the other working
    cloud servers in order. A server that fails is skipped. If every server fails this raises, so the caller marks
    the work as failed instead of reporting an error as a result."""
    from jarvis import config
    if hub.spawn_agent is None:
        raise RuntimeError("Background agents are not available right now.")
    last: Exception | None = None
    others = [] if hub.provider == "local" else [n for n in config.cloud_chain() if n != "local"]
    tried: set = set()
    for name in [None] + others:                   # on the local model nothing may go to a cloud server
        if name in tried:
            continue                               # the server in use is usually first in the chain as well
        if name is not None and hub.provider == "local":
            break                                  # he switched to the local model meanwhile
        b = None
        try:
            b = hub.spawn_agent(NOTE + note) if name is None else hub.spawn_agent(NOTE + note, name)
            tried.add(getattr(b, "server", None) or name)
            b._talk_only = talk_only
            if on_brain:
                on_brain(b)
            if seconds:
                try:
                    async with asyncio.timeout(seconds) as limit:
                        await b._chat(goal)
                except asyncio.TimeoutError:
                    if limit.expired():
                        raise _OutOfTime() from None   # the job's own time is up
                    raise RuntimeError("the server timed out") from None   # (its own timeout: try the next one)
            else:
                try:
                    await b._chat(goal)
                except asyncio.TimeoutError:
                    raise RuntimeError("the server timed out") from None
            if getattr(b, "failed", False):        # refused or cut off: its apology is not a report
                raise RuntimeError(" ".join(p.strip() for p in b._parts if p.strip()) or "the request failed")
            report = " ".join(p.strip() for p in b._parts if p.strip())
            if getattr(b, "out_of_steps", False):  # cut off in the middle: what it wrote is not a finished report
                raise TooManySteps(report)
            return report
        except _OutOfTime:
            raise asyncio.TimeoutError() from None  # out of time: not a server problem
        except asyncio.CancelledError:
            raise                                  # stopped: not a server problem
        except TooManySteps:
            raise                                  # it did work, for too long: another server would only repeat it
        except Exception as e:  # noqa: BLE001
            last = e
            if b is not None and any(step not in READ_ONLY for step, _inp, _ok in getattr(b, "_turn_steps", [])):
                # Steps already ran (notes made, tasks added): starting the goal again elsewhere would repeat them.
                # Even a step reported as failed may have acted (a send that timed out after Mail sent it); only
                # steps that just read leave the next server free to start afresh.
                raise RuntimeError(f"stopped partway: {str(e)[:160]}") from e
            hub.activity(f"{name or 'server'} could not do the job ({type(e).__name__}); trying the next one", "warn")
    raise RuntimeError(f"no server could do the job: {str(last)[:160]}")


# Tools that only look: running them again on the next server repeats nothing he would notice.
READ_ONLY = {"search_web", "read_webpage", "read_text_file", "list_folder", "find_files", "view_file", "check_mail",
             "read_mail", "mail_attention", "recall", "list_facts", "list_tasks", "list_reminders", "calendar_events",
             "search_notes", "find_contact", "get_time", "weather", "news", "system_stats", "search_content",
             "current_page", "browser_page", "now_playing", "list_running_apps", "whatsapp_unread", "instagram_unread",
             "search_chats", "list_standing_jobs", "list_drafts", "claude_task_status", "usage_report", "phone_status"}


async def await_approval(job_id: str, tool: str, args: dict, summary: str, detail: str = "") -> bool:
    """Called by the tool gate when a job reaches a risky step. Returns True if the user allowed it. detail: the
    complete inputs, kept with the approval so the dashboard can show all of what is being allowed."""
    aid = jobs.request_approval(job_id, tool, args, summary, detail)
    hub.activity(f"A job needs your OK: {summary}", "ask")
    hub.emit("job_approval", job=job_id, approval=aid, tool=tool, summary=summary, detail=detail)
    hub.say("jarvis", ASK_LINE)
    hub.emit("announce", text=ASK_LINE)
    deadline = time.time() + APPROVAL_SECONDS
    try:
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
    finally:
        jobs.settle_wait(job_id, aid)                        # waiting for him is not the job's working time


async def _watch(job_id: str, holder: dict) -> None:
    """Every two seconds, copy what the agent is writing into the job, so you can see what it is thinking."""
    last = ""
    while True:
        await asyncio.sleep(2)
        b = holder.get("b")
        text = " ".join(p.strip() for p in (getattr(b, "_parts", None) or []) if p.strip()) if b else ""
        if text and text != last:
            last = text
            jobs.set_live(job_id, text)


async def _run(job_id: str, goal: str) -> None:
    max_s = (jobs.get_job(job_id) or {}).get("max_seconds", jobs.DEFAULT_MAX_SECONDS)
    token = jobs.set_current(job_id)
    holder: dict = {}
    watcher = asyncio.ensure_future(_watch(job_id, holder))
    try:
        report = await _within_budget(job_id, max_s + 30,
                                      run_on_any("", goal, None, on_brain=lambda b: holder.__setitem__("b", b)))
        j = jobs.get_job(job_id)
        if j and j["status"] == jobs.RUNNING and not report:
            jobs.finish(job_id, jobs.FAILED, "Failed: it ended without a report.")
            _announce(f"Sir, a job ended without a report: {goal[:80]}.")
        elif j and j["status"] == jobs.FAILED:     # the gate ended it (its step or time budget): he is still told
            if report:
                jobs.log(job_id, "Report so far: " + report[:1500])
            _announce(f"Sir, a job stopped at its limit before it was finished: {goal[:80]}.")
        elif j and j["status"] == jobs.RUNNING:
            jobs.finish(job_id, jobs.DONE, "Report: " + report[:1500])
            _announce(f"Sir, a job is finished: {goal[:80]}.")
            from jarvis import standing
            standing.report_to_queue(job_id)
    except asyncio.TimeoutError:
        jobs.finish(job_id, jobs.FAILED, "Stopped: ran out of time.")
        _announce(f"Sir, a job ran out of time: {goal[:80]}.")
    except asyncio.CancelledError:
        jobs.finish(job_id, jobs.STOPPED, "Stopped.")
        raise
    except TooManySteps as e:
        jobs.finish(job_id, jobs.FAILED, "Stopped: it took too many steps.")
        if str(e):
            jobs.log(job_id, "Report so far: " + str(e)[:1500])
        _announce(f"Sir, a job stopped at its limit before it was finished: {goal[:80]}.")
    except Exception as e:  # noqa: BLE001
        jobs.finish(job_id, jobs.FAILED, f"Failed: {type(e).__name__}: {str(e)[:160]}")
        _announce(f"Sir, a job failed: {goal[:80]}.")
    finally:
        watcher.cancel()
        jobs.set_live(job_id, "")
        jobs.reset_current(token)
        _tasks.pop(job_id, None)


async def _within_budget(job_id: str, limit: float, work) -> str:
    """Run the job's work, cancelling it once it has worked longer than limit seconds. Time spent waiting for an
    approval is not counted (a plain timeout would cut off a job whose question he answers after ten minutes)."""
    task = asyncio.ensure_future(work)
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=1.0)
            j = jobs.get_job(job_id)
            if not task.done() and j is not None and jobs.active_seconds(j) > limit:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001 - (cleanup may fail while it is cut off)
                    me = asyncio.current_task()
                    if me is not None and me.cancelling():
                        raise                      # he stopped it meanwhile: a stop, not "ran out of time"
                    raise asyncio.TimeoutError()
                return task.result()               # it finished before the cancel could stop it: keep its report
        return task.result()
    except asyncio.CancelledError:
        task.cancel()
        raise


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


def stop_all() -> int:
    """The kill switch: mark every job stopped and cancel the sub-agents still running, so none keeps calling the
    model. Returns how many jobs were ended."""
    count = jobs.stop_all()
    from jarvis import prepared                       # the mail-reply writers are sub-agents too
    for task in list(_tasks.values()) + list(prepared._tasks):
        if not task.done():
            task.cancel()
    _tasks.clear()
    return count


STOPPED_LINE = ("Background jobs are stopped too, sir, and stay stopped until you say 'resume everything', "
                "choose Resume Background Work in the menu, or Jarvis restarts.")


def stop_all_and_say() -> int:
    """The menu bar's Stop All: the kill switch stays on afterwards (standing jobs and mail drafts are skipped),
    so say so and how to turn it off."""
    count = stop_all()
    hub.activity(STOPPED_LINE, "warn")
    hub.say("jarvis", STOPPED_LINE)
    hub.emit("announce", text=STOPPED_LINE)      # said aloud: the menu may be used with the dashboard closed
    return count


RESUMED_LINE = "Background work can run again, sir."


def resume_all_and_say() -> None:
    """The menu bar's Resume Background Work: said aloud, as Stop All is (the dashboard may be closed)."""
    jobs.resume_all()
    hub.activity(RESUMED_LINE, "info")
    hub.say("jarvis", RESUMED_LINE)
    hub.emit("announce", text=RESUMED_LINE)


def stop(job_id: str) -> bool:
    ok = jobs.stop_one(job_id)
    task = _tasks.pop(job_id, None)
    if task is not None and not task.done():
        task.cancel()
    return ok
