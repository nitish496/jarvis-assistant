"""WhatsApp (the Mac app): open a chat, read it, send a message, delete the last one sent.

There is no official way to script WhatsApp, so this works it like a person would: the search
box by keyboard, the screen by sight. Before anything is sent or deleted the open chat's name is
read off the screen and must match, so a message cannot go to the wrong person. Sending and
deleting always ask first.
"""
from __future__ import annotations

import asyncio
import re
import urllib.parse

from jarvis.tools import registry, screen
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
APP = "WhatsApp"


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


async def _click_box() -> None:
    """Click the message box. WhatsApp does not tell macOS where it is, but it is always at the
    bottom of the chat pane, so its place follows from the window's own position and size."""
    await _guard()
    code, out = await registry.osa('tell application "System Events" to tell process "WhatsApp" to get '
                                   '{position, size} of front window')
    n = [float(v) for v in re.findall(r"-?\d+", out)]
    if code != 0 or len(n) < 4:
        raise ToolError("I could not find the WhatsApp window.")
    await asyncio.to_thread(screen._click, n[0] + n[2] * 0.62, n[1] + n[3] - 34)
    await asyncio.sleep(0.4)


async def _front() -> None:
    code, out = await registry.sh(["open", "-a", APP])
    if code != 0:
        raise ToolError("WhatsApp is not installed on this Mac.")
    await asyncio.sleep(1.5)


def _same(want: str, seen: str) -> bool:
    a, b = (re.sub(r"[^\w]+", "", s.lower()) for s in (want, seen))
    return bool(a) and (a in b or b in a)


async def _open_chat(to: str) -> str:
    """Open the chat for a name or phone number. Returns the chat name as read from the screen."""
    await _front()
    digits = re.sub(r"[^\d]", "", to)
    if len(digits) >= 8 and not re.search(r"[A-Za-z]", to):
        await registry.sh(["open", f"whatsapp://send?phone={digits}"])
        await asyncio.sleep(2.5)
    else:
        await _keys("key code 53")                                   # escape: leave any open search
        await _keys('keystroke "f" using {command down}')
        await asyncio.sleep(0.6)
        await _keys('keystroke "a" using {command down}')            # replace whatever was searched before
        await _paste(to)
        await asyncio.sleep(2.2)
        await _keys("key code 125")                                  # down: first result
        await asyncio.sleep(0.4)
        await _keys("key code 36")                                   # return: open it
        await asyncio.sleep(1.5)
    seen = await screen._vision(await screen._shot(),
                                "This is WhatsApp on a Mac. What is the name written in the header at the top "
                                "of the chat that is open on the right? Reply with only that name, or NONE if "
                                "no chat is open.")
    seen = seen.strip().strip('"')
    if seen.upper() == "NONE" or not seen:
        raise ToolError(f"I could not open a chat with {to}.")
    if not digits or re.search(r"[A-Za-z]", to):
        if not _same(to, seen):
            raise ToolError(f"The chat that opened is {seen}, not {to}. I stopped, nothing was sent.")
    return seen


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
    where = await screen._vision(await screen._shot(),
                                 f'This is WhatsApp on a Mac. Is the text "{text[:40]}" sitting in the message '
                                 "typing box at the bottom of the open chat, not yet sent? Answer YES or NO.")
    if not where.strip().upper().startswith("YES"):
        raise ToolError("The message did not land in the chat's typing box, so I did not send it.")
    await _keys("key code 36")
    await asyncio.sleep(1.0)
    return f"Sent to {seen} on WhatsApp."


async def whatsapp_delete_last(to: str, for_everyone: bool = True) -> str:
    seen = await _open_chat(to)
    await screen.click_target("the text of the most recent message that I sent (the lowest message bubble on "
                              "the right-hand side of the chat)", right=True)
    await asyncio.sleep(0.8)
    await screen.click_target('the "Delete" item in the pop-up menu')
    await asyncio.sleep(1.0)
    choice = '"Delete for everyone"' if for_everyone else '"Delete for me"'
    try:
        await screen.click_target(f"the {choice} button")
    except ToolError:
        await screen.click_target('the "Delete for me" button' if for_everyone else 'the "Delete" button')
        choice = '"Delete for me"'
    await asyncio.sleep(1.0)
    left = await screen._vision(await screen._shot(), "Is a delete confirmation dialog or a pop-up menu still "
                                                      "open on screen? Answer YES or NO.")
    if left.strip().upper().startswith("YES"):
        await _keys("key code 53")
        raise ToolError("I could not finish deleting it. Nothing more was changed.")
    return f"Deleted my last message to {seen} ({choice.strip(chr(34))})."


register(Tool("whatsapp_read", "Open a WhatsApp chat (by contact name, group name or phone number with country "
              "code) and read the latest messages in it.", schema({"to": S}, ["to"]), "Personal", 2, whatsapp_read,
              lambda i: f"Reading WhatsApp chat with {i.get('to', '')}"))
register(Tool("whatsapp_send", "Send a WhatsApp message to a contact, group or phone number. Asks the user first.",
              schema({"to": S, "text": S}, ["to", "text"]), "Personal", 3, whatsapp_send,
              lambda i: f"WhatsApp {i.get('to', '')}: {str(i.get('text', ''))[:80]}"))
register(Tool("whatsapp_delete_last", "Delete the last WhatsApp message the user sent in a chat (for everyone by "
              "default). Asks the user first.", schema({"to": S, "for_everyone": {"type": "boolean"}}, ["to"]),
              "Personal", 3, whatsapp_delete_last,
              lambda i: f"Delete my last WhatsApp message to {i.get('to', '')}"))
