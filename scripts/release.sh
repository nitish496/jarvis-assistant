#!/bin/bash
# Builds the release archive for the version in VERSION:
#   dist/jarvis-<version>.tar.gz          the tracked files only (no .env, no .venv, no models, no data)
#   dist/jarvis-<version>.tar.gz.sha256   its checksum
#   dist/release-notes.md                 that version's entry from CHANGELOG.md
# It refuses when the changelog has no entry for the version, or when there are uncommitted changes (the archive is
# built from the last commit, so they would be left out). Runs the tests first unless --no-tests is given.
# On a Mac, scripts/make_app.sh then builds dist/Jarvis.app around an installed copy.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
V="$(tr -d '[:space:]' < VERSION)"
if ! [[ "$V" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "VERSION must look like 1.2.3 (it says '$V')." >&2; exit 1
fi
if ! grep -q "^## \[$V\]" CHANGELOG.md; then
  echo "CHANGELOG.md has no '## [$V]' entry. Write what changed first." >&2; exit 1
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "There are uncommitted changes; commit them first (the archive is built from the last commit)." >&2; exit 1
fi
if [ "${1:-}" != "--no-tests" ]; then
  PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
  "$PY" -m pytest -q -p no:cacheprovider tests
fi
mkdir -p dist
OUT="dist/jarvis-$V.tar.gz"
git archive --format=tar.gz --prefix="jarvis-$V/" -o "$OUT" HEAD
if command -v shasum >/dev/null 2>&1; then (cd dist && shasum -a 256 "jarvis-$V.tar.gz" > "jarvis-$V.tar.gz.sha256")
else (cd dist && sha256sum "jarvis-$V.tar.gz" > "jarvis-$V.tar.gz.sha256"); fi
awk -v v="$V" '$0 ~ "^## \\[" v "\\]" {on=1; next} on && /^## \[/ {exit} on {print}' CHANGELOG.md > dist/release-notes.md
echo "Built $OUT"
cat "dist/jarvis-$V.tar.gz.sha256"
