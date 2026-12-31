"""The Windows and the Mac app get a newer version by themselves (#336).

GitHub lists the SHA-256 of each file of a release. Ours is fetched from this repository's own
releases and nowhere else, and opened only when it is exactly that file. Then the server ends with
`EXIT_CODE`, and what started it, tray.ps1 or mac/main.swift, puts the new version in place and
starts it again: a program can't replace itself while it runs.

By itself only when nothing is going on and nobody has used the page for a while: the page that plays
the songs would fall silent. "Update now" on System doesn't wait for that. AUTO_UPDATE=0 leaves only
the button. Docker, git and other copies are updated their own way.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from src import new_version
from src.settings import read_env

FILES = {"installer": "Multi-MP3-setup.exe", "mac": "Multi-MP3-mac.dmg"}
FOLDER = new_version.ROOT / "update"
EXIT_CODE = 75
QUIET_FOR = 1800.0          # nobody has used the page
LOOK_EVERY = 600.0
AGAIN_AFTER = 86400.0       # a version that didn't get in place isn't tried all day
_BIGGEST = 200_000_000

_logger = logging.getLogger("multi-mp3")


class UpdateError(Exception):
    """Says in a sentence why there is no update."""


class WrongFileError(UpdateError):
    pass


def offered(output_dir: Path) -> tuple[str, dict[str, Any]] | None:
    """The newest version and our file of it, when that is newer than this one."""
    name = FILES.get(new_version.kind())
    if name is None or new_version.look(output_dir)["state"] != "newer":
        return None
    newest = new_version.releases(output_dir)["releases"][0]
    # Kept by a version from before this one, or the Mac's file isn't there yet
    file = (newest.get("files") or {}).get(name)
    return (newest["version"], {**file, "name": name}) if file else None


def _is_whole(path: Path, sha256: str) -> bool:
    try:
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == sha256
    except OSError:
        return False


def fetch(version: str, file: dict[str, Any]) -> Path:
    """The release's file, checked. One that was fetched before is used again."""
    target: Path = FOLDER / file["name"]
    if _is_whole(target, file["sha256"]):
        return target
    part = target.with_name(target.name + ".part")
    url = f"{new_version.RELEASES}/download/v{version}/{file['name']}"
    try:
        FOLDER.mkdir(exist_ok=True)
        with urlopen(Request(url, headers={"User-Agent": "Multi-MP3"}), timeout=30) as r, part.open("wb") as out:
            size = 0
            while block := r.read(1 << 20):
                size += len(block)
                if size > _BIGGEST:
                    break
                out.write(block)
        if not _is_whole(part, file["sha256"]):
            raise WrongFileError("What was downloaded isn't the file GitHub lists, so it wasn't used. Try again later.")
        part.replace(target)
    except OSError as e:
        raise UpdateError("The new version couldn't be downloaded. Is the internet working?") from e
    finally:
        with suppress(OSError):
            part.unlink(missing_ok=True)
    return target


class Updater:
    """`leave` is there only when what started the server can take it from here (src/desktop.py)."""

    def __init__(self) -> None:
        self.leave: Callable[[], None] | None = None
        self.state = "idle"             # fetching, installing
        self.error = ""
        self._one = threading.Lock()

    def can(self) -> bool:
        return self.leave is not None and new_version.kind() in FILES

    def about(self) -> dict[str, Any]:
        return {"can": self.can(), "auto": self.can() and bool(read_env("AUTO_UPDATE")),
                "state": self.state, "error": self.error}

    def tidy(self) -> None:
        """At the start: the last update is in place, or tray.ps1 / main.swift wrote down why not."""
        failed = FOLDER / "failed.txt"
        with suppress(OSError):
            self.error = failed.read_text(encoding="utf-8", errors="replace").strip()[:500]
        for old in (failed, *(FOLDER / name for name in FILES.values())):
            with suppress(OSError):
                old.unlink(missing_ok=True)

    def run(self, output_dir: Path, hold: Callable[[], None], by_itself: bool = False) -> bool:
        """Fetch it and leave. `hold` makes sure that nothing is going on and nothing starts, or raises."""
        if not self.can() or not self._one.acquire(blocking=False):
            return False
        try:
            self.state, self.error = "fetching", ""
            found = offered(output_dir)
            if found is None:
                raise UpdateError("There is nothing newer to get for this app yet.")
            version, file = found
            try:
                fetch(version, file)
            except WrongFileError:
                self._note(version)         # not again every ten minutes
                raise
            try:
                hold()
            except Exception:
                if by_itself:               # nobody asked for it, so there is nothing to say
                    self.state = "idle"
                    return False
                raise
            self._note(version)
            self.state = "installing"
            _logger.info(f"⏳ Updating to {version}: the app closes and opens again")
            assert self.leave is not None
            self.leave()
            return True
        except Exception as e:
            self.state = "idle"
            self.error = str(getattr(e, "detail", "") or e)
            _logger.warning(f"⚠️ No update: {self.error}")
            return False
        finally:
            self._one.release()

    # ── By itself ───────────────────────────────────────────────────────

    @staticmethod
    def _note(version: str) -> None:
        with suppress(OSError):
            FOLDER.mkdir(exist_ok=True)
            (FOLDER / "tried.json").write_text(json.dumps({"version": version, "at": time.time()}), encoding="utf-8")

    @staticmethod
    def _tried(version: str) -> bool:
        try:
            tried = json.loads((FOLDER / "tried.json").read_text(encoding="utf-8"))
            return bool(tried["version"] == version and 0 <= time.time() - tried["at"] < AGAIN_AFTER)
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def look(self, output_dir: Path, quiet: Callable[[], float], check: Callable[[], None],
             hold: Callable[[], None]) -> bool:
        """One look: is there something, and is this a moment for it?"""
        if not self.about()["auto"] or quiet() < QUIET_FOR:
            return False
        try:
            check()
        except Exception:
            return False            # something is going on: at the next look
        found = offered(output_dir)
        if found is None or self._tried(found[0]):
            return False

        def still() -> None:
            if quiet() < QUIET_FOR:
                raise UpdateError("Somebody uses the page.")
            hold()
        return self.run(output_dir, still, by_itself=True)

    def watch(self, where: Callable[[], Path], *args: Any) -> None:
        """`where`: the folder with the songs, which can be another one by the next look (#348)."""
        def looking() -> None:
            while True:
                time.sleep(LOOK_EVERY)
                try:
                    if self.look(where(), *args):
                        return
                except Exception as e:
                    _logger.warning(f"⚠️ Couldn't look for a newer version: {e}")
        threading.Thread(target=looking, name="update", daemon=True).start()
