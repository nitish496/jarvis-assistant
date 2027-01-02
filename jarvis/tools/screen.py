"""Eyes and a hand: look at the screen (a screenshot read by the Gemini vision model), click on
something by describing it, read the web page that is open. Needs the Screen Recording permission."""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import uuid

from jarvis import config
from jarvis.core import hub
from jarvis.tools import registry
from jarvis.tools.registry import NotDone, Tool, ToolError, register, schema
from jarvis.tools.riskwords import Risk, click_acts, new, request

S = {"type": "string"}
NO_SCREEN = ("macOS is not letting me see the screen. Allow Jarvis in System Settings, Privacy and Security, "
             "Screen Recording, then restart me.")
# Clicking something that sends, pays, deletes or gives permission asks first.
RISK = Risk("sign out|log out|install|empty")
# In a terminal or a code editor these run something too ("Terminal > Run Selected Text", "Edit > Paste").
_RUNS_TARGET = re.compile(r"\b(run|execute|debug|debugging|build|paste)\b", re.I)
BROWSERS = ("Safari", "Brave Browser", "Google Chrome", "Arc", "Microsoft Edge")


async def _capture() -> str:
    """Full-resolution screenshot on disk. The caller removes it."""
    path = os.path.join(tempfile.gettempdir(), f"jarvis_screen_{os.getpid()}_{uuid.uuid4().hex}.jpg")
    code, out = await registry.sh(["screencapture", "-x", "-t", "jpg", path], timeout=10)
    if code != 0 or not os.path.exists(path):
        raise ToolError(NO_SCREEN)
    return path


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _rm(*paths: str) -> None:
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


async def _shot() -> bytes:
    path = await _capture()
    try:
        await registry.sh(["sips", "-Z", "1600", path], timeout=10)      # smaller = faster to read
        return _read(path)
    finally:
        _rm(path)


LOCAL_ONLY = ("I can't do that on the local model: it would send your screen or file to Google. "
              "Say 'switch to the cloud model' to allow it.")


async def _vision(image: bytes, prompt: str, sharp: bool = False) -> str:
    if hub.provider == "local":
        raise ToolError(LOCAL_ONLY)
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise ToolError("Seeing the screen needs the Gemini key.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=25000))
    last: Exception | None = None
    # sharp=True (finding where to click) puts the stronger model first; reading text uses the fast one.
    models = config.VISION_MODELS if sharp else [config.GEMINI_MODEL] + list(config.GEMINI_BACKUPS)
    mime = "image/png" if image.startswith(b"\x89PNG") else "image/jpeg"     # phone screenshots are PNG
    for model in models:
        try:
            r = await client.aio.models.generate_content(
                model=model, contents=[types.Part.from_bytes(data=image, mime_type=mime), prompt])
            return (r.text or "").strip()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
    raise ToolError(f"The vision model did not answer: {str(last)[:120]}")


async def look_at_screen(question: str = "") -> str:
    q = question or "Describe what is on this screen: the app in front, and the main content."
    out = await _vision(await _shot(), q + "\nAnswer in plain short sentences. Read out exact text when asked.")
    if not out:
        raise ToolError("I could not make out the screen.")
    return out[:3000]


def _screen_size() -> tuple[float, float]:
    import Quartz
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return float(b.size.width), float(b.size.height)


def _click(x: float, y: float, double: bool = False, right: bool = False) -> None:
    import time

    import Quartz
    down, up, btn = ((Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)
                     if right else
                     (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft))
    move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), btn)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
    time.sleep(0.02)        # the pointer must land before the press; 20 ms was enough in measurement
    for n in range(2 if double else 1):
        for kind in (down, up):
            ev = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), btn)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n + 1)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.02)


_ASK = ('Detect this on the screen: "{t}". Reply with ONLY JSON: {{"found": true or false, "box_2d": '
        '[ymin, xmin, ymax, xmax], "label": "<the exact text or name of what you found>"}}. '
        'box_2d is normalized to 0-1000.')
ZOOM = 0.34          # second look: this fraction of the screen around the first guess, at full sharpness


