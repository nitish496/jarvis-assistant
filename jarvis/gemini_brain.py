"""Gemini version of the brain, for when there is a Gemini API key but no Anthropic key.

Same behaviour as jarvis.brain.Brain (fast path, tools, permission levels, sentence-by-sentence
speech, cancellable at any await); only the model call differs. Chosen automatically by
jarvis.brain.make_brain() - see config.PROVIDER.

History entries are either {"role": "user", "content": str} (a user command, added by the base
class) or google.genai `types.Content` objects (model turns and tool results). Model turns are
kept as the original Part objects so Gemini's thought signatures survive the round trip.
"""
from __future__ import annotations

import asyncio

from . import config, timing
from .brain import (HISTORY_LIMIT, MAX_STEPS, MAX_TOKENS, Brain, SentenceChunker,
                    _MissingKey, _Refused, _Truncated)
from .core import hub
from .tools import registry

class _Stalled(Exception):
    """The stream started and then went silent: the server is holding the connection open."""


MISSING_GEMINI_KEY = "I need a Gemini API key. Add it to the dot env file in the project folder."


class GeminiBrain(Brain):
    _built_for: "list[str] | None" = None       # the keys the client in use was made from (None: it was handed in)

    def _get_client(self):
        keys = config.keys("gemini")
        if self._built_for is not None and self._built_for != keys:
            self._client, self._key_n = None, 0        # a key was added or replaced on the settings screen
        if self._client is None:
            from google import genai
            from google.genai import types
            if not keys:
                raise _MissingKey()
            self._built_for = keys
            self._key_n = getattr(self, "_key_n", 0) % len(keys)
            self._client = genai.Client(api_key=keys[self._key_n], http_options=types.HttpOptions(timeout=12000))
        return self._client

    def _next_key(self) -> bool:
        """Busy or out of quota: move to the next Gemini key, if there is more than one."""
        n = len(config.keys("gemini"))
        if n < 2:
            return False
        self._key_n = (getattr(self, "_key_n", 0) + 1) % n
        self._client = None
        return True

    # ---------------------------------------------------------------- request
    def _contents(self) -> list:
        from google.genai import types
        out = []
        for m in self.history:
            if isinstance(m, dict):
                out.append(types.Content(role="model" if m.get("role") == "assistant" else "user", parts=[types.Part(text=str(m["content"]))]))
            else:
                out.append(m)
        return out

    def _gen_config(self):
        from google.genai import types
        decls = [types.FunctionDeclaration(name=t["name"], description=t.get("description", ""),
                                           parameters_json_schema=t["input_schema"])
                 for t in self._params()]
        kw = dict(system_instruction=self._system(), max_output_tokens=MAX_TOKENS,
                  tools=[types.Tool(function_declarations=decls)] if decls else None)
        if config.GEMINI_THINKING_OFF:
            kw["thinking_config"] = types.ThinkingConfig(thinking_budget=0)   # faster first word
        return types.GenerateContentConfig(**kw)

    # ---------------------------------------------------------------- loop
    async def _loop(self) -> None:
        from google.genai import types
        client = self._get_client()
        for _ in range(MAX_STEPS):
            self._state("thinking")
            parts, finish = await self._stream_once(client)
            calls = [p for p in parts if getattr(p, "function_call", None)]
            if finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
                raise _Refused()
            if finish == "MAX_TOKENS" and calls:
                raise _Truncated()
            if not calls and not any((getattr(p, "text", None) or "").strip() and not getattr(p, "thought", False)
                                     for p in parts):    # nothing at all, a broken tool call, or thoughts only
                if finish == "MAX_TOKENS":
                    raise _Truncated()
                if self._came_empty():
                    continue
                return
            self.history.append(types.Content(role="model", parts=parts))
            if not calls:
                return
            results = []
            for p in calls:
                fc = p.function_call
                args = dict(fc.args or {})
                ok, out = await registry.execute(fc.name, args)
                self._turn_steps.append((fc.name, args, bool(ok)))     # for learned routines, as Claude does
                payload = {"result": out or "Done."} if ok else {"error": out or "Failed."}
                results.append(types.Part.from_function_response(name=fc.name, response=payload))
            more = self._added()
            if more:
                results.append(types.Part(text=more))
            self.history.append(types.Content(role="user", parts=results))
            self._safe_len = len(self.history)
        self._too_many_steps()

    STALL = 4.0                  # seconds of silence, once an answer has started, before the stream is given up on

    async def _stream_once(self, client):
        """One model call. Streams text out sentence by sentence; returns (parts, finish_reason).
        A stream that stalls after it started: if there is text or a tool call, that is the answer; if there is
        nothing yet, ask once more (nothing has been spoken, so nothing is said twice)."""
        for attempt in (1, 2):
            chunker = SentenceChunker()
            round_text, parts, finish = "", [], None
            try:
                async for chunk in self._chunks(client):
                    cand = (chunk.candidates or [None])[0]
                    if cand is None:
                        continue
                    if cand.finish_reason is not None:
                        finish = getattr(cand.finish_reason, "name", str(cand.finish_reason))
                    for p in (cand.content.parts if cand.content and cand.content.parts else []):
                        if getattr(p, "thought", False):
                            parts.append(p)
                            continue
                        if getattr(p, "function_call", None):
                            parts.append(p)
                            continue
                        delta = p.text or ""
                        parts.append(p)
                        if not delta:
                            continue
                        if hub.state != "speaking":
                            self._state("speaking")
                        round_text += delta
                        self._said += delta
                        self._partial()
                        for sent in chunker.feed(delta):
                            self._say_chunk(sent)
                break
            except _Stalled:
                useful = round_text.strip() or any(getattr(p, "function_call", None) for p in parts)
                if useful:
                    hub.activity("The answer stalled, using what arrived", "warn")
                    break
                if attempt == 2:
                    raise asyncio.TimeoutError("the model went silent")
                hub.activity("The answer stalled before it began, asking again", "warn")
        for sent in chunker.flush():
            self._say_chunk(sent)
        if round_text.strip():
            self._parts.append(round_text)
            self._said += " "
        return parts, finish

    HEDGE_AFTER = 1.6            # seconds with no first word before the next helper is added. Measured live: the main
    #                              model answers in 0.8 to 1.4 s, but about a quarter of single requests stall or fail
    #                              (503 or 504, up to 15 s), and a second request fails on its own, so racing helps a lot.

    def __init__(self, *a, **k) -> None:
        super().__init__(*a, **k)
        self._injected = self._client is not None          # a client handed in (tests): never build a second one

    def _other_client(self, offset: int = 1):
        """A client on another Gemini key (`offset` keys along), to ask the same model again; None when there is no
        such other key or a client was handed in."""
        if self._injected:
            return None
        keys = config.keys("gemini")
        if len(keys) <= offset:
            return None
        from google import genai
        from google.genai import types
        n = (getattr(self, "_key_n", 0) + offset) % len(keys)
        cache = self.__dict__.setdefault("_other_clients", {})       # one client per key, kept: no new HTTP pool per step
        if cache.get(keys[n]) is None:
            cache[keys[n]] = genai.Client(api_key=keys[n], http_options=types.HttpOptions(timeout=12000))
        return cache[keys[n]]

    async def _hedged(self):
        """Open a stream on the main model. If it has not started by HEDGE_AFTER, ask the same model again on another
        key; after another HEDGE_AFTER, the backup model too. The first to start answering wins, the rest are
        cancelled. Returns (stream, first_chunk), or None to use the ordinary one-by-one path. Nothing is yielded
        here, so falling back is always safe."""
        backups = [m for m in config.GEMINI_BACKUPS if m != config.GEMINI_MODEL]
        if getattr(self, "smart", False):
            return None
        other, third = self._other_client(1), self._other_client(2)
        if not backups and other is None:
            return None

        async def open_one(model, client=None):
            stream = await (client or self._get_client()).aio.models.generate_content_stream(
                model=model, contents=self._contents(), config=self._gen_config())
            it = stream.__aiter__()
            return it, await it.__anext__()

        stages = []
        if other is not None:
            stages.append((f"Main model is slow, asking it again on another key", lambda: open_one(config.GEMINI_MODEL, other)))
        if backups:
            stages.append((f"Still slow, asking {backups[0]} too", lambda: open_one(backups[0])))
        if third is not None:
            stages.append(("Still nothing, one more try on a third key", lambda: open_one(config.GEMINI_MODEL, third)))
        tasks = [asyncio.ensure_future(open_one(config.GEMINI_MODEL))]
        try:
            while True:
                if tasks:
                    done, _ = await asyncio.wait(set(tasks), timeout=self.HEDGE_AFTER if stages else None,
                                                 return_when=asyncio.FIRST_COMPLETED)
                    winner = None
                    for t in done:                          # read every finished one, so no error goes unread
                        tasks.remove(t)
                        if t.exception() is None and winner is None:
                            winner = t
                    if winner is not None:
                        for rest in tasks:
                            rest.cancel()
                        return winner.result()
                    if done and tasks:                      # one failed, others are still going: keep waiting
                        continue
                if not stages:
                    return None
                note, start = stages.pop(0)
                hub.activity(note, "info")
                tasks.append(asyncio.ensure_future(start()))
        except asyncio.CancelledError:
            for t in tasks:
                t.cancel()
            raise
        except Exception:  # noqa: BLE001
            for t in tasks:
                t.cancel()
            return None

    async def _chunks(self, client):
        """Stream from the main model; if it fails with a server error BEFORE sending anything,
        try once more, then the backup models. (Gemini models are often overloaded: 503/504.)"""
        # Busy (503) is the model, not the key: go straight to the other model, then round again.
        models = [config.GEMINI_MODEL] + [m for m in config.GEMINI_BACKUPS if m != config.GEMINI_MODEL]
        models = models + models + models               # three quick rounds before giving up
        if getattr(self, "smart", False):               # sub-agents think harder: the stronger model first
            models = [config.GEMINI_SMART] + models
        won = await self._hedged()
        if won is not None:
            it, first = won
            timing.mark("model_first_chunk")
            yield first
            while True:
                try:
                    chunk = await asyncio.wait_for(it.__anext__(), self.STALL)
                except StopAsyncIteration:
                    return
                except asyncio.TimeoutError:
                    raise _Stalled()
                yield chunk
            return
        last: Exception | None = None
        for n, model in enumerate(models):
            started = False
            try:
                stream = await self._get_client().aio.models.generate_content_stream(
                    model=model, contents=self._contents(), config=self._gen_config())
                async for chunk in stream:
                    if not started:
                        timing.mark("model_first_chunk")
                    started = True
                    yield chunk
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                code = getattr(e, "code", None)
                retryable = code in (429, 500, 502, 503, 504) or "timed out" in str(e).lower() \
                    or isinstance(e, (asyncio.TimeoutError, ConnectionError))
                if started or not retryable:
                    raise
                last = e
                if code == 429 and self._next_key():    # a usage limit is per key: another key helps
                    hub.activity(f"Usage limit on this key, switching to key {self._key_n + 1}", "warn")
                    continue
                rounds = len(models) // 3 or 1
                if n + 1 >= rounds:                   # both models busy: wait a little before each next try
                    await asyncio.sleep(min(3.0, 0.5 * (n + 2 - rounds)))
                hub.activity(f"Model busy ({code or type(e).__name__}), trying again", "warn")
        if last:
            raise last

    # ---------------------------------------------------------------- errors, history
    async def _explain_error(self, e: Exception) -> None:
        code = getattr(e, "code", None)
        text = str(e).lower()
        if isinstance(e, _MissingKey) or code in (401, 403) or "api key" in text:
            msg = MISSING_GEMINI_KEY
        elif code == 429:
            msg = "I have hit the usage limit for now. Try again in a moment."
        elif code in (500, 503):
            msg = "The model is busy right now. Try again in a moment."
        elif isinstance(e, (asyncio.TimeoutError, ConnectionError, OSError)) or "timed out" in text:
            msg = "I cannot reach the internet right now."
        else:
            msg = "Something went wrong on my side."
        hub.activity(f"{type(e).__name__}: {str(e)[:150]}", "error")
        await self._reply_short(msg)

    def _trim(self) -> None:
        if len(self.history) <= HISTORY_LIMIT:
            return
        for i in range(len(self.history) - HISTORY_LIMIT, len(self.history)):
            if isinstance(self.history[i], dict) and self.history[i].get("role") == "user":   # a plain user command: safe place to cut
                del self.history[:i]
                return
