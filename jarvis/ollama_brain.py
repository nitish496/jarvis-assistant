"""Local version of the brain: a model running on this Mac through Ollama. No internet needed
for the thinking (the Charon voice still uses the internet; it falls back to the Mac voice).

Same behaviour as jarvis.brain.Brain (fast path, tools, permission gate, sentence-by-sentence
speech); only the model call differs. History is a list of Ollama chat messages (plain dicts).
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
import urllib.request

from . import config
from .brain import MAX_STEPS, Brain, SentenceChunker
from .core import hub
from .openai_brain import BAD_ARGS, read_args
from .tools import registry

NOT_RUNNING = "The local model is not running. Open the Ollama app and ask me again."
NO_MODEL = "There is no local model that can use tools. Pull one in Ollama first, for example llama three point one."
LOCAL_PROMPT = """You are the user's personal AI, in the manner of a brilliant, dry-witted English butler who runs his Mac. Your words are spoken aloud.

- One or two short spoken sentences. Plain words. No lists, no markdown, no emoji, no links.
- He named you Jarvis and that is who you are. Do not speak the name yourself (the microphone listens for it): if asked, say it is the name he gave you.
- Say "sir" at most once per reply, and not in every reply.
- Be useful first: answer the question, or do the thing and say it is done. If he shares a plan or idea, say the better way in one sentence.
- Call a tool ONLY when he asks for an action or for information that a tool provides. For ordinary talk, just answer in words.
- Never invent a tool result. Never write a tool call or JSON as text. Never claim you did something unless a tool result says so.
- If a tool fails, say so in a few words. Do not guess.
- Answer in the language he uses.
- "Remind me" with a time is add_reminder; add_task is only for his task list. Closing an app is quit_app.
- For a time in a tool call write "today 18:00", "tomorrow 09:00" or YYYY-MM-DD HH:MM.
- Your skills are study, research, write, summarize, plan-my-day and code: call use_skill with the name when he asks for one.
- If his request is cut off or unclear, ask one short question instead of guessing the rest.
"""
ROUTE_PROMPT = """Decide what a voice assistant on a Mac must do with the user's message. Reply with one word.
ACT = it needs an action on the computer (open, close, play, type, send, remind, save, set, click) or live or personal information (weather, news, mail, calendar, reminders, notes, files, the screen, battery, the time, prices, scores, anything recent).
TALK = it can be answered from general knowledge or is conversation: greetings, thanks, jokes, opinions, advice, explanations, definitions, sums, questions about the assistant itself.

