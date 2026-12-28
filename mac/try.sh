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

# It updates itself (#336): this same file, as if it were a newer version that has been fetched already
mkdir -p update
cp "$OLDPWD/$DMG" update/Multi-MP3-mac.dmg
touch src/gone_in_the_new_version.py
.venv/bin/python - "$MUSIC/.cache/releases.json" <<'EOF'
import hashlib, json, pathlib, sys, time
sha = hashlib.sha256(pathlib.Path("update/Multi-MP3-mac.dmg").read_bytes()).hexdigest()
pathlib.Path(sys.argv[1]).write_text(json.dumps({"asked": time.time(), "answered": True, "releases": [
    {"version": "99.0.0", "commit": "", "new": [], "at": 0, "files": {"Multi-MP3-mac.dmg": {"sha256": sha}}}]}))
EOF
APP_PID="$(pgrep -x Multi-MP3)"
curl -fsS -X POST "$PAGE/api/system/update-app"
for _ in $(seq 60); do if ! answers; then break; fi; sleep 0.5; done
for _ in $(seq 300); do if answers; then break; fi; sleep 1; done
answers || fail "it opens again after updating itself"
curl -fsS "$PAGE/api/system/app" > "$RUNNER_TEMP/app.json"
.venv/bin/python - "$RUNNER_TEMP/app.json" "$VERSION" <<'EOF' || fail "the update went well"
import json, pathlib, sys
app = json.loads(pathlib.Path(sys.argv[1]).read_text())
assert app["version"] == sys.argv[2] and app["update"]["can"] and not app["update"]["error"], app
EOF
[ ! -e src/gone_in_the_new_version.py ] || fail "the new code is in place"
[ "$(cat links.txt)" = "# mine" ] || fail "updating itself keeps the playlists"
[ "$(cat .mac-app)" = "$VERSION" ] || fail "it knows which version it has now"
[ "$(pgrep -x Multi-MP3)" = "$APP_PID" ] || fail "the icon stays"
fine "it updates itself"

# New songs go into the Music app (#338). Asked from here and not by the app: nobody is there to
# answer macOS's question whether we may, so the answer is written down beforehand, as GitHub's own
# image does for the Finder. A Mac that won't let us at all proves nothing either way.
TCC="$HOME/Library/Application Support/com.apple.TCC/TCC.db"
codesign -d -r- /System/Applications/Music.app 2>/dev/null | sed -n 's/^designated => //p' | csreq -r- -b "$RUNNER_TEMP/music.csreq" || true
sqlite3 "$TCC" "select client, auth_value, indirect_object_identifier from access where service='kTCCServiceAppleEvents'" || true
sqlite3 "$TCC" "create temp table t as select * from access where service='kTCCServiceAppleEvents' and auth_value=2 group by client;
  update t set indirect_object_identifier='com.apple.Music', indirect_object_code_identity=readfile('$RUNNER_TEMP/music.csreq');
  insert or replace into access select * from t;" || true
osascript -e 'tell application "Music" to get version' > "$RUNNER_TEMP/music.txt" 2>&1 &
ASKED=$!
( sleep 90; kill "$ASKED" 2>/dev/null ) &
wait "$ASKED" || echo "Music doesn't answer ($?)"
cat "$RUNNER_TEMP/music.txt"
cat > "$RUNNER_TEMP/music.py" <<'EOF'
import os, pathlib, shutil, subprocess, sys
sys.path.insert(0, os.getcwd())
from src import music_app
from src.state import DONE, StateStore
root, song = pathlib.Path(sys.argv[1], "for Music"), sys.argv[2]
st = StateStore(root).open("youtube", "https://www.youtube.com/playlist?list=TRY")
(root / "Zoë’s try").mkdir(parents=True)
def songs(*names):
    st.update_meta(name="Zoë’s try", folder="Zoë’s try")
    st.sync_tracks([{"key": n, "id": n, "index": i, "title": n} for i, n in enumerate(names, 1)])
    for i, n in enumerate(names, 1):
        path = root / "Zoë’s try" / f"({i:04d}) {n}.m4a"
        subprocess.run([".tools/ffmpeg", "-v", "error", "-y", "-i", song, "-c", "copy", "-metadata", f"title={n}",
                        "-metadata", f"sort_name=({i:04d}) {n}", str(path)], check=True)
        st.mark(n, DONE, file=path)
app = music_app.MusicApp()
def sync():
    app.sync(root)
    told = app.about(root)
    print(told, flush=True)
    if told["error"]:
        sys.exit(3 if "Automation" in told["error"] or "didn't answer" in told["error"] else 1)
    kept = app._read(root)["playlists"]["youtube:TRY"]
    return sorted((s[3], s[1]) for s in music_app._listed(kept["id"]))
app.switch(root, True)
songs("Zebra", "Apple")
there = sync()
assert [n for _, n in there] == ["Zebra", "Apple"], there
songs("New", "Zebra", "Apple")
there = sync()
assert there == [("(0001) New", "New"), ("(0002) Zebra", "Zebra"), ("(0003) Apple", "Apple")], there
EOF
.venv/bin/python -X utf8 "$RUNNER_TEMP/music.py" "$RUNNER_TEMP" "$SONG.m4a" &
MUSIC_TRY=$!
( sleep 240; kill "$MUSIC_TRY" 2>/dev/null ) &
went=0; wait "$MUSIC_TRY" || went=$?
case $went in
  0) fine "new songs go into the Music app, once and in order" ;;
  3|143) echo "NOT TRIED: this Mac doesn't let us control Music ($went)" ;;
  *) fail "new songs go into the Music app" ;;
esac
stop_it
