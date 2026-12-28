#!/usr/bin/env bash
# Starts the web page without Docker, and opens it in your browser. Ctrl-C stops it.
#   ./web.sh [--lan] [--no-browser] [--port 8080]
# --lan: your phone and other computers on your network can open it too
set -e
cd "$(dirname "$0")"

PORT=8080
ADDRESS=127.0.0.1
BROWSER=yes
while [ $# -gt 0 ]; do
  case "$1" in
    --lan) ADDRESS=0.0.0.0 ;;
    --no-browser) BROWSER= ;;
    --port) PORT="$2"; shift ;;
    *) echo "There is no option $1. There are: --lan, --no-browser, --port" >&2; exit 2 ;;
  esac
  shift
done
PAGE="http://localhost:$PORT"
open_page() {
  if command -v open >/dev/null; then open "$PAGE"; elif command -v xdg-open >/dev/null; then xdg-open "$PAGE"; fi
}
answers() { (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }

if [ ! -x .venv/bin/python ]; then
  echo "The app isn't set up yet. In this folder, run: uv sync --extra web" >&2
  exit 1
fi
command -v ffmpeg >/dev/null || [ -x .tools/ffmpeg ] || echo "ffmpeg isn't installed, so downloads will fail. See docs/getting-started.md." >&2
[ -d .venv-spotdl ] || echo "There is no .venv-spotdl, so Spotify links will fail. See docs/getting-started.md." >&2

# Already on, in another window: a second one could only fail
if answers; then
  echo "Something already uses port $PORT, most likely this app. Opening $PAGE"
  [ -z "$BROWSER" ] || open_page
  exit 0
fi
if [ "$ADDRESS" = 0.0.0.0 ]; then
  echo "Everybody on your network can open it: http://$(hostname):$PORT"
  echo "Set WEB_USERNAME and WEB_PASSWORD in .env to ask for a login."
fi
if [ -n "$BROWSER" ]; then
  (for _ in $(seq 120); do if answers; then open_page; break; fi; sleep 0.5; done) &
fi
exec .venv/bin/python -m uvicorn web_app:app --host "$ADDRESS" --port "$PORT" --timeout-graceful-shutdown 5
