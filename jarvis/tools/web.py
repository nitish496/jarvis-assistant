"""Web tools: search and read pages without opening a browser, weather, and opening searches
or AI chat sites (ChatGPT, Claude, Perplexity...) with the question already typed in."""
from __future__ import annotations

import html
import json
import re
import urllib.parse

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                    "Version/17.0 Safari/605.1.15"}
# Sites that accept the question in the address. {q} is the url-encoded text.
ASK_SITES = {
    "chatgpt": "https://chatgpt.com/?q={q}",
    "claude": "https://claude.ai/new?q={q}",
    "perplexity": "https://www.perplexity.ai/search?q={q}",
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "github": "https://github.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "amazon": "https://www.amazon.in/s?k={q}",
    "maps": "https://www.google.com/maps/search/{q}",
}
# Sites with no such address: open them, wait, then type into the box that has the cursor.
TYPE_SITES = {"gemini": "https://gemini.google.com/app", "copilot": "https://copilot.microsoft.com/",
              "grok": "https://grok.com/", "deepseek": "https://chat.deepseek.com/"}


_MAX_BODY = 2_000_000


_MAX_REDIRECTS = 5


def _public_ip(addr: str) -> bool:
    import ipaddress
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class _PublicResolver:
    """Resolves names to public internet addresses only. read_webpage takes any address the model gives it, so
    without this a page (or a redirect) could make Jarvis read the router, a service on this Mac or a cloud
    metadata address. The check is on the address the connection really uses, so a name that later points at a
    home-network address is refused too."""

    def __init__(self):
        from aiohttp.resolver import DefaultResolver
        self._inner = DefaultResolver()

    async def resolve(self, host, port=0, family=0):
        out = [r for r in await self._inner.resolve(host, port, family) if _public_ip(r["host"])]
        if not out:
            raise ToolError("I only read public web pages, not addresses on this Mac or the home network.")
        return out

    async def close(self):
        await self._inner.close()


def _check_public_url(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ToolError("I can only read http and https pages.")
    import ipaddress

    import yarl
    try:                                          # the host the connection will use: "１２７.0.0.1" becomes 127.0.0.1
        host = (yarl.URL(url).host or "").strip("[]").rstrip(".")
    except ValueError:
        host = ""
    if not host:
        raise ToolError("That is not a web address I can read.")
    try:
        ipaddress.ip_address(host.split("%")[0])
        literal = True
    except ValueError:
        literal = bool(re.fullmatch(r"[0-9.]+|0x[0-9a-f.x]+", host.lower()))   # 127.1, 2130706433, 0x7f.1: never public
    if literal and not _public_ip(host):
        raise ToolError("I only read public web pages, not addresses on this Mac or the home network.")
    if host.lower() == "localhost" or host.lower().endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        raise ToolError("I only read public web pages, not addresses on this Mac or the home network.")
    return url


async def _get(url: str, timeout: float = 12.0, headers: dict | None = None, public_only: bool = False) -> str:
    """Fetch a page's text. public_only: for addresses that come from the model or a page (read_webpage): every
    hop, redirects included, must be a public internet address."""
    resolver = _PublicResolver() if public_only else None
    try:
        return await _fetch(url, timeout, headers, resolver)
    finally:
        if resolver is not None:                 # the session does not close a resolver it was given
            await resolver.close()


_NOT_A_PAGE = "That link is {}, not a web page, so I cannot read it as text. Open it in the browser for him instead."


async def _fetch(url: str, timeout: float, headers: dict | None, resolver) -> str:
    import aiohttp
    public_only = resolver is not None
    connector = aiohttp.TCPConnector(resolver=resolver) if public_only else None
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout), headers=headers or UA,
                                     connector=connector) as s:
        for _ in range(_MAX_REDIRECTS + 1):
            if public_only:
                _check_public_url(url)
            async with s.get(url, allow_redirects=not public_only) as r:
                if public_only and r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    url = urllib.parse.urljoin(str(r.url), r.headers["Location"])
                    continue
                if r.status >= 400:
                    raise ToolError(f"The site answered with error {r.status}.")
                kind = r.headers.get("Content-Type", "").split(";")[0].strip().lower() if public_only else ""
                if kind and not re.search(r"^text/|html|xml|json|javascript", kind):
                    raise ToolError(_NOT_A_PAGE.format("a PDF" if kind.endswith("/pdf") else f"a file ({kind[:40]})"))
                raw = b""                                     # a page's text is in its first MB: never buffer a huge file
                while len(raw) < _MAX_BODY:
                    chunk = await r.content.read(_MAX_BODY - len(raw))
                    if not chunk:
                        break
                    raw += chunk
                if public_only and raw.startswith(b"%PDF-"):      # sent without saying so
                    raise ToolError(_NOT_A_PAGE.format("a PDF"))
                try:
                    return raw.decode(r.charset or "utf-8", errors="replace")
                except LookupError:                   # a misspelled charset ("utf8mb4"): read it as UTF-8
                    return raw.decode("utf-8", errors="replace")
        raise ToolError("That page sent me round too many redirects.")


