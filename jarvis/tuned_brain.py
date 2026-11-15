"""The local model after training: Llama 3.1 with a small set of extra weights (a LoRA adapter)
learned from scripts/train_data.py, so it answers and picks tools the way Jarvis should.

It runs in its own process (mlx_lm's server, on this Mac only) so that it can never collide with
the hearing model. Jarvis starts that process the first time the tuned model is needed. If the
adapter or the base model is missing, the plain Ollama model is used instead.
"""
from __future__ import annotations

import asyncio
import atexit
import datetime
import json
import os
import subprocess
import sys
import time
import urllib.request

from . import config, memory
from .brain import SentenceChunker
from .core import hub
from .ollama_brain import LOCAL_PROMPT, CallGate, Honest, pick_tools
from .openai_brain import OpenAIBrain

_proc: subprocess.Popen | None = None
URL = f"http://127.0.0.1:{config.TUNED_PORT}"


def ready() -> bool:
    """Is there a trained adapter, and is its base model on this Mac?"""
    if not (config.TUNED_ADAPTER / "adapters.safetensors").exists():
        return False
    if os.path.isdir(config.TUNED_BASE):
        return os.path.exists(os.path.join(config.TUNED_BASE, "model.safetensors"))
    try:
        from huggingface_hub import snapshot_download
        snapshot_download(config.TUNED_BASE, local_files_only=True)
        return True
    except Exception:
        return False


def _up(timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(URL + "/v1/models", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def start_server(wait: float = 90.0) -> bool:
    """Start the model's own process if it is not running. True once it answers."""
    global _proc
    if _up():
        return True
    if _proc is None or _proc.poll() is not None:
        _proc = subprocess.Popen(
            [sys.executable, "-m", "mlx_lm", "server", "--model", config.TUNED_BASE, "--adapter-path",
             str(config.TUNED_ADAPTER), "--host", "127.0.0.1", "--port", str(config.TUNED_PORT)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        atexit.register(stop_server)
    end = time.time() + wait
    while time.time() < end and _proc.poll() is None:
        if _up():
            return True
        time.sleep(0.5)
    return False


def stop_server() -> None:
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
    _proc = None


class TunedBrain(Honest, OpenAIBrain):
    def __init__(self, **kw) -> None:
        super().__init__(provider="tuned", base=URL + "/v1", key="local", model="jarvis-tuned", **kw)

    def _system(self) -> str:
        # Exactly the shape it was trained on.
        facts = memory.facts()
        out = LOCAL_PROMPT + f"\nIt is {datetime.datetime.now().strftime('%A %d %B %Y, %H:%M')}."
        if facts:
            out += " What you know about him: " + " ".join(facts[:8])
        return out + ("\n" + self.role_note if self.role_note else "") + ("\n" + self._nudge if self._nudge else "")

    def _last_user(self) -> str:
        for m in reversed(self.history):
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                return m["content"]
        return ""

    def _tools(self) -> list[dict]:
        return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                  "parameters": t["input_schema"]}}
                for t in pick_tools(self._last_user(), self._params())]

    async def _loop(self) -> None:
        if not _up(0.5):
            self._state("thinking", "waking the local model")
            if not await asyncio.to_thread(start_server):
                raise ConnectionError("the tuned local model did not start")
        await super()._loop()

    async def _raw_stream(self) -> tuple[str, list]:
        import aiohttp
        body = {"stream": True, "temperature": 0.3, "max_tokens": 320,
                "messages": [{"role": "system", "content": self._system()}] + list(self.history)}
        tools = self._tools()
        if tools:
            body["tools"] = tools
        chunker, gate, round_text = SentenceChunker(), CallGate(), ""

        def show(piece: str) -> None:
            nonlocal round_text
            if not piece:
                return
            if self._hold:
                round_text += piece
                return
            if hub.state != "speaking":
                self._state("speaking")
            round_text += piece
            self._said += piece
            self._partial()
            for sent in chunker.feed(piece):
                self._say_chunk(sent)

        timeout = aiohttp.ClientTimeout(total=120, sock_connect=3)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.post(self.base + "/chat/completions", json=body) as r:
                if r.status != 200:
                    raise RuntimeError(f"tuned {r.status}: {(await r.text())[:200]}")
                async for raw in r.content:
                    line = raw.strip()
                    if not line.startswith(b"data:"):
                        continue
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        break
                    delta = ((json.loads(data).get("choices") or [{}])[0].get("delta")) or {}
                    show(gate.feed(delta.get("content") or ""))
        show(gate.flush())
        if not self._hold:
            for sent in chunker.flush():
                self._say_chunk(sent)
            if round_text.strip():
                self._parts.append(round_text)
                self._said += " "
        call = gate.call()
        if not call:
            return round_text, []
        fn = call["function"]
        return round_text, [{"id": f"call_{len(self.history)}", "type": "function",
                             "function": {"name": fn["name"], "arguments": json.dumps(fn["arguments"])}}]

    async def _explain_error(self, e: Exception) -> None:
        hub.activity(f"{type(e).__name__}: {str(e)[:150]}", "error")
        await self._reply_short("The local model did not answer. Try again in a moment.")
