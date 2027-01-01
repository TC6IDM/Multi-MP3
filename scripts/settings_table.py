"""Writes the settings table in README.md: python scripts/settings_table.py

The defaults come from src/settings.py. There were four lists of these, and none had
them all (#184). A test fails when README.md isn't what this writes, or when the code
reads a setting that isn't here or in .env-example.
"""

import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.settings import known, read_env  # noqa: E402

START, END = "<!-- settings: scripts/settings_table.py writes this table -->\n", "<!-- /settings -->\n"
# The defaults that aren't in src/settings.py
ELSEWHERE = {"OUTPUT_DIR": "downloads", "LINKS_FILE": "links.txt", "WEB_BIND": "127.0.0.1", "APP_UID": "1000",
             "SPOTDL_BIN": "found by itself", "SPOTDL_PYTHON": "found by itself",
             "RUSTUNES_BIN": "—",
             "LEVEL_WORKERS": "half the processor's cores, 4 at most"}
ROWS = [
    ("OUTPUT_DIR", "Where the songs go, for the web UI and for a command line that isn't told"),
    ("LINKS_FILE", "The links file the Links tab edits, and the command line reads"),
    ("NOTIFY_URL", "ntfy topic or Discord webhook for \"run finished\" pings. Anyone who guesses the name of a topic "
                   "on ntfy.sh can read it, so pick an odd one"),
    ("NOTIFY_TOKEN", "Access token, if your ntfy server asks for one"),
    ("WEB_USERNAME WEB_PASSWORD", "Require a login. Set both or neither: with only one, it doesn't start. The browser "
                                  "sends it unencrypted with every request, so use it on a network you trust, or "
                                  "behind a proxy that adds HTTPS"),
    ("WEB_BIND", "Docker only: who can open the web UI. By default only this computer; `0.0.0.0` lets in your whole "
                 "network, a phone included. Without Docker, `web.ps1 -Lan` does the same"),
    ("ALLOWED_HOSTS", "Extra names the page may be opened under, separated by commas (`music.example.com`). "
                      "`localhost`, IP addresses, plain computer names and `.local` names always work"),
    ("APP_UID", "Docker on Linux only: your own user id (`id -u`). Build again after changing it"),
    ("AUDIO_FORMAT", "`m4a` or `mp3`, see [Apple Music](#apple-music-copytrans)"),
    ("AUDIO_QUALITY", "`small`, `standard` or `best`, for MP3 only: see [Audio quality](#audio-quality)"),
    ("LEVEL_VOLUME", "Even out the volume of every song. `0` turns it off"),
    ("LEVEL_TARGET_LUFS", "How loud, in LUFS, from -30 to -5"),
    ("LEVEL_WORKERS", "Songs levelled at once, 1 to 16"),
    ("LYRICS", "Look up each song's [lyrics](#lyrics) and put them in its file. `0` turns it off"),
    ("ACOUSTID_KEY ACOUSTID_USER_KEY", "Check that a song [found on YouTube](#is-it-the-right-song) is the right one"),
    ("SOUNDCLOUD_WORKERS YOUTUBE_WORKERS", "Songs downloading at once, 1 to 16"),
    ("SOUNDCLOUD_RATE YOUTUBE_RATE", "Songs a minute to start with (instead of the learned rate)"),
    ("SOUNDCLOUD_MIN_RATE YOUTUBE_MIN_RATE", "The slowest it backs off to, songs a minute"),
    ("SOUNDCLOUD_MAX_RATE YOUTUBE_MAX_RATE", "The fastest it goes, songs a minute"),
    ("SOUNDCLOUD_MAX_ATTEMPTS YOUTUBE_MAX_ATTEMPTS", "Tries per song before it is recorded as failed"),
    ("SPOTIFY_WORKERS SPOTIFY_THREADS", "Spotify playlists at once, and spotdl's `--threads`"),
    ("APPLEMUSIC_WORKERS", "Apple Music songs searched for on YouTube at once, 1 to 16"),
    ("SOUNDCLOUD_AUTH_TOKEN", "Optional OAuth token. A signed-in session gets much higher limits"),
    ("SOUNDCLOUD_CLIENT_ID SOUNDCLOUD_CLIENT_ID_TIMEOUT", "Skip looking up SoundCloud's client id, or allow it more "
                                                          "time (seconds, in all)"),
    ("YOUTUBE_COOKIES", "A `cookies.txt`, see [Age-restricted videos](#age-restricted-youtube-videos)"),
    ("YOUTUBE_SPONSORBLOCK", "Leave out [what isn't music](#the-parts-of-a-music-video-that-arent-music) in a music "
                             "video. `0` turns it off"),
    ("YOUTUBE_YTDLP_OPTS SOUNDCLOUD_YTDLP_OPTS", "Your own yt-dlp options, see "
                                                 "[Speed and rate limiting](#speed-and-rate-limiting)"),
    ("CLIENTID CLIENTSECRET", "Optional Spotify developer app, passed to spotdl (its owner needs Premium)"),
    ("UPDATE_CHECK", "Ask GitHub, at most once a day, whether a newer Multi-MP3 is out. System shows it. "
                     "`0` turns it off, and updating by itself too"),
    ("AUTO_UPDATE", "The Windows and the Mac app [update by themselves](#updating) when nobody uses them. "
                    "`0` leaves it to the button on System"),
    ("SPOTDL_BIN SPOTDL_PYTHON", "Where spotdl and its environment's Python are"),
    ("RUSTUNES_BIN", "Where the program that talks to an iPhone is. With it, a playlist's page has Send to iPhone"),
]


def default(name: str) -> str:
    if name in ELSEWHERE:
        return ELSEWHERE[name]
    value = read_env(name) if name in known() else None
    if isinstance(value, bool):
        return str(int(value))
    return f"{value:g}" if isinstance(value, float) else str(value) if value else "—"


def table() -> str:
    lines = ["| Variable | Default | Purpose |", "|----------|---------|---------|"]
    with patch.dict(os.environ, clear=True):
        for names, purpose in ROWS:
            defaults = list(dict.fromkeys(default(name) for name in names.split()))
            variables = " / ".join(f"`{name}`" for name in names.split())
            lines.append(f"| {variables} | {' / '.join(defaults)} | {purpose} |")
    return "\n".join(lines) + "\n"


def written(readme: str) -> str:
    before, rest = readme.split(START)
    return before + START + table() + END + rest.split(END)[1]


if __name__ == "__main__":
    page = ROOT / "README.md"
    page.write_text(written(page.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
