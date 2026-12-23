"""Agent jobs: a persistent record of each background job, its step log, its budget, and the
safety gate that every step of a job passes through.

- Jobs are saved to a JSON file, so they survive a restart. A job that was running when Jarvis stopped
  is marked "interrupted", not left looking alive.
- Budget per job: a maximum number of steps and a maximum run time. Exceeding either stops the job.
- stop_all() is the global kill switch: it stops every running job and blocks new steps until resume_all().
- Risky steps (the tool says it must ask) are not run by the job. They are queued as approvals, and the
  job waits until the user answers.
- A job may have a plan (a few plain steps, ticked off in order), words the user added while it ran, a result
  card and a line still to be said aloud. All are optional: a job saved by an older version has none of them.
"""
from __future__ import annotations

import contextvars
import json
import re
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
PLAN_MIN, PLAN_MAX = 2, 6  # steps in a plan (what the user adds later comes on top)
MAX_NOTES = 5             # things the user can add to one job while it runs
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
    from jarvis import store
    out = []
    for j in store.load_json(JOBS_FILE, list, "background jobs"):
        if isinstance(j, dict) and "id" in j and "status" in j and "goal" in j:      # one damaged job must not cost the page the rest
            for key in ("log", "approvals", "notes"):
                if key in j or key != "notes":
                    j[key] = [x for x in j.get(key) if isinstance(x, dict)] if isinstance(j.get(key), list) else []
            if not isinstance(j.get("ended_ts", 0), (int, float)):
                j["ended_ts"] = 0
            out.append(j)
    return out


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
    tmp.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")       # no indent: that is five times slower
    tmp.replace(JOBS_FILE)
    _publish(jobs)


def _publish(jobs: list[dict]) -> None:
    """Tell the dashboard the jobs changed. Never raises: a display problem must not stop a job."""
    try:
        from jarvis.core import hub
        if hub.loop is None or hub.loop.is_closed():
            return
        hub.emit_threadsafe("jobs", jobs=[public(j) for j in jobs[-30:]])
    except Exception:
        pass
    from jarvis import status
    status.publish()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _end(j: dict, status: str) -> None:
    j["status"], j["ended"], j["ended_ts"] = status, _now(), time.time()
    for a in j.get("approvals", []):              # its open question ends with it, and is not shown as waiting for him
        if a.get("state") == "pending":
            a["state"] = "closed"


def _find(jobs: list[dict], job_id: str) -> Optional[dict]:
    return next((j for j in jobs if j["id"] == job_id), None)


def recover() -> int:
    """Call at startup: any job still marked running or waiting was cut off by a restart."""
    with _lock:
        jobs = _load()
        n = 0
        for j in jobs:
            if j["status"] in (RUNNING, WAITING):
                said = str(j.get("live") or "").strip()
                if said and not j.get("card"):
                    j["card"] = {"answer": said, "details": "", "sources": [], "partial": True}
                _end(j, INTERRUPTED)
                j["live"] = ""
                j["tell"] = (f"Sir, a restart cut off a job: {str(j.get('goal', ''))[:80]}. Say 'start the job again' "
                             "if you still want it.")
                j.setdefault("log", [])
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
           "log": [{"at": _now(), "text": "Started."}], "approvals": [], "on": _model_in_use()}
    with _lock:
        jobs = _load()
        jobs.append(job)
        _save(jobs)
    return job


def _model_in_use() -> str:
    from jarvis.core import hub
    return hub.provider                 # "local" or "cloud": a job begun on this Mac is not started again elsewhere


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
            job["log"].append({"at": _now(), "text": f"Stopped: it reached its limit of {job['max_steps']} actions."})
            _save(jobs)
            raise JobStopped("Step budget used up.")
        if active_seconds(job) > job["max_seconds"]:
            _end(job, FAILED)
            job["log"].append({"at": _now(), "text": f"Stopped: it reached its limit of {round(job['max_seconds'] / 60) or 1} minutes."})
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
        j["log"].append({"at": _now(), "text": f"Waiting for your yes: {reason or tool.replace('_', ' ')}"})
    _update(job_id, fn)
    return aid


def answer_approval(job_id: str, aid: str, allow: bool, note: str = "") -> Optional[dict]:
    """The user says yes or no. A yes puts the job back to running; the caller runs the step. note: the log line, when
    it was not him who answered (nobody did in time)."""
    def fn(j):
        for a in j["approvals"]:
            if a["id"] == aid and a["state"] == "pending":
                a["state"] = "allowed" if allow else "refused"
                a["answered_at"] = time.time()
                what = a.get("reason") or str(a.get("tool", "")).replace("_", " ")
                j["log"].append({"at": _now(), "text": note or f"You said {'yes' if allow else 'no'}: {what}"})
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


# ---------------------------------------------------------------- the plan, and what he adds while it runs
_UNSEEN = re.compile("[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")   # hidden characters, and ones that turn text round


def one_line(text, limit: int) -> str:
    t = " ".join(_UNSEEN.sub(" ", str(text)).split())
    return t if len(t) <= limit else t[:limit - 1].rstrip() + "\u2026"


def _note_step(note: dict) -> dict:
    return {"text": note["text"][:1].upper() + note["text"][1:], "his": True}


