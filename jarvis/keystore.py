"""Keys and server order, edited from the settings screen. Keys live in ~/Jarvis/.env (never in git, mode 600);
only the last four characters ever go back to the screen."""
from __future__ import annotations

import os

from jarvis import config

ENV = config.ROOT / ".env"
LABELS = {"gemini": "Gemini", "openrouter": "OpenRouter", "nvidia": "NVIDIA NIM", "groq": "Groq",
          "cerebras": "Cerebras", "claude": "Claude"}
ORDER_DEFAULT = ["groq", "gemini", "claude", "cerebras", "nvidia", "openrouter"]


def _name(provider: str) -> str:
    if provider in config.OPENAI_PROVIDERS:
        return config.OPENAI_PROVIDERS[provider][1]
    return config._KEY_NAMES.get(provider, "")


def write_env(name: str, value: str) -> None:
    """Set NAME=value in .env (whole file swapped in at once), and in this running process. Empty value removes it."""
    value = (value or "").strip().replace("\n", "").replace("\r", "")
    lines = ENV.read_text().splitlines() if ENV.exists() else []
    out, done = [], False
    for line in lines:
        k = line.split("=", 1)[0].strip()
        if k == name and not line.lstrip().startswith("#"):
            if value and not done:
                out.append(f"{name}={value}")
            done = True
            continue
        out.append(line)
    if value and not done:
        out.append(f"{name}={value}")
    config.save_text(ENV, "\n".join(out) + "\n")
    try:
        os.chmod(ENV, 0o600)
    except OSError:
        pass
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)


def set_key(provider: str, value: str) -> bool:
    name = _name(provider)
    if not name:
        return False
    write_env(name, value)
    return True


def chain() -> list[str]:
    return config.cloud_chain()


def set_chain(order: list[str]) -> list[str]:
    ok = [p for p in dict.fromkeys(order) if p in LABELS]
    write_env("JARVIS_CHAIN", ",".join(ok))
    return ok


def set_ollama(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "http://" + url
    write_env("JARVIS_OLLAMA_URL", url)
    config.OLLAMA_URL = url or "http://127.0.0.1:11434"
    return config.OLLAMA_URL


def status() -> dict:
    prov = []
    for p, label in LABELS.items():
        ks = config.keys(p)
        prov.append({"id": p, "label": label, "set": bool(ks), "hint": ("…" + ks[0][-4:]) if ks else "", "keys": len(ks)})
    return {"providers": prov, "order": chain(), "ollama": {"url": config.OLLAMA_URL, "model": config.OLLAMA_MODEL}}
