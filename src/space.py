"""How much space everything in the downloads folder uses (#310). It only counts: Removed songs
and Clean up, below it on System, are what makes room.

Counting means looking at every file, which takes minutes on a slow network drive. So a
thread does it, and the page shows what was counted last until it is through."""

from __future__ import annotations

import os
import shutil
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from src.layout import DOUBLES_DIR, PARTIAL_DIR, REMOVED_DIR

KEEP = 600                  # seconds
QUICK = 0.4                 # most libraries are counted by then, and the page needn't ask twice
PARTS = ("songs", "removed", "unfinished", "own")


class Space:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._folder: Path | None = None
        self._sizes: dict[str, int] | None = None
        self._when = 0.0
        self._counting: threading.Thread | None = None

    def look(self, folder: Path, again: bool = False) -> dict[str, Any]:
        """The sizes in bytes as counted last (None before the first time), and whether
        they are being counted now. `again`: something was deleted, so count anew."""
        with self._lock:
            if folder != self._folder:
                self._folder, self._sizes = folder, None
            stale = self._sizes is None or time.time() - self._when > KEEP
            if self._counting is None and (stale or again):
                self._counting = threading.Thread(target=self._count, args=(folder,), name="space", daemon=True)
                self._counting.start()
            counting = self._counting
        if counting is not None:
            counting.join(QUICK)
        free = None
        with suppress(OSError):
            free = shutil.disk_usage(folder).free
        with self._lock:
            return {"sizes": self._sizes, "counting": self._counting is not None, "free": free}

    def _count(self, folder: Path) -> None:
        sizes = None
        try:
            sizes = count(folder)
        finally:
            with self._lock:
                self._counting = None
                if sizes is not None and folder == self._folder:
                    self._sizes, self._when = sizes, time.time()


def _part(name: str) -> str:
    if name == REMOVED_DIR:
        return "removed"
    if name == PARTIAL_DIR:
        return "unfinished"
    return "own" if name.startswith(".") and name != DOUBLES_DIR else "songs"


def count(folder: Path) -> dict[str, int]:
    sizes = dict.fromkeys(PARTS, 0)
    with suppress(OSError), os.scandir(folder) as entries:
        for entry in entries:
            sizes[_part(entry.name)] += _size(entry)
    return sizes


def _size(entry: os.DirEntry[str]) -> int:
    """A file's, or all below a folder. Not what a link leads to: that is somewhere else."""
    total = 0
    with suppress(OSError):         # deleted meanwhile, or not ours to read
        if not entry.is_dir(follow_symlinks=False):
            return entry.stat(follow_symlinks=False).st_size
        with os.scandir(entry.path) as entries:
            for inside in entries:
                total += _size(inside)
    return total
