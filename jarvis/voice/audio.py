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

# PortAudio is shared by the whole process. Re-initialising it (the only way it notices a new device) closes every
# open stream, the speaker's too. So the open outputs are kept here, and it is re-initialised only when there are none.
_pa_lock = threading.Lock()
_outputs: list = []


def open_output(**kw):
    """A started sound output (sounddevice.RawOutputStream) that opening the microphone will not kill."""
    import sounddevice as sd
    with _pa_lock:
        out = sd.RawOutputStream(**kw)
        try:
            out.start()
        except Exception:
            out.close()
            raise
        _outputs.append(out)
    return out


def close_output(out, now: bool = False) -> None:
    """Give an output back. now=True drops what it still holds (a dead device would never finish playing it)."""
    try:
        out.abort() if now else out.stop()
        out.close()
    except Exception:
        pass
    finally:
        with _pa_lock:
            if out in _outputs:
                _outputs.remove(out)


def _refresh_devices(sd) -> bool:
    """Let PortAudio see the devices there are now. False when it had to wait because something is playing."""
    with _pa_lock:
        if _outputs:
            return False
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass
    return True


_ca = None
_ca_last = None


def coreaudio_devices():
    """(devices, default input, default output) as CoreAudio numbers them, or None when it cannot be asked.
    Read in this process in well under a millisecond, so looking every few seconds costs nothing."""
    global _ca, _ca_last
    import ctypes
    import struct
    import sys
    if sys.platform != "darwin" or _ca is False:
        return None

    class Address(ctypes.Structure):
        _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]

    def code(s: str) -> int:
        return struct.unpack(">I", s.encode())[0]

    try:
        if _ca is None:
            lib = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
            # Without this CoreAudio waits for the main thread's run loop to tell it about new devices.
            none = ctypes.c_void_p(None)
            lib.AudioObjectSetPropertyData(1, ctypes.byref(Address(code("rnlp"), code("glob"), 0)), 0, None,
                                           ctypes.c_uint32(ctypes.sizeof(none)), ctypes.byref(none))
            _ca = lib

        def read(what: str) -> tuple:
            a, size = Address(code(what), code("glob"), 0), ctypes.c_uint32(0)
            if _ca.AudioObjectGetPropertyDataSize(1, ctypes.byref(a), 0, None, ctypes.byref(size)):
                raise OSError(what)
            buf = (ctypes.c_uint32 * max(1, size.value // 4))()
            if _ca.AudioObjectGetPropertyData(1, ctypes.byref(a), 0, None, ctypes.byref(size), buf):
                raise OSError(what)
            return tuple(buf[:size.value // 4])
        _ca_last = read("dev#"), read("dIn "), read("dOut")
    except Exception:  # noqa: BLE001 - never without a microphone because of this
        # A list that changes while it is read is an error too: then the last answer stands until the next look.
        if _ca_last is None:
            _ca = False
    return _ca_last


class MicStream:
    def __init__(self, log=print):
        self.log = log
        self.q: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=200)
        self._stream = None
        self._last_cb = time.time()
        self._buf = np.zeros(0, dtype=np.int16)
        self._stop = threading.Event()         # one per start(): an old watcher never outlives its own stop()
        self._open_lock = threading.Lock()     # opening and closing the stream
        self._refresh_due = False              # the devices changed while Jarvis was talking: look again after it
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
        """Something that changes when a sound device comes, goes or becomes the default one."""
        now = coreaudio_devices()
        if now is not None:
            return now
        try:                                   # the slow way: a program that takes a second of processor time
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

    def _open(self, reason: str, stop: threading.Event | None = None):
        import sounddevice as sd
        stop = stop or self._stop
        with self._open_lock:
            if stop.is_set():                  # the microphone was switched off while the devices were being checked
                return
            self._close()
            fresh = _refresh_devices(sd)
            self._refresh_due = not fresh and (self._refresh_due or reason == "audio devices changed")
            idx, name = self._pick_device(sd)
            self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", device=idx,
                                          blocksize=FRAME, callback=self._cb)
            self._stream.start()
            if stop.is_set():                  # switched off while it opened
                self._close()
                return
        self.mic_name = name
        self._last_cb = time.time()
        self._defaults = self._sys_defaults() if reason != "start" else self._defaults
        if stop.is_set():
            return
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
        self._stop.set()                       # a watcher still waiting for a slow device check must not come back
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True, name="mic-watch")
        self._thread.start()

    def _run(self, stop: threading.Event):
        last_dev_check = time.time()
        before, self._defaults = self._defaults, self._sys_defaults()
        if None not in (before, self._defaults) and before != self._defaults:
            self._refresh_due = True           # changed while the microphone was off
        try:
            self._open("start", stop)
        except Exception as e:
            self.available = False
            self._next_try = time.time() + 3.0
            self.log(f"[voice] microphone unavailable ({e}); will keep retrying")
        while not stop.wait(0.5):
            try:
                reason = None
                now = time.time()
                if self._stream is None:
                    if now >= self._next_try:
                        reason = "no microphone"
                elif now - self._last_cb > STALL_SECONDS:
                    reason = "no audio for 2.5 s"
                elif self._refresh_due and not _outputs:
                    reason = "audio devices changed"
                elif now - last_dev_check > 10:
                    last_dev_check = time.time()
                    d = self._sys_defaults()
                    if d is not None and self._defaults is not None and d != self._defaults:
                        reason = "audio devices changed"
                        self._defaults = d
                if reason:
                    self.restarts += 1
                    try:
                        self._open(reason, stop)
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
            t.join(timeout=2.0)                   # normally gone at once; a slow device check may outlast this
        self._thread = None
        got = self._open_lock.acquire(timeout=3.0)   # not got: it is opening right now, and closes it again itself
        try:
            self._close()
        finally:
            if got:
                self._open_lock.release()

    def read(self, timeout: float = 0.2):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None
