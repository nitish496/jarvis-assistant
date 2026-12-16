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
import sqlite3
from pathlib import Path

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
            when = (APPLE_EPOCH + dt.timedelta(seconds=float(msgs[0][1]))).astimezone() if msgs and msgs[0][1] else None
            rows.append({"source": "whatsapp", "who": (name or "").strip() or "Unknown", "unread": int(unread or 0),
                         "texts": texts, "when": when.isoformat(timespec="minutes") if when else "",
                         "group": str(contact or "").endswith("@g.us"), "thread": str(contact or "")})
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
    code, _ = await registry.sh(["pgrep", "-x", "Safari"], 5)
    if code != 0:
        if not launch:
            raise ToolError("Safari is not open, so Instagram was not read.")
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
        raise ToolError("Safari will not let me read Instagram yet. In Safari, turn on Develop, then "
                        "Allow JavaScript from Apple Events.")
    if code != 0:
        raise ToolError("Safari did not let me read Instagram." + (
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
        rows.append({"source": "instagram", "who": who, "unread": _ig_unread(th, items, me),
                     "texts": texts, "group": bool(th.get("is_group")), "thread": str(th.get("thread_id", ""))})
        if len(rows) >= chats:
            break
    return rows


async def instagram_rows() -> list[dict]:
    return parse_ig_inbox(await _safari_js("https://www.instagram.com/direct/inbox/", _IG_JS, settle=1.0))


async def instagram_unread() -> str:
    return chats_text(await instagram_rows(), "Instagram")


def _pick_thread(threads: list, to: str) -> dict:
    """The one existing chat meant by `to`. An exact name wins; two different chats that only partly
    match (Sam and Samantha) is a question, not a guess, as it is for WhatsApp."""
    want = " ".join(to.lower().lstrip("@").split())

    def names(t: dict) -> list[str]:
        out = [str(t.get("thread_title") or "")]
        for u in t.get("users") or []:
            out += [str(u.get("username") or ""), str(u.get("full_name") or "")]
        return [" ".join(n.lower().split()) for n in out if n.strip()]

    hits = [t for t in threads if want and any(want in n for n in names(t))]
    exact = [t for t in hits if want in names(t)]
    if len({str(t.get("thread_id")) for t in exact}) > 1:
        solo = [t for t in exact if len(t.get("users") or []) <= 1]      # their own chat over a group they are in
        if len({str(t.get("thread_id")) for t in solo}) == 1:
            return solo[0]
        shown = ", ".join(str(t.get("thread_title") or names(t)[0]) for t in exact[:4])
        raise ToolError(f"More than one Instagram chat is called {to}: {shown}. Which one did you mean?")
    if exact:
        return exact[0]
    if len({str(t.get("thread_id")) for t in hits}) > 1:
        shown = ", ".join(str(t.get("thread_title") or names(t)[0]) for t in hits[:4])
        raise ToolError(f"More than one Instagram chat matches {to}: {shown}. Which one did you mean?")
    if not hits:
        raise ToolError(f"I cannot find an Instagram chat with {to}. I only reply in chats that already exist.")
    return hits[0]


async def instagram_send(to: str, text: str) -> str:
    """Send a DM in an existing Instagram chat: the chat is opened in Safari, the text is put in
    its message box, checked, and sent. Asks first (level 3)."""
    if not text.strip():
        raise ToolError("What should the message say?")
    raw = await _safari_js("https://www.instagram.com/direct/inbox/", _IG_JS.replace("limit=20", "limit=40"), settle=1.0)
    status, _, body = raw.partition(" ")
    if status != "200":
        parse_ig_inbox(raw)                              # raises the right reason
    try:
        threads = (json.loads(body).get("inbox") or {}).get("threads") or []
    except json.JSONDecodeError as e:
        raise ToolError("Instagram's answer could not be read.") from e
    hit = _pick_thread(threads, to)
    msg = json.dumps(" ".join(text.split()))
    fill = ("(function(){var b=document.querySelector('div[role=\"textbox\"][contenteditable=\"true\"]');"
            "if(!b)return 'NOBOX';b.focus();document.execCommand('insertText',false," + msg + ");"
            "return (b.innerText||'').trim().length?'OK':'EMPTY';})()")
    out = await _safari_js(f"https://www.instagram.com/direct/t/{hit['thread_id']}/", fill, settle=3.0, keep_open=True)
    if out.strip() != "OK":
        raise ToolError("The message did not land in Instagram's message box, so I did not send it.")
    code, err = await registry.osa('tell application "Safari" to activate\ndelay 0.4\n'
                                   'tell application "System Events" to key code 36', timeout=10)
    if code != 0:
        raise ToolError("The text is typed in the Instagram chat in Safari but I could not press send.")
    return f"Sent to {hit.get('thread_title') or to} on Instagram."


register(Tool("whatsapp_unread", "List unread WhatsApp chats and their latest messages, read from the WhatsApp "
              "desktop app's own file (nothing is opened or clicked).", schema({}, []), "Personal", 1, whatsapp_unread,
              lambda i: "Reading unread WhatsApp chats"))
register(Tool("instagram_unread", "List unread Instagram DMs, read from instagram.com in Safari.", schema({}, []),
              "Personal", 1, instagram_unread, lambda i: "Reading unread Instagram DMs"))
register(Tool("instagram_send", "Reply in an existing Instagram DM chat. Asks the user first.",
              schema({"to": S, "text": S}, ["to", "text"]), "Personal", 3, instagram_send,
              lambda i: f"Send on Instagram to {i.get('to', '')}: {i.get('text', '')[:80]}"))
