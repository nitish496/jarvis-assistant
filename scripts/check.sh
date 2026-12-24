#!/usr/bin/env bash
# Everything CI runs, in one command: shell scripts parse, the bug-catching checks, then the whole test suite.
# Run it before and after every fix, and paste its last lines into the pull request as proof.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3
echo "== shell scripts parse"
for f in scripts/*.sh; do bash -n "$f"; done
echo "== bug-catching checks (ruff.toml)"
"$PY" -m ruff check .
echo "== full test suite"
"$PY" -m pytest -q -p no:cacheprovider tests
