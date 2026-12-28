"""Pinned playlists: at the top of the Library, and first in their service's lane (#291).

In a file of the page's own. links.txt is the owner's, who edits it by hand, and a
playlist's record is being written by the run that is going on."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from src.layout import web_file
from src.state import StateStore, playlist_key
from src.utils import write_safely

_lock = threading.Lock()


def _file(output_dir: Path) -> Path:
    return web_file(output_dir, "pins.json")


def pinned(output_dir: Path) -> set[tuple[str, str]]:
    """(provider, key) of each one."""
    try:
        kept = json.loads(_file(output_dir).read_text(encoding="utf-8"))
        return {(str(provider), str(key)) for provider, key in kept}
    except (OSError, ValueError, TypeError):
        return set()


def pin(store: StateStore, provider: str, key: str, on: bool) -> bool:
    """False when there is no such playlist. Forgets the ones whose record is gone, too."""
    if store.load(provider, key) is None:
        return False
    with _lock:
        now = {one for one in pinned(store.root) if store.load(*one) is not None} - {(provider, key)}
        write_safely(_file(store.root), json.dumps(sorted(now | {(provider, key)} if on else now)).encode())
    return True


def first(output_dir: Path, provider: str, links: list[str]) -> list[str]:
    """The links with the pinned ones in front, and otherwise as they were."""
    pins = pinned(output_dir)
    return sorted(links, key=lambda link: (provider, playlist_key(provider, link)) not in pins)
