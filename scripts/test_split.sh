#!/bin/bash
# Run every test file in its own Python process, one after another. The speech models are big, and one process
# that loads them for every file kept growing (17 to 27 GB in testing). A separate process per file frees them.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
limit=$(command -v timeout || command -v gtimeout || true)   # stock macOS has neither; then run without a limit
fail=0  # exit 5 = no tests run (only slow ones, which are skipped by default)
for f in tests/test_*.py; do
  ${limit:+"$limit" 600} .venv/bin/python -m pytest -q -p no:cacheprovider "$f" > /tmp/jarvis_test_one.log 2>&1; rc=$?
  if [ $rc -ne 0 ] && [ $rc -ne 5 ]; then
    echo "FAILED: $f"; tail -3 /tmp/jarvis_test_one.log; fail=1
  else
    echo "ok: $(basename "$f") $(tail -1 /tmp/jarvis_test_one.log)"
  fi
done
exit $fail
