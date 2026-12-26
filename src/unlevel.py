"""Undo the volume levelling: every song back to the volume it was downloaded with.

Levelling shifts a song's own gain by whole steps and writes down how many
(loudness.py), so the same number of steps the other way restores it, with
nothing measured or re-encoded. Only songs on record are touched: those are the
ones the app levelled.

It works on a library that is standing still, and only while LEVEL_VOLUME is
off. With it on, the next run would level everything again.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from src import aac
from src.finisher import default_workers, unlevel_file
from src.in_use import in_use
from src.state import PlaylistState, RecordError, StateStore

# A song can be in several records: one playlist saved under two links.
_Owner = tuple[PlaylistState, str, bool]        # record, track key, left the playlist?


def _songs(states: list[PlaylistState]) -> dict[Path, list[_Owner]]:
    """Every song levelling may have changed. A copy made for another playlist
    has no gain on record until it is finished, so those are looked at too."""
    songs: dict[Path, list[_Owner]] = {}
    for st in states:
        tracks = [(t, str(t["key"]), False) for t in st.ordered()]
        tracks += [(t, key, True) for key, t in st.removed().items()]
        for t, key, gone in tracks:
            path = st.file_path(t)
            if path is not None and t.get("gain") != 0:
                songs.setdefault(path, []).append((st, key, gone))
    return songs


def levelled(store: StateStore) -> int:
    """How many songs levelling has turned up or down."""
    return len({st.file_path(t) for st in store.all()
                for t in [*st.ordered(), *st.removed().values()] if t.get("gain") and t.get("file")})


class Unleveller:
    """One pass over the library, on a thread of its own."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.total = self.done = self.failed = self.restored = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict[str, Any]:
        return {"running": self.running, "total": self.total, "done": self.done,
                "failed": self.failed, "restored": self.restored}

    def start(self, store: StateStore, logger: logging.Logger) -> None:
        with self._lock:
            if self.running:
                return
            self._stop.clear()
            self.total = self.done = self.failed = self.restored = 0
            self._thread = threading.Thread(target=self._run, args=(store, logger), name="unlevel", daemon=True)
            self._thread.start()

    def stop(self, timeout: float) -> None:
        """Finish the songs in hand and leave the rest: they stay on record as levelled."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self, store: StateStore, logger: logging.Logger) -> None:
        states = store.all()
        songs = _songs(states)
        changed: set[PlaylistState] = set()         # since they were last saved
        self.total = len(songs)
        logger.info(f"🎚️ Turning {self.total} song(s) back to their own volume")

        def one(path: Path, owners: list[_Owner]) -> None:
            if self._stop.is_set():
                return
            try:
                restored = path.is_file() and unlevel_file(path)
            except Exception as e:
                logger.warning(f"⚠️ Couldn't turn back {path.name}: {e}")
                with self._lock:
                    self.done += 1
                    self.failed += 1
                return
            with self._lock:
                for st, key, gone in owners:
                    (st.note_removed if gone else st.note)(key, gain=None, target=None)
                    changed.add(st)
                self.done += 1
                self.restored += restored
                save = self.done % 100 == 0
            if save:
                self._save(changed, logger)

        try:
            with in_use(store.root), ThreadPoolExecutor(default_workers(), thread_name_prefix="unlevel") as pool:
                list(pool.map(one, songs, songs.values()))
        finally:
            self._save(changed, logger)
            aac.close_helpers()
        logger.info(f"🎚️ {self.restored} song(s) have their own volume again"
                    + (f" · {self.failed} couldn't be changed" if self.failed else ""))

    def _save(self, changed: set[PlaylistState], logger: logging.Logger) -> None:
        with self._lock:
            states = list(changed)
            changed.clear()
        for st in states:
            try:
                st.save()
            except (RecordError, OSError) as e:
                logger.warning(f"⚠️ {e}")
