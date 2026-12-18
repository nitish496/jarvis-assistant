"""Tabs Jarvis opened, so Jarvis can close them again.

Every page Jarvis opens (search results, a site it types into, a link he asked for) is written down
with its address and time. Tabs are closed after TAB_TTL minutes, or at once when he says "close the
tabs". The rule is: when in doubt, leave the tab open. A tab is closed only when
- it is the very tab the page opened in (found a few seconds after opening) and it still shows the address Jarvis
  saw there (in Safari, where the tab is known only by its position, the address Jarvis opened or the search
  page it became), or
- it shows exactly the address Jarvis opened. Plain site addresses (a home page) are only closed the first way.
  (No "starts with" search: his own search for the same words carries the site's own extra parameters too.)
So a page that moves on by itself later (a ChatGPT answer page) may be left open; his own tabs on the same site,
and a tab he has gone on to use, are never closed.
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
LOAD_WAIT = 3              # seconds before the new tab is looked up (it exists at once; its address may still move)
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
    """Remember a page Jarvis opened. Opened again: one entry, and the tabs found for it are all kept."""
    items = _load()
    old = next((x for x in items if x.get("url") == url), None)
    items = [x for x in items if x is not old]
    keep = {"tabs": _idents(old)} if old and _idents(old) else {}
    if old and old.get("seen"):
        keep["seen"] = old["seen"]                # the first tab's landing address, for the tabs already found
    items.append({"url": url, "at": time.time(), **keep})
    _save(items)


def _idents(x: dict) -> list[dict]:
    """The tabs found for an entry (see _learn_address)."""
    found = list(x.get("tabs") or [])
    if "win" in x or "tabid" in x:                # the one-tab form an earlier version wrote
        found.append({k: x[k] for k in ("app", "win", "tab", "tabid") if k in x})
    return found


async def open_page(url: str) -> None:
    """Open a page in the browser and remember it. Use this instead of `open` directly."""
    before = await front_tab(quick=True)
    code, out = await registry.sh(["open", url])
    if code != 0:
        raise ToolError(f"Could not open the browser: {out}")
    record(url)
    track(url, before if before is not None else UNKNOWN)


UNKNOWN = {"unknown": True}       # the look before the open failed: which tab is new cannot be told


def track(url: str, before: dict | None = None) -> None:
    """Look up, in the background, the tab a page just opened in (see _learn_address). Call after record().
    before: front_tab() just before the page was opened."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    from jarvis.core import keep
    keep(asyncio.ensure_future(_learn_address(url, before)))


_SERVICES = ("google.com", "youtube.com", "microsoft.com", "live.com", "apple.com", "amazon.com")


def _same_site(a: str, b: str) -> bool:
    """Two addresses on one site: the same host (without "www."), or two hosts of one big service that moves
    between them (accounts.google.com -> mail.google.com). "Last two labels" would join every .co.uk address."""
    ha, hb = (urlparse(u).netloc.lower().split(":")[0].removeprefix("www.") for u in (a, b))
    if ha == hb:
        return True
    return any((ha == s or ha.endswith("." + s)) and (hb == s or hb.endswith("." + s)) for s in _SERVICES)


_WINDOW_ASK = {
    "Safari": '''tell application "Safari"
    if (count of windows) is 0 then return "0|0||"
    tell front window to return (index of current tab as string) & "|" & ((count of tabs) as string) & "|" & (URL of current tab) & "|" & (id as string)
end tell''',
    "Google Chrome": '''tell application "Google Chrome"
    if (count of windows) is 0 then return "0|0|||"
    tell front window to return (active tab index as string) & "|" & ((count of tabs) as string) & "|" & (URL of active tab) & "|" & (id of active tab as string) & "|" & (id as string)
end tell''',
}


async def _window(app: str, wait: float) -> dict | None:
    """A browser's front window: {"index", "count", "url", "id", "win"} (count 0: no window). None if unreadable."""
    code, out = await registry.osa(_WINDOW_ASK[app], timeout=wait)
    parts = out.strip().split("|") if code == 0 else []
    if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    win = ""
    if app != "Safari" and len(parts) >= 5:            # Chrome: ...|tab id|window id
        win, parts = parts[-1].strip(), parts[:-1]
    ident = parts[-1].strip() if len(parts) >= 4 else ""
    shown = "|".join(parts[2:-1] if len(parts) >= 4 else parts[2:]).strip()
    if app == "Safari":
        win = ident
    return {"index": int(parts[0]), "count": int(parts[1]), "url": shown, "id": ident, "win": win}


