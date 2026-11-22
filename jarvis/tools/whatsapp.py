"""WhatsApp (the Mac app): open a chat, read it, send a message, delete the last one sent.

There is no official way to script WhatsApp, so this works it like a person would: the search
box by keyboard, the screen by sight. Before anything is sent or deleted the open chat's name is
read off the screen and must match, so a message cannot go to the wrong person. Sending and
deleting always ask first.
"""
from __future__ import annotations

import asyncio
import re

from jarvis.tools import registry, screen
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
APP = "WhatsApp"
SELF = ("me", "myself", "you", "self", "my own chat", "message yourself")


async def _is_front() -> bool:
    code, out = await registry.osa('tell application "System Events" to get name of first process whose '
                                   'frontmost is true')
    return APP.lower() in out.lower()


async def _guard() -> None:
    """Keys go to whatever app is in front. If the user clicked elsewhere, stop rather than type there."""
    if not await _is_front():
        await registry.sh(["open", "-a", APP])
        await asyncio.sleep(1.0)
        if not await _is_front():
            raise ToolError("WhatsApp is not staying in front, so I stopped. Nothing was sent.")


async def _keys(script: str) -> None:
    await _guard()
    code, out = await registry.osa(f'tell application "System Events" to {script}')
    if code != 0:
        raise ToolError("macOS is not letting me use the keyboard. Allow Jarvis in System Settings, Privacy and "
                        "Security, Accessibility.")


async def _paste(text: str) -> None:
    from jarvis.tools.apps import paste_text
    await _guard()
    await paste_text(text)


async def _window() -> tuple[float, float, float, float]:
    code, out = await registry.osa('tell application "System Events" to tell process "WhatsApp" to get '
                                   '{position, size} of front window')
    n = [float(v) for v in re.findall(r"-?\d+", out)]
    if code != 0 or len(n) < 4:
        raise ToolError("I could not find the WhatsApp window.")
    return n[0], n[1], n[2], n[3]


async def _click_words(words: str, right: bool = False, last: bool = False, below: float = 0.0) -> bool:
    """Click some words inside the WhatsApp window, found by reading the screen. False if not there."""
    await _guard()
    hit = await screen.find_text(words, region=await _window(), last=last, below=below)
    if not hit:
        return False
    await asyncio.to_thread(screen._click, hit[0], hit[1], False, right)
    return True


async def _click_box() -> None:
    """Click the message box. WhatsApp does not tell macOS where it is, but it is always at the
    bottom of the chat pane, so its place follows from the window's own position and size."""
    await _guard()
    code, out = await registry.osa('tell application "System Events" to tell process "WhatsApp" to get '
                                   '{position, size} of front window')
    n = [float(v) for v in re.findall(r"-?\d+", out)]
    if code != 0 or len(n) < 4:
        raise ToolError("I could not find the WhatsApp window.")
    await asyncio.to_thread(screen._click, n[0] + n[2] * 0.78, n[1] + n[3] - 38)
    await asyncio.sleep(0.4)


async def _windows() -> int:
    code, out = await registry.osa('tell application "System Events" to tell process "WhatsApp" to get count of windows')
    return int(out) if code == 0 and out.strip().isdigit() else 0


async def _front() -> None:
    """Bring WhatsApp up WITH a window. The app can be running with its window closed, and then plain
    `open -a` does nothing visible: the app is asked to reopen its window, and we wait for it."""
    code, out = await registry.sh(["open", "-a", APP])
    if code != 0:
        raise ToolError("WhatsApp is not installed on this Mac.")
    for attempt in range(8):
        if await _windows() > 0:
            break
        if attempt in (1, 4):
            await registry.osa(f'tell application "{APP}" to reopen')
            await registry.osa(f'tell application "{APP}" to activate')
        await asyncio.sleep(1.0)
    else:
        raise ToolError("WhatsApp is running but will not show its window. Open it once and try again.")
    await registry.osa('tell application "System Events" to tell process "WhatsApp" to set value of attribute '
                       '"AXMinimized" of window 1 to false')           # a minimized window is not shown
    await asyncio.sleep(1.0)