def _text(page: str) -> str:
    # Not <form>: many sites (ASP.NET) put the whole page in one.
    page = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|select|button)\b.*?</\1>", " ", page)
    page = re.sub(r"(?s)<[^>]+>", " ", page)
    return re.sub(r"\s+", " ", html.unescape(page)).strip()


async def open_web_search(query: str) -> str:
    if not query.strip():
        raise ToolError("What should I search for?")
    url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
    from jarvis.tabs import open_page
    await open_page(url)
    return f"Opened a search for {query}."


async def search_web(query: str) -> str:
    page = await _get("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query))
    out = []
    for m in re.finditer(r'(?s)class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?'
                         r'class="result__snippet"[^>]*>(.*?)</a>', page):
        link = m.group(1)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("uddg")
        out.append(f"{_text(m.group(2))} - {_text(m.group(3))} ({q[0] if q else link})")
        if len(out) >= 5:
            break
    if not out:
        raise ToolError("The search gave nothing back. Try read_webpage on a likely site, or open_web_search.")
    return "\n".join(out)


async def read_webpage(url: str) -> str:
    if not re.match(r"https?://", url, re.I):
        url = "https://" + url
    text = _text(await _get(url, public_only=True))
    if len(text) < 80:
        raise ToolError("That page has no readable text (it may need a login or a real browser).")
    return text[:3500]


# About him, not a friend: "He lives in Pune.", "His city is Pune." Where he lives counts before where he is from.
_WHO = r"(?:he|she|they|i|(?:the )?user{name})(?: (?:currently|now|also))?"
_LIVES = (_WHO + r" (?:(?:lives?|stays?) (?:in|at)|(?:is|am|are) (?:(?:currently |now )?(?:living|staying|based) in))",
          r"(?:his|her|their|my|the user's) (?:(?:home|current) )?(?:city|town|home) is(?: in)?",
          _WHO + r" (?:is|am|are) from", r"(?:his|her|their|my) (?:home ?town) is")
_PLACE = r"\s+((?:St\. )?[A-Z][\w'-]+(?: (?:(?:de|do|da|del|of|upon) )?[A-Z][\w'-]+){0,3})"


def home_city() -> str:
    """His city: JARVIS_CITY, or a remembered fact like "He lives in Pune"."""
    from jarvis import config, memory
    if config.HOME_CITY:
        return config.HOME_CITY
    name = f"|{re.escape(config.USER_NAME)}" if config.USER_NAME else ""
    facts = memory.facts()
    for how in (x.replace("{name}", name) for x in _LIVES):
        for f in facts:
            m = re.match(r"\s*(?i:" + how + ")" + _PLACE, f)
            if m:
                return m.group(1)
    return ""


async def weather(place: str = "") -> str:
    place = place.strip() or home_city()
    data = await _get("https://wttr.in/" + urllib.parse.quote(place) + "?format=%l:+%C,+%t+(feels+%f),+rain+%p,+wind+%w",
                      headers={"User-Agent": "curl/8.4.0"})
    if "<html" in data.lower():
        raise ToolError("The weather service did not answer properly. Try search_web for the weather.")
    if re.match(r"\s*-?\d+\.\d+,-?\d+\.\d+:", data):       # only a guess from the internet address, not his city
        raise ToolError("I do not know which city he is in (the guess from the internet address is just the middle "
                        "of the country). Ask him which city, save it with remember_fact as 'He lives in <city>', "
                        "then ask the weather again with that place.")
    return data.strip()[:300]


async def ask_site(site: str, text: str) -> str:
    import asyncio
    key = site.lower().strip().replace("chat gpt", "chatgpt").replace(" ", "")
    q = urllib.parse.quote(text, safe="")         # a '/' in the words must not become part of the path
    if key in ASK_SITES:
        from jarvis.tabs import open_page
        await open_page(ASK_SITES[key].format(q=q))
        return (f"Opened {site} with that typed in. It normally sends itself; if look_at_screen shows it still "
                "sitting in the box, wait two seconds and press return.")
    if key in TYPE_SITES:
        from jarvis.tabs import open_page
        await open_page(TYPE_SITES[key])
        # Wait until the page really has a box (not a fixed guess), then type into it through the page itself.
        from jarvis.tools import browser
        for _ in range(24):
            try:
                items = json.loads(await browser._run_js(browser.INDEX_JS) or "[]")
                if any(isinstance(x, dict) and x.get("kind") == "box" for x in items):
                    break
            except (ToolError, ValueError):
                pass
            await asyncio.sleep(0.5)
        browser.LAST_CONTROLS.clear()                     # INDEX_JS above gave the page new numbers
        try:
            await browser.browser_type(text, send=True)
            return f"Opened {site} and typed it in and sent it."
        except browser.SendUnclear as e:
            return f"Opened {site} and typed it in. {e}"  # typed already: typing again would double it
        except ToolError:
            pass                                          # no box or no page scripting: type by keyboard instead
        ok, res = await registry.execute("type_text", {"text": text})
        if not ok:
            raise ToolError(res)
        ok, res = await registry.execute("press_keys", {"keys": "return"})
        return f"Opened {site} and typed it in." + ("" if ok else " It is not sent yet.")
    raise ToolError(f"I do not know {site}. Known: {', '.join(list(ASK_SITES) + list(TYPE_SITES))}. "
                    "Or use open_website, wait, type_text and press_keys.")


register(Tool("open_web_search", "Open a web search results page in the browser for the user to look at. "
              "To find facts yourself, use search_web instead.", schema({"query": S}, ["query"]),
              "Web", 2, open_web_search, lambda i: f"Searching the web for {i.get('query', '')}"))
register(Tool("search_web", "Search the web yourself and get the top results with short summaries. Use for facts, "
              "news, prices, anything that may have changed.", schema({"query": S}, ["query"]), "Web", 1,
              search_web, lambda i: f"Looked up {i.get('query', '')}"))
register(Tool("read_webpage", "Fetch a public web page and return its text (no login pages).",
              schema({"url": S}, ["url"]), "Web", 1, read_webpage, lambda i: f"Read {i.get('url', '')[:60]}"))
register(Tool("weather", "Current weather. place is optional (a city); empty = where the Mac is.",
              schema({"place": S}), "Web", 1, weather, lambda i: f"Checked the weather {i.get('place', '')}".strip()))
register(Tool("ask_site", "Type a question or prompt into a website for the user and send it: chatgpt, claude, "
              "perplexity, gemini, copilot, grok, deepseek, google, youtube, github, wikipedia, amazon, maps. "
              "Use this whenever the user says 'ask ChatGPT...', 'type this in ChatGPT', 'search YouTube for...'.",
              schema({"site": S, "text": S}, ["site", "text"]), "Web", 2, ask_site,
              lambda i: f"Asking {i.get('site', '')}: {str(i.get('text', ''))[:60]}"))
