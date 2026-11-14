"""Test settings: no network voice, and plain canned replies (the persona has its own test)."""
import os

os.environ["JARVIS_TTS"] = "say"
os.environ["JARVIS_SIR"] = "0"
os.environ.setdefault("JARVIS_PROVIDER", "claude")