def _box(out: str) -> tuple[float, float, str] | None:
    m = re.search(r"\{.*\}", out, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
        if not d.get("found"):
            return None
        y0, x0, y1, x1 = (float(v) for v in d["box_2d"])
        return (x0 + x1) / 2000, (y0 + y1) / 2000, str(d.get("label") or "")
    except Exception:
        return None


async def locate(target: str) -> tuple[float, float, str]:
    """Where is it? Returns (x, y) in screen points and what was found.

    Two looks: the whole screen for a rough position, then a sharp close-up of that area for the
    exact centre. Measured on this Mac the single look was off by up to 50 points; the close-up
    brings that to a few points."""
    full = await _capture()
    small, crop = full + ".s.jpg", full + ".c.jpg"
    try:
        code, _ = await registry.sh(["sips", "-Z", "1600", full, "--out", small], timeout=10)
        if code != 0 or not os.path.exists(small):
            small = full                                 # resize failed: read the full-size shot instead
        first = _box(await _vision(_read(small), _ASK.format(t=target), sharp=True))
        if first is None:
            raise ToolError(f"I cannot see {target} on the screen.")
        fx, fy, label = first
        code, dims = await registry.sh(["sips", "-g", "pixelWidth", "-g", "pixelHeight", full])
        sizes = re.findall(r"pixel(?:Width|Height): (\d+)", dims) if code == 0 else []
        if len(sizes) != 2:                              # cannot size the close-up: keep the first look
            w, h = _screen_size()
            return fx * w, fy * h, label
        pw, ph = (int(v) for v in sizes)
        cw, ch = int(pw * ZOOM), int(ph * ZOOM)
        ox = min(max(0, int(fx * pw - cw / 2)), pw - cw)
        oy = min(max(0, int(fy * ph - ch / 2)), ph - ch)
        code, _ = await registry.sh(["sips", "-c", str(ch), str(cw), "--cropOffset", str(oy), str(ox), full,
                                     "--out", crop], timeout=10)
        nx, ny = fx, fy
        if code == 0 and os.path.exists(crop):
            second = _box(await _vision(_read(crop), _ASK.format(t=target), sharp=True))
            if second is not None:
                nx, ny = (ox + second[0] * cw) / pw, (oy + second[1] * ch) / ph
                label = second[2] or label
        w, h = _screen_size()
        return nx * w, ny * h, label
    finally:
        _rm(full, small, crop)


def _ocr(path: str) -> list[tuple[str, object]]:
    """Every line of text in an image, read by macOS itself (on this Mac, no internet)."""
    import Quartz
    import Vision
    from Foundation import NSURL
    src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(path), None)
    img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(0)                  # accurate
    req.setUsesLanguageCorrection_(False)
    Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None).performRequests_error_([req], None)
    out = []
    for o in req.results() or []:
        c = o.topCandidates_(1)
        if c:
            out.append((str(c[0].string()), c[0]))
    return out


def _ocr_hits(path: str, text: str) -> list[tuple[float, float, str]]:
    """Centres (0-1 across, 0-1 down) of every place the words appear, whole-line matches first."""
    want = " ".join(text.lower().split())
    exact, part = [], []
    for line, cand in _ocr(path):
        low = line.lower()
        i = low.find(want)
        if i < 0:
            continue
        try:
            box, _ = cand.boundingBoxForRange_error_((i, len(want)), None)
            b = box.boundingBox()
        except Exception:
            continue
        hit = (b.origin.x + b.size.width / 2, 1 - (b.origin.y + b.size.height / 2), line)
        (exact if low.strip() == want else part).append(hit)
    return exact + part


async def find_text(text: str, region: tuple[float, float, float, float] | None = None,
                    last: bool = False, below: float = 0.0, fits=None) -> tuple[float, float, str] | None:
    """Exact screen position (in points) of some visible words. region = (x, y, w, h) in points
    limits the search to one window. last=True takes the lowest match instead of the best one.
    fits(line): only a match whose whole line passes this counts."""
    path = os.path.join(tempfile.gettempdir(), f"jarvis_ocr_{os.getpid()}_{uuid.uuid4().hex}.png")
    cmd = ["screencapture", "-x", "-t", "png"]
    if region:
        cmd += ["-R", ",".join(str(int(v)) for v in region)]
    code, out = await registry.sh(cmd + [path], timeout=10)
    if code != 0 or not os.path.exists(path):
        raise ToolError(NO_SCREEN)
    try:
        hits = await asyncio.to_thread(_ocr_hits, path, text)
    finally:
        _rm(path)
    if region:
        x0, y0, w, h = region
    else:
        x0, y0 = 0.0, 0.0
        w, h = _screen_size()
    pts = [(x0 + nx * w, y0 + ny * h, line) for nx, ny, line in hits]
    pts = [p for p in pts if p[1] >= below]                 # below = ignore matches above this height
    pts = [p for p in pts if fits is None or fits(p[2])]
    if not pts:
        return None
    return max(pts, key=lambda p: p[1]) if last else pts[0]


