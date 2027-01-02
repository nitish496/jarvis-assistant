"""WhatsApp (the Mac app): open a chat, read it, send a message, delete the last one sent.

There is no official way to script WhatsApp, so this works it like a person would: the search
box by keyboard, the screen by sight. Before anything is sent or deleted the open chat's name is
read off the screen and must be the same name, so a message cannot go to the wrong person. Sending and
deleting always ask first.
"""
from __future__ import annotations

import asyncio
import re
from typing import NamedTuple

from jarvis import names
from jarvis.core import hub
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


async def _click_words(words: str, right: bool = False, last: bool = False, below: float = 0.0, region=None,
                       fits=None) -> bool:
    """Click some words inside the WhatsApp window, found by reading the screen. False if not there.
    region: only this part of the window. fits(line): the line they stand in must also pass this."""
    await _guard()
    hit = await screen.find_text(words, region=region or await _window(), last=last, below=below, fits=fits)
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


class Chat(NamedTuple):
    name: str           # as saved
    jid: str            # WhatsApp's own id: 9198...@s.whatsapp.net for a person, ...@g.us for a group
    twins: int = 0      # other chats with the same name: the name on the screen cannot tell them apart

    @property
    def digits(self) -> str:
        """The phone number that opens this chat directly; "" for a group."""
        return self.jid.split("@")[0] if self.jid.endswith("@s.whatsapp.net") else ""


def _all_chats(db=None) -> list[tuple[str, str]]:
    """(name, id) of every chat in WhatsApp's own chat file, newest first. Empty when it cannot be read."""
    import sqlite3

    from jarvis.tools import inbox
    db = db or inbox.WA_DB
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        rows = con.execute("SELECT ZPARTNERNAME, ZCONTACTJID FROM ZWACHATSESSION WHERE ZPARTNERNAME IS NOT NULL "
                           "AND ZCONTACTJID IS NOT NULL AND IFNULL(ZREMOVED, 0) = 0 "
                           "ORDER BY ZLASTMESSAGEDATE DESC").fetchall()
        con.close()
    except sqlite3.Error:
        return []                        # no Full Disk Access or no file: fall back to searching
    seen = {j: n.strip() for n, j in reversed(rows) if n.strip() and j.endswith(("@s.whatsapp.net", "@g.us", "@lid"))}
    return [(n, j) for j, n in reversed(seen.items())]


def _chats(db=None) -> list[tuple[str, str]]:
    """The same with each person once: "@lid" is a person whose number is hidden, and one that is also there with a
    number is the same chat, listed twice."""
    rows = _all_chats(db)
    people = [n for n, j in rows if j.endswith("@s.whatsapp.net")]
    return [(n, j) for n, j in rows
            if not (j.endswith("@lid") and any(names.same(n, p) for p in people))]


def _label(name: str, jid: str) -> str:
    if jid.endswith("@g.us"):
        return f"{name} (group)"
    return f"{name} (number ending {jid.split('@')[0][-4:]})" if jid.endswith("@s.whatsapp.net") else name


def find_chat(to: str, db=None, jid: str = "") -> Chat | None:
    """The one chat meant by a name, people and groups alike, or None when no chat has it.

    An exact name wins. Otherwise the name must be in the chat's name as whole words, and in one chat only. Two chats
    that fit are a question, never a guess. "Family (group)" and "Ravi (number ending 3333)", as that question lists
    them, pick one. jid: the exact chat, when it is already known (a held reply)."""
    rows = _chats(db)
    if jid:
        every = _all_chats(db)
        name = next((n for n, j in every if j == jid), to)
        if jid.endswith("@lid"):                 # listed twice (see _chats): the one with the number can be opened
            same = [j for n, j in every if names.same(n, name) and j != jid]
            if len(same) == 1 and same[0].endswith("@s.whatsapp.net"):
                return Chat(name, same[0])
        return Chat(name, jid, sum(names.same(n, name) and j != jid for n, j in rows))
    want = re.sub(r"\s+", " ", to).strip()
    end = re.search(r"\W*\b(?:number )?ending (?:in |with )?(\d{4})\W*$", want, re.I)
    if end:
        want = want[:end.start()].strip()
        rows_ = [r for r in rows if r[1].split("@")[0].endswith(end.group(1)) and not r[1].endswith("@g.us")]
    else:
        rows_ = rows
    if not want:
        return None
    hits = ([r for r in rows_ if r[0].casefold() == want.casefold()] or [r for r in rows_ if names.same(want, r[0])])
    if not hits and names.words(want)[-1:] == ["group"]:
        base = " ".join(names.words(want)[:-1])
        hits = [r for r in rows_ if r[1].endswith("@g.us") and base and names.same(base, r[0])]
    hits = hits or [r for r in rows_ if names.within(want, r[0])]
    if len(hits) > 1:
        shown = ", ".join(_label(*h) for h in hits[:4])
        raise ToolError(f"More than one chat matches {to}: {shown}. Which one did you mean?")
    if not hits:
        return None
    name, found = hits[0]
    return Chat(name, found, sum(names.same(n, name) and j != found for n, j in rows))