def plan_of(job: dict) -> list[dict]:
    """The steps as [{"text", "his", "state": done|now|next}]. Empty for a job without a plan (or a damaged one)."""
    plan = job.get("plan")
    steps = [p for p in plan if isinstance(p, dict) and p.get("text")] if isinstance(plan, list) else []
    try:
        done = int(job.get("plan_done") or 0)
    except (TypeError, ValueError):
        done = 0
    live = job.get("status") in (RUNNING, WAITING)
    return [{"text": str(p["text"]), "his": bool(p.get("his")),
             "state": "done" if n < done else "now" if n == done and live else "next"} for n, p in enumerate(steps)]


def set_plan(job_id: str, steps: list) -> Optional[dict]:
    """The job's agent states its plan, once. A later try changes nothing: something it read on a page cannot rewrite
    what the user is shown. Only the user's own additions (add_note) come on top."""
    clean = [c for c in (one_line(x, 120) for x in steps if isinstance(x, (str, int, float))) if c]
    if not PLAN_MIN <= len(clean) <= PLAN_MAX:
        raise ValueError(f"A plan has {PLAN_MIN} to {PLAN_MAX} short steps.")

    def fn(j):
        if j.get("plan") or j["status"] in FINISHED:
            return
        plan = [{"text": c} for c in clean]
        j["plan"] = plan[:-1] + [_note_step(n) for n in j.get("notes", [])] + plan[-1:]
        j["plan_done"] = 0
        j["log"].append({"at": _now(), "text": f"Made a plan of {len(clean)} steps."})
    return _update(job_id, fn)


def mark_plan(job_id: str, done: int) -> Optional[dict]:
    """The first `done` steps are finished. Never backwards, never past the end."""
    def fn(j):
        plan, was = j.get("plan") or [], j.get("plan_done") or 0
        now = min(int(done), len(plan))
        if now <= was or j["status"] in FINISHED:
            return
        j["plan_done"] = now
        for n in range(was, now):
            j["log"].append({"at": _now(), "text": f"Finished step {n + 1}: {plan[n]['text']}"})
    return _update(job_id, fn)


def start_over(job_id: str) -> None:
    """Another server takes the job from the beginning: its own plan, and everything the user added is still to do."""
    def fn(j):
        j["plan"], j["plan_done"] = [], 0
        for n in j.get("notes", []):
            n["given"] = False
    _update(job_id, fn)


def add_note(job_id: str, text: str) -> str:
    """The user's own words, added to a running job. It gets them at its next step (take_notes), and they become a step
    of its plan. Returns "" when added, else why not."""
    text, why = one_line(text, 300), [""]
    if not text:
        return "Tell me what to add, sir."

    def fn(j):
        notes = j.setdefault("notes", [])
        if j["status"] not in (RUNNING, WAITING):
            why[0] = "That job is not running any more, sir."
        elif len(notes) >= MAX_NOTES:
            why[0] = "That job already has all it can take on, sir. Start another one for this."
        else:
            notes.append({"text": text, "at": _now(), "given": False})
            if j.get("plan"):
                at = len(j["plan"]) - ((j.get("plan_done") or 0) < len(j["plan"]))      # before the last step, the report
                j["plan"].insert(at, _note_step(notes[-1]))
            j["log"].append({"at": _now(), "text": f"You added: {text}"})
    return why[0] if _update(job_id, fn) else "There is no such job, sir."


def take_notes(job_id: str) -> list[str]:
    """What the user added and the job has not been told yet. Each is handed out once."""
    job = get_job(job_id)
    if not job or job["status"] != RUNNING or not any(not n.get("given") for n in job.get("notes", [])):
        return []
    out: list[str] = []

    def fn(j):
        for n in j.get("notes", []):
            if not n.get("given"):
                n["given"] = True
                out.append(n["text"])
    _update(job_id, fn)
    return out


# ---------------------------------------------------------------- the result, and what is still to be said
def set_card(job_id: str, card: dict) -> None:
    """The result to read. When the job did all of its plan but the last step (writing this), that step is done too."""
    def fn(j):
        j["card"], plan = card, j.get("plan") or []
        if not card.get("partial") and len(plan) - 1 == (j.get("plan_done") or 0) \
                and all(n.get("given") for n in j.get("notes", [])):
            j["plan_done"] = len(plan)
    _update(job_id, fn)


def set_fields(job_id: str, **fields) -> Optional[dict]:
    return _update(job_id, lambda j: j.update(fields))


def set_approval(job_id: str, aid: str, **fields) -> None:
    def fn(j):
        for a in j.get("approvals", []):
            if a["id"] == aid:
                a.update(fields)
    _update(job_id, fn)


def public(job: dict) -> dict:
    """A job as the dashboard gets it: the saved record with the plan, the result and how it is doing in plain words."""
    from jarvis import jobtalk
    return {**job, "plan": plan_of(job), "card": jobtalk.card_of(job), "doing": jobtalk.last_action(job),
            "outcome": jobtalk.outcome(job), "can_restart": can_restart(job)}


def can_restart(job: dict) -> bool:
    return job.get("status") in (INTERRUPTED, FAILED, STOPPED) and not job.get("again")