def _asks_words(words: str, risky: bool) -> bool:
    """Does clicking something with these words ask first? risky: they send, pay or delete. Some other words only count
    where they can run a command."""
    from jarvis.tools import apps
    if not risky and not _RUNS_TARGET.search(words):
        return False
    front = apps._note_front()
    asks = risky or apps.runs_code(front)
    if asks:
        apps._note_page(front)
    return asks


def _asks_click(i: dict) -> bool:
    target, exact = str(i.get("target", "")), str(i.get("exact_text", "") or "")
    return _asks_words(f"{target} {exact}", bool(click_acts(RISK, target, exact)))


def _asks_menu(i: dict) -> bool:
    path = str(i.get("path", ""))
    return _asks_words(path, bool(RISK.found(path)))         # a menu item always does something: no titles there


def _check_label(label: str, asked: str, front: str, menu: bool = False) -> None:
    """Raises when the thing found sends, pays, deletes or runs something that the request did not say, because then
    he was not asked about it ("Continue" that turns out to be "Continue to payment"). The title of a video or a mail with
    such a word in it is not a button (see riskwords)."""
    from jarvis.tools import apps
    words = " ".join(asked.lower().split())
    said_yes = registry.gate().get("approved")
    extra = new(RISK.found(label) if menu else RISK.acts(label, request(asked)[2]), words if said_yes or menu else "")
    if not label.strip() and not said_yes:               # it could not be read, and the request has such a word
        extra, label = RISK.found(asked), "a thing whose name I could not read"
    if apps.runs_code(front):
        extra += new([w.lower() for w in _RUNS_TARGET.findall(label)], words if said_yes else "")
    if extra:
        raise ToolError(f"What I found is '{' '.join(label.split())[:80]}', and he was not asked about that, so I did not "
                        "click it. If it is the right one, use that exact name so he is asked first.")


async def _front_to_click() -> str:
    """The app in front, by name. Refuses to click while Jarvis itself is what would be clicked: its own window is in
    front, or one of its questions is waiting (the notch shows Allow over any app). Only he answers those."""
    from jarvis.core import hub
    from jarvis.tools import apps
    if hub.has_pending_permission:
        raise NotDone("Another question is waiting for his answer, so I clicked nothing. Try again after he answers.")
    await apps._asked_front()
    front = await asyncio.to_thread(apps._front_app)
    if apps.is_self(front, await asyncio.to_thread(apps._front_url, front)):
        raise NotDone("The window in front is my own dashboard, and only he clicks there. Open the app he meant first "
                      "(open_app), then try once more.")
    return front


async def _ax_find(text: str) -> tuple[float, float, str] | None:
    """Exact position and full label of a control with this exact name in the app in front, from macOS itself
    (menu bar items, buttons, links, tabs). None if there is no such control or it takes too long."""
    try:                                              # in-process first: sees web page links in Chrome too
        from jarvis.tools import ax
        pid = ax.frontmost_pid()
        el = ax.find_control(text, pid) if pid else None
        spot = ax.center(el) if el is not None else None
        if spot:
            return spot[0], spot[1], ax.label(el)
    except Exception:
        pass
    script = f'''
tell application "System Events"
    tell (first process whose frontmost is true)
        set hits to {{}}
        try
            set hits to (menu bar items of menu bar 1 whose name is {registry.aq(text)})
        end try
        if (count of hits) is 0 then
            with timeout of 5 seconds
                set hits to (UI elements of entire contents of front window whose name is {registry.aq(text)} or title is {registry.aq(text)} or description is {registry.aq(text)})
            end timeout
        end if
        if (count of hits) is 0 then return "NONE"
        set e to item 1 of hits
        set {{px, py}} to position of e
        set {{sw, sh}} to size of e
        return (px + sw / 2) & "," & (py + sh / 2)
    end tell
end tell'''
    code, out = await registry.osa(script, timeout=7)
    nums = re.findall(r"-?\d+(?:\.\d+)?", out) if code == 0 else []
    return (float(nums[0]), float(nums[1]), text) if len(nums) >= 2 else None


