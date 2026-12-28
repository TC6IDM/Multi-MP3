"""Groups of playlists, such as "Gym", to show or download by themselves (#292).

Kept like the pins (src/pins.py), in a file of the page's own: links.txt is the owner's,
and a line can't say it is in two groups without being rewritten."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from src.layout import web_file
from src.utils import write_safely

LIMIT = 100
_lock = threading.Lock()


class GroupError(ValueError):
    """Why a group can't be saved, in words for the page."""


def _file(output_dir: Path) -> Path:
    return web_file(output_dir, "groups.json")


def groups(output_dir: Path) -> list[dict[str, Any]]:
    """Each one's name and playlists, by name."""
    try:
        kept = json.loads(_file(output_dir).read_text(encoding="utf-8"))
        found = [{"name": str(g["name"]),
                  "playlists": [{"provider": str(p["provider"]), "key": str(p["key"])} for p in g["playlists"]]}
                 for g in kept]
    except (OSError, ValueError, TypeError, KeyError):
        return []
    return sorted(found, key=lambda g: g["name"].casefold())


def _write(output_dir: Path, now: list[dict[str, Any]]) -> list[dict[str, Any]]:
    write_safely(_file(output_dir), json.dumps(now, ensure_ascii=False, indent=1).encode("utf-8"))
    return groups(output_dir)


def save(output_dir: Path, name: str, was: str | None, playlists: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Make a group, or change the one that was called `was`. All of them, as they are now."""
    name = " ".join(name.split())
    if not name:
        raise GroupError("Give the group a name.")
    with _lock:
        now = groups(output_dir)
        others = [g for g in now if g["name"] != was]
        if was is not None and len(others) == len(now):
            raise GroupError(f"The group “{was}” isn’t there any more. Reload the page.")
        if any(g["name"].casefold() == name.casefold() for g in others):
            raise GroupError(f"There is already a group called “{name}”.")
        if len(others) >= LIMIT:
            raise GroupError(f"{LIMIT} groups is the most there can be.")
        mine = [{"provider": provider, "key": key} for provider, key in dict.fromkeys(playlists)]
        return _write(output_dir, [*others, {"name": name, "playlists": mine}])


def delete(output_dir: Path, name: str) -> list[dict[str, Any]]:
    """Forget a group. Its playlists stay as they are."""
    with _lock:
        now = groups(output_dir)
        left = [g for g in now if g["name"] != name]
        return now if len(left) == len(now) else _write(output_dir, left)
