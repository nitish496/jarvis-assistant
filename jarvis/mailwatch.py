"""Speak up when new mail needs him: university mail, deadlines, fees, security alerts.

Every few minutes (config.MAIL_WATCH) the unread inbox is judged by the rules in tools/mail.py.
A message is announced once; what has been announced is remembered on this Mac. The first check
after install announces nothing (everything already there is old news, and the briefing covers it).
No app is ever started just for this: a source whose app is not running is skipped.
"""
from __future__ import annotations

import asyncio
import json

from . import config
from .core import hub as _hub, keep

SEEN = config.DATA_DIR / "mail_seen.json"
KEEP = 600


def _mid(r: dict) -> str:
    """The key a mail is remembered by: its Message-ID, or, without one ("missing value"), who sent it, about what
    and when (all such mails share "missing value", so one announced would hide every later one)."""
    from .tools.mail import usable_id
    return r["id"] if usable_id(r.get("id") or "") else f"noid|{r.get('sender', '')}|{r.get('subject', '')}|{r.get('date', '')}"


def _load() -> list[str] | None:
    try:
        return list(json.loads(SEEN.read_text()))
    except Exception:
        return None


def _save(ids: list[str]) -> None:
    try:
        config.save_text(SEEN, json.dumps(ids[-KEEP:]))
    except Exception:
        pass


def line_for(new: list[dict]) -> str:
    first = new[0]
    what = "university mail" if first.get("uni") else "mail"
    head = f"Sir, new {what} needs you" if len(new) == 1 else f"Sir, {len(new)} new mails need you. The first"
    return f"{head}: from {first['sender']}, {first['subject'].rstrip('.')}."


last_rows: list[dict] = []     # what the last check read, so the suggestions need not open a Safari tab of their own
needing = 0          # last count of mail that needs him (for the notch glance line)


async def check(hub=None, rows: list[dict] | None = None) -> list[dict]:
    """One pass. Returns the messages announced."""
    hub = hub or _hub
    from . import autopilot, power
    if rows is None and power.away(0):          # locked or display off: nobody to tell, do not wake Mail or Safari
        return []
    if rows is None:
        if autopilot.quiet_now():                   # night: no talking; the mail waits and is said in the morning
            return []
        from .tools.mail import unread_rows
        rows = await unread_rows(quiet=True)         # never starts Mail or Safari by itself
        last_rows[:] = rows
    need = [r for r in rows if r["score"] >= 2]
    global needing
    needing = len(need)                              # shown on the notch: how many mails need him
    seen = _load()
    if seen is None:                                 # first time: learn what is there, say nothing
        _save([_mid(r) for r in need])
        return []
    if "missing value" in seen:                      # once, from the shared key: learn those there now, say nothing
        seen = [x for x in seen if x != "missing value"] + [_mid(r) for r in need if _mid(r) != r["id"]]
        _save(seen)
    new = [r for r in need if _mid(r) not in seen]
    if not new:
        return []
    if not autopilot.may_speak(hub):                 # he is mid-request: tell him at the next check
        return []
    new.sort(key=lambda r: -r["score"])
    line = line_for(new)
    try:
        line += autopilot.line_for(autopilot.follow_up(new))      # decided on his own: a reminder to deal with it
    except Exception:
        pass
    hub.activity(f"Mail needs attention: {new[0]['sender']} - {new[0]['subject'][:70]}", "ask")
    hub.say("jarvis", line)
    hub.emit("announce", text=line)
    try:
        import asyncio as _a
        from . import phone
        if phone.configured():
            keep(_a.ensure_future(phone.notify(line, title="Mail needs you", priority="high")))   # and on the phone
    except Exception:
        pass
    _save(seen + [_mid(r) for r in new])
    try:
        from . import prepared
        prepared.prepare_for(new)                    # draft the replies now; nothing is sent
    except Exception as e:  # noqa: BLE001
        print(f"[mail] could not prepare drafts: {e!r}")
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
