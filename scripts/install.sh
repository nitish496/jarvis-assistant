#!/bin/bash
# One-step setup: checks the Mac, makes the Python environment, installs the packages and writes .env.
# Run it from the project folder:  scripts/install.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# A Terminal running under Rosetta reports x86_64, so also ask the hardware itself.
ARM="$(uname -m)"
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = "1" ]; then ARM=arm64; fi
if [ "$(uname -s)" != "Darwin" ] || [ "$ARM" != "arm64" ]; then
  echo "Jarvis needs a Mac with Apple Silicon (M1 or newer)."; exit 1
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
  uv venv --python 3.12 .venv
fi
echo "Installing packages (a few minutes the first time) ..."
uv pip install --python .venv/bin/python -r requirements.txt

scripts/write_env.sh

VOICE_DIR="${JARVIS_KOKORO_DIR:-$ROOT/models/kokoro}"
if [ -f "$VOICE_DIR/kokoro-v1.0.onnx" ] && [ -f "$VOICE_DIR/voices-v1.0.bin" ]; then
  echo "The Kokoro voice is already installed."
else
  read -r -p "Download Jarvis's voice now (about 350 MB; without it the Mac voice is used)? [Y/n] " ANS || ANS=n
  case "${ANS:-y}" in
    [nN]*) echo "Skipped. Run scripts/get_voice.sh any time to add it." ;;
    *) scripts/get_voice.sh || echo "The voice download failed; Jarvis uses the Mac voice. Run scripts/get_voice.sh to retry." ;;
  esac
fi

echo
echo "Done. Start Jarvis with:  scripts/run.sh"
echo "The first start downloads the speech models (about 500 MB) and macOS asks for the microphone."
echo "Optional: scripts/install_launch_agent.sh starts Jarvis when you log in."
