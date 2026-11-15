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
from .brain import MAX_STEPS, Brain, SentenceChunker, system_prompt
from .core import hub
from .tools import registry

NOT_RUNNING = "The local model is not running. Open the Ollama app and ask me again."
NO_MODEL = "There is no local model that can use tools. Pull one in Ollama first, for example llama three point one."
LOCAL_PROMPT = """You are the user's personal AI, in the manner of a brilliant, dry-witted English butler who runs his Mac. Your words are spoken aloud.

- One or two short spoken sentences. Plain words. No lists, no markdown, no emoji, no links. Never say your own name.
- Say "sir" at most once per reply, and not in every reply.
- Be useful first: answer the question, or do the thing and say it is done. If he shares a plan or idea, say the better way in one sentence.
- Call a tool ONLY when he asks for an action or for information that a tool provides. For ordinary talk, just answer in words.
- Never invent a tool result. Never write a tool call or JSON as text. Never claim you did something unless a tool result says so.
- If a tool fails, say so in a few words. Do not guess.
- Answer in the language he uses.
"""
ALWAYS = ("get_time", "open_app", "open_website", "search_web")
MAX_LOCAL_TOOLS = 12
_STOPWORDS = set("the a an to of in on for and or is are my me i you it this that what please can could do "
                 "with at from by be was will would have has".split())


def _words(text: str) -> set[str]:
    import re
    return {w for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in _STOPWORDS}


def pick_tools(text: str, tools: list[dict]) -> list[dict]:
    """A small model drowns in sixty tools: it picks wrong ones and makes things up. Give it the
    few whose name or description shares words with the request, plus a handful of basics."""
    want = _words(text)
    scored = []
    for t in tools:
        name = set(t["name"].split("_"))
        desc = _words(t.get("description", ""))
        score = 3 * len(want & name) + len(want & desc) + (2 if t["name"] in ALWAYS else 0)
        scored.append((score, t["name"] in ALWAYS, t))
    scored.sort(key=lambda x: (-x[0], not x[1], x[2]["name"]))
    return [t for score, basic, t in scored[:MAX_LOCAL_TOOLS] if score > 0]


_model: str | None = None


def _tags(timeout: float = 1.5) -> list[dict]:
    with urllib.request.urlopen(config.OLLAMA_URL + "/api/tags", timeout=timeout) as r:
        return json.loads(r.read()).get("models", [])


def model_name() -> str:
    """JARVIS_OLLAMA_MODEL if set, else the first installed model that can call tools."""
    global _model
    if config.OLLAMA_MODEL:
        return config.OLLAMA_MODEL
    if _model is None:
        try:
            models = _tags()
            able = [m["name"] for m in models if "tools" in (m.get("capabilities") or [])]
            _model = (able or [m["name"] for m in models] or [""])[0]
        except Exception:
            return "ollama"
    return _model or "ollama"


def ollama_ready() -> tuple[bool, str]:
    """Is Ollama answering with a usable model? Starts the Ollama app once if it is not."""
    global _model
    for attempt in range(2):
        try:
            if not _tags():
                return False, NO_MODEL
            _model = None
            return (True, "") if model_name() not in ("", "ollama") else (False, NO_MODEL)
        except Exception:
            if attempt:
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


class OllamaBrain(Brain):
    def _tools(self) -> list[dict]:
        return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                  "parameters": t["input_schema"]}}
                for t in pick_tools(self._last_user(), self._params())]

    def _last_user(self) -> str:
        for m in reversed(self.history):
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                return m["content"]
        return ""

    def _system(self) -> str:
        import datetime

        from . import memory
        facts = memory.facts()
        out = LOCAL_PROMPT + f"\nIt is {datetime.datetime.now().strftime('%A, %H:%M')}.\n"
        if facts:
            out += "What you know about him: " + " ".join(facts[:8]) + "\n"
        return out + self.role_note

    async def _loop(self) -> None:
        for _ in range(MAX_STEPS):
            self._state("thinking")
            text, calls = await self._stream_once()
            msg: dict = {"role": "assistant", "content": text}
            if calls:
                msg["tool_calls"] = calls
            self.history.append(msg)
            if not calls:
                return
            for c in calls:
                fn = c.get("function") or {}
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                ok, out = await registry.execute(fn.get("name", ""), args)
                self.history.append({"role": "tool", "tool_name": fn.get("name", ""),
                                     "content": (out or "Done.") if ok else f"Error: {out or 'failed'}"})
            self._safe_len = len(self.history)
        hub.activity("Stopped after too many steps", "warn")

    async def _stream_once(self) -> tuple[str, list]:
        import aiohttp
        body = {"model": model_name(), "stream": True, "keep_alive": "30m",
                "messages": [{"role": "system", "content": self._system()}] + list(self.history),
                "tools": self._tools(), "options": {"num_ctx": config.OLLAMA_CTX, "temperature": 0.3}}
        chunker = SentenceChunker()
        round_text, calls, leaked = "", [], False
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
                    if not delta or leaked:
                        continue
                    if '{"name"' in round_text + delta:      # a small model writing a tool call as words
                        leaked = True
                        continue
                    if hub.state != "speaking":
                        self._state("speaking")
                    round_text += delta
                    self._said += delta
                    self._partial()
                    for sent in chunker.feed(delta):
                        self._say_chunk(sent)
        for sent in chunker.flush():
            self._say_chunk(sent)
        if round_text.strip():
            self._parts.append(round_text)
            self._said += " "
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