def find_contact(name: str, db=None) -> tuple[str, str] | None:
    """Look a person up in WhatsApp's own chat file. Returns (name as saved, phone digits), or None (also for a group).

    A one-to-one chat is opened by its phone number (whatsapp://send?phone=...), which goes straight
    to the right chat. Searching the sidebar and reading the screen was the unreliable part.
    Two chats matching (Sam and Sam Reddy) is an error, not a guess; an exact name wins.
    """
    chat = find_chat(name, db)
    return (chat.name, chat.digits) if chat and chat.digits else None


def _is_me(to: str) -> bool:
    return to.lower().strip(" ()") in SELF


def _is_number(to: str) -> bool:
    return len(re.sub(r"\D", "", to)) >= 8 and not any(c.isalpha() for c in to)


def recipient(to: str, jid: str = "") -> str:
    """Who a message for `to` would really go to, for the permission question: the name as saved, not as asked for."""
    to = str(to or "")
    try:
        if jid or not (_is_me(to) or _is_number(to)):
            chat = find_chat(to, jid=jid)
            if chat is None:
                return to
            # (another id than the one the message came from: show its number, so he can see it is the right person)
            return _label(chat.name, chat.jid) if chat.twins or not chat.digits or jid not in ("", chat.jid) else chat.name
        if _is_number(to):
            saved = name_for_number(re.sub(r"\D", "", to))
            return f"{to} ({saved})" if saved else to
    except ToolError:
        pass                             # more than one fits: the tool asks which instead of sending
    return to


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


def _readable(name: str) -> str:
    """The longest part of a name that can be read off the screen: an emoji in it is not read as text."""
    import unicodedata
    parts = "".join("\n" if unicodedata.category(c) in ("So", "Sk", "Cs", "Co", "Cn") or c in "\u200d\ufe0f" else c
                    for c in name).split("\n")
    return max((p.strip() for p in parts), key=len) or name


async def _header_shows(want: str, digits: str = "") -> bool:
    """Is the open chat the one called `want` (or, for a number, the one showing those digits)?
    The open chat's name is in the header strip at the top of the right-hand pane.
    The name sits at the left of the right-hand pane, about a third of the way across a wide
    window. (It was once looked for from 40% across, which cut it off: that was the bug.)
    The search box, which can still hold the old name, is further left and stays out of the strip.
    The whole line must be the name: "Family Doctor", or a group's member list with Family in it, is another chat."""
    x, y, w, h = await _window()
    hit = await screen.find_text(digits[-4:] if digits else _readable(want), region=(x + w * 0.27, y, w * 0.6, 75))
    if not hit:
        return False
    if want == "(You)":
        return "(you)" in hit[2].lower()
    if digits:
        seen = re.sub(r"\D", "", hit[2])
        n = min(len(seen), len(digits), 8)
        return n >= 4 and seen[-n:] == digits[-n:]
    return names.same(want, hit[2])


async def _open_chat(to: str, jid: str = "") -> str:
    """Open the chat for a name or phone number (jid: that exact chat). Returns the chat's name, checked on the screen."""
    me, number = _is_me(to) and not jid, _is_number(to) and not jid
    chat = None if me or number else await asyncio.to_thread(find_chat, to, None, jid)
    digits = re.sub(r"\D", "", to) if number else chat.digits if chat else ""
    if chat:
        to = chat.name                            # the name as saved; its number opens exactly that chat
    twins, saved = chat.twins if chat else 0, None
    if number:
        # A chat opened by phone number shows the saved name, or else the number: either must be in the header.
        saved = await asyncio.to_thread(name_for_number, digits)
        if saved:
            twins = (await asyncio.to_thread(find_chat, to, None, digits + "@s.whatsapp.net")).twins
    await _front()
    if digits:
        if twins and await _header_shows(saved or to):
            # The header would look right even if the other one stayed open.
            raise ToolError(f"Two chats are called {saved or to} and one of them is open already, so I cannot tell them "
                            "apart on the screen. Nothing was sent. Open any other chat in WhatsApp, then ask me again.")
        await registry.sh(["open", f"whatsapp://send?phone={digits}"])
        await asyncio.sleep(2.5)
    else:
        if twins:
            raise ToolError(f"More than one chat is called {to} and I cannot tell them apart on the screen, so I stopped. "
                            "Nothing was sent.")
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
            if await _click_words("(You)" if me else _readable(to), below=top,
                                  fits=None if me else lambda line: names.within(_readable(to), line)):
                break
        else:
            await _keys("key code 53")
            raise ToolError(f"I searched WhatsApp for {query} and could not find {want} in the results.")
        await asyncio.sleep(1.5)
        if me:
            to = "(You)"
    for _ in range(3):
        if number:
            if (saved and await _header_shows(saved)) or await _header_shows("", digits):
                return to
        elif await _header_shows(to):
            return to
        await asyncio.sleep(1.0)
    raise ToolError(f"The chat for {to} did not open, or the open chat has a longer name, so I stopped. Nothing was sent. "
                    "Give me the full name as WhatsApp shows it, or the phone number.")