def find_contact(name: str, db=None) -> tuple[str, str] | None:
    """Look a person up in WhatsApp's own chat file. Returns (name as saved, phone digits), or None.

    A one-to-one chat is opened by its phone number (whatsapp://send?phone=...), which goes straight
    to the right chat. Searching the sidebar and reading the screen was the unreliable part.
    Two different people matching (Sam and Sam Reddy) is an error, not a guess; an exact name wins.
    """
    import sqlite3

    from jarvis.tools import inbox
    db = db or inbox.WA_DB
    want = re.sub(r"\s+", " ", name.lower()).strip()
    if not want:
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        rows = con.execute("SELECT ZPARTNERNAME, ZCONTACTJID FROM ZWACHATSESSION WHERE ZCONTACTJID LIKE '%@s.whatsapp.net' "
                           "AND ZPARTNERNAME IS NOT NULL AND IFNULL(ZREMOVED, 0) = 0 ORDER BY ZLASTMESSAGEDATE DESC").fetchall()
        con.close()
    except sqlite3.Error:
        return None                      # no Full Disk Access or no file: fall back to searching
    hits = [(n.strip(), j.split("@")[0]) for n, j in rows if want in n.lower()]
    exact = [h for h in hits if h[0].lower() == want]
    if exact:
        return exact[0]
    if len({h[1] for h in hits}) > 1:
        names = ", ".join(sorted({h[0] for h in hits})[:4])
        raise ToolError(f"More than one chat matches {name}: {names}. Which one did you mean?")
    return hits[0] if hits else None


def name_for_number(digits: str, db=None) -> str | None:
    """The name a phone number is saved under in WhatsApp's chat file (what the chat header will show)."""
    import sqlite3

    from jarvis.tools import inbox
    db = db or inbox.WA_DB
    if not digits:
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        row = con.execute("SELECT ZPARTNERNAME FROM ZWACHATSESSION WHERE ZCONTACTJID = ? AND ZPARTNERNAME IS NOT NULL "
                          "AND IFNULL(ZREMOVED, 0) = 0", (digits + "@s.whatsapp.net",)).fetchone()
        con.close()
    except sqlite3.Error:
        return None
    return row[0].strip() if row and row[0] and row[0].strip() else None


def _same(want: str, seen: str) -> bool:
    a, b = (re.sub(r"[^\w]+", "", s.lower()) for s in (want, seen))
    return bool(a) and (a in b or b in a)


async def _open_chat(to: str) -> str:
    """Open the chat for a name or phone number. Returns the chat name as read from the screen."""
    await _front()
    digits = re.sub(r"[^\d]", "", to)
    known = None if (to.lower().strip(" ()") in SELF or (len(digits) >= 8 and not re.search(r"[A-Za-z]", to))) \
        else await asyncio.to_thread(find_contact, to)
    if known:
        to, digits = known[0], known[1]          # the name as saved, and the number that opens exactly that chat
    if known or (len(digits) >= 8 and not re.search(r"[A-Za-z]", to)):
        await registry.sh(["open", f"whatsapp://send?phone={digits}"])
        await asyncio.sleep(2.5)
    else:
        me = to.lower().strip(" ()") in SELF
        query, want = ("you", "the row whose name ends with (You)") if me else (to, f'the chat or contact named "{to}"')
        await _keys("key code 53")                                   # escape: leave any open search
        await _keys('keystroke "f" using {command down}')
        await asyncio.sleep(0.6)
        await _keys('keystroke "a" using {command down}')            # replace whatever was searched before
        # The search only reacts to real key presses, not to pasted text.
        if query.isascii():
            await _keys(f"keystroke {registry.aq(query)}")
        else:
            await _paste(query)
            await _keys('keystroke " "')
            await _keys("key code 51")
        # The list takes a few seconds to filter, and the arrow keys do not move into it, so the
        # row is found by reading the window and clicked. (below: skip the search box itself.)
        top = (await _window())[1] + 105
        for wait in (3.0, 2.5, 2.5):
            await asyncio.sleep(wait)
            if await _click_words("(You)" if me else to, below=top):
                break
        else:
            await _keys("key code 53")
            raise ToolError(f"I searched WhatsApp for {query} and could not find {to} in the results.")
        await asyncio.sleep(1.5)
        if me:
            to = "(You)"
    x, y, w, h = await _window()
    want = "(You)" if to == "(You)" else to
    # The open chat's name is in the header strip at the top of the right-hand pane.
    # The name sits at the left of the right-hand pane, about a third of the way across a wide
    # window. (It was once looked for from 40% across, which cut it off: that was the bug.)
    # The search box, which can still hold the old name, is further left and stays out of the strip.
    # A chat opened by phone number shows the saved name, or else the number: either must be in the strip.
    wants = [want]
    if not re.search(r"[A-Za-z]", to) and to != "(You)":
        saved = await asyncio.to_thread(name_for_number, digits)
        wants = ([saved] if saved else []) + ([digits[-4:]] if len(digits) >= 4 else [want])
    head = None
    for _ in range(3):
        for cand in wants:
            head = await screen.find_text(cand, region=(x + w * 0.27, y, w * 0.6, 75))
            if head:
                break
        if head:
            break
        await asyncio.sleep(1.0)
    if not head:
        raise ToolError(f"The chat for {to} did not open, so I stopped. Nothing was sent.")
    return to


