#!/usr/bin/env bash
# Makes dist/Multi-MP3-mac.dmg without a Mac: ./mac/build-linux.sh 2.1.4 v2.1.3
# For "Publish it now" (#354), on GitHub's Ubuntu: GitHub can be out of Macs for hours. The compiled program
# and the icon come out of the release named second, and installer.yml only comes here when neither has changed
# since. Compiling on Linux isn't possible: Apple allows its SDK on its own computers only.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:?Which version? For example: ./mac/build-linux.sh 2.1.4 v2.1.3}"
LAST="${2:?Around the program of which release? For example: v2.1.3}"
APP=dist/dmg/Multi-MP3.app
WORK=dist/build

# Pinned, both: what they make goes out before a Mac has opened it
SIGN_URL=https://github.com/indygreg/apple-platform-rs/releases/download/apple-codesign%2F0.29.0/apple-codesign-0.29.0-x86_64-unknown-linux-musl.tar.gz
SIGN_SHA256=dbe85cedd8ee4217b64e9a0e4c2aef92ab8bcaaa41f20bde99781ff02e600002
DMG_REPO=https://github.com/fanquake/libdmg-hfsplus
DMG_COMMIT=1cc791e4173da9cb0b0cc16c5a1aaa25d5eb5efa

rm -rf dist/dmg "$WORK"
mkdir -p dist/dmg "$WORK/dmg-tool"
sudo apt-get update -q
sudo apt-get install -y -q 7zip cmake genisoimage libbz2-dev liblzma-dev libssl-dev zlib1g-dev
curl -fsSL --retry 3 -o "$WORK/sign.tar.gz" "$SIGN_URL"
echo "$SIGN_SHA256  $WORK/sign.tar.gz" | sha256sum --check
tar -xzf "$WORK/sign.tar.gz" -C "$WORK" --strip-components 1
git -C "$WORK/dmg-tool" init -q
git -C "$WORK/dmg-tool" fetch -q --depth 1 "$DMG_REPO" "$DMG_COMMIT"
git -C "$WORK/dmg-tool" checkout -q FETCH_HEAD
cmake -S "$WORK/dmg-tool" -B "$WORK/dmg-tool/build" -DCMAKE_POLICY_VERSION_MINIMUM=3.5 >/dev/null
make -C "$WORK/dmg-tool/build" >/dev/null
DMG="$(find "$WORK/dmg-tool/build" -type f -perm -u+x -name dmg | sed -n 1p)"

gh release download "$LAST" --pattern Multi-MP3-mac.dmg --dir "$WORK/last"
7z x -y -o"$WORK/last" "$WORK/last/Multi-MP3-mac.dmg" >"$WORK/7z.log" || true       # it warns about the link to Applications
PROGRAM="$(find "$WORK/last" -path '*Multi-MP3.app/Contents/MacOS/Multi-MP3' -type f)"
ICON="$(find "$WORK/last" -path '*Multi-MP3.app/Contents/Resources/app.icns' -type f)"
if [ ! -s "$PROGRAM" ] || [ ! -s "$ICON" ]; then tail "$WORK/7z.log" >&2; exit 1; fi

mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/app"
install -m 755 "$PROGRAM" "$APP/Contents/MacOS/Multi-MP3"
install -m 644 "$ICON" "$APP/Contents/Resources/app.icns"
eval "$(grep '^FILES=(' mac/build.sh)"          # the same files
cp -R "${FILES[@]}" "$APP/Contents/Resources/app/"
find "$APP/Contents/Resources/app" -name __pycache__ -type d -prune -exec rm -rf {} +
python3 - "$APP/Contents" "$VERSION" <<'EOF'
import pathlib, plistlib, re, sys
contents, version = pathlib.Path(sys.argv[1]), sys.argv[2]
init = contents / "Resources/app/src/__init__.py"
text, found = re.subn(r'__version__ = "[^"]+"', f'__version__ = "{version}"', init.read_text(encoding="utf-8"))
assert found == 1
init.write_text(text, encoding="utf-8")
info = plistlib.loads(pathlib.Path("mac/Info.plist").read_bytes())
info["CFBundleShortVersionString"] = info["CFBundleVersion"] = version
(contents / "Info.plist").write_bytes(plistlib.dumps(info))
EOF

"$WORK/rcodesign" sign "$APP"                   # by nobody, as in build.sh
ln -s /Applications dist/dmg/Applications
genisoimage -quiet -V Multi-MP3 -D -R -apple -no-pad -o "$WORK/raw.dmg" dist/dmg
"$DMG" "$WORK/raw.dmg" dist/Multi-MP3-mac.dmg >/dev/null
7z l dist/Multi-MP3-mac.dmg >"$WORK/7z.log" || true
[ -s dist/Multi-MP3-mac.dmg ] || { echo "There is no .dmg" >&2; exit 1; }
ls -l dist/Multi-MP3-mac.dmg