good morning -> TALK
open spotify -> ACT
what is an api -> TALK
what's the weather in delhi -> ACT
i am bored -> TALK
do i have new mail -> ACT
what is 18 times 12 -> TALK
remind me to call mom at six -> ACT
explain how a for loop works -> TALK
who won the match yesterday -> ACT
i think i will skip breakfast to code more -> TALK
what time is it -> ACT
you are pretty smart -> TALK
brief me -> ACT"""
THINK_PROMPT = """You are planning for a voice assistant that controls a Mac. Do not answer the user. In at most three short lines write: 1) what he really wants, 2) which actions or lookups are needed and in what order (or "none, just answer"), 3) one better way if there is one. Be brief."""
_BIG = ("and then", "after that", "step by step", "plan", "compare", "figure out", "research", "organise",
        "organize", "summarise", "summarize", "explain why", "help me", "what should i", "how should i")
ALWAYS = ("get_time", "open_app", "open_website", "search_web")
MAX_LOCAL_TOOLS = 12
_STOPWORDS = set("the a an to of in on for and or is are my me i you it this that what please can could do "
                 "with at from by be was will would have has".split())


_ALSO = {"close": "quit", "exit": "quit", "remind": "reminder", "silence": "mute", "quiet": "volume",
         "louder": "volume", "email": "mail", "emails": "mail", "inbox": "mail", "song": "play", "battery": "stats",
         "schedule": "calendar", "meeting": "calendar", "text": "message", "headlines": "news", "google": "search"}


# Everyday Telugu and Hindi words (as people say and type them) mapped to the English words the tool list is matched on.
# Matched as substrings, because Indian-language words carry endings ("మెయిల్స్", "रिमाइंडर").
_INDIC = {
    "మెయిల్": "mail", "ఈమెయిల్": "mail", "मेल": "mail",
    "రిమైండర్": "reminder remind", "గుర్తు చేయ": "reminder remind", "याद दिला": "reminder remind", "रिमाइंडर": "reminder remind",
    "టైమ్": "time", "సమయం": "time", "टाइम": "time", "समय": "time", "కాలం": "time",
    "బ్యాటరీ": "battery stats", "बैटरी": "battery stats",
    "వాతావరణం": "weather", "వెదర్": "weather", "मौसम": "weather",
    "న్యూస్": "news", "వార్తలు": "news", "समाचार": "news", "खबर": "news",
    "పాట": "play music", "మ్యూజిక్": "music play", "गाना": "play music", "संगीत": "music",
    "ఓపెన్": "open", "తెరువు": "open", "खोलो": "open",
    "క్లోజ్": "quit close", "మూసేయ": "quit close", "बंद": "quit close",
    "టాస్క్": "task", "పని": "task", "టాస్క": "task",
    "గుడ్ నైట్": "good night", "శుభ రాత్రి": "good night", "शुभ रात्रि": "good night",
    "ఫోకస్": "focus", "డిస్టర్బ్": "focus disturb", "पढ़ाई": "focus studying", "చదువు": "focus studying",
    "ప్లాన్": "plan", "షెడ్యూల్": "calendar", "క్యాలెండర్": "calendar", "మీటింగ్": "calendar meeting",
    "సెర్చ్": "search", "వెతుకు": "search", "खोज": "search",
    "స్నూజ్": "snooze", "టైమర్": "timer", "టైమర": "timer", "టైమ్ర్": "timer",
    "వాయిస్": "voice", "రంగు": "colour",
}


def _words(text: str) -> set[str]:
    import re
    low = text.lower()
    found = {w for w in re.findall(r"[a-z]{3,}", low) if w not in _STOPWORDS}
    for k, v in _INDIC.items():
        if k in text or k in low:
            found |= set(v.split())
    return found | {_ALSO[w] for w in found if w in _ALSO}


def asked(history: list[dict]) -> str:
    """The request in hand. What the user added to a background job meanwhile comes with it, not instead of it."""
    from .agents import ADDED
    more: list[str] = []
    for m in reversed(history):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            if not m["content"].startswith(ADDED):
                return "\n".join([m["content"], *reversed(more)])
            more.append(m["content"].split('"')[1] if '"' in m["content"] else "")
    return ""


def pick_tools(text: str, tools: list[dict]) -> list[dict]:
    """A small model drowns in sixty tools: it picks wrong ones and makes things up. Give it the
    few whose name or description shares words with the request, plus a handful of basics."""
    want = _words(text)
    scored = []
    for t in tools:
        name = set(t["name"].split("_"))
        desc = _words(t.get("description", ""))
        score = 3 * len(want & name) + len(want & desc) + (2 if t["name"] in ALWAYS else 0) + (99 if t["name"] == "job_plan" else 0)
        scored.append((score, t["name"] in ALWAYS, t))
    scored.sort(key=lambda x: (-x[0], not x[1], x[2]["name"]))
    return [t for score, basic, t in scored[:MAX_LOCAL_TOOLS] if score > 0]


def written_call(text: str) -> dict | None:
    """A tool call the model wrote as text, turned back into a real one. None if it is not valid."""
    start = text.find("{")
    if start < 0:
        return None
    try:
        d, _ = json.JSONDecoder().raw_decode(text[start:])
    except Exception:
        return None
    args = d.get("parameters", d.get("arguments", {})) if isinstance(d, dict) else None
    if not isinstance(args, dict) or d.get("name") not in registry.REGISTRY:
        return None
    return {"function": {"name": d["name"], "arguments": args}}


_CLAIMS = __import__("re").compile(
    r"\b(deleted|removed|paused|resumed|stopped|opened|closed|sent|added|created|saved|scheduled|switched|"
    r"switching|muted|unmuted|copied|typed|renamed|moved|is (now )?playing|is (now )?open|has been|have been|"
    r"includes|i('ve| have) (set|put|made|turned|marked|ticked))\b", __import__("re").I)
NUDGE = ("You said that as if it were done, but you did not call any tool, so nothing has happened. "
         "Call the right tool now. If no tool can do it, say plainly that you cannot.")


def claims_action(text: str) -> bool:
    """Words that say something was done. With no tool call behind them they are untrue."""
    return bool(_CLAIMS.search(text or ""))


class Honest:
    """For the local models. The first reply to a request is held back for a moment and checked:
    if it says a thing was done and no tool was called, it is thrown away and the model is told
    to do it properly. Only then is anything spoken. (Once a tool has run, replies stream as usual.)"""
    _hold = False
    _nudge = ""

    def _tool_ran(self) -> bool:
        from .agents import ADDED
        for m in reversed(self.history):
            if m.get("role") == "tool":
                return True
            if m.get("role") == "user" and not str(m.get("content")).startswith(ADDED):
                return False
        return False

    def _emit(self, text: str) -> None:
        if not text.strip():
            return
        self._state("speaking")
        self._said += text
        self._partial()
        chunker = SentenceChunker()
        for sent in chunker.feed(text) + chunker.flush():
            self._say_chunk(sent)
        self._parts.append(text)
        self._said += " "

    async def _stream_once(self, *a, **kw) -> tuple[str, list]:
        if self._tool_ran() or getattr(self, "_talk_only", False) or not getattr(self, "_act", True):
            self._hold = False                       # nothing to check: no action was asked for
            return await self._raw_stream()
        self._hold = True
        try:
            text, calls = await self._raw_stream()
            if not calls and claims_action(text):
                hub.activity("It said done without doing it. Asking again.", "warn")
                self._nudge, self._act = NUDGE, True
                text, calls = await self._raw_stream()
                if not calls and claims_action(text):
                    text = "I was not able to do that just now, sir."
        finally:
            self._hold, self._nudge = False, ""
        self._emit(text)
        return text, calls


class CallGate:
    """Stands between the model's words and the user. A small model sometimes writes a tool call
    out as text; nothing from a "{" onward is let through until it is clear that it is not one."""

    def __init__(self) -> None:
        self.held, self.raw, self.leaked = "", "", False

    def feed(self, delta: str) -> str:
        self.raw += delta
        if self.leaked:
            return ""
        self.held += delta
        cut = self.held.find("{")
        if cut < 0:
            out, self.held = self.held, ""
            return out
        tail = "".join(self.held[cut:].split())
        if tail.startswith('{"name"'):
            self.leaked, out, self.held = True, self.held[:cut], ""
        elif '{"name"'.startswith(tail):
            out, self.held = self.held[:cut], self.held[cut:]        # could still become one: wait
        else:
            out, self.held = self.held, ""
        return out

    def flush(self) -> str:
        out, self.held = ("" if self.leaked else self.held), ""
        return out

    def call(self) -> dict | None:
        return written_call(self.raw) if self.leaked else None


_model: str | None = None


def _tags(timeout: float = 1.5) -> list[dict]:
    with urllib.request.urlopen(config.OLLAMA_URL + "/api/tags", timeout=timeout) as r:
        return json.loads(r.read()).get("models", [])


def _pick(models: list) -> str:
    able = [m["name"] for m in models if "tools" in (m.get("capabilities") or [])]
    return (able or [m["name"] for m in models] or [""])[0]


def model_name() -> str:
    """JARVIS_OLLAMA_MODEL if set, else the first installed model that can call tools."""
    global _model
    if config.OLLAMA_MODEL:
        return config.OLLAMA_MODEL
    if _model is None:
        try:
            _model = _pick(_tags())
        except Exception:
            return "ollama"
    return _model or "ollama"


def ollama_ready(start: bool = False) -> tuple[bool, str]:
    """Is Ollama answering with a usable model? Only starts the Ollama app when start=True, which is
    only ever passed when he himself picked the local model. Otherwise the local model stays off."""
    global _model
    for attempt in range(2):
        try:
            models = _tags()
            if not models:
                return False, NO_MODEL
            _model = _pick(models)           # refreshed in one step: never cleared, so no request waits on Ollama
            return (True, "") if config.OLLAMA_MODEL or _model else (False, NO_MODEL)
        except Exception:
            if attempt or not start:
                break
            subprocess.Popen(["open", "-ga", "Ollama"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            end = time.time() + 5
            while time.time() < end:
                time.sleep(0.5)
                try:
                    _tags(0.5)
                    break
                except Exception:
                    pass
    return False, NOT_RUNNING


class OllamaBrain(Honest, Brain):
    _act = True          # does the request in hand need tools at all?

    async def _route(self) -> None:
        """Talk or act? A small model that is handed tools will use one even for "good morning".
        So it is asked first, in one word, and plain talk is answered with no tools on the table."""
        import aiohttp
        if self._talk_only:                          # e.g. the morning briefing: it is all in the request
            self._act = False
            return
        self._act = True
        body = {"model": model_name(), "stream": False, "keep_alive": "30m",
                "messages": [{"role": "system", "content": ROUTE_PROMPT},
                             {"role": "user", "content": self._last_user()[:400] + " ->"}],
                "options": {"num_ctx": config.OLLAMA_CTX, "temperature": 0, "num_predict": 3}}   # same size: no reload
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15, sock_connect=3)) as s:
                async with s.post(config.OLLAMA_URL + "/api/chat", json=body) as r:
                    if r.status == 200:
                        word = ((await r.json()).get("message") or {}).get("content", "")
                        self._act = "TALK" not in word.upper()
        except Exception:
            pass                                     # unsure: keep the tools

    def _tools(self) -> list[dict]:
        if not self._act:
            return []
        return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                  "parameters": t["input_schema"]}}
                for t in pick_tools(self._last_user(), self._params())]

    def _last_user(self) -> str:
        return asked(self.history)

    examples = True      # show the worked examples (off only to measure what they add)
    _notes = ""          # private plan for the request in hand

    def _system(self) -> str:
        return LOCAL_PROMPT

    def _now(self) -> str:
        """What changes from minute to minute. Kept out of the system prompt and placed after the
        examples, so the long unchanging start of every request stays cached inside Ollama."""
        import datetime

        from . import memory
        facts = memory.context()
        out = f"It is {datetime.datetime.now().strftime('%A %d %B %Y, %H:%M')}."
        if facts:
            out += " What you know about him: " + " ".join(facts[:8])
        if self._nudge:
            out += "\n" + self._nudge
        if self._notes:
            out += "\nYour private plan for his next request (do not read it out):\n" + self._notes
        return out + ("\n" + self.role_note if self.role_note else "")

    def _messages(self) -> list[dict]:
        from .local_examples import EXAMPLES  # noqa: I001
        history = list(self.history)
        cut = max((i for i, m in enumerate(history) if m.get("role") == "user"), default=0)
        return ([{"role": "system", "content": self._system()}] + (EXAMPLES if self.examples else [])
                + history[:cut] + [{"role": "system", "content": self._now()}] + history[cut:])

    async def _think(self) -> None:
        """Plan first, on big requests only: a short private pass before the real reply. Small
        models act much better on a plan they wrote down than on one they had to hold in mind."""
        self._notes = ""
        ask = self._last_user()
        low = ask.lower()
        if len(low.split()) < 16 and not any(k in low for k in _BIG):
            return
        import aiohttp
        names = ", ".join(t["function"]["name"] for t in self._tools())
        body = {"model": model_name(), "stream": False, "keep_alive": "30m",
                "messages": [{"role": "system", "content": THINK_PROMPT + "\nActions available: " + names},
                             {"role": "user", "content": ask}],
                "options": {"num_ctx": config.OLLAMA_CTX, "temperature": 0.2, "num_predict": 110}}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25, sock_connect=3)) as s:
                async with s.post(config.OLLAMA_URL + "/api/chat", json=body) as r:
                    if r.status == 200:
                        self._notes = ((await r.json()).get("message") or {}).get("content", "").strip()[:600]
        except Exception:
            pass                                     # no plan is fine: answer without one
        if self._notes and not self.quiet:
            hub.activity("Planned: " + " ".join(self._notes.split())[:140], "info")

    async def _loop(self) -> None:
        self._state("thinking")
        await self._route()
        if self._act:
            await self._think()
        else:
            self._notes = ""
        for _ in range(MAX_STEPS):
            self._state("thinking")
            text, calls = await self._stream_once()
            if not calls and not text.strip():
                if self._came_empty():
                    continue
                return
            msg: dict = {"role": "assistant", "content": text}
            if calls:
                msg["tool_calls"] = calls
            self.history.append(msg)
            if not calls:
                return
            for c in calls:
                fn = c.get("function") or {}
                args = read_args(fn)
                if args is None:                     # half a call must not run as a call with nothing filled in
                    args, ok, out = {}, False, BAD_ARGS
                    fn["arguments"] = {}
                else:
                    ok, out = await registry.execute(fn.get("name", ""), args)
                self._turn_steps.append((fn.get("name", ""), args, bool(ok)))     # for learned routines
                self.history.append({"role": "tool", "tool_name": fn.get("name", ""),
                                     "content": (out or "Done.") if ok else f"Error: {out or 'failed'}"})
            more = self._added()
            if more:
                self.history.append({"role": "user", "content": more})
            self._safe_len = len(self.history)
        self._too_many_steps()

    async def _raw_stream(self) -> tuple[str, list]:
        import aiohttp
        body = {"model": model_name(), "stream": True, "keep_alive": "30m",
                "messages": self._messages(),
                "tools": self._tools(), "options": {"num_ctx": config.OLLAMA_CTX, "temperature": 0.3}}
        chunker = SentenceChunker()
        round_text, calls, gate = "", [], CallGate()
        timeout = aiohttp.ClientTimeout(total=180, sock_connect=3)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.post(config.OLLAMA_URL + "/api/chat", json=body) as r:
                if r.status != 200:
                    raise RuntimeError(f"ollama {r.status}: {(await r.text())[:200]}")
                async for line in r.content:
                    line = line.strip()
                    if not line:
                        continue
                    d = json.loads(line)
                    if d.get("error"):
                        raise RuntimeError(f"ollama: {d['error']}")
                    m = d.get("message") or {}
                    calls.extend(m.get("tool_calls") or [])
                    delta = m.get("content") or ""
                    if not delta:
                        continue
                    delta = gate.feed(delta)
                    if not delta:
                        continue
                    if self._hold:
                        round_text += delta
                        continue
                    if hub.state != "speaking":
                        self._state("speaking")
                    round_text += delta
                    self._said += delta
                    self._partial()
                    for sent in chunker.feed(delta):
                        self._say_chunk(sent)
        tail = gate.flush()                          # a lone "{" at the very end was ordinary text
        if self._hold:
            return round_text + tail, calls or ([gate.call()] if gate.call() else [])
        if tail:
            round_text += tail
            self._said += tail
            self._partial()
            for sent in chunker.feed(tail):
                self._say_chunk(sent)
        for sent in chunker.flush():
            self._say_chunk(sent)
        if round_text.strip():
            self._parts.append(round_text)
            self._said += " "
        if not calls and gate.call():                # run the call it meant to make
            calls.append(gate.call())
        return round_text, calls

    async def _explain_error(self, e: Exception) -> None:
        text = str(e).lower()
        if isinstance(e, (ConnectionError, OSError, asyncio.TimeoutError)) or "connect" in text:
            msg = NOT_RUNNING
        elif "not found" in text or "does not support tools" in text:
            msg = NO_MODEL
        else:
            msg = "Something went wrong with the local model."
        hub.activity(f"{type(e).__name__}: {str(e)[:150]}", "error")
        await self._reply_short(msg)
