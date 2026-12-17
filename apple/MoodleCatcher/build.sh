#!/bin/bash
# Build "Robin Moodle Catcher.app", install it to ~/Applications and register it for moodlemobile:// links.
# Run from anywhere:  bash apple/MoodleCatcher/build.sh   (uv run robin setup moodle --catch runs it if needed)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
NAME="Robin Moodle Catcher.app"
BUILD="$HERE/../build/MoodleCatcher/$NAME"
DEST="$HOME/Applications/$NAME"
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister

rm -rf "$BUILD"
mkdir -p "$BUILD/Contents/MacOS"
swiftc -O -swift-version 5 "$HERE/main.swift" -o "$BUILD/Contents/MacOS/RobinMoodleCatcher"
cp "$HERE/Info.plist" "$BUILD/Contents/Info.plist"
codesign --force --sign - "$BUILD" >/dev/null 2>&1 || true   # ad-hoc signature (local use)
mkdir -p "$HOME/Applications"
rm -rf "$DEST"
cp -R "$BUILD" "$DEST"
"$LSREGISTER" -f "$DEST"
echo "installed and registered: ~/Applications/$NAME"
