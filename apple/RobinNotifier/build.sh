#!/bin/bash
# Build "Robin.app" (notifications shown as Robin) and install it to ~/Applications.
# Run from anywhere:  bash apple/RobinNotifier/build.sh   (uv run robin setup notifications runs it)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
NAME="Robin.app"
BUILD="$HERE/../build/RobinNotifier/$NAME"
DEST="$HOME/Applications/$NAME"
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister

rm -rf "$BUILD"
mkdir -p "$BUILD/Contents/MacOS"
swiftc -O -swift-version 5 "$HERE/main.swift" -o "$BUILD/Contents/MacOS/RobinNotifier"
cp "$HERE/Info.plist" "$BUILD/Contents/Info.plist"
codesign --force --sign - "$BUILD" >/dev/null 2>&1 || true   # ad-hoc signature (local use)
mkdir -p "$HOME/Applications"
rm -rf "$DEST"
cp -R "$BUILD" "$DEST"
"$LSREGISTER" -f "$DEST"
echo "installed: ~/Applications/$NAME"