_FILLER = {"the", "a", "an", "button", "link", "icon", "menu", "item", "tab", "field", "box", "on", "in", "at",
           "of", "to", "screen", "top", "bottom", "left", "right", "this", "that", "my", "your"}


def _label_guess(target: str) -> str:
    """A short label the target probably shows on screen: 'the Send button' -> 'Send'. '' if unsure."""
    words = [w for w in re.findall(r"[A-Za-z0-9'&]+", target) if w.lower() not in _FILLER]
    return " ".join(words) if 1 <= len(words) <= 2 else ""


async def click_target(target: str, double: bool = False, right: bool = False, exact_text: str = "",
                       check: bool = True, front: str = "") -> str:
    """check=False: the label is the name of a chat, whose words say nothing about what the click does."""
    asked = f"{target} {exact_text}"

    # Fastest first: macOS's own accessibility tree, in process, press without moving the mouse.
    if not right:
        name = exact_text or (re.search(r'["\u201c]([^"\u201d]{1,60})["\u201d]', target) or [None, ""])[1] \
            or _label_guess(target)
        if name and not double:
            from jarvis.tools import ax
            el = await asyncio.to_thread(ax.find_control, name)
            if el is not None:
                if check:
                    _check_label(await asyncio.to_thread(ax.label, el), asked, front)
                if await asyncio.to_thread(ax.press, el):
                    return name
    if not exact_text:                                   # a label quoted in the description: try it as the name
        q = re.search(r'["\u201c]([^"\u201d]{1,40})["\u201d]', target)
        exact_text = q.group(1) if q else ""
    if not exact_text:
        # A plain label ("Send", "Search bar") is found by reading the words on screen, about 1 s, instead of
        # two vision looks (about 5 s). Only taken when a whole line on screen reads exactly as that label.
        guess = _label_guess(target)
        if guess:
            seen = await find_text(guess)
            if seen and seen[2].strip().lower() == guess.lower():
                exact_text = guess
    hit = await _ax_find(exact_text) if exact_text else None
    if not hit and exact_text:                           # not a control macOS knows: read the screen for the words
        seen = await find_text(exact_text)
        hit = seen or None
    if hit:
        x, y, label = hit[0], hit[1], exact_text
    else:
        hit = await locate(target)
        x, y, label = hit
    if check:
        _check_label(hit[2], asked, front)
    await asyncio.to_thread(_click, x, y, bool(double), bool(right))
    return label or target


async def click_menu(path: str) -> str:
    """Click a menu item by its path, e.g. 'File > Save As...', in the app in front. One step, no screen read."""
    from jarvis.tools import ax
    front = await _front_to_click()
    el = await asyncio.to_thread(ax.find_menu_item, path)
    if el is None:
        raise ToolError(f"I could not find the menu item {path} in the app in front.")
    title = " ".join((await asyncio.to_thread(ax.label, el)).split())
    _check_label(f"{path} {title}", path, front, menu=True)
    if not await asyncio.to_thread(ax.press, el):
        pos = await asyncio.to_thread(ax.center, el)
        if pos is None:
            raise ToolError(f"Found {path} but could not press it.")
        await asyncio.to_thread(_click, pos[0], pos[1])
    top = path.rpartition(">")[0].strip()                 # say the item's own name: it may be longer than was asked
    return f"Clicked {(top + ' > ' if top else '') + title if title else path}."


async def click_on_screen(target: str, double: bool = False, right: bool = False, exact_text: str = "") -> str:
    front = await _front_to_click()
    return f"Clicked {await click_target(target, double, right, exact_text, front=front)}."


async def current_page() -> str:
    code, front = await registry.osa('tell application "System Events" to get name of first process whose '
                                     'frontmost is true')
    order = [b for b in BROWSERS if b.lower() in front.lower()] + list(BROWSERS)
    for app in order:
        code, running = await registry.osa(f'application "{app}" is running')
        if running.strip() != "true":
            continue
        tab = "current tab of front window" if app == "Safari" else "active tab of front window"
        title = "name" if app == "Safari" else "title"
        code, out = await registry.osa(f'tell application "{app}" to get (URL of {tab}) & linefeed & ({title} of {tab})')
        if code == 0 and out.strip():
            url, _, name = out.partition("\n")
            return f"{app}: {name.strip()} ({url.strip()})"
    raise ToolError("No browser window is open.")


MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
        ".heic": "image/heic", ".gif": "image/gif", ".pdf": "application/pdf", ".mp4": "video/mp4",
        ".mov": "video/quicktime", ".webm": "video/webm", ".m4v": "video/mp4", ".mp3": "audio/mp3",
        ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg"}
INLINE_MAX = 18 * 1024 * 1024


async def view_file(path: str, question: str = "") -> str:
    from jarvis.tools.files import _view_path
    p = str(_view_path(path))             # home, external drives, attachments; never secrets: it goes to Gemini
    if not os.path.isfile(p):
        raise ToolError(f"There is no file at {path}.")
    mime = MIME.get(os.path.splitext(path)[1].lower()) or MIME.get(os.path.splitext(p)[1].lower())   # the name he gave, else the target
    if not mime:
        raise ToolError("I can view images, PDFs, video and audio. For text or code use read_text_file.")
    if hub.provider == "local":
        raise ToolError(LOCAL_ONLY)
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise ToolError("Viewing files needs the Gemini key.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=120000))
    q = (question or "Describe this in detail: what it is and what it says or shows.") + \
        "\nAnswer in plain sentences. Quote exact text when asked for it."
    if os.path.getsize(p) <= INLINE_MAX:
        part = types.Part.from_bytes(data=await asyncio.to_thread(_read, p), mime_type=mime)
    else:                                           # big files (long videos) go up first, then are read
        f = await client.aio.files.upload(file=p, config=types.UploadFileConfig(mime_type=mime))
        for _ in range(60):
            if getattr(f.state, "name", str(f.state)) != "PROCESSING":
                break
            await asyncio.sleep(2)
            f = await client.aio.files.get(name=f.name)
        state = getattr(f.state, "name", str(f.state))
        if state != "ACTIVE":
            raise ToolError("The file could not be prepared for viewing "
                            f"({'it was still processing after two minutes' if state == 'PROCESSING' else state.lower()}).")
        part = types.Part.from_uri(file_uri=f.uri, mime_type=mime)
    last: Exception | None = None
    for model in config.VISION_MODELS:
        try:
            r = await client.aio.models.generate_content(model=model, contents=[part, q])
            return (r.text or "").strip()[:4000] or "I could not make anything of it."
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
    raise ToolError(f"The model could not read the file: {str(last)[:120]}")


register(Tool("view_file", "Look at a file and answer a question about it: images and photos, PDFs, videos, "
              "audio recordings. Give the full path. Use for anything the user attached that is not plain text.",
              schema({"path": S, "question": S}, ["path"]), "Files", 1, view_file,
              lambda i: f"Viewed {os.path.basename(str(i.get('path', '')))}"))
register(Tool("look_at_screen", "Look at the user's screen and answer a question about it (what is open, read "
              "text on a page or in an app, what an error says, where something is). Use it whenever you need "
              "to SEE something, including the content of a web page that is open.",
              schema({"question": S}), "Screen", 1, look_at_screen,
              lambda i: f"Looked at the screen: {str(i.get('question', ''))[:60]}".rstrip(": ")))
register(Tool("click_menu", "Click a menu item in the app in front by its path, e.g. 'File > Save As...' or "
              "'Edit > Select All'. One step, no screenshot. Items that send, delete or run something ask the user first.",
              schema({"path": S}, ["path"]), "Screen", 2, click_menu,
              lambda i: f"Clicking menu {i.get('path', '')}", ask=_asks_menu))
register(Tool("click_on_screen", "Click something visible on the screen, described in words (a button, link, "
              "tab, field, menu item, account name). Look first if unsure it is there. Clicking something that "
              "sends, pays or deletes asks the user first.",
              schema({"target": S, "double": {"type": "boolean"}, "right": {"type": "boolean"},
                      "exact_text": {"type": "string", "description": "If the thing has a visible label, its exact text (e.g. Send, File, Sign in). Makes the click exact."}}, ["target"]), "Screen", 3,
              click_on_screen,
              lambda i: f"Click {i.get('target', '')}" + (f" (\"{i['exact_text']}\")" if i.get("exact_text") else ""),
              ask=_asks_click))
register(Tool("current_page", "The address and title of the web page open in the browser.", schema(), "Screen", 1,
              current_page, lambda i: "Checked the open page"))
