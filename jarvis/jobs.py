"""Agent jobs: a persistent record of each background job, its step log, its budget, and the
safety gate that every step of a job passes through.

- Jobs are saved to a JSON file, so they survive a restart. A job that was running when Jarvis stopped
  is marked "interrupted", not left looking alive.
- Budget per job: a maximum number of steps and a maximum run time. Exceeding either stops the job.
- stop_all() is the global kill switch: it stops every running job and blocks new steps until resume_all().
- Risky steps (the tool says it must ask) are not run by the job. They are queued as approvals, and the
  job waits until the user answers.
"""
from __future__ import annotations

import contextvars
import json
import threading
import time
import uuid
from datetime import datetime
from typing import Optional

from jarvis import config

JOBS_FILE = config.TASKS_FILE.with_name("jobs.json")
DEFAULT_MAX_STEPS = 30
DEFAULT_MAX_SECONDS = 600
RUNNING, WAITING, DONE, FAILED, STOPPED, INTERRUPTED = "running", "waiting", "done", "failed", "stopped", "interrupted"
FINISHED = (DONE, FAILED, STOPPED, INTERRUPTED)
KEEP_FINISHED = 200       # finished jobs kept in jobs.json (it is read every second while a job runs)

_lock = threading.RLock()
_stopped = False          # the global kill switch
_current: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("jarvis_job", default=None)


def current_job() -> Optional[str]:
    """The job whose step is running in this context, or None for an ordinary voice or chat request."""
    return _current.get()


def set_current(job_id: Optional[str]):
    return _current.set(job_id)


def reset_current(token) -> None:
    _current.reset(token)


class JobStopped(Exception):
    """Raised inside a job when it must not take another step."""


# ---------------------------------------------------------------- storage
def _load() -> list[dict]:
    try:
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        return [j for j in data if isinstance(j, dict) and "id" in j] if isinstance(data, list) else []
    except Exception:
        return []


def _save(jobs: list[dict]) -> None:
    done = [j for j in jobs if j.get("status") in FINISHED]
    if len(done) > KEEP_FINISHED:
        # The ones that ended longest ago go (not the ones created first: a long job that has just ended, after
        # many quick ones, must keep its report).
        done.sort(key=lambda j: (str(j.get("ended") or j.get("started") or ""), j.get("ended_ts", 0)))
        drop = {id(j) for j in done[:len(done) - KEEP_FINISHED]}
        jobs = [j for j in jobs if id(j) not in drop]
    JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = JOBS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(JOBS_FILE)
    _publish(jobs)


def _publish(jobs: list[dict]) -> None:
    """Tell the dashboard the jobs changed. Never raises: a display problem must not stop a job."""
    try:
        from jarvis.core import hub
        if hub.loop is None or hub.loop.is_closed():
            return
        hub.emit_threadsafe("jobs", jobs=jobs[-30:])
    except Exception:
        pass
    from jarvis import status
    status.publish()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _end(j: dict, status: str) -> None:
    j["status"], j["ended"], j["ended_ts"] = status, _now(), time.time()


def _find(jobs: list[dict], job_id: str) -> Optional[dict]:
    return next((j for j in jobs if j["id"] == job_id), None)


def recover() -> int:
    """Call at startup: any job still marked running or waiting was cut off by a restart."""
    with _lock:
        jobs = _load()
        n = 0
        for j in jobs:
            if j["status"] in (RUNNING, WAITING):
                _end(j, INTERRUPTED)
                j["log"].append({"at": _now(), "text": "Jarvis restarted while this job was running."})
                n += 1
        if n:
            _save(jobs)
        return n


# ---------------------------------------------------------------- public API
def list_jobs(status: Optional[str] = None) -> list[dict]:
    with _lock:
        jobs = _load()
    return [j for j in jobs if status is None or j["status"] == status]


def get_job(job_id: str) -> Optional[dict]:
    with _lock:
        return _find(_load(), job_id)


def create(goal: str, max_steps: int = DEFAULT_MAX_STEPS, max_seconds: int = DEFAULT_MAX_SECONDS) -> dict:
    goal = (goal or "").strip()
    if not goal:
        raise ValueError("A job needs a goal.")
    job = {"id": uuid.uuid4().hex[:8], "goal": goal, "status": RUNNING, "started": _now(), "ended": None,
           "max_steps": int(max_steps), "max_seconds": int(max_seconds), "steps": 0, "started_at": time.time(),
           "log": [{"at": _now(), "text": "Started."}], "approvals": []}
    with _lock:
        jobs = _load()
        jobs.append(job)
        _save(jobs)
    return job


def _update(job_id: str, fn) -> Optional[dict]:
    with _lock:
        jobs = _load()
        job = _find(jobs, job_id)
        if job is None:
            return None
        fn(job)
        _save(jobs)
        return job


def log(job_id: str, text: str) -> None:
    _update(job_id, lambda j: j["log"].append({"at": _now(), "text": text}))


