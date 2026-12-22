#!/bin/bash
# Install Jarvis as a login item (LaunchAgent). Usage: scripts/install_launch_agent.sh [--dry-run DIR]
#   --dry-run DIR : write the plist into DIR and lint it, do NOT touch ~/Library/LaunchAgents or launchctl.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL=com.jarvis.assistant
LOGDIR="$HOME/Library/Logs/Jarvis"
TEMPLATE="$ROOT/packaging/$LABEL.plist.template"
DRY=""
if [ "${1:-}" = "--dry-run" ]; then DRY="${2:?directory required}"; mkdir -p "$DRY"; fi
DEST_DIR="${DRY:-$HOME/Library/LaunchAgents}"
DEST="$DEST_DIR/$LABEL.plist"
mkdir -p "$DEST_DIR" "$LOGDIR"

APP_LAUNCHER="$ROOT/dist/Jarvis.app/Contents/MacOS/Jarvis"
if [ -x "$APP_LAUNCHER" ]; then
  ARGS=("$APP_LAUNCHER")
else
  PY="$ROOT/.venv/bin/python"
  [ -x "$PY" ] || { echo "Missing $PY - create the venv first (see README)"; exit 1; }
  ARGS=("$PY" -m jarvis.app --open)
fi

python3 - "$TEMPLATE" "$DEST" "$ROOT" "$LOGDIR" "${ARGS[@]}" <<'PY'
import sys
from xml.sax.saxutils import escape                 # a folder named "R&D" must not break the plist
t, dest, root, logdir = sys.argv[1:5]
args = "\n".join(f"        <string>{escape(a)}</string>" for a in sys.argv[5:])
s = open(t).read().replace("@@PROGRAM_ARGS@@", args).replace("@@ROOT@@", escape(root)).replace("@@LOGDIR@@", escape(logdir))
open(dest, "w").write(s)
PY
plutil -lint "$DEST"

if [ -n "$DRY" ]; then echo "Dry run: wrote and linted $DEST (nothing loaded)"; exit 0; fi

UIDN="$(id -u)"
launchctl bootout "gui/$UIDN/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UIDN" "$DEST"
echo "Installed and loaded $DEST. Jarvis now starts at login."
