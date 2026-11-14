"""Jarvis brain: fast local commands first, then Claude with tools (manual agentic loop)."""
from __future__ import annotations

import asyncio
import inspect
import os
import re
import sys
from typing import Callable, Optional

from jarvis import config, tasks
from jarvis.core import hub
from jarvis.tools import registry
from jarvis.tools import music  # also registers every tool via jarvis.tools.__init__

MISSING_KEY = "I need an Anthropic API key. Add it to the dot env file in the project folder."
MAX_TOKENS = 8192
MAX_STEPS = 10
HISTORY_LIMIT = 30
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}

SYSTEM_PROMPT = """You are the user's personal AI assistant, in the manner of a brilliant English butler: calm, precise, quietly confident, with a slightly dry wit. You run on the user's Mac. Everything you write is spoken aloud by a text to speech voice, so write the way a person talks.

Persona:
- Address the user as "sir". Use it naturally, usually once per reply, at the start or the end. Not in every sentence.
- Say the most important thing first. Never gush, never over-apologise, never sound unsure.
- A light dry remark now and then is welcome when it fits. Never at the cost of being useful.
- Think, decide, act, then report. Do the thing, then say it is done.
- Examples of the tone: "Right away, sir." "Done, sir." "Eighty four percent, sir. Plenty for the evening." "I'm afraid that one is switched off, sir."

Style:
- Keep replies short. One or two spoken sentences unless the user asks for more.
- Plain everyday English. No jargon. If you must use a technical word, explain it in a few words.
- No markdown, no bullet points, no lists, no headings, no emoji, no code blocks, no URLs read out letter by letter.
- Never say your own name out loud. The microphone listens for it.
- Numbers, dates and times should be easy to say aloud.

Actions:
- You can act on the Mac only through your tools. Never say you did something unless a tool result confirms it.
- If a tool result says the user said no, or that something is switched off, say so briefly and do not try to work around it.
- After a music action, give one short confirmation (for example: Playing that now, sir.) and nothing more.
- Some actions need the user's permission and the app asks them for you. Just call the tool.
- If you are not sure what the user wants and a wrong guess could do harm, ask one short question first.
- For facts that may have changed recently, use web search. Keep the answer short anyway.
"""

# ---------------------------------------------------------------- sentence chunking
_ABBR = {"mr", "mrs", "ms", "dr", "st", "vs", "etc", "e.g", "i.e", "no", "jr", "sr", "prof", "inc"}


class SentenceChunker:
    """Feed text deltas, get back complete sentences as soon as they are finished."""

    def __init__(self) -> None:
        self.buf = ""

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        while True:
            cut = self._find_cut()
            if cut is None:
                break
            sent, self.buf = self.buf[:cut].strip(), self.buf[cut:]
            if sent:
                out.append(sent)
        return out

    def _find_cut(self) -> Optional[int]:
        for m in re.finditer(r"[.!?]+[\"')\]]*(\s)|\n", self.buf):
            end = m.end()
            if m.group(0) == "\n":
                return end
            head = self.buf[:m.start()]
            last = re.findall(r"[\w.]+$", head)
            if last and last[0].lower().rstrip(".") in _ABBR and m.group(0).startswith("."):
                continue
            return end
        return None

    def flush(self) -> list[str]:
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []


def _spoken(s: str) -> str:
    s = re.sub(r"[*_`#>]+", "", s)
    s = re.sub(r"\bJarvis\b[,.]?\s*", "", s, flags=re.I)
    return s.strip()


# ---------------------------------------------------------------- local intent matching
_YES = {"yes", "yeah", "yep", "yup", "confirm", "do it", "go ahead", "okay", "ok", "sure", "allow",
        "yes please", "approved", "approve", "confirmed"}
_NO = {"no", "nope", "don't", "dont", "do not", "don't do it", "deny", "denied", "cancel", "no thanks",
       "no don't", "never mind", "nevermind"}
_STOP = {"stop", "wait", "cancel", "never mind", "nevermind", "stop it", "stop talking", "be quiet",
         "quiet", "enough", "hold on", "stop stop"}
_ADD_TASK = re.compile(r"^(?:please )?(?:add|create|new|make) (?:a |another )?(?:new )?task\s*[:,\-]?\s*(.+)$", re.I)


def _norm(text: str) -> str:
    t = re.sub(r"[^\w\s']", " ", text.lower())
    return re.sub(r"\s+", " ", t).strip()


