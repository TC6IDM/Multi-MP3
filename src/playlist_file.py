"""One <Playlist>.m3u8 beside each playlist's folder, listing its songs in order.

A folder of songs arrives in a player as loose songs. iTunes and most other
players import an .m3u8 as a playlist, with the order it was written in (#45).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any

from src import layout
from src.naming import song_for
from src.state import PlaylistState, RecordError
from src.utils import write_safely

# How we know the file is ours to rewrite: a playlist of the same name that the
# owner made in a player is left alone.
MARK = "# Made by Multi-MP3, and written again after each run"


def _lines(songs: Iterable[tuple[PlaylistState, dict[str, Any]]], beside: Path) -> list[str]:
    lines = []
    for st, t in songs:
        # Not only songs marked done: after a reset the old file is still there, and plays.
        path = st.file_path(t)
        if path is None or not path.is_file():
            continue
        title, artist = song_for(st.provider, t)
        artist = artist or ", ".join(a for a in (t.get("artists") or []) if a)
        said = " ".join((f"{artist} - {title}" if artist else title or path.stem).split())
        seconds = round((t.get("duration_ms") or 0) / 1000) or -1       # -1: not known
        # Relative, so the library can move; "/" because Windows opens that too.
        where = Path(os.path.relpath(path, beside)).as_posix()
        if where.startswith("#"):
            where = f"./{where}"        # "#1 Hits/…" would be a comment
        lines += [f"#EXTINF:{seconds},{said}", where]
    return lines


def _is_ours(path: Path) -> bool:
    with path.open(encoding="utf-8", errors="replace") as f:
        return any(f.readline().rstrip("\n") == MARK for _ in range(3))


def _points_nowhere(path: Path) -> bool:
    songs = [line for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    return not any((path.parent / song).exists() for song in songs)


def _write(target: Path, name: str, rows: Iterable[tuple[PlaylistState, dict[str, Any]]]) -> bool:
    """False when there is nothing to list yet, or somebody else's file has the name."""
    songs = _lines(rows, target.parent)
    if not _is_ours(target) if target.exists() else not songs:
        return False
    text = "\n".join(["#EXTM3U", MARK, f"#PLAYLIST:{' '.join(name.split())}", *songs, ""]).encode("utf-8")
    if not target.exists() or target.read_bytes() != text:
        write_safely(target, text)
    return True


def write_combined(root: Path, folder: str, name: str, rows: Iterable[tuple[PlaylistState, dict[str, Any]]],
                   logger: logging.Logger) -> None:
    """The one of a few playlists together (src/combining.py). Never fails a run."""
    target = layout.playlist_file(root, folder)
    try:
        _write(target, name, rows)
    except OSError as e:
        logger.warning(f"⚠️ Couldn't write {target.name}: {e}")


def drop_if_empty(playlist: Path) -> None:
    """Delete one of ours when none of its songs is there any more."""
    with suppress(OSError):
        if playlist.is_file() and _is_ours(playlist) and _points_nowhere(playlist):
            playlist.unlink()


def write_playlist(st: PlaylistState, logger: logging.Logger) -> None:
    """Bring a playlist's .m3u8 up to date with its record. Never fails a run."""
    if not st.folder or st.combined:            # its songs are in the combination's
        return
    target = layout.playlist_file(st.root, st.folder)
    try:
        name = str(st.data.get("name") or Path(st.folder).name)
        if not _write(target, name, [(st, t) for t in st.ordered()]):
            return
        now, before = target.relative_to(st.root).as_posix(), st.data.get("playlist_file")
        if now != before:
            st.update_meta(playlist_file=now)
            st.save()
            # The playlist was renamed, and its songs with it. Another playlist
            # can have the old name by now: then that file still lists songs.
            old = st.root / before if before else None
            if old:
                drop_if_empty(old)
    except (OSError, RecordError) as e:
        logger.warning(f"⚠️ Couldn't write {target.name}: {e}")
