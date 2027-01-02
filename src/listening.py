"""Every song that is here, for the page that plays them on a phone (#327).

The names and the order are the playlist page's own (src/playlist_page.py), so a title
typed by hand counts here too. Only names are read, never a song: 5,000 of them have
to be on the screen before anybody wonders whether the page is broken.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from src import combined_page, pins, playlist_page
from src.layout import REMOVED_DIR
from src.state import PlaylistState, StateStore


def playlists(root: Path) -> list[dict[str, Any]]:
    """The folders with songs in them, pinned ones first. OSError when `root` itself isn't there."""
    records: dict[str, list[PlaylistState]] = {}
    for st in StateStore(root).all():
        records.setdefault(st.folder.casefold(), []).append(st)
    combined = {c["folder"].casefold(): c for c in combined_page.all_of_them(root)}         # one playlist here (#387)
    for folder, c in combined.items():
        known = {(st.provider, st.key): st for of_it in records.values() for st in of_it}
        wanted = [(p["provider"], p["key"]) for p in c["playlists"]]
        records[folder] = [known[one] for one in wanted if one in known]
    at_the_top = pins.pinned(root)
    found = []
    for folder in os.listdir(root):
        if folder.startswith(".") or folder.casefold() == REMOVED_DIR.casefold():
            continue
        try:                # not is_dir(): Windows says no to a folder whose name ends in a space
            files = sorted((root / folder).iterdir())
        except OSError:
            continue
        of_it = records.get(folder.casefold(), [])
        songs = [{"file": row.path.partition("/")[2], "title": row.title, "artist": row.artist}
                 for row in playlist_page.rows(root, files, of_it) if row.path]
        if songs:
            name = of_it[0].summary()["name"] if of_it else ""
            if folder.casefold() in combined:
                name = combined[folder.casefold()]["name"]
            found.append({"name": name or folder, "folder": folder, "songs": songs,
                          "covers": [folder, *(st.folder for st in of_it if st.folder != folder)],
                          "pinned": any((st.provider, st.key) in at_the_top for st in of_it)})
    return sorted(found, key=lambda p: (not p["pinned"], p["name"].casefold()))
