#!/usr/bin/env bash
set -e

IMAGE_NAME="multi-mp3-cli"

# Build image (cached if unchanged)
docker build --target cli -t "$IMAGE_NAME" .

# Ensure downloads folder exists
mkdir -p downloads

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
  -v "$(pwd)/.spotdl:/root/.config/spotdl" \
  -v "$(pwd)/$INPUT_FILE:/app/input_links.txt:ro" \
  -v "$(pwd)/downloads:/app/music" \
  "$IMAGE_NAME" \
  "input_links.txt" "/app/music" "${EXTRA_ARGS[@]}"
