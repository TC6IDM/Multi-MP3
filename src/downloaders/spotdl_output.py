"""What the lines that spotdl prints mean. Text in, meaning out: no process, no files
but its own list of errors, so a changed line of output is a one-line test."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# spotdl_runner.py prints the playlist's song list on one line behind this. It can't
# import the app, so it has copies of both markers: tests/test_spotdl_runner.py compares them.
SONGS_MARKER = "@@MULTIMP3_SONGS@@"
GONE_MARKER = "@@MULTIMP3_GONE@@"       # Spotify has no such playlist (any more)

# High-frequency subprocess output that must never reach the SSE stream.
# Progress ticks arrive many times per second per download; forwarding them
# floods the browser and freezes the log pane.
_NOISE = re.compile(
    r'\[download\]\s+\d+\.?\d*%'          # yt-dlp percentage ticks
    r'|ETA\s+\d'                           # ETA updates
    r'|\d+\.?\d*(?:Ki|Mi|Gi)?B/s'          # transfer-rate updates
    r'|frame=\s*\d+'                       # ffmpeg progress
    r'|size=\s*\d+'                        # ffmpeg size updates
    r'|\r'                                 # carriage-return redraws
)

# What a line about one song has in it. Its title can look like any of the above.
_ABOUT_A_SONG = ('Downloaded "', "open.spotify.com/track/", "No results found for song:")

# YouTube refusing whoever asks (#369). spotdl breaks its lines at 80 characters, and
# in the first real one "Sign in to" was on one and the rest on the next. The whole
# sentence, or a song called "Not a Bot" would count.
_REFUSED = re.compile(r"confirm you.{1,8}re not a bot", re.I)
REFUSALS = 3        # songs in a row, and spotdl is stopped: it would ask for every other one too

# How spotdl reports a failed song, in its output and in its --save-errors file:
#   https://open.spotify.com/track/<id> - AudioProviderError: ...
# The link is the only reliable way to tell which song it was. The " - " has to
# be there: other lines name a track's link without anything having failed.
_FAILED = re.compile(r"https?://open\.spotify\.com/track/([A-Za-z0-9]+)\S*\s*-\s*(.+)")

# spotdl titles can still arrive without a closing quote if any TUI
# wrapping occurs, so the closing quote is optional and a trailing
# "  module.py:123" suffix (Rich's log location column) is trimmed.
# The title itself can have quotes in it: it ends at the one before the ":".
_DONE = re.compile(r'Downloaded\s+"(.+?)(?:"(?::|\s*$|\s{2,})|\s{2,}\S+\.py:\d+|$)')
_SKIPPED = re.compile(
    r'"([^"]*?)"\s+(?:is\s+)?already\s+(?:downloaded|exists)'
    r'|Skipping\s+(.+?)\s+\(file already exists\)'
)
_SEARCHING = re.compile(r'Searching for\s+"([^"]*?)(?:"|\s{2,}\S+\.py:\d+|$)')
# --simple-tui emits per-song status lines ("Artist - Title: Downloading")
# and a running tally ("7/23 complete"). Deliberately excludes ": Done",
# because spotdl also prints `Downloaded "..."` for the same track and
# counting both would advance progress twice.
_ACTIVE = re.compile(
    r'^\s*(.+?):\s+(?:Searching for song|Getting audio meta|Downloading'
    r'|Embedding metadata|Converting)\s*$'
)
_TALLY = re.compile(r'^\s*(\d+)/(\d+)\s+complete\s*$')
# spotdl also fails without ever naming a Spotify URL, e.g.
#   LookupError: No results found for song: SHAKING - CARBONE
# Here the song title is the only handle we get.
_NOT_FOUND = re.compile(r'(?:LookupError:\s*)?No results found for song:\s*(.+?)\s*$')


class SpotdlOutput:
    """One run of spotdl, line by line. Counts the songs that failed."""

    def __init__(self) -> None:
        self.errors = 0
        self.last_error = ""
        self.turned_away = False        # YouTube refused REFUSALS songs in a row
        self._refused = 0
        self._line_before = ""

    def watch(self, line: str) -> None:
        """Does YouTube still give it songs? A search that works says nothing: those go on
        while every video is refused."""
        line = line.strip()
        if _REFUSED.search(f"{self._line_before} {line}"):
            self._refused += 1
            self.turned_away = self.turned_away or self._refused >= REFUSALS
            line = ""                   # or it counts again with the next one
        elif _DONE.search(line):
            self._refused = 0
        self._line_before = line

    @staticmethod
    def is_noise(line: str) -> bool:
        """Nothing for the page. A song called "BETA 2" or "DEBUG" isn't: taken for
        ffmpeg talking, its row stayed at "downloading" for the rest of the run (#109)."""
        if any(words in line for words in _ABOUT_A_SONG):
            return False
        return "DEBUG" in line or "[debug]" in line or _NOISE.search(line) is not None

    def parse(self, line: str) -> tuple[str, dict[str, Any]] | None:
        """The progress event a line stands for, and its data, if it stands for one."""
        # Before the completion patterns: a failure line also contains a track URL
        # and would otherwise be misread as progress.
        if m := _FAILED.search(line):
            self.errors += 1
            self.last_error = m.group(2).strip()[:200]
            return "track_failed", {"track_id": m.group(1), "error": self.last_error}
        if m := _NOT_FOUND.search(line):
            self.errors += 1
            self.last_error = "No match found on YouTube"
            return "track_failed", {"title": m.group(1).strip(), "error": self.last_error}
        if m := _DONE.search(line):
            return "track_complete", {"title": m.group(1).strip()}
        if m := _SKIPPED.search(line):
            return "track_complete", {"title": (m.group(1) or m.group(2) or "").strip()}
        if m := _SEARCHING.search(line):
            return "searching", {"query": m.group(1).strip()}
        if m := _TALLY.search(line):
            return "tally", {"done": int(m.group(1)), "total": int(m.group(2))}
        if m := _ACTIVE.search(line):
            return "searching", {"query": m.group(1).strip()}
        return None


def read_errors(path: Path | None) -> dict[str, str]:
    """spotdl's --save-errors file: failed Spotify track id → the error, in file order.

    A line with the time, then one per failure:
      https://open.spotify.com/track/<id> - AudioProviderError: ...
    """
    if path is None:
        return {}
    found: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if m := _FAILED.search(line):
                found.setdefault(m.group(1), m.group(2).strip()[:300])
    except OSError:
        pass            # no file: nothing failed
    return found
