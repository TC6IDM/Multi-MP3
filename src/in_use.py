"""Which runs are writing under downloads/ right now, whatever started them.

The web page, the command line and Docker can all work in one folder, and none
of them knows about the others. A restart of the web container cleaned up "since
no job can be running yet", and deleted the half-finished downloads of a
command-line run (#128). So each run keeps a small file in .web/ fresh for as
long as it lasts. Not a real file lock: those don't reach across from Docker to
Windows, and not only a process id, which means nothing on the other side. The file
does say which computer and process it is from, so that on the same computer nobody
waits for a run whose window was closed.
"""

from __future__ import annotations

import os
import platform
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import psutil

from src.layout import WEB_DIR, web_file
from src.reach import disk_time

_FRESHEN_EVERY = 60.0
_OVER_AFTER = 600.0         # a run that was killed leaves its file: nobody has touched it for this long


@contextmanager
def in_use(output_dir: Path) -> Iterator[None]:
    """Tell the others that a run is going on, until the block ends."""
    note = web_file(output_dir, f"running-{uuid.uuid4().hex[:12]}.lock")
    over = threading.Event()

    def freshen() -> None:
        while not over.wait(_FRESHEN_EVERY):
            with suppress(OSError):
                note.touch()

    # A disk that can't take it is no reason not to run
    with suppress(OSError):
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(f"{os.getpid()} {psutil.Process().create_time()} {platform.node()}", encoding="utf-8")
    threading.Thread(target=freshen, name="in-use", daemon=True).start()
    try:
        yield
    finally:
        over.set()
        with suppress(OSError):
            note.unlink(missing_ok=True)


def _is_dead(note: Path) -> bool:
    """Was it killed? Only for a process of this computer: nothing is known of others."""
    pid, started, computer = note.read_text(encoding="utf-8").split(" ", 2)
    if computer != platform.node():
        return False
    try:
        return bool(abs(psutil.Process(int(pid)).create_time() - float(started)) > 1)     # its number, used again
    except psutil.NoSuchProcess:
        return True


def is_in_use(output_dir: Path) -> bool:
    """Is any run going on in this folder? Files of runs that are over are deleted."""
    found = False
    for note in (output_dir / WEB_DIR).glob("running-*.lock"):
        with suppress(OSError):
            dead = False
            with suppress(ValueError, psutil.Error):        # one from an older version says nothing
                dead = _is_dead(note)
            touched = note.stat().st_mtime
            # Old by our clock. By the drive's own it can be fresh: a network drive that is
            # ten minutes behind had each run's file deleted under it (#307)
            if not dead and (time.time() - touched < _OVER_AFTER or disk_time(note.parent) - touched < _OVER_AFTER):
                found = True
            else:
                note.unlink()
    return found
