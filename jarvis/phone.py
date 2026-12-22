"""Jarvis and your Android phone, through ntfy (free, open source; the ntfy app is free on Android).

Jarvis sends a notification to your phone: to your OUTBOX topic. You answer with a message to your INBOX
topic (the ntfy app can publish). Jarvis listens on the INBOX and reads your answer aloud and answers
the question it asked.

Setup (once): run "python -m jarvis.phone setup" in the Jarvis folder. It makes two long random topic names, saves them
in .env as JARVIS_NTFY_OUT and JARVIS_NTFY_IN and shows them. Install the free "ntfy" app on the phone and subscribe to
both. A topic name is a password: whoever knows the IN name can give Jarvis commands and answer his questions.
Calls are not free, so Jarvis does not ring the phone; it notifies it.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid

import aiohttp

from jarvis.core import hub as _hub

SERVER = os.getenv("JARVIS_NTFY_SERVER", "https://ntfy.sh").rstrip("/")
OUT = os.getenv("JARVIS_NTFY_OUT", "")
IN = os.getenv("JARVIS_NTFY_IN", "")
_pending: dict[str, asyncio.Future] = {}
SHORT = 20                 # a topic name under this many characters can be guessed
STALE = 300                # seconds: a command that waited longer than this while the link was down is not run


def configured() -> bool:
    return bool(OUT)


async def notify(text: str, title: str = "Jarvis", priority: str = "default") -> bool:
    """Send one line to the phone. False if it could not be sent (never raises)."""
    if not OUT:
        return False
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
            async with s.post(f"{SERVER}/{OUT}", data=text.encode("utf-8"),
                              headers={"Title": title, "Priority": priority}) as r:
                return r.status == 200
    except Exception as e:  # noqa: BLE001
        print(f"[phone] notify failed: {e!r}")
        return False


async def ask(question: str, wait: float = 900.0) -> str:
    """Ask on the phone and wait for the answer (up to `wait` seconds). Returns '' if no answer."""
    qid = uuid.uuid4().hex[:6]
    fut = asyncio.get_running_loop().create_future()
    _pending[qid] = fut
    try:
        if not await notify(f"{question}\n(answer with: {qid} your answer)", title="Jarvis asks", priority="high"):
            return ""
        return await asyncio.wait_for(fut, wait)
    except asyncio.TimeoutError:
        return ""
    finally:
        _pending.pop(qid, None)


def _route(message: str) -> None:
    """A message from the phone: answers a question if it starts with the question id, else is news for Jarvis."""
    msg = message.strip()
    head, _, rest = msg.partition(" ")
    if head in _pending and not _pending[head].done():
        _pending[head].set_result(rest.strip())
        _hub.say("jarvis", f"From your phone: {rest.strip()}")
        return
    if msg:
        _hub.submit_threadsafe(msg, "phone")       # submit() shows it in the chat itself


def _missed(message: str, age: float) -> None:
    """A message sent while the link was down. An answer to an open question and a recent command still count. A bare
    yes or no does not: it was meant for the question of that time, not for one asked since."""
    from jarvis.core import answer_of
    msg = message.strip()
    head = msg.partition(" ")[0]
    if head in _pending or (age <= STALE and answer_of(msg) is None):
        _route(msg)
    elif msg:
        _hub.activity(f"From your phone, but too late to act on: {msg[:120]}", "warn")


def warn_if_short() -> str:
    """A line for the log and the dashboard when a topic name is easy to guess. "" when both are fine."""
    bad = [n for n, v in (("JARVIS_NTFY_IN", IN), ("JARVIS_NTFY_OUT", OUT)) if v and len(v) < SHORT]
    if not bad:
        return ""
    return (f"The phone link is easy to guess: {' and '.join(bad)} in .env should be at least {SHORT} random characters. "
            "Anyone who guesses the IN name can give me commands and answer my questions. Remove them from .env and run "
            "python -m jarvis.phone setup for new ones.")


def setup() -> str:
    """Make the topic names that are missing, save them in .env and say what to do with them."""
    import secrets

    from jarvis import keystore
    got = {}
    for name, now in (("JARVIS_NTFY_OUT", OUT), ("JARVIS_NTFY_IN", IN)):
        got[name] = now or "jarvis-" + secrets.token_urlsafe(24)
        if not now:
            keystore.write_env(name, got[name])
    return ("In the ntfy app on the phone, subscribe to both topics. Keep the names secret, like passwords.\n"
            f"  Jarvis to you (JARVIS_NTFY_OUT): {got['JARVIS_NTFY_OUT']}\n"
            f"  you to Jarvis (JARVIS_NTFY_IN):  {got['JARVIS_NTFY_IN']}\n"
            "They are saved in .env. Restart Jarvis to use them.")


async def listen(hub=None) -> None:
    """Background: read the INBOX topic as a live stream. Reconnects after drops, and then also asks for what was
    sent meanwhile."""
    if not IN:
        return
    warning = warn_if_short()
    if warning:
        print(f"[phone] {warning}")
        _hub.activity(warning, "warn")
    last = 0                                     # the server's clock at the last sign of life; 0: never connected yet
    done: list[str] = []                         # ids already handled: "since" includes messages of that same second
    while True:
        opened = 0
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_read=90)) as s:
                async with s.get(f"{SERVER}/{IN}/json", params={"since": str(last)} if last else None) as r:
                    async for raw in r.content:
                        try:
                            ev = json.loads(raw)
                            at = int(ev.get("time") or time.time())
                        except Exception:
                            continue
                        opened = opened or (at if ev.get("event") == "open" else int(time.time()))
                        if ev.get("event") == "message" and ev.get("message") and ev.get("id") not in done:
                            if ev.get("id"):
                                done[:] = done[-200:] + [ev["id"]]
                            if last and at < opened:
                                _missed(str(ev["message"]), opened - at)
                            else:
                                _route(str(ev["message"]))
                        if not last or ev.get("event") != "open":     # (what was missed comes after "open")
                            last = max(last, at)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[phone] listen: {e!r}")
        await asyncio.sleep(10)


if __name__ == "__main__":
    import sys
    print(setup() if sys.argv[1:] == ["setup"] else "To make the phone topics: python -m jarvis.phone setup")
