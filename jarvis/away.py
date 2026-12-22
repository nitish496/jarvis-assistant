"""Away mode: Jarvis minds his messages while he is gone, as his second brain.

While away is on, every few minutes the unread WhatsApp chats, Instagram DMs and mail that needs
him are checked. For each new one, a reply is written in his voice by the local model on this Mac
(nothing about his messages goes to the cloud for this) and HELD. Nothing is ever sent on its own.
When he is back, Jarvis tells him what came in and what it would reply; he says which to send,
change or drop, and each send still asks first.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time

from . import config, names
from .core import hub as _hub, keep
from .tools import registry
from .tools.registry import Tool, ToolError, register, schema

DIR = config.DATA_DIR
STATE = DIR / "away.json"
EVERY = 5 * 60                       # seconds between checks while away
HARD_CAP = 500                       # even replies still held: days away with a busy inbox must not grow the file for ever
SEEN_CAP = 3000                      # keys of handled messages whose drafts were trimmed
KEEP = 50                            # drafts kept at most

DRAFT_PROMPT = """You write a short reply to a message, on behalf of the user (he is away right now). Write it the way he would text: first person, casual, warm, short, in the same language as the message. You are not Jarvis in this reply; you are him.
Rules: never decide anything for him. For money, meetings, plans, deadlines or favours, do not say yes and do not say no: say he will get back to them on it soon. No questions back to them. Never write his name: you are him, so say I. Do not invent feelings, places or facts that are not in the message. One or two short sentences. Never share private details. If the message needs nothing, write a short friendly acknowledgement. Reply with the message text only, no quotes.
What you know about him: {facts}
From: {who} ({source}{group})
Their message: {text}"""


def _load() -> dict:
    from jarvis import store
    return _number(store.load_json(STATE, dict, "away mode"))


def _number(d: dict) -> dict:
    """Give each held reply a number of its own, kept until it is handled and not used again: after "drop 1", 2 is
    still 2. (Places in the list moved up, so "drop 1 and 2" dropped 1 and 3.)"""
    held = [x for x in d.get("drafts", []) if x.get("status") == "held"]
    if held:
        d["next"] = max([int(d.get("next") or 1)] + [x["num"] + 1 for x in held if x.get("num")])
        for x in held:
            if not x.get("num"):
                x["num"] = d["next"]
                d["next"] += 1
    return d


def _save(d: dict) -> None:
    _number(d)
    kept = config.trim_finished(d.get("drafts", []), KEEP, lambda x: x.get("status") != "held")[-HARD_CAP:]
    gone = [x["key"] for x in d.get("drafts", []) if x not in kept and x.get("key")]
    if gone:                           # a trimmed reply is still handled: its message must not be drafted again
        d["seen"] = (d.get("seen", []) + gone)[-SEEN_CAP:]
    d["drafts"] = kept
    config.save_text(STATE, json.dumps(d, indent=1))


def is_away() -> bool:
    return bool(_load().get("away"))


def key(row: dict) -> str:
    from jarvis.tools.mail import usable_id
    raw = _old_raw(row)
    if row.get("source") == "mail" and not usable_id(row.get("id") or "") and row.get("date"):
        raw += f"|{row['date']}"          # no Message-ID ("missing value"): the time it came tells two mails apart
    elif row.get("id"):                   # two mails with the same sender and subject are two messages
        raw += f"|{row['id']}"
    elif row.get("stamp"):                # a chat: "call me" again tomorrow, or a second photo, is a new message
        raw += f"|{row['stamp']}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _old_raw(row: dict) -> str:
    return f"{row['source']}|{row['who']}|{' / '.join(row.get('texts') or [])}"


KEY_VERSION = 3


def _v2_key(row: dict) -> str:
    """The key of version 2: the id appended as it was, "missing value" too."""
    return hashlib.sha1(f"{_old_raw(row)}|{row['id']}".encode()).hexdigest()[:16]


def old_key(row: dict) -> str:
    """The key before mail rows carried their id: drafts and seen lists saved by an older version use it."""
    return hashlib.sha1(_old_raw(row).encode()).hexdigest()[:16]


async def write_draft(row: dict) -> str:
    """A reply in his voice, from the local model. Falls back to a plain holding line."""
    from jarvis import memory
    from jarvis.ollama_brain import model_name
    import aiohttp
    texts = list(row.get("texts") or [])
    if row.get("source") == "mail" and row.get("id"):
        # A mail is answered from what it says, not from its subject alone (only while Mail is open: never start it)
        from jarvis.tools import mail
        if mail.usable_id(row["id"]) and await mail._running("Mail"):
            body = await mail.message_text(row["id"], 1500)
            if body:
                texts.append(body)
    prompt = DRAFT_PROMPT.format(facts="; ".join(memory.facts()[:12]) or "nothing yet", who=row["who"],
                                 source=row["source"], group=", a group chat" if row.get("group") else "",
                                 text=" / ".join(texts) or "(media)")
    try:
        body = {"model": model_name(), "prompt": prompt, "stream": False,
                "options": {"temperature": 0.3, "num_predict": 160}}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
            async with s.post(config.OLLAMA_URL + "/api/generate", json=body) as r:
                text = (await r.json()).get("response", "").strip().strip('"')
        text = " ".join(text.split())[:400]
        if text and text[-1] not in ".!?)" and any(c in text for c in ".!?"):
            text = text[:max(text.rfind(c) for c in ".!?") + 1]       # cut a half-finished last sentence
        if text:
            return text
    except Exception as e:  # noqa: BLE001
        print(f"[away] draft error: {e!r}")
    return "Hey, I'm away right now. I'll get back to you soon."


async def gather() -> list[dict]:
    """Everything that might need a reply: unread chats and mail that needs him."""
    from jarvis.tools import inbox, mail
    rows: list[dict] = []
    for fn in (lambda: asyncio.to_thread(inbox.whatsapp_rows), inbox.instagram_rows):
        try:
            rows += [r for r in await fn() if not r.get("group")]      # groups are told, not answered
        except ToolError as e:
            print(f"[away] {e}")
    try:
        for m in await mail.unread_rows(quiet=True):
            if m.get("score", 0) >= 2 and m.get("source") == "mailapp":   # send_reply answers only Mail-app mail
                rows.append({"source": "mail", "who": m["sender"], "texts": [m["subject"]], "id": m.get("id", ""),
                             "address": m.get("address", ""), "subject": m["subject"], "date": m.get("date", "")})
    except ToolError as e:
        print(f"[away] {e}")
    return rows


async def check(hub=None, rows: list[dict] | None = None) -> int:
    """One pass while away: draft a reply for each new message. Returns how many were added."""
    d = _load()
    if not d.get("away"):
        return 0
    rows = await gather() if rows is None else rows
    have = {x["key"] for x in d.get("drafts", [])} | set(d.get("seen", []))
    ver = d.get("key_version", 1)
    if ver < KEY_VERSION and any(r.get("source") == "mail" and r.get("id") for r in rows):
        # (only once mail was really read: with Mail closed there is nothing to move yet)
        # Once, after mail keys gained the message id: the mails handled under the old key are marked handled
        # under the new one. Later mails with the same sender and subject are new messages and are drafted.
        # Gathering took seconds: a reply sent or "I'm back" said meanwhile is in the file, not in this copy.
        d = _load()
        have = {x["key"] for x in d.get("drafts", [])} | set(d.get("seen", []))
        # When two unread mails share the old key, one of them is new and there is no telling which: both get a
        # held draft (he approves or drops it) rather than a new mail being taken as handled.
        # Version 2 to 3: a mail without a Message-ID was keyed by "missing value", now by when it came.
        from jarvis.tools.mail import usable_id
        prev = old_key if ver < 2 else _v2_key
        rows_ = [r for r in rows if r.get("id") and (ver < 2 or (r.get("source") == "mail" and not usable_id(r["id"])))]
        olds = [prev(r) for r in rows_]
        moved = [key(r) for r in rows_ if prev(r) in have and olds.count(prev(r)) == 1]
        d["seen"] = (d.get("seen", []) + moved)[-SEEN_CAP:]
        d["key_version"] = KEY_VERSION
        _save(d)
        have |= set(moved)
    # Once per app, after chat keys gained the time of the newest message: the chats handled under the old key are
    # marked handled under the new one, as for mail above.
    apps = {r["source"] for r in rows if r.get("source") != "mail" and r.get("stamp")} - set(d.get("chat_keys", []))
    if apps:
        d = _load()
        have = {x["key"] for x in d.get("drafts", [])} | set(d.get("seen", []))
        rows_ = [r for r in rows if r["source"] in apps and r.get("stamp")]
        olds = [old_key(r) for r in rows_]
        moved = [key(r) for r in rows_ if old_key(r) in have and olds.count(old_key(r)) == 1]
        d["seen"] = (d.get("seen", []) + moved)[-SEEN_CAP:]
        d["chat_keys"] = sorted(set(d.get("chat_keys", [])) | apps)
        _save(d)
        have |= set(moved)
    new = []
    for row in rows:
        k = key(row)
        if k in have:
            continue
        draft = await write_draft(row)
        new.append({**row, "key": k, "draft": draft, "at": time.time(), "status": "held"})
        have.add(k)
    # Drafting takes a while; a reply may have been sent meanwhile. Add to the file as it is now, so a sent reply
    # is not saved back as held (and sent twice).
    d = _load()
    if not d.get("away"):
        return 0                        # he said he is back while the replies were being written: hold nothing
    have = {x.get("key") for x in d.get("drafts", [])} | set(d.get("seen", []))
    new = [x for x in new if x["key"] not in have]
    added = len(new)
    if added:
        d.setdefault("drafts", []).extend(new)
        _save(d)
        (hub or _hub).activity(f"Away: {added} new message{'s' if added != 1 else ''}, reply drafted and held", "info")
    return added


async def run(hub=None) -> None:
    await asyncio.sleep(60)
    while True:
        try:
            if is_away():
                await check(hub)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[away] check error: {e!r}")
        await asyncio.sleep(EVERY)


def _held(d: dict) -> list[dict]:
    return [x for x in d.get("drafts", []) if x.get("status") == "held"]


def drafts_text(d: dict | None = None) -> str:
    held = _held(d or _load())
    if not held:
        return "No replies are waiting."
    lines = [f"{len(held)} repl{'ies' if len(held) != 1 else 'y'} waiting for his OK:"]
    for x in held:
        said = " / ".join(x.get("texts") or []) or "(media)"
        lines.append(f"{x['num']}. {x['who']} on {x['source']}: \"{said}\". Drafted reply: \"{x['draft']}\"")
    return "\n".join(lines)


# ---------------------------------------------------------------- tools

async def set_away(away: bool) -> str:
    d = _load()
    d["away"] = bool(away)
    d["since"] = time.time() if away else d.get("since")
    _save(d)
    if away:
        keep(asyncio.ensure_future(check()))
        return ("Away mode is on. I will watch WhatsApp, Instagram and mail, write a reply for each new message "
                "and hold it. Nothing is sent until he says so.")
    return "Away mode is off. " + drafts_text(d)


async def list_drafts() -> str:
    return drafts_text()


def _pick(n: int, key: str = "") -> tuple[dict, dict]:
    """The held reply with this number. key: the one he was asked about, which it must still be."""
    d = _load()
    x = next((x for x in _held(d) if x["num"] == n), None)
    if x is None:
        raise ToolError(f"There is no reply number {n}. {drafts_text(d)}")
    if key and _send_key(x) != key:
        raise ToolError(f"Number {n} is another reply now, not the one he was asked about, so nothing was sent. {drafts_text(d)}")
    return d, x


_SENDING: set = set()          # held replies being sent right now: a second send must not send one twice


def _send_key(x: dict) -> str:
    return str(x.get("key") or (x.get("source"), x.get("who"), x.get("draft")))


async def resolve_draft(inp: dict) -> dict:
    """Before the question: which held reply, its whole text and where it goes. The yes is for exactly that."""
    x = _pick(int(inp.get("number", 0)))[1]
    if x["source"] == "mail":
        from jarvis.tools import mail
        registry.gate()["reply_to"] = await mail.answers_to(x.get("address") or x["who"], x.get("subject", ""), x.get("id", ""))
    return {**inp, "text": str(inp.get("text") or "").strip() or x["draft"], "key": _send_key(x)}


async def send_draft(number: int, text: str = "", key: str = "") -> str:
    d, x = _pick(int(number), key)
    k = _send_key(x)
    if k in _SENDING:
        raise ToolError(f"The reply to {x['who']} is being sent right now; it goes once.")
    _SENDING.add(k)
    try:
        out = await _send(x, text)
    except asyncio.CancelledError as e:
        step = getattr(e, "sending", None)
        if step is None:                 # stopped before anything went out: it stays held
            _SENDING.discard(k)
        else:                            # Stop came while it was going out: it goes, so it must be marked as sent
            keep(asyncio.ensure_future(_settle(step, x, text.strip() or x["draft"], k)))
        raise
    except BaseException:
        _SENDING.discard(k)
        raise
    _SENDING.discard(k)
    return out


async def _settle(step, x: dict, body: str, k: str) -> None:
    """After a Stop: wait for the send that could not be called back, and mark the reply as sent if it went."""
    try:
        await step
    except Exception:  # noqa: BLE001 - it did not go: it stays held
        pass
    else:
        _mark_sent(x, body)
    finally:
        _SENDING.discard(k)


async def _send(x: dict, text: str) -> str:
    body = text.strip() or x["draft"]
    # The very chat the message came from, by its id. Two people can have the same name.
    if x["source"] == "whatsapp":
        from jarvis.tools.whatsapp import whatsapp_send
        out = await whatsapp_send(x["who"], body, **({"jid": x["thread"]} if x.get("thread") else {}))
    elif x["source"] == "instagram":
        from jarvis.tools.inbox import instagram_send
        out = await instagram_send(x["who"], body, **({"thread": x["thread"]} if x.get("thread") else {}))
    elif x["source"] == "mail":
        from jarvis.tools.mail import send_reply
        out = await send_reply(sender=x.get("address") or x["who"], subject=x.get("subject", ""), body=body,
                               message_id=x.get("id", ""))   # the very mail it was drafted for
    else:
        raise ToolError("I do not know how to send that one.")
    _mark_sent(x, body)
    return out


def _mark_sent(x: dict, body: str) -> None:
    # Sending takes seconds; the away check may have saved new drafts meanwhile. Mark this one on the file as it
    # is now, so those are not written over by the copy read before the send.
    d = _load()
    for y in d.get("drafts", []):
        if y.get("key") == x.get("key") and y.get("status") == "held":
            y["status"], y["sent"] = "sent", body
            break
    _save(d)


async def drop_draft(number: int) -> str:
    d, x = _pick(int(number))
    if _send_key(x) in _SENDING:
        raise ToolError(f"The reply to {x['who']} is being sent right now, so it cannot be dropped.")
    x["status"] = "dropped"
    _save(d)
    return f"Dropped the reply to {x['who']}."


def _recipient(x: dict) -> str:
    """Who a held reply really goes to."""
    who = x["who"]
    if x["source"] == "whatsapp" and x.get("thread"):
        from jarvis.tools.whatsapp import recipient
        return recipient(who, x["thread"])             # with the end of the number when two people have this name
    if x["source"] == "instagram":
        from jarvis.tools.inbox import with_handle
        return with_handle(who, x.get("handle", ""))
    if x["source"] == "mail":
        from jarvis.tools.mail import goes_to
        return (f"{who} <{x['address']}>" if x.get("address") and who != x["address"] else who) + goes_to()
    return who


def _send_summary(i: dict) -> str:
    try:
        x = _pick(int(i.get("number", 0)))[1]
        who = _recipient(x)
        if x["source"] == "mail" and x.get("subject"):
            who += f", about {names.short(x['subject'])},"
        return f"Send to {who} on {x['source']}: {names.short(i.get('text') or x['draft'], 120)}"
    except Exception:
        return f"Send held reply {i.get('number')}"


register(Tool("set_away", "Turn away mode on or off. On: while he is away, new WhatsApp, Instagram and mail "
              "messages get a reply drafted and held (never sent). Off: he is back; tell him what is waiting.",
              schema({"away": {"type": "boolean"}}, ["away"]), "Personal", 1, set_away,
              lambda i: "Away mode on" if i.get("away") else "Away mode off"))
register(Tool("list_drafts", "List the messages that came in while he was away and the replies drafted for them. "
              "Each reply keeps its number until it is sent or dropped; the others do not move up.",
              schema({}, []), "Personal", 1, list_drafts, lambda i: "Listing held replies"))
register(Tool("send_draft", "Send one held reply, optionally with changed text. number: the one list_drafts shows "
              "for it; it stays right after others were sent or dropped ('send 1 and 2' is number 1, then number 2). Asks first.",
              schema({"number": {"type": "integer"}, "text": {"type": "string"}}, ["number"]), "Personal", 3,
              send_draft, _send_summary, resolve=resolve_draft,
              more=lambda i: f"to: {_recipient(_pick(int(i.get('number', 0)))[1])}"))
register(Tool("drop_draft", "Drop one held reply without sending. number: the one list_drafts shows for it; it stays "
              "right after others were sent or dropped ('drop 1 and 2' is number 1, then number 2).",
              schema({"number": {"type": "integer"}}, ["number"]), "Personal", 1, drop_draft,
              lambda i: f"Dropping held reply {i.get('number')}"))
