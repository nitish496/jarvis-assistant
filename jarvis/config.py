"""Jarvis settings. Values come from ~/Jarvis/.env (KEY=VALUE lines) or the environment."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.path.expanduser("~/Library/Application Support/Jarvis"))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_env() -> None:
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

HOST = "127.0.0.1"
PORT = int(os.getenv("JARVIS_PORT", "8765"))
DASHBOARD_URL = f"http://{HOST}:{PORT}/"

# Claude (default per Anthropic guidance; JARVIS_MODEL=claude-haiku-5-5 is the cheap, fast option)
MODEL = os.getenv("JARVIS_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("JARVIS_EFFORT", "low")

# Voice
WAKE_WORD = "jarvis"
# small.en: measured on real speaker-to-mic audio, it hears "Jarvis" right where base.en did not
# ("Jarl Lewis"). About 0.15 s per command on Apple Silicon.
WHISPER_MODEL = os.getenv("JARVIS_WHISPER_MODEL", "mlx-community/whisper-small.en-mlx")
TTS_VOICE = os.getenv("JARVIS_VOICE", "")          # empty = system default voice
TTS_RATE = int(os.getenv("JARVIS_RATE", "185"))    # words per minute
MIC = os.getenv("JARVIS_MIC", "")                  # part of a device name; empty = built-in mic
HOTKEY = "<alt>+<space>"                           # Option+Space: push-to-talk / stop

# Files
TASKS_FILE = DATA_DIR / "tasks.json"
ACTION_LOG = DATA_DIR / "actions.jsonl"
SETTINGS_FILE = DATA_DIR / "settings.json"
