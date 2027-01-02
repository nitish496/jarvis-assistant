#!/bin/bash
# One-step setup: checks the Mac, makes the Python environment, installs the packages and writes .env.
# Run it from the project folder:  scripts/install.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Both kinds of Mac work. A Terminal running under Rosetta reports x86_64, so also ask the hardware itself.
ARM="$(uname -m)"
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = "1" ]; then ARM=arm64; fi
if [ "$(uname -s)" != "Darwin" ]; then
  echo "Jarvis needs a Mac: it works through macOS (Music, Mail, Calendar, the menu bar)."; exit 1
fi
MACOS="$(sw_vers -productVersion 2>/dev/null || echo 0)"
# On Apple Silicon the speech packages (onnxruntime, mlx) are only published for macOS 14 and up.
if [ "$ARM" = "arm64" ]; then NEED=14; else NEED=13; fi
if [ "${MACOS%%.*}" -lt "$NEED" ]; then echo "Jarvis needs macOS $NEED or newer on this Mac (it has $MACOS)."; exit 1; fi
if [ "$ARM" != "arm64" ]; then
  echo "This is an Intel Mac: Jarvis runs in light mode here, with speech recognition made for this processor."
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "Jarvis uses uv to install Python packages. Install it first:"
  echo "  brew install uv      (or see https://docs.astral.sh/uv/)"
  exit 1
fi

if [ -x .venv/bin/python ]; then
  echo "Using the existing .venv ..."
else
  echo "Making the Python 3.12 environment in .venv ..."
  # The Python must be the kind this Mac's chip runs itself, also when this Terminal runs under Rosetta.
  if [ "$ARM" = "arm64" ]; then uv venv --python cpython-3.12-macos-aarch64 .venv; else uv venv --python 3.12 .venv; fi
fi
echo "Installing packages (a few minutes the first time) ..."
uv pip install --python .venv/bin/python -r requirements.txt

scripts/write_env.sh

VOICE_DIR="${JARVIS_KOKORO_DIR:-$ROOT/models/kokoro}"
if [ -f "$VOICE_DIR/kokoro-v1.0.onnx" ] && [ -f "$VOICE_DIR/voices-v1.0.bin" ]; then
  echo "The Kokoro voice is already installed."
else
  if [ "$ARM" = "arm64" ]; then
    DEF=y; read -r -p "Download Jarvis's voice now (about 350 MB; without it the Mac voice is used)? [Y/n] " ANS || ANS=n
  else
    DEF=n; read -r -p "Download Jarvis's own voice (about 350 MB)? It is real work for an Intel processor; the Mac voice is almost free. [y/N] " ANS || ANS=n
  fi
  case "${ANS:-$DEF}" in
    [nN]*) echo "Skipped. Run scripts/get_voice.sh any time to add it." ;;
    *) scripts/get_voice.sh || echo "The voice download failed; Jarvis uses the Mac voice. Run scripts/get_voice.sh to retry." ;;
  esac
fi

echo
echo "Done. Start Jarvis with:  scripts/run.sh"
echo "The first start downloads the speech models (200 to 500 MB) and macOS asks for the microphone."
echo "Optional: scripts/install_launch_agent.sh starts Jarvis when you log in."
