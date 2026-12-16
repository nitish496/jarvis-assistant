#!/bin/bash
# Downloads the Kokoro voice (about 350 MB) into models/kokoro, the voice Jarvis speaks with on the Mac itself.
# Each file is checked against its known SHA-256 before it is used; a broken or partial download is thrown away.
# Safe to run again: files already in place and correct are kept.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="${JARVIS_KOKORO_DIR:-$ROOT/models/kokoro}"
BASE="${JARVIS_VOICE_URL:-https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0}"
mkdir -p "$DIR"

sha() { if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1; else sha256sum "$1" | cut -d' ' -f1; fi; }

PART=""
trap 'if [ -n "$PART" ]; then rm -f "$PART"; fi' EXIT
trap 'exit 130' INT TERM HUP

get() {  # name sha256
  local name="$1" want="$2" dest="$DIR/$1"
  if [ -f "$dest" ] && [ "$(sha "$dest")" = "$want" ]; then
    echo "$name: already there."
    return 0
  fi
  echo "Downloading $name ..."
  PART="$dest.part"
  curl -fL --retry 3 --progress-bar -o "$PART" "$BASE/$name"
  if [ "$(sha "$PART")" != "$want" ]; then
    echo "$name did not download correctly (checksum differs). Nothing was changed; try again later." >&2
    exit 1
  fi
  mv "$PART" "$dest"
  PART=""
}

get kokoro-v1.0.onnx 7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5
get voices-v1.0.bin  bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
echo "Voice ready in $DIR."
