"""Standing jobs: goals that Jarvis works on by itself, on a schedule, and reports back to a queue.

A standing job has a goal and an interval in hours. When it is due (and it is not night, and nothing has
stopped Jarvis), it runs as a background job. Its report goes to the work queue (prepared.py), where you
read it and mark it done. Creating or removing a standing job always asks you first; a run never sends,
deletes or pays for anything on its own: anything that would must come back to the queue for your OK.
Each morning Jarvis gives a short summary of what is waiting.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid

from jarvis import config, store

FILE = config.DATA_DIR / "standing.json"
MIN_HOURS, MAX_HOURS = 0.5, 24 * 7
MORNING_HOUR, MORNING_END = 8, 12              # the morning summary is said between these hours only
MARK = config.DATA_DIR / "morning_said.txt"   # the day it was last said, so a restart does not say it again


def _load() -> list[dict]:
    return [x for x in store.load_json(FILE, list, "standing jobs") if isinstance(x, dict) and "id" in x]


def _save(items: list[dict]) -> None:
    config.save_text(FILE, json.dumps(items, indent=1, ensure_ascii=False))


def list_standing() -> list[dict]:
    return _load()


def add(goal: str, every_hours: float) -> dict:
    goal = " ".join(str(goal).split())
    if not goal:
        raise ValueError("A standing job needs a goal.")
    hours = max(MIN_HOURS, min(MAX_HOURS, float(every_hours)))
    items = _load()
    item = {"id": uuid.uuid4().hex[:6], "goal": goal, "every_hours": hours, "enabled": True,
            "last_run": 0.0, "last_job": "", "created": time.time()}
    items.append(item)
    _save(items)
    return item


def remove(item_id: str) -> bool:
    items = _load()
    kept = [x for x in items if x["id"] != item_id and x["goal"].lower() != item_id.lower()]
    if len(kept) == len(items):
        return False
    _save(kept)
    return True


def due(now: float | None = None) -> list[dict]:
    now = now or time.time()
    return [x for x in _load() if x.get("enabled") and now - x.get("last_run", 0) >= x["every_hours"] * 3600]


def _mark(item_id: str, **fields) -> None:
    items = _load()
    for x in items:
        if x["id"] == item_id:
            x.update(fields)
    _save(items)


def run_due(now: float | None = None) -> list[str]:
    """Start the standing jobs that are due. Returns their job ids. Must run on the hub's loop."""
    from jarvis import agents, autopilot, jobs
    if autopilot.quiet_now() or jobs.is_stopped():
        return []
    started = []
    for item in due(now):
        try:
            job = agents.start(item["goal"])
        except RuntimeError:
            break
        _mark(item["id"], last_run=time.time(), last_job=job["id"])
        started.append(job["id"])
    return started


def report_to_queue(job_id: str) -> None:
    """When a background job that came from a standing job finishes, put its report in the work queue."""
    from jarvis import jobs, prepared
    if not any(x.get("last_job") == job_id for x in _load()):
        return                                   # an ordinary job: its report stays in its log
    job = jobs.get_job(job_id)
    if not job or job["status"] != jobs.DONE:
        return
    goal = job["goal"]
    report = next((x["text"] for x in reversed(job["log"]) if x["text"].startswith("Report: ")), "")
    body = report[len("Report: "):]
    if job.get("card"):                          # the whole result, without the job's remarks along the way
        from jarvis import jobtalk
        body = jobtalk.card_text(job)[len(goal):].strip()
    prepared.add("report", f"Report: {goal[:70]}", body or "(no report)", goal=goal)


def moved(old_job: str, new_job: str) -> None:
    """A run that was cut off is started again: the report of the new job is the one for the queue."""
    for x in _load():
        if x.get("last_job") == old_job:
            _mark(x["id"], last_job=new_job)


def morning_summary(now=None) -> str:
    from jarvis import prepared
    waiting = prepared.open_items()
    if not waiting:
        return "Good morning, sir. Nothing is waiting for you."
    drafts = sum(1 for x in waiting if x["kind"] == "mail_reply")
    reports = sum(1 for x in waiting if x["kind"] == "report")
    parts = []
    if drafts:
        parts.append(f"{drafts} draft repl{'y' if drafts == 1 else 'ies'} to approve")
    if reports:
        parts.append(f"{reports} report{'s' if reports != 1 else ''} to read")
    return "Good morning, sir. While you were away: " + " and ".join(parts) + "."


async def loop(hub) -> None:
    """Every few minutes: start due standing jobs, and once each morning give the summary."""
    from jarvis import autopilot
    await asyncio.sleep(90)
    while True:
        try:
            run_due()
            now = time.localtime()
            day = time.strftime("%Y-%m-%d")
            said = MARK.read_text().strip() if MARK.exists() else ""
            if MORNING_HOUR <= now.tm_hour < MORNING_END and said != day and autopilot.may_speak(hub):
                MARK.write_text(day)
                line = morning_summary()
                hub.say("jarvis", line)
                hub.emit("announce", text=line)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[standing] {e!r}")
        await asyncio.sleep(300)
