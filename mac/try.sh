#!/usr/bin/env bash
# Installs Multi-MP3-mac.dmg, opens the app, updates it and stops it. For CI: it uses the real places.
set -euo pipefail
if [ -z "${CI:-}" ]; then echo "This installs the real app. Only for a computer that is thrown away." >&2; exit 1; fi
DMG="${1:-dist/Multi-MP3-mac.dmg}"
HOME_OF_APP="$HOME/Library/Application Support/Multi-MP3"
MUSIC="$RUNNER_TEMP/Zoë's music"
PAGE=http://localhost:8080

fine() { echo "ok: $1"; }
fail() {
  echo "Not so: $1" >&2
  tail -n 60 "$HOME_OF_APP/setup.log" "$MUSIC/.web/server.log" >&2 || true
  exit 1
}
answers() { curl -fs -m 20 -o /dev/null "$PAGE/api/status"; }
open_it() {
  open /Applications/Multi-MP3.app --args --hidden --music "$MUSIC"
  for _ in $(seq 300); do if answers; then fine "the page answers"; return; fi; sleep 2; done
  fail "the page answers"
}
stop_it() {
  pkill -x Multi-MP3          # not a clean end, and the server still goes with it
  for _ in $(seq 60); do if ! answers; then fine "the server is gone with the app"; return; fi; sleep 1; done
  fail "the server is gone with the app"
}

VOLUME="$RUNNER_TEMP/dmg"
hdiutil attach "$DMG" -nobrowse -readonly -mountpoint "$VOLUME"
ditto "$VOLUME/Multi-MP3.app" /Applications/Multi-MP3.app
hdiutil detach "$VOLUME"
codesign --verify --strict /Applications/Multi-MP3.app || fail "the signature is whole"

open_it
cd "$HOME_OF_APP"
curl -fsS "$PAGE/api/system" > "$RUNNER_TEMP/system.json"
curl -fsS "$PAGE/api/system/app" > "$RUNNER_TEMP/app.json"
VERSION="$(defaults read /Applications/Multi-MP3.app/Contents/Info CFBundleShortVersionString)"
.venv/bin/python - "$RUNNER_TEMP" "$VERSION" <<'EOF' || fail "it finds its tools, and knows its version"
import json, pathlib, sys
system, app = (json.loads(pathlib.Path(sys.argv[1], n).read_text()) for n in ("system.json", "app.json"))
print(json.dumps(system, indent=1))
assert system["ffmpeg"] and system["spotdl"], system
assert app["kind"] == "mac" and app["version"] == sys.argv[2], app
EOF
fine "it finds ffmpeg and spotdl, and knows that it is $VERSION"
.venv-spotdl/bin/spotdl --version || fail "spotdl starts"
[ -d "$MUSIC/.web" ] || fail "it works in the music folder"

# It makes songs, measures and hears them
SONG="$RUNNER_TEMP/song"
for kind in "m4a -c:a aac" "mp3 -c:a libmp3lame"; do
  # shellcheck disable=SC2086
  .tools/ffmpeg -v error -y -f lavfi -i sine=440:d=3 ${kind#* } "$SONG.${kind%% *}" || fail "ffmpeg makes ${kind%% *}"
  .tools/ffmpeg -hide_banner -nostats -i "$SONG.${kind%% *}" -af ebur128 -f null - 2>&1 | grep "Integrated loudness" >/dev/null || fail "ffmpeg measures"
  .tools/fpcalc "$SONG.${kind%% *}" | grep FINGERPRINT= >/dev/null || fail "fpcalc hears"
done
.tools/ffprobe -v error -show_format "$SONG.m4a" >/dev/null || fail "ffprobe reads"
fine "the tools work"
stop_it

echo "# mine" > links.txt
cp .env "$RUNNER_TEMP/env"
touch src/gone_in_the_new_version.py
echo 0.0.1 > .mac-app         # as if an older version had been there
open_it
[ "$(cat links.txt)" = "# mine" ] || fail "an update keeps the playlists"
cmp .env "$RUNNER_TEMP/env" || fail "an update keeps the settings"
[ ! -e src/gone_in_the_new_version.py ] || fail "an update leaves no old code"
fine "an update keeps what is the person's own"
stop_it
