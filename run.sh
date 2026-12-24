#!/usr/bin/env bash
set -e

IMAGE_NAME="multi-mp3-cli"

# Build image (cached if unchanged)
# It runs as you, so that what it downloads is yours. (Below 1000 are root and the
# system's own, a Mac's 501 included, where it doesn't matter.)
APP_UID="$(id -u)"
[ "$APP_UID" -ge 1000 ] || APP_UID=1000
docker build --target cli --build-arg APP_UID="$APP_UID" -t "$IMAGE_NAME" .

# Made here: Docker would make them as root, and then the app can't write in them
mkdir -p downloads .spotdl

# Use links.txt by default, or first arg if provided
INPUT_FILE="${1:-links.txt}"

# Forward additional args (e.g. --parallel) to the container
shift 2>/dev/null || true
EXTRA_ARGS=("$@")

# .env is optional, and Docker makes a folder in the place of a file that isn't there.
if [ "$INPUT_FILE" = "links.txt" ] && [ ! -e links.txt ]; then
  cp links.example.txt links.txt
  echo "There was no links.txt, so here is an empty one. Put your playlist links in it, then run this again." >&2
  exit 1
fi
if [ ! -f "$INPUT_FILE" ]; then
  echo "There is no $INPUT_FILE here. Make one with a playlist link on each line." >&2
  exit 1
fi
ENV_MOUNT=()
if [ -f .env ]; then
  ENV_MOUNT=(-v "$(pwd)/.env:/app/.env:ro")
fi

docker run --rm ${ENV_MOUNT[@]+"${ENV_MOUNT[@]}"} \
  -v "$(pwd)/.spotdl:/home/app/.config/spotdl" \
  -v "$(pwd)/$INPUT_FILE:/app/input_links.txt:ro" \
  -v "$(pwd)/downloads:/app/music" \
  "$IMAGE_NAME" \
  "input_links.txt" "/app/music" "${EXTRA_ARGS[@]}"