async def front_tab(quick: bool = False) -> dict | None:
    """The browser in front and its front window's current tab: {"app", "index", "count", "url", "id", "win"} (id:
    Safari's window id, Chrome's tab id; win: the window's id). {"app": name} when another app is in front.
    "others": the front window of each other running browser ({"count", "win", ...}), where a page may open too.
    None when it cannot be read (the look failed or timed out).
    quick: the look just before a page opens, which must not hold the page up (a cold browser still gets 2 s)."""
    wait = 2 if quick else 10
    # Which app is in front, and which browsers run (asked of System Events: asking a browser itself starts it)
    probe = ('tell application "System Events" to return (name of first application process whose frontmost is '
             'true) & "|" & ' + ' & "|" & '.join(f'((exists process "{b}") as string)' for b in BROWSERS))
    code, out = await registry.osa(probe, timeout=2 if quick else 5)
    if code != 0 or not out.strip():
        return None
    head = out.strip().split("|")
    app = head[0].strip()
    running = {b for b, flag in zip(BROWSERS, head[1:]) if flag.strip().lower() == "true"}
    if app in BROWSERS:
        running.add(app)
    names = [b for b in BROWSERS if b in running]
    looks = await asyncio.gather(*(_window(b, wait) for b in names))      # at the same time: one wait, not several
    seen = dict(zip(names, looks))
    if app in BROWSERS:
        if seen.get(app) is None or not seen[app]["count"]:
            return None
        res = {"app": app, **seen[app]}
    else:
        res = {"app": app}
    others = {b: w for b, w in seen.items() if b != app and w is not None}
    if others:
        res["others"] = others
    return res


async def _learn_address(url: str, before: dict | None = None) -> None:
    """Find the tab the page opened in and remember it: which tab it is (Safari: window id and position; Chrome:
    the tab's id), so it can be closed later whatever its address has become, and the address it shows now.
    Only the browser in front is read (the one the page opened in), and only when its current tab is the newest
    one in the window and the only one that came: the window had one tab fewer just before the page opened, or
    is a new window holding just that page. Otherwise it may be one of his own tabs: nothing is learned."""
    if before is None or before.get("unknown"):
        return                                    # when in doubt, learn nothing (the tab may still close by address)
    await asyncio.sleep(LOAD_WAIT)
    now = await front_tab()
    if now is None or "count" not in now or now["index"] != now["count"]:
        return                                    # no browser in front, or he is on an older tab of his own
    prior = before if before.get("app") == now["app"] and "count" in before else \
        (before.get("others") or {}).get(now["app"])
    if prior is None or (prior.get("win") and now.get("win") and prior["win"] != now["win"]):
        if now["count"] != 1:
            return                                # not the window looked at before: only a new one with just the page
    elif now["count"] != prior["count"] + 1:
        return                                    # not exactly the one new tab in that window: one may be his own
    app, ident, shown = now["app"], now["id"], now["url"]
    parts = [str(now["index"])]
    if shown and not _same_site(shown, url):
        return                                    # another site in that tab: not the page Jarvis opened
    items = _load()                               # read now: the list may have changed while this waited
    for x in items:
        if x.get("url") == url:
            if shown and shown != url:
                x["seen"] = shown
            if ident.isdigit():
                tab = {"app": app, "win": int(ident), "tab": int(parts[0])} if app == "Safari" else \
                    {"app": app, "tabid": int(ident)}
                x["tabs"] = [t for t in _idents(x) if t != tab] + [tab]
                for k in ("app", "win", "tab", "tabid"):
                    x.pop(k, None)
    _save(items)


def _host(url: str) -> str:
    return urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")


def _plain(url: str) -> bool:
    """A site's home page ("https://youtube.com/"): his own tabs show it too, so it is never searched by address."""
    p = urlparse(url)
    return p.path in ("", "/") and not p.query


def _same_page(a: str, b: str) -> bool:
    """The same address, ignoring a trailing slash. The part after "#" counts: Gmail shows each view (the inbox,
    a thread, a reply being written) only there, and a tab he has gone on to use must not look like Jarvis's.
    The browser's tidying does not count either: http or https, "www." and the case of the host ("YouTube.com"
    shows as "https://www.youtube.com/"). The case of the path does (video ids are case-sensitive)."""
    def norm(u: str) -> str:
        base, sep, frag = u.strip().partition("#")
        p = urlparse(base)
        host = p.netloc.lower().removeprefix("www.")
        rest = base[len(p.scheme) + 3 + len(p.netloc):] if p.scheme and p.netloc else base
        return host + rest.rstrip("/") + sep + frag
    return norm(a) == norm(b)


