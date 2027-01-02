"""Setup check: `python -m jarvis.doctor` (or `scripts/doctor.sh`) says what is ready and what to fix.

For a new user, and for helping one: each line is OK, FIX (Jarvis cannot work until it is fixed) or NOTE
(something works less well). Nothing here changes anything; --online also checks that the Anthropic key is
accepted, with one free request (the model list). Exit code 1 when anything needs fixing.
"""
from __future__ import annotations

import importlib.util
import os
import re
import stat
import sys
from pathlib import Path

from jarvis import config

OK, FIX, NOTE = "OK", "FIX", "NOTE"

# Package (import name) -> what stops working without it.
PACKAGES = {
    "anthropic": "answers from Claude",
    "aiohttp": "the dashboard",
    "numpy": "the voice",
    "psutil": "battery and processor readings",
    "sounddevice": "hearing you through the microphone",
    ("sherpa_onnx" if config.STT_ENGINE == "cpu" else "mlx_whisper"): "understanding speech",
    "openwakeword": "the wake word 'Jarvis'",
    "kokoro_onnx": "Jarvis's own voice",
    "rumps": "the menu bar icon",
    "pynput": "the Control+Space hotkey",
}
_MAC_ONLY = {"sounddevice", "mlx_whisper", "sherpa_onnx", "openwakeword", "kokoro_onnx", "rumps", "pynput"}


def _python() -> tuple[str, str, str]:
    v = sys.version_info
    if v[:2] == (3, 12):
        return OK, f"Python {v[0]}.{v[1]}", ""
    return NOTE, f"Python {v[0]}.{v[1]}", "Jarvis is tested on Python 3.12: run scripts/install.sh to make that .venv."


def _packages(mac: bool) -> list[tuple[str, str, str]]:
    out = []
    for mod, what in PACKAGES.items():
        if not mac and mod in _MAC_ONLY:
            continue
        if importlib.util.find_spec(mod) is None:
            out.append((FIX, f"Package {mod} missing ({what})", "Run scripts/install.sh again."))
    return out or [(OK, "Packages installed", "")]


def _env_file() -> tuple[str, str, str]:
    env = config.ROOT / ".env"
    if not env.exists():
        if any(config.keys(p) for p in ("claude", "gemini", *config.OPENAI_PROVIDERS)):
            return NOTE, "No .env settings file (keys come from this terminal's environment)", \
                "Jarvis started at login or from the Dock does not see them: run scripts/install.sh to keep them in .env."
        return FIX, "No .env settings file", "Run scripts/install.sh (it asks for your key and writes .env)."
    mode = stat.S_IMODE(env.stat().st_mode)
    if mode & 0o077:
        return FIX, f".env can be read by other users (mode {oct(mode)})", f"Run: chmod 600 {env}"
    return OK, ".env present, readable only by you", ""


def _keys() -> tuple[str, str, str]:
    have = [p for p in ("claude", "gemini", *config.OPENAI_PROVIDERS) if config.keys(p)]
    if not have:
        return FIX, "No AI key", "Put ANTHROPIC_API_KEY=... in .env, or add a key in Settings (S) on the dashboard."
    if "claude" not in have:
        return NOTE, f"No Anthropic key; answering with {', '.join(have)}", \
            "Claude gives the best answers: add ANTHROPIC_API_KEY to .env."
    return OK, "AI keys: " + ", ".join(have), ""


def _mistyped() -> list[tuple[str, str, str]]:
    """Lines in .env that were typed so that they do not mean what was meant. A key's value is never shown."""
    out = [(NOTE, f"{name} is not a number, so the default is used", "Fix or remove that line in .env.")
           for name in config.BAD_SETTINGS]
    bases = [*config._KEY_NAMES.values(), *(p[1] for p in config.OPENAI_PROVIDERS.values())]
    for name in (f"{base}{n}" for base in bases for n in ["", *(f"_{i}" for i in range(2, 10))]):
        if re.search(r"\s", os.getenv(name, "").strip()):
            out.append((FIX, f"{name} has spaces in it, so it will be refused",
                        "In .env, leave only the key after the = sign (no note on the same line)."))
    return out


