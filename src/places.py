"""Where the songs and the links file are kept, chosen on System (#348).

Both are lines in `.env`, which the daily sync and the command line read too, so that is where a choice
goes. Nothing is ever moved or deleted here: web_app.py only looks somewhere else from then on.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import dotenv

from src.layout import STATE_DIR
from src.maintenance import cant_write, in_docker
from src.new_version import ROOT
from src.tools import subprocess_env
from src.utils import write_safely

LIBRARY, LINKS = "OUTPUT_DIR", "LINKS_FILE"
ENV = ROOT / ".env"
BIGGEST = 500_000           # bytes: the owner's list is about 2 KB
PICK_SECONDS = 600          # a dialog nobody answers is closed

_picking = threading.Lock()


class PlaceError(ValueError):
    """Says in a sentence why this can't be the place."""


def _path(text: str) -> Path:
    text = text.strip().strip('"').strip()          # Windows' "Copy as path" puts quotes around it
    # The last one: dotenv would fill in a variable there
    if not text or any(ord(c) < 32 for c in text) or "${" in text:
        raise PlaceError("Type the whole path, or choose it with Browse.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        example = "D:\\Music\\Multi-MP3" if os.name == "nt" else "/Users/you/Music/Multi-MP3"
        raise PlaceError(f"That is only a part of a path. A whole one looks like {example}.")
    return Path(os.path.normpath(path))


def library(text: str) -> Path:
    """The folder for the songs, which needn't be there yet. Raises PlaceError."""
    path = _path(text)
    if path == ROOT or (path.is_relative_to(ROOT) and path.relative_to(ROOT).parts[0].casefold() != "downloads"):
        raise PlaceError("That is the app's own folder, which an update empties. Choose one of your own.")
    if path.exists() and not path.is_dir():
        raise PlaceError("That is a file. The songs need a folder.")
    return path


def make(folder: Path) -> None:
    """There and writable, or PlaceError. Only once the person is sure: a typing mistake would leave a folder behind."""
    if problem := cant_write(folder):
        raise PlaceError(problem)


def playlists_in(folder: Path) -> int:
    """How many playlists are on record there: a folder without any is no library yet."""
    try:
        return sum(1 for _ in (folder / STATE_DIR).glob("*/*.json"))
    except OSError:
        return 0


def links(text: str) -> Path:
    """The links file, which needn't be there yet. Raises PlaceError.

    Only a .txt: the Links tab shows what is in it, and that must never be somebody's .env."""
    path = _path(text)
    if path.is_dir():
        path /= "links.txt"
    if path.suffix.casefold() != ".txt":
        raise PlaceError("The links file has to be a .txt file, like links.txt.")
    if path.exists():
        try:
            if path.stat().st_size > BIGGEST:
                raise PlaceError("That file is too big to be a list of links.")
            path.read_text(encoding="utf-8")
        except UnicodeDecodeError as e:
            raise PlaceError("That isn't a text file the app can read. Save it as UTF-8 first.") from e
        except OSError as e:
            raise PlaceError(f"The app can't read {path}: {e.strerror or e}") from e
    return path


def bring_links(new: Path, now: Path) -> bool:
    """A links file that isn't there yet gets the list there is now. True if it did."""
    if new.exists():
        return False
    make(new.parent)
    try:
        write_safely(new, now.read_bytes() if now.is_file() else b"")
    except OSError as e:
        raise PlaceError(f"The app can't write {new}: {e.strerror or e}") from e
    return True


def remember(name: str, path: Path) -> None:
    """For the next start, the daily sync and the command line. The other lines of .env stay as they are."""
    # Forward slashes, as setup.ps1 writes them: a person who edits the file needn't know about escaping
    text = path.as_posix() if os.name == "nt" else str(path)
    try:
        dotenv.set_key(ENV, name, text)
        if dotenv.dotenv_values(ENV).get(name) == text:
            return
    except OSError as e:
        raise PlaceError(f"The app can't write its settings file, {ENV}: {e.strerror or e}") from e
    raise PlaceError("That name can't be kept in the settings file. Choose one without unusual characters.")


def why_not(told: set[str], from_here: bool) -> str:
    """Why they can't be changed on this page, or nothing."""
    if in_docker():
        return "With Docker, both are set in docker-compose.yml, under volumes."
    if told:
        return f"Set outside the app, which goes before what is chosen here: {', '.join(sorted(told))}."
    if not from_here:
        return "To change them, open this page on the computer Multi-MP3 runs on."
    return ""


# ── The computer's own dialog ───────────────────────────────────────────

# In front of the browser: a program without a window of its own would open it behind
_WINDOWS = """
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
$top = New-Object Windows.Forms.Form -Property @{ TopMost = $true; ShowInTaskbar = $false; Opacity = 0 }
$top.StartPosition = "CenterScreen"
$top.Show(); $top.Activate()
if ($env:MULTIMP3_PICK -eq "library") {
    $ask = New-Object Windows.Forms.FolderBrowserDialog
    $ask.Description = "Where should the songs be?"
    $ask.SelectedPath = $env:MULTIMP3_FROM
    if ($ask.ShowDialog($top) -eq "OK") { [Console]::Write($ask.SelectedPath) }
} else {
    $ask = New-Object Windows.Forms.OpenFileDialog
    $ask.Title = "Choose the links file, or type a new name"
    $ask.Filter = "Text files|*.txt"
    $ask.CheckFileExists = $false
    $ask.InitialDirectory = Split-Path $env:MULTIMP3_FROM
    $ask.FileName = Split-Path $env:MULTIMP3_FROM -Leaf
    if ($ask.ShowDialog($top) -eq "OK") { [Console]::Write($ask.FileName) }
}
"""
_MAC = {
    "library": 'activate\nPOSIX path of (choose folder with prompt "Where should the songs be?")',
    "links": 'activate\nPOSIX path of (choose file with prompt "Choose the links file" of type {"txt"})',
}


def can_pick() -> bool:
    return sys.platform in ("win32", "darwin") and not in_docker()


def pick(what: str, now: Path) -> str:
    """What the person chose in the computer's own dialog. Empty: they closed it."""
    if not can_pick():
        raise PlaceError("There is no dialog for it here. Type the path.")
    if not _picking.acquire(blocking=False):
        raise PlaceError("A window to choose in is open already. It may be behind this one.")
    try:
        if sys.platform == "win32":
            command = ["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command", _WINDOWS]
        else:
            command = ["osascript", "-e", _MAC[what]]
        said = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PICK_SECONDS,
            stdin=subprocess.DEVNULL, env={**subprocess_env(), "MULTIMP3_PICK": what, "MULTIMP3_FROM": str(now)},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return ""
    except OSError as e:
        raise PlaceError("The window to choose in couldn't be opened. Type the path.") from e
    finally:
        _picking.release()
    return said.stdout.strip()          # a Mac ends with an error when it is closed
