"""Small choices that survive a restart (which brain, which ears). One JSON file."""
from __future__ import annotations

import json
import threading

from jarvis import config, store

_lock = threading.Lock()          # put() reads, changes and writes the whole file, from the voice threads and the server


def get(key: str, default: str = "") -> str:
    try:
        return str(store.load_json(config.SETTINGS_FILE, dict, "settings").get(key, default))
    except Exception:
        return default


def put(key: str, value: str) -> None:
    try:
        with _lock:
            d = store.load_json(config.SETTINGS_FILE, dict, "settings")
            d[key] = value
            config.save_text(config.SETTINGS_FILE, json.dumps(d))
    except Exception as e:  # noqa: BLE001
        print(f"[settings] could not save: {e!r}")
