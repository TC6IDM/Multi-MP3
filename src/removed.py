"""What is in _removed/: songs that left their playlists, since when, and emptying it.

Tidying only ever moves songs there, so it grows for as long as the app is used
(#141). Nothing here runs by itself: the System tab shows what there is, and the
owner empties it.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.in_use import in_use
from src.layout import REMOVED_DIR, cache_file
from src.songfile import is_song
from src.state import RecordError, StateStore
from src.utils import write_safely

AGES = (30, 90, 365)            # days, as the page offers them
_SEEN = "removed-seen.json"


@dataclass(frozen=True)
class RemovedSong:
    path: Path
    size: int
    since: float                # when it left its playlist, as far as anybody knows


def files(root: Path) -> Iterator[tuple[Path, os.stat_result]]:
    """Every song in _removed/. Not rglob: Windows says that a folder whose name
    ends in a space isn't one, and lists it all the same."""
    for folder, _, names in os.walk(root / REMOVED_DIR):
        for name in sorted(names):
            path = Path(folder, name)
            if is_song(path) and not name.startswith(".") and not path.is_symlink():
                with suppress(OSError):
                    yield path, path.stat()


def look(store: StateStore) -> list[RemovedSong]:
    """The songs in _removed/, with the day each one came there.

    A song's record says when it left. A stray that tidying swept up has none,
    and its own dates are the download's or the upload's: by those, a song moved
    yesterday could be years old. So the first day it was seen here is written
    down, and counts. Each run looks as well, not only the page.
    """
    left: dict[Path, float] = {}
    for st in store.all():
        for t in st.removed().values():
            path = st.file_path(t)
            if path is not None and t.get("removed_at"):
                left[path] = max(left.get(path, 0.0), float(t["removed_at"]))
    note = cache_file(store.root, _SEEN)
    seen = _read(note)
    now = time.time()
    fresh: dict[str, list[float]] = {}
    songs = []
    for path, stat in files(store.root):
        since = left.get(path)
        if since is None:
            name = path.relative_to(store.root).as_posix()
            first, written = seen.get(name, (now, stat.st_mtime))
            # Another date: another song, which got the name of one that is gone
            since = first if written == stat.st_mtime else now
            fresh[name] = [since, stat.st_mtime]
        songs.append(RemovedSong(path, stat.st_size, since))
    if fresh != seen:
        with suppress(OSError):         # then it counts from the next look
            write_safely(note, json.dumps(fresh).encode())
    return songs


def _read(note: Path) -> dict[str, list[float]]:
    try:
        data = json.loads(note.read_text(encoding="utf-8"))
        return {str(k): [float(v[0]), float(v[1])] for k, v in data.items()}
    except (OSError, ValueError, AttributeError, TypeError, IndexError, KeyError):
        return {}


def summary(store: StateStore) -> dict[str, Any]:
    """For the page: the folders, and what emptying would delete at each age."""
    songs = look(store)
    used = _in_playlists(store)
    folders: dict[str, dict[str, Any]] = {}
    for s in songs:
        name = s.path.parent.relative_to(store.root / REMOVED_DIR).as_posix()
        f = folders.setdefault(name, {"name": name, "songs": 0, "bytes": 0})
        f["songs"] += 1
        f["bytes"] += s.size
    now = time.time()
    older = {}
    for days in AGES:
        old = [s for s in songs if _old(s, days, now) and s.path not in used]
        older[str(days)] = {"songs": len(old), "bytes": sum(s.size for s in old)}
    return {"songs": len(songs), "bytes": sum(s.size for s in songs), "older": older,
            "folders": sorted(folders.values(), key=lambda f: str(f["name"]).casefold())}


def _old(song: RemovedSong, days: int, now: float) -> bool:
    return song.since < now - days * 86400


def _in_playlists(store: StateStore) -> set[Path]:
    """Songs a playlist has, or has again: a run that was cut off hadn't fetched them back yet."""
    return {p for st in store.all() for t in st.ordered() if (p := st.file_path(t)) is not None}


def empty(store: StateStore, days: int, logger: logging.Logger) -> dict[str, int]:
    """Delete the songs that left their playlist more than `days` days ago, for good.

    The caller sees to it that no run is going on.
    """
    gone: set[Path] = set()
    freed = failed = 0
    with in_use(store.root):
        used = _in_playlists(store)
        now = time.time()
        for s in look(store):
            if not _old(s, days, now) or s.path in used:
                continue
            try:
                s.path.unlink()
            except OSError as e:
                logger.warning(f"⚠️ Couldn't delete {s.path.name} from {REMOVED_DIR}/: {e}")
                failed += 1
                continue
            gone.add(s.path)
            freed += s.size
        for folder in {p.parent for p in gone}:
            with suppress(OSError):
                folder.rmdir()          # only when nothing is left in it
        for st in store.all():
            keys = [key for key, t in st.removed().items() if st.file_path(t) in gone]
            if keys:
                st.forget_removed(keys)
                try:
                    st.save()
                except (RecordError, OSError) as e:
                    logger.warning(f"⚠️ {e}")
        look(store)
    logger.info(f"🗑️ Deleted {len(gone)} song(s) from {REMOVED_DIR}/ that left their playlist over {days} days ago")
    return {"removed": len(gone), "freed_bytes": freed, "failed": failed}
