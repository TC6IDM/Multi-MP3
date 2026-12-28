#!/usr/bin/env bash
# Downloads the playlists of a links file, in Docker: ./run.sh [links file] [options]
# The options go to main.py: ./run.sh --help lists what there is.
set -e

IMAGE_NAME="multi-mp3-cli"
HERE="$(cd "$(dirname "$0")" && pwd)"

# links.txt, or the first word when that isn't an option
INPUT_FILE=links.txt
if [ $# -gt 0 ] && [ "${1#-}" = "$1" ]; then
  INPUT_FILE="$1"
  shift
fi
if [ "$INPUT_FILE" != "links.txt" ] && [ -f "$INPUT_FILE" ]; then
  LINKS_PATH="$(cd "$(dirname "$INPUT_FILE")" && pwd)/$(basename "$INPUT_FILE")"
else
  LINKS_PATH="$HERE/$INPUT_FILE"
fi

# From here on in the folder of this script, wherever it was started
cd "$HERE"
if [ "$INPUT_FILE" = "links.txt" ] && [ ! -e links.txt ]; then
  cp links.example.txt links.txt
  echo "There was no links.txt, so here is an empty one. Put your playlist links in it, then run this again." >&2
  exit 1
fi
if [ ! -f "$LINKS_PATH" ]; then
  echo "There is no $INPUT_FILE here. Make one with a playlist link on each line." >&2
  exit 1
fi

# Build image (cached if unchanged)
# It runs as you, so that what it downloads is yours. (Below 1000 are root and the
# system's own, a Mac's 501 included, where it doesn't matter.)
APP_UID="$(id -u)"
[ "$APP_UID" -ge 1000 ] || APP_UID=1000
docker build --target cli --build-arg APP_UID="$APP_UID" -t "$IMAGE_NAME" .

# Made here: Docker would make them as root, and then the app can't write in them
mkdir -p downloads .spotdl

# .env is optional, and Docker makes a folder in the place of a file that isn't there.
ENV_MOUNT=()
if [ -f .env ]; then
  ENV_MOUNT=(-v "$HERE/.env:/app/.env:ro")
fi

docker run --rm ${ENV_MOUNT[@]+"${ENV_MOUNT[@]}"} \
  -v "$HERE/.spotdl:/home/app/.config/spotdl" \
  -v "$LINKS_PATH:/app/input_links.txt:ro" \
  -v "$HERE/downloads:/app/music" \
  "$IMAGE_NAME" \
  "input_links.txt" "/app/music" "$@"