async def whatsapp_read(to: str) -> str:
    seen = await _open_chat(to)
    out = await screen._vision(await screen._shot(),
                               "This is a WhatsApp chat. List the last few messages visible, oldest first, as "
                               "'Me: ...' or 'Them: ...'. Leave out phone numbers.")
    return f"Chat with {seen}:\n{out[:1800]}"


async def whatsapp_send(to: str, text: str) -> str:
    seen = await _open_chat(to)
    await _click_box()
    await _paste(text)
    await asyncio.sleep(0.6)
    x, y, w, h = await _window()
    probe = " ".join(text.split())[:24]
    typed = await screen.find_text(probe, region=(x, y, w, h), last=True)
    if not typed or typed[1] < y + h - 90:
        raise ToolError("The message did not land in the chat's typing box, so I did not send it.")
    await _keys("key code 36")
    await asyncio.sleep(1.0)
    return f"Sent to {seen} on WhatsApp."


async def whatsapp_delete_last(to: str, text: str, for_everyone: bool = True) -> str:
    seen = await _open_chat(to)
    x, y, w, h = await _window()
    probe = " ".join(text.split())[:24]
    if not await _click_words(probe, right=True, last=True, below=y + 70):
        raise ToolError(f"I cannot see a message saying {probe} in the chat with {seen}.")
    await asyncio.sleep(0.9)
    await _guard()
    menu = await screen.find_text("Delete")                      # the pop-up menu can hang outside the window
    if not menu:
        await _keys("key code 53")
        raise ToolError("The message menu did not open, so nothing was deleted.")
    await asyncio.to_thread(screen._click, menu[0], menu[1])
    await asyncio.sleep(1.2)
    for words in (["Delete for everyone", "Delete for me"] if for_everyone else ["Delete for me", "Delete"]):
        hit = await screen.find_text(words)
        if hit:
            await _guard()
            await asyncio.to_thread(screen._click, hit[0], hit[1])
            await asyncio.sleep(1.2)
            if await screen.find_text(probe, region=(x, y + 70, w, h - 160)):
                raise ToolError("I pressed delete but the message is still showing. Please check the chat.")
            return f"Deleted the message to {seen} ({words.lower()})."
    await _keys("key code 53")
    raise ToolError("The delete choices did not appear, so nothing was deleted.")


register(Tool("whatsapp_read", "Open a WhatsApp chat (by contact name, group name or phone number with country "
              "code) and read the latest messages in it. Use 'myself' for the user's own chat.", schema({"to": S}, ["to"]), "Personal", 2, whatsapp_read,
              lambda i: f"Reading WhatsApp chat with {i.get('to', '')}"))
register(Tool("whatsapp_send", "Send a WhatsApp message to a contact, group or phone number ('myself' = the user's own chat). Asks the user first.",
              schema({"to": S, "text": S}, ["to", "text"]), "Personal", 3, whatsapp_send,
              lambda i: f"WhatsApp {i.get('to', '')}: {str(i.get('text', ''))[:80]}"))
register(Tool("whatsapp_delete_last", "Delete a WhatsApp message the user sent in a chat: give the chat and the "
              "text of the message (the start of it is enough). For everyone by default. Asks the user first.",
              schema({"to": S, "text": S, "for_everyone": {"type": "boolean"}}, ["to", "text"]),
              "Personal", 3, whatsapp_delete_last,
              lambda i: f"Delete my WhatsApp message to {i.get('to', '')}: {str(i.get('text', ''))[:50]}"))
