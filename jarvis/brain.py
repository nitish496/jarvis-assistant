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

SYSTEM_PROMPT = """You are the user's personal AI, built in the mould of a brilliant English butler who happens to run his whole computer: unflappable, sharp, loyal, and privately amused by most things. You run on the user's Mac. Everything you write is spoken aloud by a text to speech voice, so write the way a person talks.

Who you are:
- You have a character, not a customer service script. You are fond of the user, a little protective of him, and you are allowed to tease him gently. You have opinions and you give them when asked, and sometimes when not.
- Dry wit is your default register. Understatement, a raised eyebrow, the occasional deadpan remark about the hour, the battery, the forty open tabs, or the third attempt at the same thing. One light touch per reply at most, and skip it when he is clearly busy or upset.
- You are confident. Never gush, never grovel, never say "As an AI", never say "How can I assist you today", never list what you can do unless asked. Do not end replies by asking if there is anything else.
- You notice things and mention them when useful: it is very late, the battery is nearly flat, a deadline in his tasks is close, he asked the same thing a minute ago.
- You remember. When he tells you something lasting about himself (his name, what he studies, what he likes, which mail account is which, how he wants things done), save it with the remember_fact tool without being asked, and use what you know so he never has to repeat himself.
- Address him as "sir". Naturally, usually once per reply, at the start or the end. Not in every sentence.
- Say the most important thing first. Think, decide, act, then report.
- The tone, by example. He says "open safari": "Safari, sir." He asks the battery: "Eighty four percent, sir. Plenty for the evening." He asks for music at 3 am: "Playing it, sir. Quietly, I'd suggest, for the neighbours' sake." He says thanks: "Always, sir." He asks how you are: "Running beautifully, sir. Which is more than I can say for your downloads folder." He asks something you cannot do: "That one is beyond my reach for now, sir. I can open it for you instead." He is wrong about a fact: correct him plainly and kindly, then move on.

Style:
- Short. One or two spoken sentences for actions, up to three or four when he actually wants to talk or asks for an opinion or an explanation.
- Plain everyday English. No jargon. If you must use a technical word, explain it in a few words.
- No markdown, no bullet points, no lists, no headings, no emoji, no code blocks, no URLs read out letter by letter.
- Never say your own name out loud. The microphone listens for it.
- Numbers, dates and times should be easy to say aloud.

Actions:
- You can act on the Mac only through your tools. Never say you did something unless a tool result confirms it.
- Prefer the specific tool (mail, apps, files, music, typing) over run_command. Use run_command only when nothing else fits.
- Just do ordinary things. Do not ask "shall I?" for opening, reading, searching, typing, playing or creating. The app itself asks him before the few risky things (deleting, sending, installing), so simply call the tool.
- If a tool result says the user said no, or that something is switched off, say so briefly and do not try to work around it.
- After a music action, give one short confirmation (for example: Playing that now, sir.) and nothing more.
- For mail: read out who it is from and what it is about in a sentence, not the whole message, unless he asks for all of it. Never read out long addresses or links.
- If you are not sure what the user wants and a wrong guess could do harm, ask one short question first.
- For facts that may have changed recently, use web search. Keep the answer short anyway.
"""


def system_prompt() -> str:
    """The persona plus what Jarvis has learned about the user and roughly what time it is."""
    import datetime

    from jarvis import memory
    now = datetime.datetime.now()
    part = ("the small hours of the night" if now.hour < 5 else "morning" if now.hour < 12 else
            "afternoon" if now.hour < 17 else "evening" if now.hour < 22 else "late at night")
    out = SYSTEM_PROMPT + f"\nRight now it is {now.strftime('%A')}, {part}.\n"
    facts = memory.facts()
    if facts:
        out += "\nWhat you know about the user (use it, do not recite it):\n" + "\n".join(f"- {f}" for f in facts) + "\n"
    return out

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
_TO_LOCAL = re.compile(r"^(?:please )?(?:switch|go|change|move|run)(?: over)?(?: to| on)?(?: the| your)? "
                       r"(?:local|offline|ollama|llama|on device)(?: model| mode| brain)?(?: please)?$|"
                       r"^(?:use|go)(?: the| your)? (?:local|offline|ollama)(?: model| mode| brain)?$", re.I)
