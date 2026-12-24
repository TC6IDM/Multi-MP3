"""Which runs are writing under downloads/ right now, whatever started them.

The web page, the command line and Docker can all work in one folder, and none
of them knows about the others. A restart of the web container cleaned up "since
no job can be running yet", and deleted the half-finished downloads of a
command-line run (#128). So each run keeps a small file in .web/ fresh for as
long as it lasts. Not a real file lock: those don't reach across from Docker to
Windows, and not a process id, which means nothing on the other side.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from src.layout import WEB_DIR, web_file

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
        note.touch()
    threading.Thread(target=freshen, name="in-use", daemon=True).start()
    try:
        yield
    finally:
        over.set()
        with suppress(OSError):
            note.unlink(missing_ok=True)


def is_in_use(output_dir: Path) -> bool:
    """Is any run going on in this folder? Files of runs that are over are deleted."""
    found = False
    for note in (output_dir / WEB_DIR).glob("running-*.lock"):
        with suppress(OSError):
            if time.time() - note.stat().st_mtime < _OVER_AFTER:
                found = True
            else:
                note.unlink()
    return found
