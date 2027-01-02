"""What a playlist's page shows: its songs in order, by name (#206), the missing ones in their places (#207).

The files in the folder are the truth about what is there; the playlist's record
knows what they are called, where they belong, and what should be there and isn't.
The page used to show the file names, "(0016) Static Weather" beside a 14 that
counted the files, and a playlist with a gap looked complete.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src import loudness
from src.models import NO_REASON, PROVIDER_LABELS
from src.naming import known, song_for, source_song
from src.songfile import NUMBER_PREFIX, is_song, read_tag
from src.state import DONE, FAILED, IGNORED, PENDING, UNAVAILABLE, PlaylistState, StateStore


@dataclass
class Row:
    title: str
    number: int | None = None       # its place in the playlist, the number in its file's name
    path: str = ""                  # below the downloads folder; "" when the song isn't there
    size: int = 0
    status: str = DONE              # as on record; pending when its file has gone
    artist: str = ""
    why: str = ""                   # it isn't there
    video: dict[str, Any] | None = None         # the one our YouTube search took it from (#39)
    found: bool = False             # and the playlist's own service didn't have it
    provider: str = ""              # and its key in the record: which song its buttons mean
    key: str = ""
    playlist: str = ""              # the record's own key and folder, in a combination of several (#387)
    folder: str = ""
    source: tuple[str, str] = ("", "")          # its title and artist there, whatever somebody typed (#295)


def records_of(store: StateStore, folder: str) -> list[PlaylistState]:
    """The playlists that use this folder. Mostly one; one saved under two links has two."""
    return [st for s in store.summaries() if s["folder"].casefold() == folder.casefold()
            and (st := store.load(s["provider"], s["key"])) is not None]


def rows(root: Path, files: Iterable[Path], records: list[PlaylistState]) -> list[Row]:
    """The songs, in the playlist's order. A file no record knows goes by its own name and number."""
    tracks = {t["file"]: (st, t) for st in reversed(records) for t in st.ordered() if t.get("file")}
    found = []
    for f in files:
        if not is_song(f):
            continue
        try:
            size = f.stat().st_size
        except FileNotFoundError:
            continue                # a run has just given it another name
        row = Row("", path=f.relative_to(root).as_posix(), size=size)
        if numbered := NUMBER_PREFIX.match(f.name):
            row.number = int(numbered.group(1))
        if row.path in tracks:
            st, t = tracks[row.path]
            row.title, row.artist = _said(t, *song_for(st.provider, t))
            row.source = _said(t, *source_song(st.provider, t))
            row.provider, row.key, row.playlist, row.folder = st.provider, t["key"], st.key, st.folder
            row.video = _video(t.get("match"))
            # Every song of an Apple Music playlist comes from YouTube, so there it says nothing
            row.found = row.video is not None and st.provider != "applemusic" and not row.video["by_hand"]
        row.title = row.title or NUMBER_PREFIX.sub("", f.stem) or f.stem
        found.append(row)
    return sorted(found + _missing(records, {r.path for r in found}),
                  key=lambda r: (r.number is None, r.number or 0, r.title.casefold()))


def _said(t: dict[str, Any], title: str, artist: str | None) -> tuple[str, str]:
    return known(title), known(artist or ", ".join(str(a) for a in t.get("artists") or [] if a))


def _video(match: dict[str, Any] | None) -> dict[str, Any] | None:
    if not match:
        return None
    url, title = str(match.get("url") or ""), str(match.get("title") or "")
    return {"url": url if url.startswith("https://") else "", "title": title or "a video",
            "by_hand": bool(match.get("by_hand")),                                  # src/chosen.py
            "where": PROVIDER_LABELS["soundcloud" if "soundcloud.com/" in url else "youtube"],
            "percent": round(float(match.get("score") or 0) * 100),
            "sounds_like": str((match.get("heard") or {}).get("as") or "")}        # src/acoustid.py


def _missing(records: list[PlaylistState], there: set[str]) -> list[Row]:
    """The songs on record without a file here."""
    found: dict[tuple[str, str, str], Row] = {}     # each once, also in a playlist under two links
    for st in records:
        for t in st.ordered():
            if t.get("file") in there or (st.combined and t.get("double")):     # another playlist's is there for it
                continue
            title = known(song_for(st.provider, t)[0]) or f"Track {t.get('index')}"
            number = (t.get("place") if st.combined else
                      t.get("file_index") if st.provider == "spotify" else t.get("index"))
            status = str(t.get("status")) if t.get("status") in (FAILED, UNAVAILABLE, IGNORED) else PENDING
            found.setdefault((st.provider, t["key"], st.folder), Row(
                title, int(number) if number is not None else None, status=status,
                artist=", ".join(str(a) for a in t.get("artists") or [] if a),
                why=_why(st.provider, status, t), provider=st.provider, key=t["key"],
                playlist=st.key, folder=st.folder))
    return list(found.values())


def tags(path: Path) -> list[tuple[str, str]]:
    """What a song's file says about itself, in words (#43). Read from the file and not
    from the record: this is what Apple Music gets, also when tagging it went wrong."""
    number, _, total = read_tag(path, "TRCK").partition("/")
    return [("Title", read_tag(path, "TIT2") or "Not set"),
            ("Sorts as", read_tag(path, "TSOT") or "Not set, so by its title"),
            ("Album", read_tag(path, "TALB") or "Not set"),
            ("Track", (f"{number} of {total}" if total else number) or "Not set"),
            ("Volume", _volume(path))]


def _volume(path: Path) -> str:
    steps = loudness.read_gain(path)
    if steps is None:
        return "Not levelled"
    if steps:
        return f"Turned {'up' if steps > 0 else 'down'} {abs(steps) * loudness.STEP_DB:.1f} dB"
    kept = re.search(r"left as is: ([^;]+)", read_tag(path, f"TXXX:{loudness.GAIN_TAG}"))
    return f"Left as it is: {kept.group(1)}" if kept else "Already right"


def _why(provider: str, status: str, t: dict[str, Any]) -> str:
    if status == PENDING:
        return "Its file is gone, so the next run downloads it again" if t.get("status") == DONE else "Still to do"
    if status == IGNORED:
        return "Ignored, so runs leave it out"
    said = str(t.get("error") or "").strip().rstrip(".")
    if said == "This video is DRM protected":
        return f"{PROVIDER_LABELS[provider]} only streams it encrypted"
    if status == UNAVAILABLE:
        return "Gone at the source" if said in ("", "Not available", "Video unavailable") else said
    return NO_REASON if said in ("", "Download failed") else said       # the second only repeats the status (#209)
