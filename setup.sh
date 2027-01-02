#!/usr/bin/env bash
# Gets everything Multi-MP3 needs into this folder, on a Mac: Python, its packages, spotdl's
# own, and ffmpeg. It needs the internet and a few minutes, but no password and no Homebrew.
# Multi-MP3.app runs it (mac/main.swift). Run it again after an update, or when it was
# interrupted: what is there already is kept.
#   ./setup.sh [--music FOLDER] [--tools-only]
# --music: where the songs go, if there is no .env yet. Otherwise ~/Music/Multi-MP3
# --tools-only: only what is missing of uv, ffmpeg, fpcalc and rustunes
set -euo pipefail
cd "$(dirname "$0")"

MUSIC=
TOOLS_ONLY=
while [ $# -gt 0 ]; do
  case "$1" in
    --music) MUSIC="${2:?--music needs a folder}"; shift ;;
    --tools-only) TOOLS_ONLY=yes ;;
    *) echo "There is no option $1. There are: --music, --tools-only" >&2; exit 2 ;;
  esac
  shift
done

if [ "$(uname -s)" != Darwin ]; then
  echo "This is for a Mac. On Windows it is ./setup.ps1, and for Linux see docs/getting-started.md." >&2
  exit 1
fi

# The computer's own kind, also where this runs translated for Intel
CHIP="$(uname -m)"
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ]; then CHIP=arm64; fi

# Exactly these files: a download that is anything else is thrown away
UV=https://github.com/astral-sh/uv/releases/download/0.14.0
FFMPEG=https://github.com/jellyfin/jellyfin-ffmpeg/releases/download/v8.1.3-2
FPCALC=https://github.com/acoustid/chromaprint/releases/download/v1.6.2
FPCALC_URL=$FPCALC/chromaprint-fpcalc-1.6.2-macos-universal.tar.gz
FPCALC_SHA256=53d9368f96017fb288d74f6ed4d928f7bbbfb2ff81e69b4ef67b6ceeb217d9b2
# Talks to an iPhone (src/iphone.py): our fork, built by GitHub from one commit, with its licences
RUSTUNES=https://github.com/TC6IDM/rustunes/releases/download/multi-mp3-3
if [ "$CHIP" = arm64 ]; then
  UV_URL=$UV/uv-aarch64-apple-darwin.tar.gz
  UV_SHA256=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1
  FFMPEG_URL=$FFMPEG/jellyfin-ffmpeg_8.1.3-2_portable_macarm64-gpl.tar.xz
  FFMPEG_SHA256=d898cc819e7c4e9219d6410ddbdaada0838f14bec6ff89e283639915394cb43f
  RUSTUNES_URL=$RUSTUNES/rustunes-aarch64-apple-darwin.tar.gz
  RUSTUNES_SHA256=84998b1c392790b3c08ba05803ccc0ad4712534e645565e16d68b1b641870fcd
else
  UV_URL=$UV/uv-x86_64-apple-darwin.tar.gz
  UV_SHA256=07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45
  FFMPEG_URL=$FFMPEG/jellyfin-ffmpeg_8.1.3-2_portable_mac64-gpl.tar.xz
  FFMPEG_SHA256=d394180f1155f84857544a48a99869f5741ccc50c5a1f73d2797429a2b326448
  RUSTUNES_URL=$RUSTUNES/rustunes-x86_64-apple-darwin.tar.gz
  RUSTUNES_SHA256=c427d9ad7da56f82eb5104ee7234d9599a767dc0f5afc26fc31cef0939ad93f3
fi

# get_tool NAME URL SHA256 FILE...     A name with / after it is the whole download, as a folder
get_tool() {
  local name="$1" url="$2" sum="$3" file found
  shift 3
  if [ "$(cat ".tools/$name.sha256" 2>/dev/null || true)" = "$sum" ]; then return; fi
  if [ -n "$TOOLS_ONLY" ] && command -v "$1" >/dev/null; then return; fi     # an app set up by hand mostly has them
  echo "Downloading $name"
  rm -rf .tools/unpacked
  mkdir -p .tools/unpacked
  if ! curl -fsSL --retry 3 -o .tools/unpacked/archive "$url"; then
    echo "$name couldn't be downloaded. Is the internet connection working?" >&2
    exit 1
  fi
  if [ "$(shasum -a 256 .tools/unpacked/archive | cut -d ' ' -f 1)" != "$sum" ]; then
    rm -rf .tools/unpacked
    echo "The download of $name isn't the file it should be, so it wasn't used. Try again later." >&2
    exit 1
  fi
  tar -xf .tools/unpacked/archive -C .tools/unpacked
  if [ "$1" = "$name/" ]; then
    rm -rf ".tools/$name" .tools/unpacked/archive
    mv .tools/unpacked ".tools/$name"
    echo "$sum" > ".tools/$name.sha256"
    return
  fi
  for file in "$@"; do
    found="$(find .tools/unpacked -type f -name "$file" | sed -n 1p)"
    if [ -z "$found" ]; then echo "There is no $file in the download of $name." >&2; exit 1; fi
    chmod +x "$found"
    mv -f "$found" ".tools/$file"
  done
  rm -rf .tools/unpacked
  echo "$sum" > ".tools/$name.sha256"
}

run() {
  local what="$1"
  shift
  echo "$what"
  if ! "$@"; then echo "That didn't work: $what. The lines above say why." >&2; exit 1; fi
}

mkdir -p .tools
get_tool uv "$UV_URL" "$UV_SHA256" uv
get_tool ffmpeg "$FFMPEG_URL" "$FFMPEG_SHA256" ffmpeg ffprobe
get_tool fpcalc "$FPCALC_URL" "$FPCALC_SHA256" fpcalc
get_tool rustunes "$RUSTUNES_URL" "$RUSTUNES_SHA256" rustunes/
if [ -n "$TOOLS_ONLY" ]; then
  echo "The app has its tools now. Restart it if it runs."
  exit 0
fi

# Python too comes into this folder, and leaves with it
export UV_PYTHON_INSTALL_DIR="$PWD/.tools/python" UV_CACHE_DIR="$PWD/.tools/cache"
export UV_PYTHON_PREFERENCE=only-managed UV_PYTHON_INSTALL_BIN=0
unset VIRTUAL_ENV
# --inexact: what else somebody put in there stays
run "Installing the app" .tools/uv sync --locked --inexact --extra web --python 3.13
if [ ! -x .venv-spotdl/bin/python ]; then
  run "Making a place for spotdl" .tools/uv venv --clear .venv-spotdl --python 3.13
fi
run "Installing spotdl, for Spotify" .tools/uv pip install --python .venv-spotdl -r requirements-spotdl.txt
rm -rf "$UV_CACHE_DIR"

# A set-up from before this keeps its folder: "downloads", beside the app. Not Documents, as on
# Windows: iCloud can have that one, and would upload every song
if [ -z "$MUSIC" ] && [ ! -d downloads ]; then MUSIC="$HOME/Music/Multi-MP3"; fi
if [ -n "$MUSIC" ] && [ ! -e .env ]; then
  mkdir -p "$MUSIC"
  quoted="$(printf '%s' "$MUSIC" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g")"
  printf "# Where the songs go. .env-example has every setting\nOUTPUT_DIR='%s'\n" "$quoted" > .env
fi
echo "Multi-MP3 is ready."
