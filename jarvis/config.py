"""Jarvis settings. Values come from the .env file in the project folder (KEY=VALUE lines) or the environment."""
from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("JARVIS_DATA_DIR") or os.path.expanduser("~/Library/Application Support/Jarvis"))   # tests set JARVIS_DATA_DIR to a scratch folder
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

BAD_SETTINGS: list[str] = []       # settings whose value is not a number: the default is used, and the doctor names them


def _number(name: str, default, kind=float):
    """A number from .env. A blank or mistyped one must not stop Jarvis (and the doctor) from starting."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return kind(raw)
    except ValueError:
        BAD_SETTINGS.append(name)
        print(f"[config] {name} is not a number; using {default}", file=sys.stderr)
        return default


# The user's first name, for sign-offs on drafted replies. Empty: no name is written.
USER_NAME = os.getenv("JARVIS_USER_NAME", "").strip()

HOST = "127.0.0.1"
PORT = _number("JARVIS_PORT", 8765, int)
DASHBOARD_URL = f"http://{HOST}:{PORT}/"

# Claude (default per Anthropic guidance; JARVIS_MODEL=claude-haiku-5-5 is the cheap, fast option)
MODEL = os.getenv("JARVIS_MODEL", "claude-opus-5-5")
# Easy requests (a greeting, a fact, one simple action) go to this smaller, faster model; hard ones use MODEL.
FAST_MODEL = os.getenv("JARVIS_FAST_MODEL", "claude-haiku-5-5")
EFFORT = os.getenv("JARVIS_EFFORT", "low")

# Which model family thinks for Jarvis. "claude" needs ANTHROPIC_API_KEY, "gemini" needs GEMINI_API_KEY.
# Default: Claude when an Anthropic key is present, otherwise Gemini when a Gemini key is present.
PROVIDER = os.getenv("JARVIS_PROVIDER", "").lower() or (
    "claude" if os.getenv("ANTHROPIC_API_KEY") or not os.getenv("GEMINI_API_KEY") else "gemini")
# Measured on this key (4 calls each): gemini-3.5-flash-lite answered every time in 0.5-1.0 s; the
# other models mostly returned 503/504 "overloaded". The backups are tried only if the first fails.
# Measured 2026-11-17 with the full system prompt and 80 tools: gemini-3.1-flash-lite first word 1.47 s and
# 10/10 tools right; gemini-3.5-flash-lite 3.5 s (also 10/10); gemini-3.6-flash over a minute (not for chat).
GEMINI_MODEL = os.getenv("JARVIS_GEMINI_MODEL", "gemini-3.1-flash-lite")
GEMINI_SMART = os.getenv("JARVIS_GEMINI_SMART", "gemini-3.6-flash")     # for sub-agents and deep work
GEMINI_BACKUPS = [m for m in os.getenv("JARVIS_GEMINI_BACKUPS", "gemini-3.5-flash-lite").split(",") if m]
# gemini-3.5-flash-lite rejects a zero thinking budget (400), so thinking is left at the model default
# unless JARVIS_GEMINI_THINKING=off is set for a model that accepts it.
# Seeing the screen: the stronger model first (it points far more accurately), the fast one as backup.
VISION_MODELS = [m for m in os.getenv("JARVIS_VISION_MODELS", "gemini-3.5-flash-lite,gemini-3.6-flash,gemini-3.1-flash-lite").split(",") if m]
GEMINI_THINKING_OFF = os.getenv("JARVIS_GEMINI_THINKING", "").lower() in ("off", "0", "false", "no")

# Extra cloud servers that speak the OpenAI chat format: name -> (address, key name in .env, model,
# words to look for if that model is gone). A server joins in as soon as its key is in .env.
OPENAI_PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY",
             os.getenv("JARVIS_GROQ_MODEL", "openai/gpt-oss-120b"),
             ("gpt-oss-120b", "llama-3.3-70b", "kimi-k2", "qwen", "gpt-oss-20b", "llama")),
    "cerebras": ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY",
                 os.getenv("JARVIS_CEREBRAS_MODEL", "gpt-oss-120b"), ("gpt-oss-120b", "qwen", "llama")),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
                   os.getenv("JARVIS_OPENROUTER_MODEL", "openai/gpt-oss-120b"), ("gpt-oss-120b", "llama-3.3-70b")),
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY",
               os.getenv("JARVIS_NVIDIA_MODEL", "meta/llama-3.3-70b-instruct"), ("llama-3.3-70b", "llama")),
}


_KEY_NAMES = {"gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY"}


def keys(provider: str) -> list[str]:
    """Every key held for a server: NAME, then NAME_2, NAME_3 ... up to NAME_9. With more than
    one, a busy or used-up key hands over to the next, so the same server can keep answering."""
    name = OPENAI_PROVIDERS[provider][1] if provider in OPENAI_PROVIDERS else _KEY_NAMES.get(provider, "")
    if not name:
        return []
    found = [os.getenv(name, "")] + [os.getenv(f"{name}_{n}", "") for n in range(2, 10)]
    return list(dict.fromkeys(k.strip() for k in found if k.strip()))


def has_key(provider: str) -> bool:
    return bool(keys(provider))                  # same rule as keys(): backup keys count, blank ones do not


def cloud_chain() -> list[str]:
    """Cloud servers in the order they are tried. If one is busy or fails, the next one answers.
    JARVIS_CHAIN=groq,gemini sets the order by hand; otherwise: Groq (fastest), the main provider,
    then the rest - each only if its key is present."""
    names = [n.strip() for n in os.getenv("JARVIS_CHAIN", "").lower().split(",") if n.strip()] or \
        ["groq", PROVIDER, "gemini", "claude", "cerebras", "nvidia", "openrouter"]
    out = [n for n in dict.fromkeys(names) if has_key(n)]
    return out or [PROVIDER]


def model_of(provider: str) -> str:
    if provider in OPENAI_PROVIDERS:
        return OPENAI_PROVIDERS[provider][2]
    return GEMINI_MODEL if provider == "gemini" else MODEL


# Local model (Ollama on this Mac). Empty model = the first installed model that can call tools.
OLLAMA_URL = os.getenv("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("JARVIS_OLLAMA_MODEL", "")
OLLAMA_CTX = _number("JARVIS_OLLAMA_CTX", 8192, int)

# The trained local model: base weights from Hugging Face plus the adapter made by scripts/train_local.sh.
# JARVIS_LOCAL=ollama goes back to the plain Ollama model.
_BASE_DIR = Path(__file__).resolve().parent.parent / "models" / "llama31-4bit"      # a copy kept in the project
TUNED_BASE = os.getenv("JARVIS_TUNED_BASE") or (str(_BASE_DIR) if (_BASE_DIR / "model.safetensors").exists()
                                                else "mlx-community/Meta-Llama-3.1-8B-Instruct-4bit")
TUNED_ADAPTER = Path(os.getenv("JARVIS_TUNED_ADAPTER", str(Path(__file__).resolve().parent.parent / "models" / "jarvis-lora")))
TUNED_PORT = _number("JARVIS_TUNED_PORT", 8766, int)
WAKE_REPLY = os.getenv("JARVIS_WAKE_REPLY", "1") != "0"         # answer a bare "Jarvis" aloud
LOCAL_ENGINE = os.getenv("JARVIS_LOCAL", "auto").lower()      # auto | tuned | ollama

# Butler persona: address the user as "sir". JARVIS_SIR=0 turns it off.
# "Jarvis, make a video": sent to this Claude Code session in the Claude desktop app, then watched.
VIDEO_CHAT = os.getenv("JARVIS_VIDEO_CHAT", "Script and animation workflow")
VIDEO_ASK = os.getenv("JARVIS_VIDEO_ASK", "Make a video")
PERSONA_SIR = os.getenv("JARVIS_SIR", "1").lower() not in ("0", "false", "no", "off")

# Voice
WAKE_WORD = "jarvis"
# small.en: measured on real speaker-to-mic audio, it hears "Jarvis" right where base.en did not
# ("Jarl Lewis"). About 0.15 s per command on Apple Silicon.
# Ears for other languages (Telugu, Hindi, ...): a bigger model that hears many languages. It is
# downloaded (about 1.6 GB) the first time "all languages" is switched on.
WHISPER_MULTI = os.getenv("JARVIS_WHISPER_MULTI", "mlx-community/whisper-large-v3-turbo")
HOME_CITY = os.getenv("JARVIS_CITY", "")          # for weather; else a remembered "He lives in ..."
WHISPER_TE = os.getenv("JARVIS_WHISPER_TE", "")   # optional bigger model for the Telugu pass only
# Which program listens: "mlx" (Apple Silicon's graphics chip) or "cpu" (any processor; see voice/stt_cpu.py).
STT_ENGINE = os.getenv("JARVIS_STT", "").lower() or ("cpu" if platform.machine() in ("x86_64", "AMD64") else "mlx")
WHISPER_MODEL = os.getenv("JARVIS_WHISPER_MODEL", "mlx-community/whisper-small.en-mlx")
# Speech engine: "charon" = the Gemini live voice the earlier Jarvis had (needs GEMINI_API_KEY and
# internet); "say" = the built-in Mac voice (offline). Default: charon when a Gemini key exists.
# "kokoro" = a small speech model on this Mac: one steady voice, offline. Used by default when its
# files are there, because the Gemini voice was measured to drift in pitch from line to line.
KOKORO_DIR = Path(os.getenv("JARVIS_KOKORO_DIR", str(Path(__file__).resolve().parent.parent / "models" / "kokoro")))
KOKORO_VOICE = os.getenv("JARVIS_KOKORO_VOICE", "bm_george")
KOKORO_SPEED = _number("JARVIS_KOKORO_SPEED", 1.05)
TTS_ENGINE = os.getenv("JARVIS_TTS", "").lower() or (
    "kokoro" if (KOKORO_DIR / "kokoro-v1.0.onnx").exists() else "charon" if os.getenv("GEMINI_API_KEY") else "say")
CHARON_VOICE = os.getenv("JARVIS_CHARON_VOICE", "Charon")
CHARON_MODELS = [m for m in os.getenv("JARVIS_CHARON_MODELS", "gemini-3.8-live,gemini-3.1-flash-live-preview").split(",") if m]
TTS_VOICE = os.getenv("JARVIS_VOICE", "")          # empty = system default voice
TTS_RATE = _number("JARVIS_RATE", 185, int)    # words per minute
MIC = os.getenv("JARVIS_MIC", "")                  # part of a device name; empty = built-in mic
HOTKEY = "<alt>+<space>"                           # Option+Space: push-to-talk / stop
# Every combination that works as push-to-talk. Control+Space was added beside Option+Space.
HOTKEYS = [h.strip() for h in os.getenv("JARVIS_HOTKEYS", "<alt>+<space>,<ctrl>+<space>").split(",") if h.strip()]
# Mail that needs him. UNI_DOMAINS: the university's mail domains (set in .env), so its mail is
# always counted as needing attention. MAIL_WATCH: minutes between checks for new such mail (0 = off).
UNI_DOMAINS = [d for d in os.getenv("JARVIS_UNI_DOMAINS", "").split(",") if d.strip()]
MAIL_WATCH = _number("JARVIS_MAIL_WATCH", 20.0)
# The microphone sleeps (stream closed, nothing listens) when the screen is locked or the display is off, or after
# this many minutes with no key or mouse; it wakes on the first touch. 0 = never sleep on idle.
MIC_SLEEP_MIN = _number("JARVIS_MIC_SLEEP_MIN", 10.0)
# The university Google address, when that account cannot be added to the Mail app. Its unread mail
# is then read through Safari, where he is signed in to it (set in .env; nothing is stored here).
UNI_MAIL = os.getenv("JARVIS_UNI_MAIL", "").strip()

# Files
TASKS_FILE = DATA_DIR / "tasks.json"
ACTION_LOG = DATA_DIR / "actions.jsonl"
SETTINGS_FILE = Path(os.getenv("JARVIS_SETTINGS_FILE", "") or DATA_DIR / "settings.json")
MEMORY_FILE = Path(os.getenv("JARVIS_MEMORY_FILE", "") or DATA_DIR / "memory.json")


def save_text(path, text: str, mode: int | None = None) -> None:
    """Save a small file whole or not at all: written beside the old one, then swapped in. mode (e.g. 0o600 for the
    file with the keys) is set on the new file before any text goes in, so it is never readable by others."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    if mode is None:
        tmp.write_text(text, encoding="utf-8")
    else:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        os.fchmod(fd, mode)                      # a .tmp left from before keeps its old mode otherwise
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    tmp.replace(path)


def trim_finished(items: list, keep: int, finished) -> list:
    """At most `keep` items, by dropping the oldest finished ones (finished(item) is true) first. Items still
    waiting are never dropped to make room."""
    over = len(items) - keep
    if over <= 0:
        return list(items)
    drop = {id(x) for x in [x for x in items if finished(x)][:over]}
    return [x for x in items if id(x) not in drop]


def port_taken(host: str | None = None, port: int | None = None) -> bool:
    """True when something listens on Jarvis's dashboard port. A plain bind() test also fails for a minute after
    Jarvis quits (closed connections linger in TIME_WAIT), so the probe allows reuse, as the dashboard itself does,
    and a live listener is also found by connecting to it."""
    import socket
    host, port = host or HOST, port or PORT
    try:
        with socket.create_connection((host if host not in ("0.0.0.0", "") else "127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        pass
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        s.close()
