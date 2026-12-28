#!/usr/bin/env bash
# Makes dist/Multi-MP3-mac.dmg, on a Mac with Xcode's command line tools: ./mac/build.sh 2.1.0
# For .github/workflows/installer.yml, and to try it by hand.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:?Which version? For example: ./mac/build.sh 2.1.0}"
APP=dist/dmg/Multi-MP3.app

# What the app needs to run, as in installer/multi-mp3.iss (tests/test_mac.py compares)
FILES=(main.py web_app.py src templates static pyproject.toml uv.lock requirements-spotdl.txt README.md LICENSE .env-example links.example.txt setup.sh web.sh)

rm -rf dist/dmg dist/build
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/app" dist/build/app.iconset
cp -R "${FILES[@]}" "$APP/Contents/Resources/app/"
find "$APP/Contents/Resources/app" -name __pycache__ -type d -prune -exec rm -rf {} +
# The app itself has to know which release it is, or System says for ever that there is a newer one (#308)
INIT="$APP/Contents/Resources/app/src/__init__.py"
sed -i '' -E "s/__version__ = \"[^\"]+\"/__version__ = \"$VERSION\"/" "$INIT"
grep -qF "\"$VERSION\"" "$INIT"

cp mac/Info.plist "$APP/Contents/Info.plist"
for key in CFBundleShortVersionString CFBundleVersion; do
  /usr/libexec/PlistBuddy -c "Set :$key $VERSION" "$APP/Contents/Info.plist"
done

for size in 16 32 128 256; do
  sips -z $size $size static/icons/icon-512.png --out "dist/build/app.iconset/icon_${size}x$size.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) static/icons/icon-512.png --out "dist/build/app.iconset/icon_${size}x$size@2x.png" >/dev/null
done
cp static/icons/icon-512.png dist/build/app.iconset/icon_512x512.png
iconutil -c icns dist/build/app.iconset -o "$APP/Contents/Resources/app.icns"

# For Apple's own chips and for Intel, in one file
for chip in arm64 x86_64; do
  swiftc -O -swift-version 5 -target "$chip-apple-macos13.0" mac/main.swift -o "dist/build/$chip"
done
lipo -create dist/build/arm64 dist/build/x86_64 -output "$APP/Contents/MacOS/Multi-MP3"

# Signed by nobody ("-"): Apple's chips refuse a program without any signature. A real one
# needs a paid Apple developer account, and until then macOS warns at the first start.
codesign --force --sign - "$APP"
codesign --verify --strict "$APP"

ln -s /Applications dist/dmg/Applications
# "Resource busy" now and then, while the Mac still looks at the new files
for try in 1 2 3; do
  if hdiutil create -volname Multi-MP3 -srcfolder dist/dmg -ov -format UDZO dist/Multi-MP3-mac.dmg; then break; fi
  if [ $try = 3 ]; then exit 1; fi
  sleep 10
done