def _match(url: str) -> list[str]:
    """The addresses a tab Jarvis opened can show: the recorded one, with or without a trailing slash. A plain
    "contains host and path" test would also close his own tabs on that site (all his Gmail or ChatGPT tabs)."""
    p = urlparse(url)
    if not p.scheme or not p.netloc:
        return []
    if "#" in url:                                 # the part after "#" counts (see _same_page): that address only
        return [url]
    trimmed = url.rstrip("/")
    host = p.netloc.lower().removeprefix("www.")
    rest = trimmed[len(p.scheme) + 3 + len(p.netloc):]
    # the browser's tidying of the same address: https, "www.", the host in lower case
    tidy = {f"{s}://{h}{rest}{end}" for s in ("http", "https") for h in (host, "www." + host) for end in ("", "/")}
    return sorted({url, trimmed, trimmed + "/"} | tidy)


async def close_recorded(older_than: float = 0.0) -> int:
    """Close the Safari and Chrome tabs whose address Jarvis recorded. Returns how many closed."""
    items = _load()
    now = time.time()
    due = [x for x in items if now - x.get("at", 0) >= older_than]
    if not due:
        return 0
    # First the tabs whose identity is known (closed whatever their address is now), then an address search for
    # every entry: it finds a tab whose identity was not learned or no longer fits, and a second tab of the same page.
    closed = await _close_known(due)
    # (only the address Jarvis opened: a learned landing page such as Gmail's inbox is shown by his own tabs too)
    keys = sorted({k for x in due if not _plain(x["url"]) for k in _match(x["url"])})
    if not keys:                                   # nothing more to find by address: forget these entries
        _forget(due)
        return closed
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
            considering case
                if tabURL is not "" and ({conds}) then
                    close tab i of w
                    set n to n + 1
                end if
            end considering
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


async def _close_known(due: list[dict]) -> int:
    """Close the tabs whose identity _learn_address found, if each still shows the address Jarvis opened or saw
    there (a Safari position can shift onto another tab, and he may have gone on to use the tab). Returns how
    many closed."""
    closed = 0
    running: dict[str, bool] = {}
    found = [(x, t) for x in due for t in _idents(x)]
    # Safari tabs are found by position: close the later ones first so the earlier positions stay right.
    for x, t in sorted(found, key=lambda xt: -int(xt[1].get("tab", 0))):
        app = t.get("app")
        if app not in BROWSERS:
            continue
        if app not in running:
            running[app] = (await registry.sh(["pgrep", "-x", app], 5))[0] == 0
        if not running[app]:
            continue                               # the browser was quit: the tab is gone
        pages = [u for u in (x["url"], x.get("seen")) if u]
        if app == "Safari":
            # A position is no identity: after he closes an earlier tab it can point at one of his own showing
            # the same landing page (his Gmail inbox). So only the address Jarvis opened, or the search page it
            # became (the site adds its own parameters: "?q=python&sca_esv=..."), is closed this way.
            # A home page is never closed this way either: his own tab at that place may show it too.
            pages = [u for u in [x["url"]] if not _plain(u)] + [u for u in [x.get("seen")] if u and urlparse(u).query]
            if not pages:
                continue
            where = f"tab {int(t['tab'])} of window id {int(t['win'])}"
            code, now = await registry.osa(f'tell application "Safari" to return URL of {where}', timeout=10)
            if code == 0 and now.strip() and any(_same_page(now.strip(), u) for u in pages):
                code, _ = await registry.osa(f'tell application "Safari" to close {where}', timeout=10)
                closed += code == 0                       # Safari fails (code != 0) when there is no such tab
        else:
            tid = int(t["tabid"])
            code, now = await registry.osa(f'''
tell application "Google Chrome"
    repeat with w in windows
        repeat with t in tabs of w
            if id of t is {tid} then return URL of t
        end repeat
    end repeat
    return ""
end tell''', timeout=10)
            if code == 0 and now.strip() and any(_same_page(now.strip(), u) for u in pages):
                code, out = await registry.osa(f'''
tell application "Google Chrome"
    repeat with w in windows
        repeat with t in tabs of w
            if id of t is {tid} then
                close t
                return "1"
            end if
        end repeat
    end repeat
    return "0"
end tell''', timeout=10)
                closed += code == 0 and out.strip() == "1"   # "0": the tab was gone already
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
    had = len(_load())
    n = await close_recorded(0.0)
    if n == 0 and had == 0:
        return "There are no tabs of mine open."
    if n == 0:
        # (his own tabs are never searched for: a tab that moved on or shows a home page may be one of his)
        return ("I closed nothing: none of the tabs I opened still shows the page I opened there. They may be "
                "closed already, or show another page now, and those I left open.")
    return f"Closed {n} tab{'s' if n != 1 else ''} I opened."


register(Tool("close_tabs", "Close the browser tabs Jarvis opened (search results, sites, links he asked for). "
              "Never closes his own tabs.", schema({}, []), "Web", 1, close_tabs, lambda i: "Closing my tabs"))
