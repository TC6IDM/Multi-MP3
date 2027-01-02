"""Which playlists are combined into one (#386): one folder, one numbering and one .m3u8 for a few
of Spotify's, YouTube's and the others'.

Kept like the groups (src/groups.py), in a file of the page's own. This only reads and keeps the
list: src/combining.py makes the files follow it, and each record says what was last done
(`combined` on the record, `place` and `double` on its songs).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.layout import web_file
from src.utils import write_safely


def _file(output_dir: Path) -> Path:
    return web_file(output_dir, "combined.json")


class CombinedError(ValueError):
    """Why playlists can't be combined like this, in words for the page."""


def combinations(output_dir: Path) -> list[dict[str, Any]]:
    """Each one's name, its folder and its playlists in order, by name. Raises CombinedError when
    the list is there but can't be read: "none" would take every combination apart."""
    path = _file(output_dir)
    if not path.is_file():
        return []
    try:
        found = [{"name": str(c["name"]), "folder": str(c["folder"]),
                  "playlists": [{"provider": str(p["provider"]), "key": str(p["key"])} for p in c["playlists"]]}
                 for c in json.loads(path.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError, KeyError) as e:
        raise CombinedError(f"The list of combined playlists ({path.name}) can’t be read: {e}") from e
    return sorted(found, key=lambda c: c["name"].casefold())


def write(output_dir: Path, now: list[dict[str, Any]]) -> None:
    write_safely(_file(output_dir), json.dumps(now, ensure_ascii=False, indent=1).encode("utf-8"))


def folders(output_dir: Path) -> set[str]:
    """The folders that are theirs, which no playlist may take."""
    try:
        return {c["folder"] for c in combinations(output_dir)}
    except CombinedError:
        return set()
