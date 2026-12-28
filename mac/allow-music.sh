#!/usr/bin/env bash
# Writes down that scripts may control Music, as somebody's "Allow" would. For CI only.
set -euo pipefail
if [ -z "${CI:-}" ]; then echo "This changes what macOS allows. Only for a computer that is thrown away." >&2; exit 1; fi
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
