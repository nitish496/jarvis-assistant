"""Prepared work: things Jarvis has already done and is holding for your approval.

When important mail arrives that needs a reply, a silent sub-agent writes a draft reply in the background.
The draft is stored here and shown on the dashboard, with Approve and Dismiss, and Jarvis says it is ready.
Nothing is sent until you approve. Approving sends it through the mail send tool; dismissing throws it away.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid

from jarvis import config
from jarvis.core import hub, keep

FILE = config.DATA_DIR / "prepared.json"
KEEP = 60
HARD_CAP = 600                        # even drafts still waiting: the file must not grow for ever
READ_TRIES = 3                        # Mail may not have the new message downloaded yet: try again before giving up
RETRY_WAIT = 60                       # seconds between tries
NO_REPLY = re.compile(r"no-?reply|do-?not-?reply|donotreply|notification|newsletter|mailer-daemon|marketing", re.I)
NOTE = ("\n\nYou are preparing a draft reply for the user to approve. Write only the body of the reply, in plain English, "
        "as the user would write it: short, polite, specific. {signoff} Do not invent facts, dates, "
        "amounts, progress, status or promises (for example never say a thing is 'on track' or 'done' unless the email says so); "
        "use a short bracketed placeholder such as [date] or [status] where one is needed. Do not use any tools. "
        "Output only the reply text.")
_tasks: set = set()
_sending: set = set()          # drafts being sent right now: a second approve must not send the same reply twice


def note() -> str:
    """The drafting instructions, signed with the name from JARVIS_USER_NAME (set by scripts/install.sh)."""
    name = config.USER_NAME
    return NOTE.format(signoff=f"Sign off with '{name}'." if name else "End without a name; the user signs it.")


def _load() -> list[dict]:
    from jarvis import store
    return [x for x in store.load_json(FILE, list, "prepared drafts") if isinstance(x, dict) and "id" in x]


def _save(items: list[dict]) -> None:
    try:
        # Trimmed items are not remembered here: the mail watcher (mailwatch.SEEN) hands over each message once.
        kept = config.trim_finished(items, KEEP, lambda x: x.get("state") != "awaiting")[-HARD_CAP:]
        config.save_text(FILE, json.dumps(kept, indent=1, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        print(f"[prepared] could not save: {e!r}")
    _publish()


def _publish() -> None:
    try:
        if hub.loop is None or hub.loop.is_closed():
            return
        hub.emit_threadsafe("prepared", items=open_items())
    except Exception:
        pass
    from jarvis import status
    status.publish()


def open_items() -> list[dict]:
    return [x for x in _load() if x.get("state") == "awaiting"]


def needs_reply(row: dict) -> bool:
    """A person wrote to him, not a shop, a service or a no-reply address."""
    return not NO_REPLY.search(f"{row.get('address', '')} {row.get('sender', '')}")


def add(kind: str, title: str, body: str, **extra) -> dict:
    item = {"id": uuid.uuid4().hex[:8], "kind": kind, "title": title, "body": body, "state": "awaiting",
            "created": time.time(), **extra}
    items = _load()
    items.append(item)
    _save(items)
    return item


def _set(item_id: str, **fields) -> dict | None:
    items = _load()
    hit = next((x for x in items if x["id"] == item_id), None)
    if hit is None:
        return None
    hit.update(fields)
    _save(items)
    return hit


def latest_open(kind: str = "") -> dict | None:
    """The newest item waiting for him; with a kind, the newest of that kind ("send the draft" is about a mail reply,
    never about a report that came in after it)."""
    items = [x for x in open_items() if not kind or x.get("kind") == kind]
    return items[-1] if items else None


async def approve(item_id: str) -> str:
    """The user said yes. Send it through the mail send tool, then mark it sent."""
    items = _load()
    item = next((x for x in items if x["id"] == item_id and x.get("state") == "awaiting"), None)
    if item is None or item_id in _sending:
        return "That draft is no longer waiting."
    if item["kind"] == "mail_reply":
        if item.get("unsure"):                    # (once: he has now been told, so a second yes sends it)
            _set(item_id, unsure=False)
            return ("I was closed while sending that one, sir, so it may already have gone. Check Sent in Mail; "
                    "tell me again if you still want it sent.")
        # A stop or a new request cancels this caller, but not the send: Mail is already doing it on another thread.
        # So sending and marking it sent are one task of their own, and a second approve is refused until it ends.
        _sending.add(item_id)
        task = keep(asyncio.ensure_future(_send_reply(item)))
        try:
            return await asyncio.shield(task)     # the caller says it (the brain replies, the dashboard shows it)
        except asyncio.CancelledError:
            if not task.done():                   # nobody is left to say how it went: put it in the feed
                task.add_done_callback(lambda t: None if t.cancelled() else hub.activity(t.result(), "info"))
            raise
    _set(item_id, state="read")
    return "Marked as read."


async def _send_reply(item: dict) -> str:
    from jarvis.tools import mail
    try:
        who = item.get("address") or item["sender"]
        goes = await mail.answers_to(who, item["subject"], item["message_id"]) if item.get("message_id") else ""
        if goes and goes != item.get("reply_to"):       # (once: he has now been told, so a second yes sends it)
            _set(item["id"], reply_to=goes, title=f"{item['title']} (the answer goes to {goes})")
            return (f"I have not sent it, sir. The answer to that mail would go to {goes}, not to {item['sender']}. "
                    "Tell me again if you still want it sent.")
        out = await mail.send_reply(sender=who, subject=item["subject"], body=item["body"],
                                    message_id=item.get("message_id", ""))   # the very mail it was written for
        _set(item["id"], state="sent", sent_at=time.time())
        return out
    except asyncio.CancelledError:                # only when Jarvis is quitting: the mail may or may not have gone
        _set(item["id"], unsure=True)
        raise
    except Exception as e:  # noqa: BLE001 - keep it waiting so it can be tried again
        _set(item["id"], last_error=str(e)[:160])
        return f"I could not send it, sir: {str(e)[:120]}"
    finally:
        _sending.discard(item["id"])


def dismiss(item_id: str) -> bool:
    if item_id in _sending:                       # too late: it is on its way, so "nothing was sent" would be untrue
        return False
    return _set(item_id, state="dismissed") is not None


async def _draft_mail_reply(row: dict) -> None:
    from jarvis import agents, jobs
    from jarvis.tools import mail
    text = ""
    # (no Message-ID: nothing to look it up by, so no point waiting for Mail to download it)
    for attempt in range(READ_TRIES if mail.usable_id(row.get("id", "")) else 1):
        if attempt:
            await asyncio.sleep(RETRY_WAIT)
        if jobs.is_stopped() or not await mail._running("Mail"):
            return                      # (asking Mail for the text would start it again after he quit it)
        text = await mail.message_text(row.get("id", ""))
        if text:
            break
    if not text:            # the writer has no tools: without the message itself a draft would be guesswork
        hub.activity(f"No draft reply to {row.get('sender', 'a mail')}: I could not read the message in Mail.",
                     "warn")
        return
    goal = (f"Write the reply to this email.\nFrom: {row.get('sender', '')}\nSubject: {row.get('subject', '')}\n"
            f"Received: {row.get('date', '')}\n\n{text}")
    try:
        body = await agents.run_on_any(note(), goal, 120, talk_only=True)
    except Exception as e:  # noqa: BLE001 - every server failed: nothing is queued, nothing is sent
        print(f"[prepared] draft failed: {e!r}")
        return
    body = (body or "").strip()
    if not body or jobs.is_stopped():             # "stop everything" came while it was being written
        return
    item = add("mail_reply", f"Reply to {row.get('sender', 'them')}: {row.get('subject', '')}", body,
               sender=row.get("sender", ""), subject=row.get("subject", ""), address=row.get("address", ""),
               message_id=row.get("id", ""))
    line = f"Sir, I have a draft reply to {row.get('sender', 'someone')} ready for your approval."
    hub.activity(line, "ask")
    hub.say("jarvis", line)
    hub.emit("announce", text=line)


def prepare_for(rows: list[dict]) -> None:
    """Start drafting replies for the mail that needs one. Never sends anything."""
    # Only mail in the Mail app can be answered (send_reply finds it there); the university feed and the extra
    # IMAP accounts are not in Mail, so a draft for them could never be sent.
    from jarvis import jobs
    if jobs.is_stopped():                         # "stop everything": no new model calls
        return
    wanted = [r for r in rows if r.get("source") == "mailapp" and needs_reply(r)][:2]
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    for r in wanted:
        t = loop.create_task(_draft_mail_reply(r))
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)
