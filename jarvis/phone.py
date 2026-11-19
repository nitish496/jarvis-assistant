"""Jarvis and your Android phone, through ntfy (free, open source; the ntfy app is free on Android).

Jarvis sends a notification to your phone: to your OUTBOX topic. You answer with a message to your INBOX
topic (the ntfy app can publish). Jarvis listens on the INBOX and reads your answer aloud and answers
the question it asked.

Setup (once): install the free "ntfy" app on the phone, subscribe to the two topics below, and put them in
~/Jarvis/.env as JARVIS_NTFY_OUT and JARVIS_NTFY_IN. A topic name is a password: make it long and random.
Calls are not free, so Jarvis does not ring the phone; it notifies it.
"""
from __future__ import annotations

import asyncio
import json
import os
import uuid

import aiohttp

from jarvis.core import hub as _hub

SERVER = os.getenv("JARVIS_NTFY_SERVER", "https://ntfy.sh").rstrip("/")
OUT = os.getenv("JARVIS_NTFY_OUT", "")
IN = os.getenv("JARVIS_NTFY_IN", "")
_pending: dict[str, asyncio.Future] = {}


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
        _hub.say("user", msg, source="phone")
        _hub.submit_threadsafe(msg, "phone")


async def listen(hub=None) -> None:
    """Background: read the INBOX topic as a live stream. Reconnects after drops."""
    if not IN:
        return
    while True:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_read=90)) as s:
                async with s.get(f"{SERVER}/{IN}/json") as r:
                    async for raw in r.content:
                        try:
                            ev = json.loads(raw)
                        except Exception:
                            continue
                        if ev.get("event") == "message" and ev.get("message"):
                            _route(str(ev["message"]))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[phone] listen: {e!r}")
        await asyncio.sleep(10)
