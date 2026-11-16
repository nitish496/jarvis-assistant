"""Speak up when new mail needs him: university mail, deadlines, fees, security alerts.

Every few minutes (config.MAIL_WATCH) the unread inbox is judged by the rules in tools/mail.py.
A message is announced once; what has been announced is remembered on this Mac. The first check
after install announces nothing (everything already there is old news, and the briefing covers it).
The Mail app is never started just for this: if it is not running, the check is skipped.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from . import config
from .core import hub as _hub

SEEN = Path(os.path.expanduser("~/Library/Application Support/Jarvis")) / "mail_seen.json"
KEEP = 600


def _load() -> list[str] | None:
    try:
        return list(json.loads(SEEN.read_text()))
    except Exception:
        return None


def _save(ids: list[str]) -> None:
    try:
        SEEN.parent.mkdir(parents=True, exist_ok=True)
        SEEN.write_text(json.dumps(ids[-KEEP:]))
    except Exception:
        pass


def line_for(new: list[dict]) -> str:
    first = new[0]
    what = "university mail" if first.get("uni") else "mail"
    head = f"Sir, new {what} needs you" if len(new) == 1 else f"Sir, {len(new)} new mails need you. The first"
    return f"{head}: from {first['sender']}, {first['subject'].rstrip('.')}."


async def _mail_running() -> bool:
    p = await asyncio.create_subprocess_exec("pgrep", "-x", "Mail", stdout=asyncio.subprocess.DEVNULL)
    return await p.wait() == 0


async def check(hub=None, rows: list[dict] | None = None) -> list[dict]:
    """One pass. Returns the messages announced."""
    hub = hub or _hub
    if rows is None:
        if not await _mail_running():
            return []
        from .tools.mail import unread_rows
        rows = await unread_rows()
    need = [r for r in rows if r["score"] >= 2]
    seen = _load()
    if seen is None:                                 # first time: learn what is there, say nothing
        _save([r["id"] for r in need])
        return []
    new = [r for r in need if r["id"] not in seen]
    if not new:
        return []
    if hub.busy or hub.state != "idle":              # he is mid-request: tell him at the next check
        return []
    new.sort(key=lambda r: -r["score"])
    line = line_for(new)
    hub.activity(f"Mail needs attention: {new[0]['sender']} - {new[0]['subject'][:70]}", "ask")
    hub.say("jarvis", line)
    hub.emit("announce", text=line)
    _save(seen + [r["id"] for r in new])
    return new


async def run(hub=None) -> None:
    if config.MAIL_WATCH <= 0:
        return
    await asyncio.sleep(45)                          # let start-up finish first
    while True:
        try:
            await check(hub)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[mail] watch error: {e!r}")
        await asyncio.sleep(max(60.0, config.MAIL_WATCH * 60))
