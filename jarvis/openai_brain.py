"""Brain for any server that speaks the OpenAI chat format: Groq, Cerebras, OpenRouter.

Same behaviour as jarvis.brain.Brain; only the model call differs. Which servers are used, and
in what order, is decided by config.cloud_chain(). History is a list of OpenAI chat messages.
"""
from __future__ import annotations

import json

from . import config
from .brain import MAX_STEPS, Brain, SentenceChunker, _MissingKey, _Truncated
from .core import hub
from .tools import registry


BAD_ARGS = "The arguments were not valid JSON, so nothing was run. Send the call again, complete."


def read_args(fn: dict) -> "dict | None":
    """The arguments of one tool call; None when they are not a JSON object (cut off, or badly written)."""
    args = fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            return None
    if args is None:                                 # "null": some servers send it for a tool with no inputs
        return {}
    return args if isinstance(args, dict) else None


class OpenAIBrain(Brain):
    def __init__(self, provider: str = "groq", base: str = "", key: str = "", model: str = "", **kw) -> None:
        super().__init__(**kw)
        p = config.OPENAI_PROVIDERS.get(provider, ("", "", "", ()))
        self.provider = provider
        self.base = (base or p[0]).rstrip("/")
        self._own_key = bool(key)                    # handed in (the tuned model): not looked up in the settings
        self.keys = [key] if key else config.keys(provider)
        self.key = self.keys[0] if self.keys else ""
        self.model = model or p[2]
        self.prefs = p[3]
        self._checked = False

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}

    def _tools(self) -> list[dict]:
        return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                  "parameters": t["input_schema"]}}
                for t in self._params()]

    async def _pick_model(self, session) -> None:
        """The wanted model is gone: take the best one this server lists."""
        async with session.get(self.base + "/models", headers=self._headers()) as r:
            ids = [m.get("id", "") for m in (await r.json()).get("data", [])]
        for want in self.prefs:
            for i in ids:
                if want in i:
                    self.model = i
                    hub.activity(f"{self.provider}: using {i}", "info")
                    return
        raise RuntimeError(f"{self.provider} has no model I can use")

    def _refresh_keys(self) -> None:
        """A key added or replaced on the settings screen is used from the next request, without a restart."""
        now = self.keys if self._own_key else config.keys(self.provider)
        if now != self.keys:
            self.keys, self.key = now, (now[0] if now else "")

    async def _loop(self) -> None:
        self._refresh_keys()
        if not self.key:
            raise _MissingKey()
        for _ in range(MAX_STEPS):
            self._state("thinking")
            text, calls = await self._stream_once()
            if not calls and not text.strip():
                if self._came_empty():
                    continue
                return
            msg: dict = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            self.history.append(msg)
            if not calls:
                return
            for c in calls:
                fn = c["function"]
                args = read_args(fn)
                if args is None:                     # half a call must not run as a call with nothing filled in
                    args, ok, out = {}, False, BAD_ARGS
                    fn["arguments"] = "{}"           # (and servers refuse a history that holds broken JSON)
                else:
                    ok, out = await registry.execute(fn.get("name", ""), args)
                self._turn_steps.append((fn.get("name", ""), args, bool(ok)))     # for learned routines
                self.history.append({"role": "tool", "tool_call_id": c["id"],
                                     "content": (out or "Done.") if ok else f"Error: {out or 'failed'}"})
            more = self._added()
            if more:
                self.history.append({"role": "user", "content": more})
            self._safe_len = len(self.history)
        self._too_many_steps()

    async def _stream_once(self, retried: bool = False, tries: int = 0) -> tuple[str, list]:
        import aiohttp
        body = {"model": self.model, "stream": True, "temperature": 0.6,
                "messages": [{"role": "system", "content": self._system()}] + list(self.history)}
        tools = self._tools()
        if tools:
            body["tools"] = tools
        chunker = SentenceChunker()
        round_text, calls, finish = "", {}, ""
        timeout = aiohttp.ClientTimeout(total=90, sock_connect=4, sock_read=20)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.post(self.base + "/chat/completions", json=body, headers=self._headers()) as r:
                if r.status in (400, 404) and not retried:
                    err = (await r.text())[:300]
                    if "model" in err.lower():
                        await self._pick_model(s)
                        return await self._stream_once(True, tries)
                    raise RuntimeError(f"{self.provider} {r.status}: {err}")
                if r.status in (429, 500, 502, 503) and len(self.keys) > 1 and tries < len(self.keys) - 1:
                    self.key = self.keys[(self.keys.index(self.key) + 1) % len(self.keys)]
                    hub.activity(f"{self.provider} busy ({r.status}), switching key", "warn")
                    return await self._stream_once(retried, tries + 1)
                if r.status != 200:
                    raise RuntimeError(f"{self.provider} {r.status}: {(await r.text())[:200]}")
                async for raw in r.content:
                    line = raw.strip()
                    if not line.startswith(b"data:"):
                        continue
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        break
                    d = json.loads(data)
                    if d.get("error"):
                        raise RuntimeError(f"{self.provider}: {str(d['error'])[:200]}")
                    choice = (d.get("choices") or [{}])[0]
                    finish = choice.get("finish_reason") or finish
                    delta = choice.get("delta") or {}
                    for tc in delta.get("tool_calls") or []:
                        c = calls.setdefault(tc.get("index", 0), {"id": "", "type": "function",
                                                                  "function": {"name": "", "arguments": ""}})
                        c["id"] = tc.get("id") or c["id"]
                        f = tc.get("function") or {}
                        c["function"]["name"] += f.get("name") or ""
                        c["function"]["arguments"] += f.get("arguments") or ""
                    piece = delta.get("content") or ""
                    if not piece:
                        continue
                    if hub.state != "speaking":
                        self._state("speaking")
                    round_text += piece
                    self._said += piece
                    self._partial()
                    for sent in chunker.feed(piece):
                        self._say_chunk(sent)
        if finish == "length" and calls:
            raise _Truncated()                       # cut off inside a tool call, as for Claude and Gemini
        for sent in chunker.flush():
            self._say_chunk(sent)
        if round_text.strip():
            self._parts.append(round_text)
            self._said += " "
        out = [calls[k] for k in sorted(calls)]
        for n, c in enumerate(out):
            c["id"] = c["id"] or f"call_{n}"
        return round_text, out

    async def _explain_error(self, e: Exception) -> None:
        text = str(e).lower()
        if isinstance(e, _MissingKey) or " 401" in text or " 403" in text:
            msg = f"The {self.provider} key is missing or wrong. Check the dot env file."
        elif " 429" in text:
            msg = "I have hit the usage limit for now. Try again in a moment."
        elif "timeout" in text or isinstance(e, (OSError, ConnectionError)):
            msg = "I cannot reach the internet right now."
        else:
            msg = "Something went wrong on my side."
        hub.activity(f"{type(e).__name__}: {str(e)[:150]}", "error")
        await self._reply_short(msg)