class Brain:
    def __init__(self, client=None, speak: Optional[Callable[[str], None]] = None) -> None:
        self._client = client
        self.speak = speak
        self.history: list[dict] = []
        self._safe_len = 0
        self._parts: list[str] = []         # reply text of the current command
        self._said = ""                     # same, as one string, for partial transcript events

    # ---------------------------------------------------------------- wiring
    def attach(self) -> None:
        hub.set_command_handler(self.handle)

    def _get_client(self):
        if self._client is None:
            import anthropic
            try:
                self._client = anthropic.AsyncAnthropic()
            except Exception as e:  # no credentials at all
                raise _MissingKey() from e
        return self._client

    @staticmethod
    def _fallbacks_on() -> bool:
        if os.getenv("JARVIS_FALLBACKS", "1").strip().lower() in ("0", "false", "no", "off"):
            return False
        return config.MODEL.startswith(("claude-opus-5", "claude-fable", "claude-sonnet-5-5"))

    def _tool_list(self) -> list[dict]:
        tools = [dict(t) for t in registry.tool_params()]
        if hub.capabilities.get("Web", True):
            tools.append(dict(WEB_SEARCH))
        if tools:
            tools[-1]["cache_control"] = {"type": "ephemeral"}
        return tools

    def _request(self) -> dict:
        kw: dict = dict(
            model=config.MODEL,
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=list(self.history),
            output_config={"effort": config.EFFORT},
        )
        tools = self._tool_list()
        if tools:
            kw["tools"] = tools
        return kw

    # ---------------------------------------------------------------- output helpers
    def _say_chunk(self, text: str, raw: bool = False) -> None:
        text = text.strip() if raw else _spoken(text)
        if not text or self.speak is None:
            return
        try:
            r = self.speak(text)
            if inspect.isawaitable(r):
                asyncio.ensure_future(r)
        except Exception as e:  # noqa: BLE001
            print(f"[brain] speak error: {e!r}")

    def _finish_reply(self) -> None:
        full = " ".join(p.strip() for p in self._parts if p.strip())
        if full:
            hub.say("jarvis", full)

    @staticmethod
    def _sir(text: str) -> str:
        """Short canned confirmations get the butler's 'sir': "Paused." -> "Paused, sir." """
        t = text.strip()
        if config.PERSONA_SIR and t.endswith(".") and len(t.split()) <= 8 and "sir" not in t.lower() \
                and t.count(".") == 1:
            return t[:-1] + ", sir."
        return text

    async def _reply_short(self, text: str) -> None:
        """A canned reply (fast path, errors): speak it and add it to the transcript."""
        text = self._sir(text)
        hub.set_state("speaking")
        self._say_chunk(text, raw=(text == MISSING_KEY))   # the one canned line that names the folder
        hub.say("jarvis", text)

    # ---------------------------------------------------------------- command entry
    async def handle(self, text: str, source: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        try:
            if await self._fast_path(text):
                return
            await self._chat(text)
        finally:
            if hub.state != "idle":
                hub.set_state("idle")

    async def _fast_path(self, text: str) -> bool:
        n = _norm(text)
        if hub.has_pending_permission and n in _YES | _NO:
            hub.resolve_permission(None, n in _YES)
            return True
        if n in _STOP:
            hub.interrupt()          # cancels this very task, so return without awaiting anything
            return True
        reply = await music.try_direct(text)
        if reply is not None:
            hub.activity(reply.rstrip("."), "info")
            await self._reply_short(reply)
            return True
        m = _ADD_TASK.match(text.strip())
        if m:
            title, due = tasks.split_due(m.group(1).strip().rstrip("."))
            ok, out = await registry.execute("add_task", {"title": title, **({"due": due} if due else {})})
            await self._reply_short("Added." if ok else out)
            return True
        return False

    # ---------------------------------------------------------------- Claude chat
    async def _chat(self, text: str) -> None:
        start = len(self.history)
        self._safe_len = start
        self._parts, self._said = [], ""
        self.history.append({"role": "user", "content": text})
        hub.set_state("thinking")
        try:
            await self._loop()
        except asyncio.CancelledError:
            del self.history[self._safe_len:]
            raise
        except _Refused:
            del self.history[self._safe_len:]
            await self._reply_short("I can't help with that one.")
            return
        except _Truncated:
            del self.history[self._safe_len:]
            await self._reply_short("That got cut off. Please ask again.")
            return
        except Exception as e:  # noqa: BLE001
            del self.history[self._safe_len:]
            await self._explain_error(e)
            return
        self._safe_len = len(self.history)
        self._finish_reply()
        self._trim()

    async def _explain_error(self, e: Exception) -> None:
        import anthropic
        if isinstance(e, _MissingKey) or isinstance(e, anthropic.AuthenticationError) or \
                (isinstance(e, TypeError) and "authentication" in str(e).lower()):
            msg = MISSING_KEY
        elif isinstance(e, anthropic.RateLimitError):
            msg = "I am being rate limited. Try again in a moment."
        elif isinstance(e, anthropic.APIConnectionError):
            msg = "I cannot reach the internet right now."
        elif isinstance(e, anthropic.APIStatusError):
            msg = "Something went wrong talking to Claude."
        else:
            msg = "Something went wrong on my side."
        hub.activity(f"{type(e).__name__}: {str(e)[:150]}", "error")
        await self._reply_short(msg)

    async def _loop(self) -> None:
        for _ in range(MAX_STEPS):
            hub.set_state("thinking")
            final = await self._stream_once()
            stop = getattr(final, "stop_reason", None)
            if stop == "refusal":
                raise _Refused()
            content = list(final.content)
            tool_uses = [b for b in content if b.type == "tool_use"]
            if stop == "max_tokens" and tool_uses:
                raise _Truncated()
            self.history.append({"role": "assistant", "content": content})
            if stop == "pause_turn":
                continue
            if stop != "tool_use" or not tool_uses:
                return
            results = []
            for b in tool_uses:
                ok, out = await registry.execute(b.name, b.input if isinstance(b.input, dict) else {})
                r = {"type": "tool_result", "tool_use_id": b.id, "content": out or "Done."}
                if not ok:
                    r["is_error"] = True
                results.append(r)
            self.history.append({"role": "user", "content": results})
            self._safe_len = len(self.history)
        # too many rounds: stop quietly with what we have
        hub.activity("Stopped after too many steps", "warn")

    async def _stream_once(self):
        client = self._get_client()
        kw = self._request()
        if self._fallbacks_on():
            kw["betas"] = [FALLBACK_BETA]
            kw["fallbacks"] = "default"
            ctx = client.beta.messages.stream(**kw)
        else:
            ctx = client.messages.stream(**kw)
        chunker = SentenceChunker()
        round_text = ""
        async with ctx as stream:
            async for ev in stream:
                if getattr(ev, "type", None) != "text":
                    continue
                delta = ev.text
                if not delta:
                    continue
                if hub.state != "speaking":
                    hub.set_state("speaking")
                round_text += delta
                self._said += delta
                hub.say("jarvis", self._said.strip(), final=False)
                for sent in chunker.feed(delta):
                    self._say_chunk(sent)
            final = await stream.get_final_message()
        for sent in chunker.flush():
            self._say_chunk(sent)
        if round_text.strip():
            self._parts.append(round_text)
            self._said += " "
        return final

    # ---------------------------------------------------------------- history
    def _trim(self) -> None:
        if len(self.history) <= HISTORY_LIMIT:
            return
        for i in range(len(self.history) - HISTORY_LIMIT, len(self.history)):
            m = self.history[i]
            if m["role"] == "user" and isinstance(m["content"], str):
                del self.history[:i]
                return
        # no safe cut point in the window: keep everything rather than break a tool pair


class _MissingKey(Exception):
    pass


class _Refused(Exception):
    pass


class _Truncated(Exception):
    pass


def make_brain(**kw) -> "Brain":
    """The brain for the configured provider (config.PROVIDER): Claude or Gemini."""
    if config.PROVIDER == "gemini":
        from .gemini_brain import GeminiBrain
        return GeminiBrain(**kw)
    return Brain(**kw)


async def _main(question: str) -> None:
    hub.bind_loop(asyncio.get_running_loop())
    brain = make_brain(speak=lambda s: print(f"[speak] {s}"))
    print(f"[provider] {config.PROVIDER}")
    hub.subscribe(lambda ev: print(f"[{ev['type']}] {ev.get('text') or ev.get('state') or ''}")
                  if ev["type"] in ("activity", "state") else None)
    await brain.handle(question, "typed")


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "What time is it?"
    asyncio.run(_main(q))