def finish(job_id: str, status: str, note: str = "") -> None:
    def fn(j):
        if j["status"] in FINISHED:
            return                      # a finished job is not reopened by a late step
        _end(j, status)
        if note:
            j["log"].append({"at": _now(), "text": note})
    _update(job_id, fn)


# ---------------------------------------------------------------- safety gate
def stop_all() -> int:
    """Kill switch: stop every running or waiting job and refuse new steps until resume_all()."""
    global _stopped
    _stopped = True
    n = 0
    with _lock:
        jobs = _load()
        for j in jobs:
            if j["status"] in (RUNNING, WAITING):
                _end(j, STOPPED)
                j["log"].append({"at": _now(), "text": "Stopped by you."})
                n += 1
        _save(jobs)
    return n


def resume_all() -> None:
    global _stopped
    _stopped = False


def is_stopped() -> bool:
    return _stopped


def check_step(job_id: str) -> None:
    """Call before every step. Raises JobStopped if the kill switch is on, the job is no longer
    running, or its step or time budget is used up. Otherwise counts the step."""
    with _lock:
        if _stopped:
            raise JobStopped("Everything is stopped.")
        jobs = _load()
        job = _find(jobs, job_id)
        if job is None:
            raise JobStopped("No such job.")
        if job["status"] != RUNNING:
            raise JobStopped(f"Job is {job['status']}.")
        if job["steps"] >= job["max_steps"]:
            _end(job, FAILED)
            job["log"].append({"at": _now(), "text": f"Stopped: used the {job['max_steps']}-step budget."})
            _save(jobs)
            raise JobStopped("Step budget used up.")
        if active_seconds(job) > job["max_seconds"]:
            _end(job, FAILED)
            job["log"].append({"at": _now(), "text": f"Stopped: over the {job['max_seconds']}-second time budget."})
            _save(jobs)
            raise JobStopped("Time budget used up.")
        job["steps"] += 1
        _save(jobs)


def request_approval(job_id: str, tool: str, args: dict, reason: str = "", detail: str = "") -> str:
    """A risky step is not run. It is queued for the user, and the job waits. Returns the approval id. detail: the
    complete inputs, shown with the question when the reason (a short summary) leaves something out."""
    aid = uuid.uuid4().hex[:6]

    def fn(j):
        j["approvals"].append({"id": aid, "tool": tool, "args": args, "reason": reason, "detail": detail,
                               "state": "pending",
                               "asked_at": time.time()})
        j["status"] = WAITING
        j["log"].append({"at": _now(), "text": f"Waiting for your OK to run {tool}."})
    _update(job_id, fn)
    return aid


def answer_approval(job_id: str, aid: str, allow: bool) -> Optional[dict]:
    """The user says yes or no. A yes puts the job back to running; the caller runs the step."""
    def fn(j):
        for a in j["approvals"]:
            if a["id"] == aid and a["state"] == "pending":
                a["state"] = "allowed" if allow else "refused"
                a["answered_at"] = time.time()
                j["log"].append({"at": _now(), "text": f"{'Allowed' if allow else 'Refused'}: {a['tool']}."})
                if j["status"] == WAITING and not any(x["state"] == "pending" for x in j["approvals"]):
                    j["status"] = RUNNING
    return _update(job_id, fn)


def stop_one(job_id: str) -> bool:
    """Stop one job (the user pressed Stop on it). Returns False if it was not running."""
    with _lock:
        jobs = _load()
        job = _find(jobs, job_id)
        if job is None or job["status"] in FINISHED:
            return False
        _end(job, STOPPED)
        job["log"].append({"at": _now(), "text": "Stopped by you."})
        _save(jobs)
    return True


def active_seconds(job: dict) -> float:
    """How long the job has been working: time spent waiting for his OK does not count against its budget, also
    while a question is still waiting (or answered but not yet settled by settle_wait)."""
    now = time.time()
    open_waits = sum((a.get("answered_at") or now) - a["asked_at"] for a in job.get("approvals", [])
                     if a.get("asked_at") and not a.get("settled"))
    return now - job["started_at"] - job.get("waited", 0.0) - max(0.0, open_waits)


def settle_wait(job_id: str, aid: str) -> None:
    """Move one approval's waiting time into the job's "waited" total, once."""
    def fn(j):
        for a in j.get("approvals", []):
            if a["id"] == aid and a.get("asked_at") and not a.get("settled"):
                j["waited"] = j.get("waited", 0.0) + max(0.0, (a.get("answered_at") or time.time()) - a["asked_at"])
                a["settled"] = True
    _update(job_id, fn)


def set_live(job_id: str, text: str) -> None:
    """What the job is saying right now (its latest thinking). Not logged: it changes as the job writes."""
    def fn(j):
        j["live"] = " ".join(str(text).split())[-500:]
    _update(job_id, fn)
