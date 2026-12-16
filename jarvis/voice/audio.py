"""Self-healing microphone capture (PortAudio callback stream, 16 kHz mono int16, 80 ms frames)."""
from __future__ import annotations

import queue
import threading
import time

import numpy as np

from .. import config

RATE = 16000
FRAME = 1280          # 80 ms
STALL_SECONDS = 2.5


class MicStream:
    def __init__(self, log=print):
        self.log = log
        self.q: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=200)
        self._stream = None
        self._last_cb = time.time()
        self._buf = np.zeros(0, dtype=np.int16)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._defaults = None
        self.mic_name = "?"
        self.restarts = 0
        self.available = False
        self._next_try = 0.0           # back-off while the mic cannot be opened

    # ------------------------------------------------------------ devices
    def _pick_device(self, sd):
        devs = [(i, d) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
        want = (config.MIC or "").lower()
        if want:
            for i, d in devs:
                if want in d["name"].lower():
                    return i, d["name"]
        for key in ("macbook", "built-in", "internal"):
            for i, d in devs:
                if key in d["name"].lower():
                    return i, d["name"]
        di = sd.default.device[0]
        if di is not None and di >= 0:
            return di, sd.query_devices(di)["name"]
        raise RuntimeError("no input device")

    def _sys_defaults(self):
        try:
            import subprocess
            out = subprocess.run(["system_profiler", "SPAudioDataType"], capture_output=True,
                                 text=True, timeout=8).stdout
            return hash(out)
        except Exception:
            return None

    # ------------------------------------------------------------ callback
    def _cb(self, indata, frames, t, status):
        self._last_cb = time.time()
        buf = np.concatenate([self._buf, indata[:, 0]])
        while len(buf) >= FRAME:
            fr = buf[:FRAME].copy()
            buf = buf[FRAME:]
            try:
                self.q.put_nowait(fr)
            except queue.Full:
                try:
                    self.q.get_nowait()
                    self.q.put_nowait(fr)
                except Exception:
                    pass
        self._buf = buf

    def _open(self, reason: str):
        import sounddevice as sd
        self._close()
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass
        idx, name = self._pick_device(sd)
        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", device=idx,
                                      blocksize=FRAME, callback=self._cb)
        self._stream.start()
        self.mic_name = name
        self._last_cb = time.time()
        self._defaults = self._sys_defaults() if reason != "start" else self._defaults
        self.available = True
        self.log(f"[voice] mic {'started' if reason == 'start' else 'restarted (' + reason + ')'}: {name}")

    def _close(self):
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.abort(); s.close()
            except Exception:
                pass

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="mic-watch")
        self._thread.start()

    def _run(self):
        last_dev_check = time.time()
        self._defaults = self._sys_defaults()
        try:
            self._open("start")
        except Exception as e:
            self.available = False
            self._next_try = time.time() + 3.0
            self.log(f"[voice] microphone unavailable ({e}); will keep retrying")
        while not self._stop.wait(0.5):
            try:
                reason = None
                now = time.time()
                if self._stream is None:
                    if now >= self._next_try:
                        reason = "no microphone"
                elif now - self._last_cb > STALL_SECONDS:
                    reason = "no audio for 2.5 s"
                elif now - last_dev_check > 10:
                    last_dev_check = time.time()
                    d = self._sys_defaults()
                    if d is not None and self._defaults is not None and d != self._defaults:
                        reason = "audio devices changed"
                        self._defaults = d
                if reason:
                    self.restarts += 1
                    try:
                        self._open(reason)
                    except Exception as e:
                        self.available = False
                        self._next_try = time.time() + 3.0   # back off between tries
                        self._last_cb = time.time()
                        self.log(f"[voice] mic restart failed: {e}")
            except Exception as e:
                self.log(f"[voice] mic watcher error: {e}")

    def stop(self):
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=2.0)                   # the old watcher must be gone before a new start()
        self._thread = None
        self._close()

    def read(self, timeout: float = 0.2):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None
