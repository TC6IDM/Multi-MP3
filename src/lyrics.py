"""Song lyrics, from LRCLIB (https://lrclib.net): free, open, and no key needed.

Apple Music shows the lyrics in a song's own file (#51). spotdl used to look for
them at Genius, Musixmatch and AZLyrics. By December 2026 all three answered with
nothing, at up to 5 seconds a song, so its search is off and every song is looked
up here instead, Spotify's too.

It is asked with the title and the artist, nothing else. No lyrics is better than
another song's: a result counts only with the right name, artist and length.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from src.match import ACCEPT, Candidate, Want, bare_title, score
from src.naming import known, song_for
from src.settings import read_env
from src.songfile import seconds

_SEARCH = "https://lrclib.net/api/search"
_TIMEOUT = 10
_GIVE_UP = 3            # tries in a row without an answer, and the rest of the run goes without
_SAME_LENGTH = 5.0      # seconds: another recording can have a verse more
_LONGEST = 15 * 60      # a mix, not a song
_TIMESTAMP = re.compile(r"^\s*(?:\[\d+:\d+(?:[.:]\d+)?\]\s*)+", re.M)


def enabled() -> bool:
    return bool(read_env("LYRICS"))


class LyricsFinder:
    """Asked by the Finisher's threads. One per run."""

    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger
        self._lock = threading.Lock()
        self._unanswered = 0

    @property
    def off(self) -> bool:
        """LRCLIB doesn't answer, so nobody asks it any more in this run."""
        return self._unanswered >= _GIVE_UP

    def for_track(self, provider: str, t: dict[str, Any], path: Path) -> str | None:
        """For the Finisher: a track on record, and its file."""
        title, artist = song_for(provider, t)
        names = [artist, *(t.get("artists") or [])]
        # The file's own length: one cut by SponsorBlock is nearer to the album's than the video was
        return self.find(Want(known(title), [str(a) for a in names if a and known(str(a))], seconds(path),
                              by_uploader=artist is None and provider != "spotify"))

    def find(self, want: Want) -> str | None:
        """The song's lyrics, "" if there are none, or None if nobody could say."""
        artist = next((a for a in want.artists if a), "")
        if not want.title or not artist or not want.duration or want.duration > _LONGEST:
            return ""
        if self.off:
            return None
        found = ""
        try:
            # "Song (feat. Someone) - Remastered 2011" is there as "Song"
            for title in dict.fromkeys([want.title, bare_title(want.title)]):
                found = found or pick(want, self._ask(title, artist))
        except (OSError, ValueError) as e:          # URLError is an OSError, bad JSON a ValueError
            # Too many requests: the next one would only make it worse
            now = _GIVE_UP if isinstance(e, HTTPError) and e.code == 429 else 1
            with self._lock:
                was, self._unanswered = self._unanswered, self._unanswered + now
            if was < _GIVE_UP <= was + now:
                self.logger.warning(f"⚠️ No lyrics for now, lrclib.net doesn't answer: {e}. The next run tries again")
            return None
        with self._lock:
            if not self.off:
                self._unanswered = 0
        return found

    def _ask(self, title: str, artist: str) -> list[Any]:
        url = f"{_SEARCH}?{urlencode({'track_name': title, 'artist_name': artist})}"
        with urlopen(Request(url, headers={"User-Agent": "lyrics-lookup/1.0"}), timeout=_TIMEOUT) as resp:
            found = json.loads(resp.read(5_000_000))
        if not isinstance(found, list):
            raise ValueError("not a list of songs")
        return found


def pick(want: Want, results: list[Any]) -> str:
    """The lyrics of the result that is surely this song, or ""."""
    best, lyrics = 0.0, ""
    for r in results:
        if not isinstance(r, dict) or r.get("instrumental"):
            continue
        title, artist, length = r.get("trackName"), r.get("artistName"), r.get("duration")
        text = _plain(r)
        if not (text and title and artist and isinstance(length, (int, float)) and want.duration):
            continue
        if abs(length - want.duration) > _SAME_LENGTH:
            continue
        # As an upload would name it, so that another artist's song of this name loses
        sure = score(want, Candidate("", f"{artist} - {title}", duration=float(length))).score
        if sure >= ACCEPT and sure > best:
            best, lyrics = sure, text
    return lyrics


def _plain(result: dict[str, Any]) -> str:
    text = result.get("plainLyrics") or _TIMESTAMP.sub("", str(result.get("syncedLyrics") or ""))
    return str(text).replace("\r\n", "\n").replace("\x00", "").strip()
