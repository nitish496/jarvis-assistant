#!/bin/bash
# Run Jarvis from the project folder. Extra flags are passed through (e.g. --no-voice --no-brief).
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$ROOT/.venv/bin/python" -m jarvis.app --open "$@"
