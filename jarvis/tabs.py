"""Tabs Jarvis opened, so Jarvis can close them again.

Every page Jarvis opens (search results, a site it types into, a link he asked for) is written down
with its address and time. Tabs are closed after TAB_TTL minutes, or at once when he says "close the
tabs". Only tabs showing exactly an address Jarvis recorded are closed (query included); his own tabs on the
same site are left alone. Pages often move once loaded (a ChatGPT question becomes /c/<id>, Gmail adds #inbox),
so a few seconds after opening one, the address its tab really shows is recorded too.
"""
from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import urlparse

from jarvis import config
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

FILE = config.DATA_DIR / "tabs.json"
TAB_TTL = 20 * 60          # seconds a tab Jarvis opened may stay
SWEEP_EVERY = 120
LOAD_WAIT = 8              # seconds a page gets to load (and redirect) before its real address is read
BROWSERS = ("Safari", "Google Chrome")


def _load() -> list[dict]:
    try:
        d = json.loads(FILE.read_text())
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    config.save_text(FILE, json.dumps(items[-200:]))


def record(url: str) -> None:
    """Remember a page Jarvis opened."""
    items = [x for x in _load() if x.get("url") != url]
    items.append({"url": url, "at": time.time()})
    _save(items)


async def open_page(url: str) -> None:
    """Open a page in the browser and remember it. Use this instead of `open` directly."""
    code, out = await registry.sh(["open", url])
    if code != 0:
        raise ToolError(f"Could not open the browser: {out}")
    record(url)
    from jarvis.core import keep
    keep(asyncio.ensure_future(_learn_address(url)))


def _host(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


async def _learn_address(url: str) -> None:
    """Once the page has loaded, record the address its tab shows (the front tab of a browser on the same site)."""
    await asyncio.sleep(LOAD_WAIT)
    for app in BROWSERS:
        code, _ = await registry.sh(["pgrep", "-x", app], 5)
        if code != 0:
            continue
        tab = "current tab of front window" if app == "Safari" else "active tab of front window"
        code, out = await registry.osa(f'tell application "{app}" to get URL of {tab}', timeout=10)
        shown = out.strip() if code == 0 else ""
        if shown and shown != url and _host(shown) == _host(url):
            items = _load()                       # read now: the list may have changed while this waited
            for x in items:
                if x.get("url") == url:
                    x["seen"] = shown
            _save(items)
            return


def _match(url: str) -> list[str]:
    """The addresses a tab Jarvis opened can show: the recorded one, with or without a trailing slash. A plain
    "contains host and path" test would also close his own tabs on that site (all his Gmail or ChatGPT tabs)."""
    p = urlparse(url)
    if not p.scheme or not p.netloc:
        return []
    base = url.split("#", 1)[0]
    trimmed = base.rstrip("/")
    return sorted({base, trimmed, trimmed + "/"})


async def close_recorded(older_than: float = 0.0) -> int:
    """Close the Safari and Chrome tabs whose address Jarvis recorded. Returns how many closed."""
    items = _load()
    now = time.time()
    due = [x for x in items if now - x.get("at", 0) >= older_than]
    if not due:
        return 0
    keys = sorted({k for x in due for u in (x["url"], x.get("seen") or "") if u for k in _match(u)})
    if not keys:                                   # nothing that can name a tab: just forget these entries
        _forget(due)
        return 0
    closed = 0
    for app in BROWSERS:
        code, _ = await registry.sh(["pgrep", "-x", app], 5)
        if code != 0:
            continue
        conds = " or ".join(f"tabURL is {aq(k)}" for k in keys)
        script = f'''
tell application "{app}"
    set n to 0
    repeat with w in windows
        set i to (count of tabs of w)
        repeat while i >= 1
            set tabURL to ""
            try
                set tabURL to URL of tab i of w
            end try
            if tabURL is not "" and ({conds}) then
                close tab i of w
                set n to n + 1
            end if
            set i to i - 1
        end repeat
    end repeat
    return n
end tell'''
        code, out = await registry.osa(script, timeout=30)
        if code == 0 and out.strip().isdigit():
            closed += int(out.strip())
    _forget(due)
    return closed


def _forget(done: list[dict]) -> None:
    """Drop these entries from the list as it is now: pages recorded while the sweep was running stay."""
    gone = {(x.get("url"), x.get("at")) for x in done}
    _save([x for x in _load() if (x.get("url"), x.get("at")) not in gone])


async def sweep_forever() -> None:
    """Background: close Jarvis's own tabs once they are older than TAB_TTL."""
    await asyncio.sleep(90)
    while True:
        try:
            if _load():
                await close_recorded(older_than=TAB_TTL)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[tabs] sweep error: {e!r}")
        await asyncio.sleep(SWEEP_EVERY)


async def close_tabs() -> str:
    n = await close_recorded(0.0)
    left = len(_load())
    if n == 0 and left == 0:
        return "There are no tabs of mine open."
    return f"Closed {n} tab{'s' if n != 1 else ''} I opened." + (
        "" if n else " Some were already closed by you; nothing else was touched.")


register(Tool("close_tabs", "Close the browser tabs Jarvis opened (search results, sites, links he asked for). "
              "Never closes his own tabs.", schema({}, []), "Web", 1, close_tabs, lambda i: "Closing my tabs"))
