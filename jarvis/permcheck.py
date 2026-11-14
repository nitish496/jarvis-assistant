"""macOS permission checks for Jarvis.

check_all() -> list of {name, status, why, fix}; status is "granted" | "missing" | "unknown".
`python -m jarvis.permcheck` prints a table.

macOS grants these permissions to the HOST app (Terminal/iTerm when you run from a
shell, Jarvis.app when packaged), so results reflect the host that launched Python.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

PANES = {
    "Microphone": "Privacy_Microphone",
    "Accessibility": "Privacy_Accessibility",
    "Screen Recording": "Privacy_ScreenCapture",
    "Full Disk Access": "Privacy_AllFiles",
    "Automation": "Privacy_Automation",
    "Input Monitoring": "Privacy_ListenEvent",
}

_APP_PROCESS = {"Music": "Music", "Finder": "Finder", "System Events": "System Events"}


def _entry(name, status, why, fix):
    return {"name": name, "status": status, "why": why, "fix": fix}


def check_microphone() -> dict:
    why = "Needed to hear you (wake word and speech-to-text)."
    fix = ("System Settings > Privacy & Security > Microphone: switch on your host app "
           "(Terminal or Jarvis).")
    try:
        import AVFoundation  # type: ignore
        st = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeAudio)
        # 0 not determined, 1 restricted, 2 denied, 3 authorized
        if st == 3:
            return _entry("Microphone", "granted", why, "")
        if st == 0:
            return _entry("Microphone", "missing", why,
                          "Not asked yet. macOS will prompt the first time Jarvis listens - click Allow. " + fix)
        return _entry("Microphone", "missing", why, fix)
    except Exception as e:
        return _entry("Microphone", "unknown", why,
                      f"Could not check ({type(e).__name__}); install pyobjc-framework-AVFoundation. " + fix)


def check_accessibility() -> dict:
    why = "Needed for the Option+Space hotkey and for controlling other apps' windows."
    fix = ("System Settings > Privacy & Security > Accessibility: switch on your host app "
           "(Terminal or Jarvis). Also add it under Input Monitoring if the hotkey does nothing.")
    try:
        from ApplicationServices import AXIsProcessTrusted  # type: ignore
        return _entry("Accessibility", "granted" if AXIsProcessTrusted() else "missing", why,
                      "" if AXIsProcessTrusted() else fix)
    except Exception as e:
        return _entry("Accessibility", "unknown", why,
                      f"Could not check ({type(e).__name__}); install pyobjc-framework-ApplicationServices.")


def check_screen_recording() -> dict:
    why = "Only needed if you ask Jarvis to look at your screen."
    fix = "System Settings > Privacy & Security > Screen & System Audio Recording: switch on your host app."
    try:
        from Quartz import CGPreflightScreenCaptureAccess  # type: ignore
        ok = bool(CGPreflightScreenCaptureAccess())
        return _entry("Screen Recording", "granted" if ok else "missing", why, "" if ok else fix)
    except Exception as e:
        return _entry("Screen Recording", "unknown", why,
                      f"Could not check ({type(e).__name__}); install pyobjc-framework-Quartz.")


def check_full_disk() -> dict:
    why = "Only needed if you want Jarvis to read protected folders (Mail, Messages, Safari data)."
    fix = "System Settings > Privacy & Security > Full Disk Access: switch on your host app, then restart Jarvis."
    for p in (Path.home() / "Library/Mail", Path.home() / "Library/Safari"):
        try:
            if p.exists():
                os.listdir(p)
                return _entry("Full Disk Access", "granted", why, "")
        except PermissionError:
            return _entry("Full Disk Access", "missing", why, fix)
        except OSError:
            continue
    try:
        with open(Path.home() / "Library/Application Support/com.apple.TCC/TCC.db", "rb") as f:
            f.read(1)
        return _entry("Full Disk Access", "granted", why, "")
    except PermissionError:
        return _entry("Full Disk Access", "missing", why, fix)
    except OSError:
        return _entry("Full Disk Access", "unknown", why, "Could not tell; only matters for protected folders.")


def _running(app: str) -> bool:
    try:
        r = subprocess.run(["pgrep", "-x", _APP_PROCESS.get(app, app)], capture_output=True, timeout=3)
        return r.returncode == 0
    except Exception:
        return False


def check_automation(app: str) -> dict:
    name = f"Automation: {app}"
    why = {"Music": "Needed to play, pause and skip songs in the Music app.",
           "Finder": "Needed to open, move and trash files via Finder.",
           "System Events": "Needed for volume, app control and keystrokes."}[app]
    fix = (f"System Settings > Privacy & Security > Automation: under your host app (Terminal or Jarvis) "
           f"switch on {app}.")
    if not _running(app):
        return _entry(name, "unknown", why, f"Unknown until first use ({app} is not running; Jarvis will not launch it just to check).")
    try:
        r = subprocess.run(["osascript", "-e", f'tell application "{app}" to get name'],
                           capture_output=True, text=True, timeout=4)
    except subprocess.TimeoutExpired:
        return _entry(name, "unknown", why, "The check timed out - a permission dialog may be waiting on screen. Click Allow, then re-check.")
    except Exception as e:
        return _entry(name, "unknown", why, f"Could not run osascript: {e}")
    if r.returncode == 0:
        return _entry(name, "granted", why, "")
    if "-1743" in r.stderr:
        return _entry(name, "missing", why, fix)
    return _entry(name, "unknown", why, f"Unexpected response: {r.stderr.strip()[:120]}")


def check_all() -> list[dict]:
    return [
        check_microphone(),
        check_accessibility(),
        check_automation("Music"),
        check_automation("Finder"),
        check_automation("System Events"),
        check_screen_recording(),
        check_full_disk(),
    ]


def open_settings(name: str) -> bool:
    key = "Automation" if name.startswith("Automation") else name
    pane = PANES.get(key, "")
    url = "x-apple.systempreferences:com.apple.preference.security" + (f"?{pane}" if pane else "")
    return subprocess.run(["open", url]).returncode == 0


def missing(results: list[dict] | None = None) -> list[dict]:
    return [r for r in (results if results is not None else check_all()) if r["status"] == "missing"]


def format_table(results: list[dict]) -> str:
    w = max(len(r["name"]) for r in results)
    lines = [f"{'Permission'.ljust(w)}  {'Status'.ljust(8)}  Note"]
    for r in results:
        note = r["fix"] or r["why"]
        lines.append(f"{r['name'].ljust(w)}  {r['status'].ljust(8)}  {note}")
    return "\n".join(lines)


if __name__ == "__main__":
    print("Permissions below apply to the app that launched this process (Terminal, or Jarvis.app).\n")
    print(format_table(check_all()))