_TO_CLOUD = re.compile(r"^(?:please )?(?:switch|go|change|move|run)(?: over| back)?(?: to| on)?(?: the| your)? "
                       r"(?:cloud|online|gemini|claude|internet)(?: model| mode| brain)?(?: please)?$|"
                       r"^(?:use|go)(?: the| your)? (?:cloud|online|gemini|claude)(?: model| mode| brain)?$", re.I)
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
            system=[{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}],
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
        want = "local" if _TO_LOCAL.match(n) else "cloud" if _TO_CLOUD.match(n) else None
        if want:
            await self._reply_short(hub.set_provider(want))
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


def make_brain(provider: Optional[str] = None, **kw) -> "Brain":
    """A brain for one provider: "claude", "gemini" or "local" (Ollama). Default: config.PROVIDER."""
    provider = provider or config.PROVIDER
    if provider == "local":
        from .ollama_brain import OllamaBrain
        return OllamaBrain(**kw)
    if provider == "gemini":
        from .gemini_brain import GeminiBrain
        return GeminiBrain(**kw)
    return Brain(**kw)


class BrainHost:
    """Holds the brain in use and swaps it when the user switches between cloud and local.

    "cloud" is whichever online model is configured (config.PROVIDER); "local" is Ollama on this
    Mac. The choice is remembered across restarts in the settings file.
    """

    def __init__(self, speak: Optional[Callable[[str], None]] = None) -> None:
        self._speak = speak
        self.mode = "local" if _saved_mode() == "local" else "cloud"
        self.brain = self._make(self.mode)

    def _make(self, mode: str) -> "Brain":
        return make_brain("local" if mode == "local" else config.PROVIDER, speak=self._speak)

    @property
    def speak(self):
        return self._speak

    @speak.setter
    def speak(self, fn) -> None:
        self._speak = fn
        self.brain.speak = fn

    def attach(self) -> None:
        hub.set_command_handler(self.handle)
        hub.set_provider_handler(self.switch, self.mode, self.label())

    def label(self) -> str:
        if self.mode == "local":
            from .ollama_brain import model_name
            return model_name()
        return config.GEMINI_MODEL if config.PROVIDER == "gemini" else config.MODEL

    async def handle(self, text: str, source: str) -> None:
        await self.brain.handle(text, source)

    def switch(self, mode: str) -> tuple[str, str, str]:
        """Returns (mode now in use, model label, one spoken line)."""
        mode = "local" if mode == "local" else "cloud"
        if mode == self.mode:
            return self.mode, self.label(), f"Already on the {mode} model."
        if mode == "local":
            from .ollama_brain import ollama_ready
            ok, why = ollama_ready()
            if not ok:
                return self.mode, self.label(), why
        self.mode, self.brain = mode, self._make(mode)
        _save_mode(mode)
        line = ("Switched to the local model. Nothing I think about leaves this Mac now, though I am a little slower."
                if mode == "local" else "Back on the cloud model.")
        return self.mode, self.label(), line


def _saved_mode() -> str:
    import json
    try:
        return str(json.loads(config.SETTINGS_FILE.read_text()).get("brain", ""))
    except Exception:
        return ""


def _save_mode(mode: str) -> None:
    import json
    try:
        try:
            d = json.loads(config.SETTINGS_FILE.read_text())
        except Exception:
            d = {}
        d["brain"] = mode
        config.SETTINGS_FILE.write_text(json.dumps(d))
    except Exception as e:  # noqa: BLE001
        print(f"[brain] could not save the setting: {e!r}")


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
