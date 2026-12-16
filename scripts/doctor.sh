#!/bin/bash
# Setup check: what is ready and what to fix. --online also checks that the Anthropic key is accepted.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "No .venv yet: run scripts/install.sh first."; exit 1
fi
exec "$PY" -m jarvis.doctor "$@"
