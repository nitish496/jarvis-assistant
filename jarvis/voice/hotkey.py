"""Global push-to-talk keys (Option+Space and Control+Space) via pynput. Never crashes the app if it cannot start."""
from __future__ import annotations

from .. import config


def key_token(k):
    """Layout-proof key identity: Option+Space can arrive as ' ' or a non-breaking space."""
    from pynput import keyboard
    if isinstance(k, keyboard.Key):
        return "alt" if k.name.startswith("alt") else "ctrl" if k.name.startswith("ctrl") else k.name
    if getattr(k, "vk", None) == 49 or getattr(k, "char", None) in (" ", "\xa0"):
        return "space"
    ch = getattr(k, "char", None)
    return ch.lower() if ch else getattr(k, "vk", None)


class Hotkey:
    def __init__(self, on_down, on_up, log=print):
        self.on_down, self.on_up, self.log = on_down, on_up, log
        self.listener = None
        self._down = False
        self._keys: set = set()

    def start(self) -> bool:
        try:
            from pynput import keyboard
            combos = [{key_token(k) for k in keyboard.HotKey.parse(h)} for h in config.HOTKEYS]

            def held() -> bool:
                return any(c <= self._keys for c in combos)

            def press(k):
                try:
                    self._keys.add(key_token(k))
                    if not self._down and held():
                        self._down = True
                        self.on_down()
                except Exception as e:                  # never let a callback kill the listener
                    self.log(f"[voice] hotkey error: {e!r}")

            def release(k):
                try:
                    self._keys.discard(key_token(k))
                    if self._down and not held():
                        self._down = False
                        self.on_up()
                except Exception as e:
                    self.log(f"[voice] hotkey error: {e!r}")

            listener = keyboard.Listener(on_press=press, on_release=release)
            listener.daemon = True
            listener.start()
            listener.wait()
            if not listener.is_alive():
                raise RuntimeError("listener thread exited")
            self.listener = listener
            return True
        except Exception as e:
            self.log(f"[voice] hotkey {config.HOTKEYS} unavailable ({e}); grant Accessibility / Input "
                     "Monitoring to the host app. Continuing without hotkey.")
            return False

    def stop(self):
        try:
            if self.listener:
                self.listener.stop()
        except Exception:
            pass
