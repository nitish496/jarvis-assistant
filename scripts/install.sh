#!/bin/bash
# One-step setup: checks the Mac, makes the Python environment, installs the packages and writes .env.
# Run it from the project folder:  scripts/install.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "Jarvis needs a Mac with Apple Silicon (M1 or newer)."; exit 1
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "Jarvis uses uv to install Python packages. Install it first:"
  echo "  brew install uv      (or see https://docs.astral.sh/uv/)"
  exit 1
fi

echo "Making the Python 3.12 environment in .venv ..."
uv venv --python 3.12 .venv
echo "Installing packages (a few minutes the first time) ..."
uv pip install --python .venv/bin/python -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  read -r -p "Your first name (for signing drafted replies, Enter to skip): " NAME || true
  read -r -s -p "Anthropic API key (Enter to skip, you can add it later in settings): " KEY || true
  echo
  [ -n "${NAME:-}" ] && printf '\nJARVIS_USER_NAME=%s\n' "$NAME" >> .env
  if [ -n "${KEY:-}" ]; then
    /usr/bin/sed -i '' "s|^ANTHROPIC_API_KEY=.*|ANTHROPIC_API_KEY=$KEY|" .env
  fi
  echo "Wrote .env (only readable by you)."
else
  echo ".env already exists; left as it is."
fi

echo
echo "Done. Start Jarvis with:  scripts/run.sh"
echo "The first start downloads the speech models (about 500 MB) and macOS asks for the microphone."
echo "Optional: scripts/install_launch_agent.sh starts Jarvis when you log in."
