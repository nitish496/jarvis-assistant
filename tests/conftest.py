"""Test settings: no network voice, and plain canned replies (the persona has its own test)."""
import os

os.environ["JARVIS_TTS"] = "say"
os.environ["JARVIS_SIR"] = "0"
os.environ.setdefault("JARVIS_PROVIDER", "claude")

import tempfile
_tmp = tempfile.mkdtemp(prefix="jarvis-test-")
os.environ["JARVIS_MEMORY_FILE"] = os.path.join(_tmp, "memory.json")
os.environ["JARVIS_SETTINGS_FILE"] = os.path.join(_tmp, "settings.json")
