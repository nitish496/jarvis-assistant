#!/bin/bash
# Writes .env from .env.example with his name and Anthropic key. Called by install.sh; runs from the project folder.
# Nothing is written until both questions are answered: the new file is built beside .env and only moved into place
# at the end. Stopping at a question (Ctrl-C) leaves no .env and no half-written copy, so the next run asks again.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ -f .env ]; then
  echo ".env already exists; left as it is."
  exit 0
fi

TMP=""
cleanup() { if [ -n "$TMP" ]; then rm -f "$TMP"; fi; }
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

read -r -p "Your first name (for signing drafted replies, Enter to skip): " NAME || true
read -r -s -p "Anthropic API key (Enter to skip, you can add it later in settings): " KEY || true
echo

umask 077                                   # the copy holding the key is never readable by others
TMP="$(mktemp .env.XXXXXX)"
chmod 600 "$TMP"
# Written by the shell itself, so the key never shows in the process list and any character in it is safe.
while IFS= read -r LINE || [ -n "$LINE" ]; do
  case "$LINE" in
    ANTHROPIC_API_KEY=*) if [ -n "${KEY:-}" ]; then printf 'ANTHROPIC_API_KEY=%s\n' "$KEY"; else printf '%s\n' "$LINE"; fi ;;
    *) printf '%s\n' "$LINE" ;;
  esac
done < .env.example > "$TMP"
if [ -n "${NAME:-}" ]; then printf '\nJARVIS_USER_NAME=%s\n' "$NAME" >> "$TMP"; fi
mv "$TMP" .env
TMP=""
echo "Wrote .env (only readable by you)."
