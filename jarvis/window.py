"""Dashboard window. `python -m jarvis.window` (own process; pywebview needs a main thread).

If a window process is already running, bring it to front instead of opening a second.
Falls back to the default browser if pywebview is unavailable.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

from jarvis import config

PID_FILE = config.DATA_DIR / "window.pid"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _existing_pid() -> int | None:
    try:
        pid = int(PID_FILE.read_text().strip())
    except Exception:
        return None
    if pid != os.getpid() and _alive(pid):
        try:
            cmd = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
            if "jarvis.window" in cmd:
                return pid
        except Exception:
            pass
    return None


def _front(pid: int) -> None:
    script = f'tell application "System Events" to set frontmost of (first process whose unix id is {pid}) to true'
    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5)


def open_window(url: str | None = None) -> int:
    """Spawn (or raise) the window process. Called from the menu bar / app. Returns pid."""
    if os.environ.get("JARVIS_NO_WINDOW"):      # used by tests
        return 0
    pid = _existing_pid()
    if pid:
        try:
            _front(pid)
        except Exception:
            pass
        return pid
    p = subprocess.Popen([sys.executable, "-m", "jarvis.window"] + ([url] if url else []), cwd=str(config.ROOT),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    return p.pid


def main() -> int:
    url = config.DASHBOARD_URL
    for a in sys.argv[1:]:
        if a.startswith("http"):
            url = a
    pid = _existing_pid()
    if pid:
        _front(pid)
        return 0
    try:
        import webview  # type: ignore
    except Exception as e:
        print(f"[window] pywebview unavailable ({e!r}); opening default browser", file=sys.stderr)
        subprocess.run(["open", url])
        return 0
    PID_FILE.write_text(str(os.getpid()))
    try:
        webview.create_window("Jarvis", url, width=1200, height=800, background_color="#05080f",
                              text_select=True)      # off by default: nothing could be selected or copied
        webview.start()
    finally:
        try:
            if PID_FILE.read_text().strip() == str(os.getpid()):
                PID_FILE.unlink()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    t0 = time.time()
    rc = main()
    sys.exit(rc)
