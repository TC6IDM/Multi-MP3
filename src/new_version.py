"""Is there a newer Multi-MP3, and what is new in it (#308)? Getting it is src/updater.py's.

One request for GitHub's public list of releases, with the app's name and nothing else, at most
once a day: when the page is opened, and in the Windows and the Mac app also by itself. "Check for
updates" asks at once (#342). UPDATE_CHECK=0 turns it off.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src import __version__
from src.layout import cache_file
from src.maintenance import in_docker
from src.settings import read_env
from src.tools import subprocess_env
from src.utils import write_safely

ROOT = Path(__file__).resolve().parent.parent
RELEASES = "https://github.com/TC6IDM/Multi-MP3/releases"
_LIST = "https://api.github.com/repos/TC6IDM/Multi-MP3/releases?per_page=30"
A_DAY = 86400.0
AN_HOUR = 3600.0        # after no answer at all, a laptop that was offline say
A_MINUTE = 60.0         # for somebody who keeps pressing the button: GitHub answers an address 60 times an hour
SHOWN = 30              # lines of what is new

_VERSION = re.compile(r"v?(\d+(?:\.\d+){1,3})")
# A line of the notes GitHub writes: "* Title by @somebody in https://…/pull/12"
_MERGED = re.compile(r"^[*-] (.+?)(?: by @([\w\[\]-]+) in https://\S+)?\s*$", re.M)
# Merged like anything else, but nobody who uses the app has anything from it
_NOT_THE_APP = re.compile(r"^Sync claude-workflow\b", re.I)
_asking = threading.Lock()


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def _read(answer: Any) -> list[dict[str, Any]]:
    """GitHub's list, as what is kept of it: newest first, without drafts and try-outs."""
    found = []
    for r in answer:
        m = _VERSION.fullmatch(str(r.get("tag_name") or ""))
        if m is None or r.get("draft") or r.get("prerelease"):
            continue
        new = [title for title, by in _MERGED.findall(str(r.get("body") or ""))
               if by != "dependabot[bot]" and not _NOT_THE_APP.match(title)]
        # created_at is the date of the commit it was made from, not of the release
        found.append({"version": m[1], "commit": str(r.get("target_commitish") or ""), "new": new,
                      "at": datetime.fromisoformat(str(r["created_at"])).timestamp(),
                      "files": {str(a.get("name")): {"sha256": str(a["digest"])[7:]} for a in r.get("assets") or []
                                if str(a.get("digest") or "").startswith("sha256:")}})
    return sorted(found, key=lambda r: _number(r["version"]), reverse=True)


def _ask() -> list[dict[str, Any]]:
    headers = {"User-Agent": "Multi-MP3", "Accept": "application/vnd.github+json"}
    with urlopen(Request(_LIST, headers=headers), timeout=10) as r:
        return _read(json.loads(r.read(5_000_000)))


def releases(output_dir: Path, now: bool = False) -> dict[str, Any]:
    """What GitHub said last, asked again when that was a day ago, or `now`: {asked, answered, releases}."""
    path = cache_file(output_dir, "releases.json")
    with _asking:           # two pages opened at once
        try:
            kept = json.loads(path.read_text(encoding="utf-8"))
            wait = (A_MINUTE if kept["answered"] else 0) if now else A_DAY if kept["answered"] else AN_HOUR
            if 0 <= time.time() - kept["asked"] < wait and isinstance(kept["releases"], list):
                return dict(kept)
            before = kept["releases"]
        except (OSError, ValueError, KeyError, TypeError):
            before = []
        kept = {"asked": time.time(), "answered": True, "releases": before}
        try:
            kept["releases"] = _ask()
        except HTTPError:                           # refused, or no such page: it was asked all the same
            pass
        except Exception as e:
            logging.getLogger("multi-mp3").debug(f"Couldn't ask GitHub for a newer version: {e}")
            kept["answered"] = False
        try:
            write_safely(path, json.dumps(kept, ensure_ascii=False).encode("utf-8"))
        except OSError as e:
            logging.getLogger("multi-mp3").debug(f"Couldn't keep what GitHub said: {e}")
        return kept


# ── Which of them this copy has ─────────────────────────────────────────

def _git(*args: str) -> int | None:
    """The exit code, None when there is no git."""
    try:
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, timeout=20,
                              stdin=subprocess.DEVNULL, env=subprocess_env()).returncode
    except (OSError, subprocess.SubprocessError):
        return None


def kind() -> str:
    """How this copy got here, which is also how it is updated."""
    if in_docker():
        return "docker"
    if (ROOT / ".git").exists():
        return "git"
    if (ROOT / ".mac-app").is_file():       # mac/main.swift writes it
        return "mac"
    return "installer" if (ROOT / "unins000.exe").is_file() else "copy"


def _files_from() -> float:
    """When the newest of the app's files was written: a pull, a download or a copy gives
    every file it changes a new date, and Docker keeps those dates in the image."""
    return max((p.stat().st_mtime for p in (ROOT / "src").rglob("*.py")), default=0.0)


def _has(how: str) -> Callable[[dict[str, Any]], bool]:
    """Is this release in this copy? The number only says so where installer.yml wrote it,
    in the Windows installer and the Mac app: everywhere else it is the same for many releases."""
    if how in ("installer", "mac"):
        return lambda r: _number(r["version"]) <= _number(__version__)
    if how == "git" and _git("rev-parse", "HEAD") == 0:
        return lambda r: bool(r["commit"]) and _git("merge-base", "--is-ancestor", r["commit"], "HEAD") == 0
    written = _files_from()
    return lambda r: bool(r["at"] <= written)


def look(output_dir: Path, now: bool = False) -> dict[str, Any]:
    """For the page. `state`: off, unknown (GitHub couldn't be asked), none (no release yet), latest or newer."""
    how = kind()
    told: dict[str, Any] = {"version": __version__, "kind": how, "state": "off", "newest": None, "new": [],
                            "url": RELEASES}
    if not read_env("UPDATE_CHECK"):
        return told
    kept = releases(output_dir, now)
    told["asked"], told["answered"] = kept["asked"], kept["answered"]
    out = kept["releases"]
    if not out:
        return {**told, "state": "none" if kept["answered"] else "unknown"}
    has, missing = _has(how), []
    for r in out:
        if has(r):
            break           # and so it has everything before that one
        missing.append(r)
    lines = list(dict.fromkeys(line for r in missing for line in r["new"]))
    return {**told, "state": "newer" if missing else "latest", "newest": out[0]["version"], "new": lines[:SHOWN],
            "url": f"{RELEASES}/tag/v{out[0]['version']}" if missing else RELEASES}
