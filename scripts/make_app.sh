#!/bin/bash
# Build dist/Jarvis.app: a thin launcher around this project folder (not self-contained).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/dist/Jarvis.app"
VERSION="$(cat "$ROOT/VERSION")"
BUILD="$(git -C "$ROOT" rev-list --count HEAD 2>/dev/null || echo 1)"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>Jarvis</string>
    <key>CFBundleDisplayName</key><string>Jarvis</string>
    <key>CFBundleIdentifier</key><string>com.jarvis.assistant</string>
    <key>CFBundleExecutable</key><string>Jarvis</string>
    <key>CFBundleIconFile</key><string>Jarvis</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>$BUILD</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>LSUIElement</key><true/>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSMicrophoneUsageDescription</key><string>Jarvis listens for the wake word "Jarvis" and your commands.</string>
    <key>NSAppleEventsUsageDescription</key><string>Jarvis controls Music, Finder and System Events when you ask it to.</string>
    <key>NSCalendarsUsageDescription</key><string>Jarvis reads your calendar to tell you what is coming up.</string>
    <key>NSCalendarsFullAccessUsageDescription</key><string>Jarvis reads your calendar to tell you what is coming up.</string>
</dict>
</plist>
PL

ROOT_Q="$(printf '%q' "$ROOT")"                       # a $, quote or backtick in the folder name stays text
cat > "$APP/Contents/MacOS/Jarvis" <<LAUNCH
#!/bin/bash
# Thin launcher: runs the project's venv. Edit ROOT if you move the project folder.
ROOT=$ROOT_Q
cd "\$ROOT"
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"
exec "\$ROOT/.venv/bin/python" -m jarvis.app --open "\$@"
LAUNCH
chmod +x "$APP/Contents/MacOS/Jarvis"

# Original icon: a dark rounded square with a cyan ring, drawn with Python (no external assets).
TMP="$(mktemp -d)"
"$ROOT/.venv/bin/python" - "$TMP" <<'PY' || echo "icon skipped"
import sys, struct, zlib, math
out = sys.argv[1]
N = 1024
rows = []
for y in range(N):
    row = bytearray([0])
    for x in range(N):
        dx, dy = x - N/2, y - N/2
        r = math.hypot(dx, dy)
        # rounded-square mask
        a = 255
        cx, cy, rad = abs(dx) - (N/2 - 180), abs(dy) - (N/2 - 180), 180
        if cx > 0 and cy > 0 and math.hypot(cx, cy) > rad: a = 0
        elif cx > rad or cy > rad: a = 0
        if a == 0:
            row += bytes((0, 0, 0, 0)); continue
        col = (5, 8, 15)
        if 250 < r < 330: col = (0, 200, 255)
        elif r < 120: col = (0, 200, 255) if r < 100 else (5, 80, 110)
        row += bytes((*col, 255))
    rows.append(bytes(row))
raw = b"".join(rows)
def chunk(t, d):
    c = struct.pack(">I", len(d)) + t + d
    return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
open(out + "/icon.png", "wb").write(png)
PY
if [ -f "$TMP/icon.png" ]; then
  IS="$TMP/Jarvis.iconset"; mkdir -p "$IS"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$TMP/icon.png" --out "$IS/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$TMP/icon.png" --out "$IS/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$IS" -o "$APP/Contents/Resources/Jarvis.icns" || echo "iconutil failed; no icon"
fi
rm -rf "$TMP"

plutil -lint "$APP/Contents/Info.plist"
codesign --force --deep -s - "$APP"
codesign -dv "$APP" 2>&1 | sed 's/^/  /'
echo "Built $APP"
