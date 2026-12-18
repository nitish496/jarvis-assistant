"""Read a web page the way a person sees it: opened in Safari, scripts run, prices and times filled in.

read_webpage fetches the raw page, which is empty for sites that draw their content with JavaScript
(ticket sites, shops, maps). This opens the page in a real browser tab and reads what it shows. It needs
Safari's Develop > "Allow JavaScript from Apple Events"; without it, the page is read off the screen instead.
"""
from __future__ import annotations

import asyncio
import re

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
TEXT_JS = "(document.body.innerText||'').replace(/\\s+/g,' ').trim().slice(0,6000)"


async def _read_by_eye(url: str, question: str) -> str:
    from urllib.parse import urlparse

    from jarvis.tools import screen
    host = urlparse(url).netloc.lower().removeprefix("www.")
    if not host:
        raise ToolError("That does not look like a link I can open.")
    code, out = await registry.osa(f'''
tell application "Safari"
    activate
    if (count of windows) is 0 then make new document
    set w to front window
    set t to make new tab at end of tabs of w with properties {{URL:{registry.aq(url)}}}
    set current tab of w to t
    return ((id of w) as string) & "|" & ((index of t) as string)
end tell''', timeout=20)
    if code != 0:
        raise ToolError("Safari would not open the page.")
    win, _, idx = out.strip().partition("|")
    if not win.isdigit() or not idx.isdigit():
        raise ToolError("Safari would not open the page.")
    try:
        await asyncio.sleep(7.0)
        code, now = await registry.osa(f'tell application "Safari" to get URL of current tab of window id {win}', timeout=8)
        code2, front = await registry.osa('tell application "System Events" to get name of first process whose frontmost is true', timeout=5)
        if code != 0 or host not in now.lower() or "safari" not in front.lower():
            raise ToolError("I opened the page but Safari is not showing it in front, so I did not read the screen "
                            "(it would be the wrong thing). Turn on Develop, Allow JavaScript from Apple Events in Safari "
                            "and I can read pages without looking at the screen.")
        seen = await screen.look_at_screen(question or "Read out the prices, times, names and dates shown on this page.")
    finally:
        await registry.osa(f'''
tell application "Safari"
    try
        set t to tab {idx} of window id {win}
        if (URL of t) contains {registry.aq(host)} then close t   -- the tab it opened, never his own on that site
    end try
end tell''', timeout=8)
    return ("Safari does not let me read page text yet (Develop, Allow JavaScript from Apple Events), so I read "
            "the screen instead:\n" + (seen or "Nothing readable was on the screen."))


async def read_live_page(url: str, question: str = "") -> str:
    from jarvis.tools import inbox
    url = url.strip()
    if not url:
        raise ToolError("Which page? Give me the link.")
    if not re.match(r"https?://", url, re.I):
        url = "https://" + url
    try:
        out = (await inbox._safari_js(url, TEXT_JS, settle=4.0, launch=True)).strip()
    except ToolError as e:
        if "Allow JavaScript" not in str(e):
            raise
        # No permission to run scripts in Safari: open the page in its own tab, make sure THAT tab is the
        # one in front, read it off the screen, and close only that tab.
        return await _read_by_eye(url, question)
    if len(out) < 80:
        raise ToolError("The page opened but showed almost no text. It may need a login, or it is still loading.")
    return out[:5000]


register(Tool("read_live_page", "Open a link in the browser and read what the page actually shows, including prices, "
              "ticket costs, showtimes and availability that load with scripts. Use this, not read_webpage, for "
              "shopping, tickets, bookings, maps and any page that read_webpage finds empty. Optional question says "
              "what to look for.", schema({"url": S, "question": S}, ["url"]), "Web", 2, read_live_page,
              lambda i: f"Reading the page {str(i.get('url', ''))[:60]}"))
