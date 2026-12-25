"""What a playlist's page shows: its songs in order, by name (#206).

The files in the folder are the truth about what is there; the playlist's record
knows what they are called and where they belong. The page used to show the file
names, "(0016) Static Weather" beside a 14 that counted the files.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from src.naming import known, song_for
from src.songfile import NUMBER_PREFIX, is_song
from src.state import PlaylistState, StateStore


@dataclass
class Row:
    title: str
    number: int | None = None       # its place in the playlist, the number in its file's name
    path: str = ""                  # below the downloads folder
    size: int = 0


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
        row = Row("", path=f.relative_to(root).as_posix(), size=f.stat().st_size)
        if numbered := NUMBER_PREFIX.match(f.name):
            row.number = int(numbered.group(1))
        if row.path in tracks:
            st, t = tracks[row.path]
            row.title = known(song_for(st.provider, t)[0])
        row.title = row.title or NUMBER_PREFIX.sub("", f.stem) or f.stem
        found.append(row)
    return sorted(found, key=lambda r: (r.number is None, r.number or 0, r.title.casefold()))
