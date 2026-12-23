"""One answer to "what is Jarvis doing for me?", read from the raw stores: jobs, drafts and standing jobs.

summary() returns what needs the user, what is running, and what finished today. The notch and the
dashboard header show it, so the answer is the same everywhere.
"""
from __future__ import annotations

import time

from jarvis import jobs, prepared, standing


def summary(now: float | None = None) -> dict:
    now = now or time.time()
    midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    all_jobs = jobs.list_jobs()
    waiting_approvals = sum(1 for j in all_jobs if j.get("status") not in jobs.FINISHED
                            for a in j.get("approvals", []) if a.get("state") == "pending")
    drafts = [x for x in prepared.open_items() if x.get("kind") == "mail_reply"]
    reports = [x for x in prepared.open_items() if x.get("kind") == "report"]
    running = [j for j in all_jobs if j["status"] == jobs.RUNNING]
    done_today = [j for j in all_jobs if j["status"] == jobs.DONE and (j.get("ended") or "") >= time.strftime(
        "%Y-%m-%dT00:00", time.localtime(now))]
    needs = []
    if waiting_approvals:
        needs.append(f"{waiting_approvals} job step{'s' if waiting_approvals != 1 else ''} to approve")
    if drafts:
        needs.append(f"{len(drafts)} draft repl{'y' if len(drafts) == 1 else 'ies'} to send")
    if reports:
        needs.append(f"{len(reports)} report{'s' if len(reports) != 1 else ''} to read")
    now_at = ""
    if len(running) == 1:                        # one job with a plan: how far it is
        plan = jobs.plan_of(running[0])
        at = next((n for n, s in enumerate(plan, 1) if s["state"] == "now"), 0)
        now_at = f"Working: step {at} of {len(plan)}" if at else ""
    cut = sum(1 for j in all_jobs if j["status"] == jobs.INTERRUPTED and not j.get("again")
              and now - j.get("ended_ts", 0) < 24 * 3600)
    headline = ", ".join(needs) if needs else (now_at or "Working on {} job{}".format(len(running), "s" if len(running) != 1 else "")
                                              if running else f"{cut} job{'s' if cut != 1 else ''} cut off by a restart"
                                              if cut else "Nothing needs you")
    return {
        "headline": headline,
        "needs_you": needs,
        "running": [{"id": j["id"], "goal": j["goal"][:80], "steps": j.get("steps", 0)} for j in running],
        "done_today": len(done_today),
        "standing": len([x for x in standing.list_standing() if x.get("enabled")]),
    }


def publish() -> None:
    """Tell the screens the status changed. Never raises: a display problem must not stop the work."""
    try:
        from jarvis.core import hub
        if hub.loop is None or hub.loop.is_closed():
            return
        hub.emit_threadsafe("status", status=summary())
    except Exception:  # noqa: BLE001
        pass
