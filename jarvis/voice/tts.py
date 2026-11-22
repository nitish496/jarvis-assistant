"""Streamed, instantly cancellable speech using macOS `say`, one subprocess per sentence."""
from __future__ import annotations

import queue
import re
import subprocess
import threading
import time

from .. import config
from ..core import hub as _default_hub

_SPLIT = re.compile(r"(?<=[.!?])\s+")
MIN_CHUNK = 12          # shorter sentence fragments are glued to the next one


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SPLIT.split(text.strip()) if p.strip()]
    out: list[str] = []
    carry = ""
    for p in parts:
        p = (carry + " " + p).strip() if carry else p
        if len(p) < MIN_CHUNK:
            carry = p
        else:
            out.append(p); carry = ""
    if carry:
        if out:
            out[-1] += " " + carry
        else:
            out.append(carry)
    return out


class Speaker:
    def __init__(self, use_hub: bool = True, say_cmd: list[str] | None = None, hub=None):
        self.hub = hub or _default_hub
        self._q: "queue.Queue[tuple[int, str]]" = queue.Queue()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._gen = 0                       # bumped by stop(); the worker drops stale chunks
        self._pending = 0                   # queued + playing chunks
        self._idle = threading.Event(); self._idle.set()
        self.speaking_until = 0.0           # short tail after the last chunk (room echo)
        self.use_hub = use_hub
        self._say = say_cmd or ["say"]
        self.last_stop_latency: float | None = None
        self._worker = threading.Thread(target=self._run, daemon=True, name="tts")
        self._worker.start()
        if use_hub:
            self.hub.on_stop(self.stop)

    @property
    def is_speaking(self) -> bool:
        return self._pending > 0

    # ------------------------------------------------------------ API
    def speak(self, text_chunk: str) -> None:
        """Non-blocking. Queues the text sentence by sentence; audio starts with the first one."""
        sentences = split_sentences(text_chunk or "")
        if not sentences:
            return
        from jarvis import timing
        timing.spoken()
        with self._lock:
            for s in sentences:
                self._pending += 1
                self._q.put((self._gen, s))
            self._idle.clear()

    def stop(self) -> None:
        """Kill the running `say` (mid-word) and drop everything queued."""
        t0 = time.time()
        was_speaking = False
        with self._lock:
            was_speaking = self._pending > 0
            self._gen += 1
            while True:
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    break
            self._pending = 0
            p = self._proc
            if p is not None and p.poll() is None:
                try:
                    p.kill()
                except Exception:
                    pass
            self.speaking_until = 0.0
            self._idle.set()
        if p is not None:
            try:
                p.wait(timeout=1)
            except Exception:
                pass
            self.last_stop_latency = time.time() - t0
        if was_speaking:
            self._to_idle()

    def wait_done(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    # ------------------------------------------------------------ hub state
    def _to_idle(self) -> None:
        if not self.use_hub or not self.hub.loop:
            return

        def _idle():
            if self.hub.state == "speaking":
                self.hub.set_state("idle")
        try:
            self.hub.loop.call_soon_threadsafe(_idle)
        except RuntimeError:             # loop already closed
            pass

    def _to_speaking(self) -> None:
        if self.use_hub:
            try:
                self.hub.set_state_threadsafe("speaking")
            except RuntimeError:
                pass

    # ------------------------------------------------------------ worker
    def _run(self) -> None:
        while True:
            gen, text = self._q.get()
            with self._lock:
                if gen != self._gen:
                    continue            # stale: stop() already reset the counters
                cmd = list(self._say)
                if config.TTS_VOICE:
                    cmd += ["-v", config.TTS_VOICE]
                cmd += ["-r", str(config.TTS_RATE), "--", text]
                try:
                    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception as e:
                    print(f"[voice] say failed: {e}")
                    self._pending = max(0, self._pending - 1)
                    if self._pending == 0:
                        self._idle.set()
                    continue
                self._proc = proc
            self._to_speaking()
            with self._lock:
                stale = gen != self._gen
            if stale:                   # stop() landed before the state flip: undo it
                self._to_idle()
            proc.wait()
            drained = False
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                if gen == self._gen:    # not stopped meanwhile
                    self._pending = max(0, self._pending - 1)
                    if self._pending == 0:
                        self._idle.set()
                        self.speaking_until = time.time() + 0.4
                        drained = True
            if drained:
                self._to_idle()