def _voice() -> tuple[str, str, str]:
    d = config.KOKORO_DIR
    if (d / "kokoro-v1.0.onnx").exists() and (d / "voices-v1.0.bin").exists():
        return OK, "Jarvis's voice installed", ""
    return NOTE, "Jarvis's own voice is not installed (the Mac voice is used)", "Run scripts/get_voice.sh."


def _light() -> tuple[str, str, str]:
    from jarvis import light
    what = {"auto": "automatic", "on": "always on", "off": "always off"}[light.mode()]
    return OK, f"Light mode {'on' if light.on() else 'off'} ({what}); change it in Settings (S) on the dashboard", ""


def _data_dir() -> tuple[str, str, str]:
    d = Path(config.DATA_DIR)
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".doctor-probe"
        probe.write_text("x")
        probe.unlink()
        return OK, f"Data folder writable ({d})", ""
    except OSError as e:
        return FIX, f"Cannot write the data folder {d}", f"Check its permissions ({e.strerror})."


def _port() -> tuple[str, str, str]:
    if not config.port_taken():
        return OK, f"Dashboard port {config.PORT} free", ""
    return NOTE, f"Port {config.PORT} is in use (Jarvis may already be running)", \
        "If Jarvis is not running, start it with: scripts/run.sh --port 8800"


def _permissions() -> list[tuple[str, str, str]]:
    try:
        from jarvis import permcheck
        res = permcheck.check_all()
    except Exception as e:  # noqa: BLE001
        return [(NOTE, "Could not check macOS permissions", str(e)[:120])]
    out = []
    for r in res:
        if r["status"] == "missing":
            out.append((FIX if r["name"] == "Microphone" else NOTE, f"Permission missing: {r['name']}", r["fix"]))
    return out or [(OK, "macOS permissions granted (for the app that ran this check)", "")]


def _online() -> tuple[str, str, str]:
    keys = config.keys("claude")
    if not keys:
        return NOTE, "Anthropic key not checked (none set)", ""
    try:
        import anthropic
        anthropic.Anthropic(api_key=keys[0], timeout=15).models.list(limit=1)
        return OK, "Anthropic key accepted", ""
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__
        if "Authentication" in name or "PermissionDenied" in name:
            return FIX, "Anthropic rejected the key", "Check ANTHROPIC_API_KEY in .env (a new key from the console)."
        return NOTE, f"Could not reach Anthropic ({name})", "Check the internet connection."


def run(online: bool = False, mac: bool | None = None) -> list[tuple[str, str, str]]:
    mac = sys.platform == "darwin" if mac is None else mac
    checks = [_python(), *_packages(mac), _env_file(), _keys(), *_mistyped(), _voice(), _light(), _data_dir(), _port()]
    if mac:
        checks += _permissions()
    if online:
        checks.append(_online())
    return checks


def render(checks) -> str:
    from jarvis import __version__
    lines = [f"Jarvis {__version__} setup check"]
    for status, what, fix in checks:
        lines.append(f"  [{status:>4}] {what}" + (f"\n         -> {fix}" if fix and status != OK else ""))
    bad = sum(1 for c in checks if c[0] == FIX)
    lines.append("Ready." if not bad else f"{bad} thing{'s' if bad > 1 else ''} to fix before Jarvis can work.")
    return "\n".join(lines)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    checks = run(online="--online" in argv)
    print(render(checks))
    return 1 if any(c[0] == FIX for c in checks) else 0


if __name__ == "__main__":
    import warnings
    warnings.simplefilter("ignore")      # PYTHONWARNINGS set here would be too late: Python reads it at start
    sys.exit(main())