async def whatsapp_read(to: str) -> str:
    if hub.provider == "local":
        raise ToolError(screen.LOCAL_ONLY)          # before opening: an opened chat shows as read to the sender
    seen = await _open_chat(to)
    out = await screen._vision(await screen._shot(),
                               "This is a WhatsApp chat. List the last few messages visible, oldest first, as "
                               "'Me: ...' or 'Them: ...'. Leave out phone numbers.")
    return f"Chat with {seen}:\n{out[:1800]}"


async def _box_text() -> str:
    """What is in the message box now: all of it is selected and copied. His clipboard is given back."""
    from jarvis.tools import apps
    old = await apps._clip_get()
    try:
        await apps._clip_set(b"")
        await _keys('keystroke "a" using {command down}')
        await _keys('keystroke "c" using {command down}')
        await asyncio.sleep(0.25)
        return (await apps._clip_get()).decode("utf-8", "replace").strip()
    finally:
        await apps._clip_set(old)


def _letters(text: str) -> str:
    """A text without spaces, line breaks and formatting marks: WhatsApp may show *bold* or a list its own way."""
    return "".join(names.words(text)) or "".join(text.split())


async def _landed(text: str) -> bool:
    """Is the text, and nothing else, in the message box?"""
    inside = await _box_text()
    if inside:
        return _letters(inside) == _letters(text)
    # Nothing could be copied: look for the end of the message at the bottom of the chat pane.
    x, y, w, h = await _window()
    lines = [" ".join(ln.split()) for ln in text.splitlines() if ln.strip()] or [text]
    rows = sum(1 + len(ln) // 60 for ln in lines)
    top = y + h - min(90 + 18 * (rows - 1), h * 0.5)
    for probe in dict.fromkeys((lines[-1][:24], lines[-1][-12:].strip())):
        hit = await screen.find_text(probe, region=(x + w * 0.27, y, w * 0.73, h), last=True)
        if hit and hit[1] >= top:
            return True
    return False


async def whatsapp_send(to: str, text: str, jid: str = "") -> str:
    if not text.strip():
        raise ToolError("What should the message say?")
    seen = await _open_chat(to, jid)
    await _click_box()
    draft = await _box_text()                                        # WhatsApp keeps an unsent draft per chat
    await _keys('keystroke "a" using {command down}')                # the message replaces it, so only the message goes
    await _paste(text)
    await asyncio.sleep(0.6)
    if not await _landed(text):
        await _click_box()
        await _keys('keystroke "a" using {command down}')            # leave the box as it was: a retry starts clean
        await (_paste(draft) if draft else _keys("key code 51"))
        raise ToolError("The message did not land in the chat's typing box, so I did not send it.")
    await _guard()

    async def press() -> None:
        code, _ = await registry.osa('tell application "System Events" to key code 36')
        if code != 0:
            raise ToolError("The message is typed in the chat but I could not press send.")
    sending = asyncio.ensure_future(press())
    with names.no_way_back(sending):
        await asyncio.shield(sending)
        await asyncio.sleep(1.0)
        left = await _box_text() if await _is_front() else ""
    if left and _letters(left) == _letters(text):
        raise ToolError(f"The message is typed in the chat with {seen} but WhatsApp did not send it. It is still in the box.")
    note = f" An unsent draft was in the box and I replaced it. It said: {draft[:500]}" if draft else ""
    return f"Sent to {seen} on WhatsApp.{note}"


def _menu_line(line: str) -> bool:
    """The message menu's own "Delete" or "Delete message", not "Delete chat" from the chat list's menu."""
    w = [x for x in names.words(line) if len(x) > 1]                 # (its icon can be read as a stray letter)
    return w in (["delete"], ["delete", "message"])


async def whatsapp_delete_last(to: str, text: str, for_everyone: bool = True, jid: str = "") -> str:
    seen = await _open_chat(to, jid)
    x, y, w, h = await _window()
    probe = " ".join(text.split())[:24]
    if not probe:
        raise ToolError("Which message? Give me its text.")
    # His own messages sit on the right of the chat pane. Looking only there leaves out the chat list, whose menu
    # deletes a whole chat, and what the other person wrote.
    mine = (x + w * 0.45, y + 70, w * 0.55, h - 70)
    start, whole = " ".join(names.words(probe)) or probe, len(" ".join(text.split())) <= 24

    def fits(line: str) -> bool:
        said = " ".join(names.words(line)) or line.strip()
        return said.startswith(start) and (not whole or said[len(start):len(start) + 1] in ("", " "))

    def exact(line: str) -> bool:                                    # nothing after it but the time and the ticks
        said = " ".join(names.words(line)) or line.strip()
        return fits(line) and all(len(w) == 1 or w.isdigit() or w in ("am", "pm", "edited")
                                  for w in said[len(start):].split())
    for its in ([exact, fits] if whole else [fits]):                 # "ok" itself before the start of "ok see you at six"
        if await _click_words(probe, right=True, last=True, region=mine, fits=its):
            break
    else:
        raise ToolError(f"I cannot see a message of his saying {probe} in the chat with {seen}. Nothing was deleted.")
    await asyncio.sleep(0.9)
    await _guard()
    menu = await screen.find_text("Delete")                      # the pop-up menu can hang outside the window
    if not menu or not _menu_line(menu[2]):
        await _keys("key code 53")
        raise ToolError("The message menu did not open, so nothing was deleted.")
    await asyncio.to_thread(screen._click, menu[0], menu[1])
    await asyncio.sleep(1.2)
    for words in (["Delete for everyone", "Delete for me"] if for_everyone else ["Delete for me"]):
        hit = await screen.find_text(words)
        if hit:
            await _guard()
            await asyncio.to_thread(screen._click, hit[0], hit[1])
            await asyncio.sleep(1.2)
            if await screen.find_text(probe, region=(mine[0], mine[1], mine[2], h - 160), last=True, fits=its):
                raise ToolError("I pressed delete but the message is still showing. Please check the chat.")
            return f"Deleted the message to {seen} ({words.lower()})."
    await _keys("key code 53")
    raise ToolError("The delete choices did not appear, so nothing was deleted.")


async def resolve_chat(inp: dict) -> dict:
    """Before the permission question: settle which chat is meant, so the question names it and the message goes to
    that very chat. Raises when more than one fits."""
    to = str(inp.get("to", ""))
    if inp.get("jid") or _is_me(to) or _is_number(to):
        return inp
    chat = await asyncio.to_thread(find_chat, to)
    return {**inp, "to": chat.name, "jid": chat.jid} if chat else inp


register(Tool("whatsapp_read", "Open a WhatsApp chat (by contact name, group name or phone number with country "
              "code) and read the latest messages in it. Use 'myself' for the user's own chat.", schema({"to": S}, ["to"]), "Personal", 2, whatsapp_read,
              lambda i: f"Reading WhatsApp chat with {i.get('to', '')}"))
register(Tool("whatsapp_send", "Send a WhatsApp message to a contact, group or phone number ('myself' = the user's own chat). "
              "Give the name as he said it. If more than one chat matches, the answer lists them: ask him which, then use "
              "that name exactly as listed. Asks the user first.",
              schema({"to": S, "text": S}, ["to", "text"]), "Personal", 3, whatsapp_send,
              lambda i: f"WhatsApp {recipient(i.get('to', ''), i.get('jid', ''))}: {names.short(i.get('text', ''))}")
         ).resolve = resolve_chat
register(Tool("whatsapp_delete_last", "Delete a WhatsApp message the user sent in a chat: give the chat and the "
              "text of the message (the start of it is enough). For everyone by default. Asks the user first.",
              schema({"to": S, "text": S, "for_everyone": {"type": "boolean"}}, ["to", "text"]),
              "Personal", 3, whatsapp_delete_last,
              lambda i: f"Delete my WhatsApp message to {recipient(i.get('to', ''), i.get('jid', ''))}: "
                        f"{names.short(i.get('text', ''), 50)}")).resolve = resolve_chat
