"""Unread chats outside mail: WhatsApp and Instagram.

WhatsApp: read straight from the desktop app's own chat file (ChatStorage.sqlite), opened
read-only. macOS only lets a program read it with Full Disk Access; without it, the reason is
said instead. Nothing is clicked and WhatsApp is never opened for this.

Instagram: there is no Mac app, so the web inbox is read where he is already signed in: a Safari
tab is opened on instagram.com, the inbox is asked for, and the tab is closed again. This needs
Safari's Develop > "Allow JavaScript from Apple Events". Sending a reply asks first.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import sqlite3
from pathlib import Path

from jarvis import names
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

S = {"type": "string"}
WA_DB = Path(os.path.expanduser(
    "~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite"))
APPLE_EPOCH = dt.datetime(2001, 1, 1, tzinfo=dt.timezone.utc)
IG_APP_ID = "936619743392459"          # the id instagram.com itself sends with its own inbox requests
NO_FDA = ("WhatsApp was not read: macOS needs Full Disk Access for Jarvis. Turn it on in System Settings, "
          "Privacy and Security, Full Disk Access.")


# ---------------------------------------------------------------- WhatsApp

def _cols(con, table: str) -> set[str]:
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def whatsapp_rows(db: Path = WA_DB, chats: int = 8, per_chat: int = 3) -> list[dict]:
    """Chats with unread messages, newest first, each with its last few incoming messages."""
    if not db.exists():
        raise ToolError("WhatsApp's chat file is not on this Mac. Is the WhatsApp desktop app set up?")
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        con.execute("select 1 from ZWACHATSESSION limit 1")
    except sqlite3.Error as e:
        if "authoriz" in str(e).lower() or "unable to open" in str(e).lower():
            raise ToolError(NO_FDA) from e
        raise ToolError(f"WhatsApp's chat file could not be read: {e}") from e
    try:
        sc, mc = _cols(con, "ZWACHATSESSION"), _cols(con, "ZWAMESSAGE")
        where = "ZUNREADCOUNT > 0" + (" AND IFNULL(ZARCHIVED, 0) = 0" if "ZARCHIVED" in sc else "") \
            + (" AND IFNULL(ZREMOVED, 0) = 0" if "ZREMOVED" in sc else "")
        jid = "ZCONTACTJID" if "ZCONTACTJID" in sc else "''"
        sessions = con.execute(
            f"SELECT Z_PK, ZPARTNERNAME, ZUNREADCOUNT, {jid} FROM ZWACHATSESSION WHERE {where} "
            f"ORDER BY ZLASTMESSAGEDATE DESC LIMIT ?", (chats,)).fetchall()
        mine = "IFNULL(ZISFROMME, 0) = 0" if "ZISFROMME" in mc else "1"
        rows = []
        for pk, name, unread, contact in sessions:
            msgs = con.execute(
                f"SELECT ZTEXT, ZMESSAGEDATE FROM ZWAMESSAGE WHERE ZCHATSESSION = ? AND {mine} "
                f"AND ZTEXT IS NOT NULL AND ZTEXT != '' ORDER BY ZMESSAGEDATE DESC LIMIT ?",
                (pk, min(int(unread or 1), per_chat))).fetchall()
            texts = [" ".join(str(t).split())[:200] for t, _ in reversed(msgs)]
            # the newest message of any kind: a photo or voice note has no text but is a new message all the same
            newest = con.execute(f"SELECT MAX(ZMESSAGEDATE) FROM ZWAMESSAGE WHERE ZCHATSESSION = ? AND {mine}",
                                 (pk,)).fetchone()[0]
            when = (APPLE_EPOCH + dt.timedelta(seconds=float(newest))).astimezone() if newest else None
            rows.append({"source": "whatsapp", "who": (name or "").strip() or "Unknown", "unread": int(unread or 0),
                         "texts": texts, "when": when.isoformat(timespec="minutes") if when else "",
                         "group": str(contact or "").endswith("@g.us"), "thread": str(contact or ""),
                         "stamp": str(newest or "")})
        return rows
    finally:
        con.close()


def chats_text(rows: list[dict], app: str) -> str:
    if not rows:
        return f"No unread {app} messages."
    total = sum(r.get("unread", 1) for r in rows)
    lines = [f"Unread {app}: {total} message{'s' if total != 1 else ''} in {len(rows)} chat{'s' if len(rows) != 1 else ''}."]
    for i, r in enumerate(rows, 1):
        tag = " (group)" if r.get("group") else ""
        said = " / ".join(r["texts"]) or "(a photo, voice note or other media)"
        lines.append(f"{i}. {r['who']}{tag}: {said}")
    return "\n".join(lines)


async def whatsapp_unread() -> str:
    return chats_text(await asyncio.to_thread(whatsapp_rows), "WhatsApp")


# ---------------------------------------------------------------- Instagram

_IG_JS = ("(function(){try{var x=new XMLHttpRequest();"
          "x.open('GET','/api/v1/direct_v2/inbox/?persistentBadging=true&folder=&limit=20&thread_message_limit=3',false);"
          f"x.setRequestHeader('X-IG-App-ID','{IG_APP_ID}');x.setRequestHeader('X-Requested-With','XMLHttpRequest');"
          "x.send();return x.status+' '+x.responseText;}catch(e){return 'ERR '+e;}})()")


async def _safari_js(url: str, js: str, settle: float = 0.0, keep_open: bool = False, launch: bool = False) -> str:
    """Open url in a new Safari tab, wait for it, run js there, close the tab, return the result.
    launch: start Safari if it is not running (for a page he asked to see; never for background checks)."""
    what = "Instagram" if "instagram.com/" in url else "that page"
    code, _ = await registry.sh(["pgrep", "-x", "Safari"], 5)
    if code != 0:
        if not launch:
            raise ToolError(f"Safari is not open, so {what} was not read.")
        await registry.sh(["open", "-a", "Safari"], 10)
        await asyncio.sleep(2.5)
    script = f'''
tell application "Safari"
    if (count of windows) is 0 then make new document
    set w to front window
    set keep to current tab of w
    set t to make new tab at end of tabs of w with properties {{URL:{aq(url)}}}
    set ready to ""
    repeat 40 times
        delay 0.5
        try
            set ready to (do JavaScript "document.readyState" in t)
            if ready is "complete" then exit repeat
        on error e
            if e contains "Apple Events" or e contains "JavaScript" then
                try
                    close t
                end try
                return "NOJS " & e
            end if
        end try
    end repeat
    delay {settle}
    set out to (do JavaScript {aq(js)} in t)
    {"set current tab of w to t" if keep_open else'try' + chr(10) + '        close t' + chr(10) + '    end try' + chr(10) + '    try' + chr(10) + '        set current tab of w to keep' + chr(10) + '    end try'}
    return out
end tell'''
    code, out = await registry.osa(script, timeout=45)
    if out.startswith("NOJS") or "Allow JavaScript from Apple Events" in out:
        raise ToolError(f"Safari will not let me read {what} yet. In Safari, turn on Develop, then "
                        "Allow JavaScript from Apple Events.")
    if code != 0:
        raise ToolError(f"Safari did not let me read {what}." + (
            " Allow it in System Settings, Privacy and Security, Automation." if "-1743" in out else ""))
    return out


def _ig_unread(th: dict, items: list, me: str) -> int:
    """Messages from others newer than what the viewer last saw. Without a last-seen time the thread
    is known to be unread but not by how many, so it counts as 1."""
    try:
        seen = int(((th.get("last_seen_at") or {}).get(me) or {}).get("timestamp") or 0)
    except (TypeError, ValueError):
        seen = 0
    if not seen:
        return 1
    n = 0
    for it in items:
        try:
            if int(it.get("timestamp") or 0) > seen:
                n += 1
        except (TypeError, ValueError):
            pass
    return max(1, n)


def _handle(th: dict) -> str:
    """The @name of the one person in a chat. Anybody can call himself Priya; the @name is his alone."""
    users = th.get("users") or []
    return str(users[0].get("username") or "") if len(users) == 1 and not th.get("is_group") else ""


def with_handle(who: str, handle: str) -> str:
    return f"{who} (@{handle})" if handle and handle.lower() != who.lower() else who


def parse_ig_inbox(raw: str, chats: int = 8) -> list[dict]:
    """The inbox answer from instagram.com, as rows like the WhatsApp ones (unread threads only)."""
    status, _, body = raw.partition(" ")
    if status != "200":
        if status in ("401", "403") or "login" in body[:300].lower():
            raise ToolError("Safari is not signed in to Instagram, so Instagram was not read.")
        raise ToolError(f"Instagram did not answer properly ({status[:20]}).")
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        raise ToolError("Instagram's answer could not be read.") from e
    me = str((data.get("viewer") or {}).get("pk") or (data.get("viewer") or {}).get("id") or "")
    rows = []
    for th in (data.get("inbox") or {}).get("threads") or []:
        if not th.get("read_state"):                     # 0 read, 1 unread
            continue
        items = [it for it in th.get("items") or [] if str(it.get("user_id")) != me]
        texts = []
        for it in reversed(items[:3]):
            t = it.get("text") or {"media_share": "(shared a post)", "clip": "(shared a reel)",
                                   "voice_media": "(voice note)", "media": "(photo or video)",
                                   "link": (it.get("link") or {}).get("text"), "like": "(liked)"}.get(it.get("item_type"))
            if t:
                texts.append(" ".join(str(t).split())[:200])
        who = th.get("thread_title") or ", ".join(u.get("username", "") for u in th.get("users") or []) or "Someone"
        rows.append({"source": "instagram", "who": who, "handle": _handle(th), "unread": _ig_unread(th, items, me),
                     "texts": texts, "group": bool(th.get("is_group")), "thread": str(th.get("thread_id", "")),
                     # which message is the newest one: "call me" said again tomorrow is a new message
                     "stamp": max((str(it.get("timestamp") or "") for it in items), key=lambda t: (len(t), t), default="")})
        if len(rows) >= chats:
            break
    return rows


async def instagram_rows() -> list[dict]:
    return parse_ig_inbox(await _safari_js("https://www.instagram.com/direct/inbox/", _IG_JS, settle=1.0))


async def instagram_unread() -> str:
    return chats_text(await instagram_rows(), "Instagram")


def _pick_thread(threads: list, to: str) -> dict:
    """The one existing chat meant by `to`. An exact name wins; two different chats that only partly
    match (Sam and Sam Reddy) is a question, not a guess, as it is for WhatsApp. Names match by whole words: a chat
    that only has the letters in it (Joanna for Ann) is never taken, but is named so he can say if he meant it."""
    at = re.search(r"\(@([\w.]+)\)\s*$", to)                 # "Priya (@priya.s)", as the questions name them
    if at:
        threads = [t for t in threads if _handle(t).lower() == at.group(1).lower()]
    want = " ".join((at.group(1) if at else to).lower().lstrip("@").split())

    def is_group(t: dict) -> bool:
        return bool(t.get("is_group")) or len(t.get("users") or []) > 1

    def called(t: dict) -> list[str]:
        out = [str(t.get("thread_title") or "")]
        for u in t.get("users") or []:
            out += [str(u.get("username") or ""), str(u.get("full_name") or "")]
        return [" ".join(n.lower().split()) for n in out if n.strip()]

    def label(t: dict) -> str:
        return with_handle(str(t.get("thread_title") or called(t)[0]), _handle(t))

    # A group is meant only by its own title. A person who is in it ("Maya, Ravi") is not the group.
    people = [t for t in threads if is_group(t) and any(names.within(want, n) for n in called(t)[1:])
              and not names.same(want, str(t.get("thread_title") or ""))]
    threads = [t for t in threads if t not in people]
    near = [t for t in threads if want and any(want in n for n in called(t))]
    hits = [t for t in threads if want and any(names.within(want, n) for n in called(t))]
    exact = [t for t in threads if want and any(names.same(want, n) for n in called(t))]
    if len({str(t.get("thread_id")) for t in exact}) > 1:
        solo = [t for t in exact if len(t.get("users") or []) <= 1]      # their own chat over a group they are in
        if len({str(t.get("thread_id")) for t in solo}) == 1:
            return solo[0]
        shown = ", ".join(label(t) for t in exact[:4])
        raise ToolError(f"More than one Instagram chat is called {to}: {shown}. Which one did you mean?")
    if exact:
        return exact[0]
    if len({str(t.get("thread_id")) for t in hits}) > 1:
        shown = ", ".join(label(t) for t in hits[:4])
        raise ToolError(f"More than one Instagram chat matches {to}: {shown}. Which one did you mean?")
    if not hits and near:
        shown = ", ".join(label(t) for t in near[:4])
        many = len({str(t.get("thread_id")) for t in near}) > 1
        raise ToolError(f"More than one Instagram chat matches {to}: {shown}. Which one did you mean?" if many else
                        f"No Instagram chat is called {to}. The closest is {shown}. Is that the one?")
    if not hits:
        raise ToolError(f"I cannot find an Instagram chat with {to}. I only reply in chats that already exist.")
    return hits[0]


async def _ig_thread(to: str) -> dict:
    """The existing Instagram chat meant by `to`, looked up in his inbox."""
    raw = await _safari_js("https://www.instagram.com/direct/inbox/", _IG_JS.replace("limit=20", "limit=40"), settle=1.0)
    status, _, body = raw.partition(" ")
    if status != "200":
        parse_ig_inbox(raw)                              # raises the right reason
    try:
        threads = (json.loads(body).get("inbox") or {}).get("threads") or []
    except json.JSONDecodeError as e:
        raise ToolError("Instagram's answer could not be read.") from e
    return _pick_thread(threads, to)


_IG_BOX = "document.querySelector('div[role=\"textbox\"][contenteditable=\"true\"]')"


async def instagram_send(to: str, text: str, thread: str = "") -> str:
    """Send a DM in an existing Instagram chat: the chat is opened in Safari, the text is put in
    its message box, checked, and sent. Asks first (level 3). thread: that exact chat, when it is already known."""
    if not text.strip():
        raise ToolError("What should the message say?")
    hit = {"thread_id": thread, "thread_title": to} if thread else await _ig_thread(to)
    here = f"/direct/t/{hit['thread_id']}"
    msg = json.dumps(" ".join(text.split()))
    # A draft of his already in the box would be sent along with the message, so nothing is typed on top of one.
    fill = (f"(function(){{var b={_IG_BOX};if(!b)return 'NOBOX';var m={msg};b.focus();"
            "var had=(b.innerText||'').trim();if(had&&had!==m)return 'DRAFT '+had.slice(0,200);"
            "if(!had)document.execCommand('insertText',false,m);"
            "return (b.innerText||'').trim().length?'OK':'EMPTY';})()")
    out = (await _safari_js(f"https://www.instagram.com{here}/", fill, settle=3.0, keep_open=True)).strip()
    if out.startswith("DRAFT "):
        raise ToolError(f"There is an unsent draft in that Instagram chat already: {out[6:]}. I left it alone and sent "
                        "nothing. The chat is open in Safari: send or clear the draft there, then ask me again.")
    if out != "OK":
        raise ToolError("The message did not land in Instagram's message box, so I did not send it.")

    async def press() -> None:
        # Return goes to whatever is in front, so it is pressed only with that very chat in front.
        code, said = await registry.osa(f'''
tell application "Safari" to activate
delay 0.4
tell application "System Events" to set inFront to name of first process whose frontmost is true
tell application "Safari"
    if inFront is not "Safari" or (URL of current tab of front window) does not contain {aq(here)} then return "NOTFRONT"
    do JavaScript {aq(f"var b={_IG_BOX};if(b)b.focus();")} in current tab of front window
end tell
tell application "System Events" to key code 36
return ""''', timeout=10)
        if said.strip() == "NOTFRONT":
            raise ToolError("The text is typed in the Instagram chat in Safari, but that chat was not in front, so I did "
                            "not press send.")
        if code == 124:
            raise ToolError("Safari was too slow, so I do not know if the Instagram message went. Check the chat before "
                            "sending it again.")
        if code != 0:
            raise ToolError("The text is typed in the Instagram chat in Safari but I could not press send.")
    sending = asyncio.ensure_future(press())
    with names.no_way_back(sending):
        await asyncio.shield(sending)
        await asyncio.sleep(0.8)
        code, left = await registry.osa(f'''
tell application "Safari"
    if (URL of current tab of front window) does not contain {aq(here)} then return ""
    return (do JavaScript {aq(f"(function(){{var b={_IG_BOX};return b&&(b.innerText||'').trim()==={msg}?'LEFT':'';}})()")} in current tab of front window)
end tell''', timeout=8)
    if code == 0 and left.strip() == "LEFT":
        raise ToolError("The text is still in the Instagram message box in Safari: it was not sent.")
    return f"Sent to {hit.get('thread_title') or to} on Instagram."


async def resolve_thread(inp: dict) -> dict:
    """Before the permission question: find the chat, so the question names it and the message goes to that very one."""
    if inp.get("thread") or not str(inp.get("text", "")).strip():
        return inp
    to = str(inp.get("to", ""))
    hit = await _ig_thread(to)
    return {**inp, "to": with_handle(hit.get("thread_title") or to, _handle(hit)), "thread": str(hit["thread_id"])}


register(Tool("whatsapp_unread", "List unread WhatsApp chats and their latest messages, read from the WhatsApp "
              "desktop app's own file (nothing is opened or clicked).", schema({}, []), "Personal", 1, whatsapp_unread,
              lambda i: "Reading unread WhatsApp chats"))
register(Tool("instagram_unread", "List unread Instagram DMs, read from instagram.com in Safari.", schema({}, []),
              "Personal", 1, instagram_unread, lambda i: "Reading unread Instagram DMs"))
register(Tool("instagram_send", "Reply in an existing Instagram DM chat. Asks the user first.",
              schema({"to": S, "text": S}, ["to", "text"]), "Personal", 3, instagram_send,
              lambda i: f"Send on Instagram to {i.get('to', '')}: {names.short(i.get('text', ''))}")).resolve = resolve_thread
