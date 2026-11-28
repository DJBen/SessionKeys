#!/bin/sh
# Builds "SessionKeys Bluetooth.app" in ~/.sessionkeys. The login helper starts
# the Bluetooth bridge through it so that macOS asks "SessionKeys Bluetooth
# would like to use Bluetooth" once, instead of silently hiding all devices.
# See host/ble_launcher.c for why. Run again after moving the project folder.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${1:-$(dirname "$HERE")/.venv/bin/python3}"
APP="$HOME/.sessionkeys/SessionKeys Bluetooth.app"

[ -x "$PYTHON" ] || { echo "No Python at $PYTHON (make the .venv first; see docs/bluetooth.md)"; exit 1; }
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>com.sessionkeys.bluetooth</string>
    <key>CFBundleName</key><string>SessionKeys Bluetooth</string>
    <key>CFBundleExecutable</key><string>sessionkeys-bluetooth</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSUIElement</key><true/>
    <key>NSBluetoothAlwaysUsageDescription</key>
    <string>SessionKeys talks to your desk pad over Bluetooth.</string>
</dict>
</plist>
EOF
clang -O2 -Wall -DREAL_PYTHON="\"$PYTHON\"" \
    -o "$APP/Contents/MacOS/sessionkeys-bluetooth" "$HERE/ble_launcher.c"
codesign --force --sign - "$APP" >/dev/null 2>&1
echo "Built $APP"
echo "It runs $PYTHON"
