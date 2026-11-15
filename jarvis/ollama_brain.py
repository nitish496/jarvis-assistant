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
LOCAL_EXTRA = ("\nYou are running as a small local model. Call a tool only when the user asks for an action or for "
               "information a tool provides. For ordinary conversation, simply answer in words. Never write "
               "tool calls or JSON as text.\n")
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
                for t in registry.tool_params()]

    async def _loop(self) -> None:
        for _ in range(MAX_STEPS):
            hub.set_state("thinking")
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
                "messages": [{"role": "system", "content": system_prompt() + LOCAL_EXTRA}] + list(self.history),
                "tools": self._tools(), "options": {"num_ctx": config.OLLAMA_CTX, "temperature": 0.6}}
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
                        hub.set_state("speaking")
                    round_text += delta
                    self._said += delta
                    hub.say("jarvis", self._said.strip(), final=False)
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
