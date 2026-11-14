#!/bin/bash
# Remove the Jarvis LaunchAgent (stops it and deletes the plist).
set -uo pipefail
LABEL=com.jarvis.assistant
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$DEST"
echo "Removed $DEST (Jarvis will no longer start at login)."
