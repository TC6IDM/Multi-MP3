"""The whole library as a spreadsheet (#296): one line for each song on record."""

from __future__ import annotations

import csv
import io
from typing import Any
from urllib.parse import quote

from src.models import PROVIDER_LABELS
from src.naming import known, song_for
from src.state import DONE, FAILED, IGNORED, UNAVAILABLE, StateStore

COLUMNS = ("Playlist", "Number", "Song", "Artist", "Service", "Status", "Link")
# The page's own words. Anything else is still to do.
_WORDS = {DONE: "Downloaded", FAILED: "Failed", UNAVAILABLE: "Unavailable", IGNORED: "Ignored"}


def as_csv(store: StateStore) -> bytes:
    out = io.StringIO()
    sheet = csv.writer(out)
    sheet.writerow(COLUMNS)
    for st in sorted(store.all(), key=lambda st: str(st.data.get("name") or "").casefold()):
        for t in st.ordered():
            title, artist = song_for(st.provider, t)
            sheet.writerow(map(_cell, (
                st.data.get("name") or "", t.get("index") or "", known(title) or f"Track {t.get('index')}",
                known(artist or ", ".join(str(a) for a in t.get("artists") or [] if a)),
                PROVIDER_LABELS[st.provider], _WORDS.get(str(t.get("status")), "To do"), _link(st.provider, t))))
    # Without the mark in front, Excel reads "é" as two other letters
    return out.getvalue().encode("utf-8-sig", errors="replace")


def _cell(value: Any) -> Any:
    """A song called "=1+1" is a formula to Excel, and anybody can name an upload. The
    apostrophe is Excel's own way to say that a cell is text."""
    return f"'{value}" if str(value)[:1] in tuple("=+-@\t\r") else value


def _link(provider: str, t: dict[str, Any]) -> str:
    song = quote(str(t.get("id") or ""), safe="")
    if provider == "youtube":
        return f"https://www.youtube.com/watch?v={song}" if song else ""
    if provider == "soundcloud":
        # The record has no address, only the number. SoundCloud's own player takes that
        return f"https://w.soundcloud.com/player/?url=https%3A//api.soundcloud.com/tracks/{song}" if song else ""
    return str(t.get("url") or "")
