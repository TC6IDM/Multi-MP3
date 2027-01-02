"""Which folder a playlist's files go in, when two playlists want the same one.

Folders are named after the playlist, so two YouTube playlists both called
"Music", or a Spotify "Chill" and a SoundCloud "Chill", used to share one: their
numbers collided, and tidying had to leave alone any file it couldn't place.
Now the playlist that was there first keeps the plain name and the other gets
"Music (2)". A playlist alone in its folder never sees any of this: its folder
stays exactly as named, since a changed name means a whole new download.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from src import layout
from src.combined import folders as combined_folders
from src.naming import not_a_device
from src.state import DONE, PlaylistState, StateStore, folder_key

# What the app keeps beside the playlists' folders. One called _removed
# had its songs among those that wait there to be deleted.
_OURS = {getattr(layout, name).casefold() for name in dir(layout) if name.endswith("_DIR")}
# The most a disk takes for one name, and what is left for " (2)" and ".m3u8"
_LONGEST, _ROOM = 255, 240


def _length(name: str) -> int:
    """As the disk counts it: Windows in UTF-16, Linux in bytes, where a Japanese letter is three."""
    if os.name == "nt":
        return len(name.encode("utf-16-le", "surrogatepass")) // 2
    return len(name.encode("utf-8", "replace"))


def usable_folder(name: str, root: Path) -> str:
    """`name`, or the nearest one that can be a playlist's folder under `root`.

    Every name that worked before stays exactly as it is. These never did (#303): ".."
    is the folder above ours, and Spotify's songs went there; Windows opens nothing in
    "Mix..." or "nul"; and no disk has a name of 300 letters.
    """
    if not name.strip(" ."):
        name = "Playlist"
    if name.casefold() in _OURS:
        name = f"{name} (playlist)"
    if _length(name) > _LONGEST:
        while _length(name) > _ROOM:
            name = name[:-1]
        name = name.rstrip(" .")
    if os.name == "nt":
        try:
            there = name in os.listdir(root)
        except OSError:
            there = False
        if not there:
            name = not_a_device(name.rstrip(" ."))
    return name


@dataclass(frozen=True)
class Claim:
    folder: str
    # The folder it shared until now, when this run is what separates them.
    came_from: str = ""
    # Files that belong to other playlists: never moved, renamed or replaced.
    foreign: set[Path] = field(default_factory=set)


def _path_parts(url: str) -> list[str]:
    return [p for p in urlparse(url).path.split("/") if p]


def same_playlist(a: PlaylistState, b: PlaylistState, b_keys: Iterable[str]) -> bool:
    """One playlist saved under two links, so with two records. Those go on
    sharing a folder: splitting them would keep every song twice."""
    if a.provider != b.provider:
        return False
    pa, pb = _path_parts(str(a.data.get("url") or "")), _path_parts(str(b.data.get("url") or ""))
    if not pa or not pb:
        return False
    if a.provider == "spotify":            # /playlist/<id> and /intl-de/playlist/<id>
        return pa[-1] == pb[-1]
    if a.provider == "youtube":            # the record's key is the list id already
        return False
    pa, pb = [p.lower() for p in pa], [p.lower() for p in pb]
    if len(pa) >= 3 and pa[:3] == pb[:3]:  # …/sets/<name> and …/sets/<name>/s-<secret>
        return True
    # A renamed SoundCloud playlist has a new address: same uploader, same songs.
    ka, kb = {t["key"] for t in a.ordered()}, set(b_keys)
    return pa[0] == pb[0] and bool(ka and kb) and len(ka & kb) >= 0.8 * min(len(ka), len(kb))


def _others(store: StateStore, st: PlaylistState, keys: Iterable[str]) -> list[PlaylistState]:
    keys = set(keys)
    return [o for o in store.everyone()
            if (o.provider, o.key) != (st.provider, st.key) and not same_playlist(o, st, keys)]


def _files(others: list[PlaylistState], *folders: str) -> set[Path]:
    wanted = {folder_key(f) for f in folders if f}
    return {path for o in others for t in o.ordered()
            if (path := o.file_path(t)) is not None
            and folder_key(str(t.get("file")).split("/")[0]) in wanted}


def is_foreign(path: Path, foreign: set[Path]) -> bool:
    """Is this another playlist's file, also when its name is written differently?"""
    if path in foreign:
        return True
    try:
        return path.exists() and any(f.name.casefold() == path.name.casefold() and f.exists() and f.samefile(path)
                                     for f in foreign)
    except OSError:
        return False


def foreign_files(store: StateStore, st: PlaylistState) -> set[Path]:
    """The files in this playlist's folder that other playlists' records own."""
    return _files(_others(store, st, [t["key"] for t in st.ordered()]), st.folder) | _combined_files(store, st)


def _combined_files(store: StateStore, st: PlaylistState) -> set[Path]:
    """The files that are in a combination this playlist isn't in. Saved under two links, one playlist
    has two records with the same files: the other link's would take them out of it again."""
    return {path for o in store.everyone()
            if o.combined and o.combined != st.combined and (o.provider, o.key) != (st.provider, st.key)
            for t in o.ordered() if (path := o.file_path(t)) is not None}


def _holds(store: StateStore, o: PlaylistState, folder: str) -> bool:
    """Is this folder taken by `o`: given to it in this run, or with its files in it?"""
    if store.claims.get((o.provider, o.key)) == folder.casefold():
        return True
    if o.folder.casefold() != folder.casefold():
        return False
    for t in o.ordered():
        path = o.file_path(t)
        # (An old SoundCloud archive can say "done" without naming the file.)
        if path.is_file() if path is not None else t.get("status") == DONE:
            return True
    return False


def _seniority(st: PlaylistState) -> tuple[float, str, str]:
    return float(st.data.get("created_at") or 0), st.provider, st.key


def claim_folder(store: StateStore, st: PlaylistState, wanted: str, keys: Iterable[str],
                 matches: Callable[[str], int]) -> Claim:
    """The folder this playlist should use, given the one named after it.

    `keys` are the playlist's tracks as just read, `matches(folder)` counts how
    many of them have a file there already. Call it with `store.folder_lock`
    held, up to the end of tidying: lanes run at the same time, and two new
    playlists of one name would both find it free.
    """
    if not wanted:
        return Claim("")
    others = _others(store, st, keys)
    combined = {folder_key(f) for f in combined_folders(store.root)}        # nobody's own (src/combined.py)

    def free(folder: str) -> bool:
        return folder_key(folder) not in combined and not any(_holds(store, o, folder) for o in others)

    def give(folder: str) -> Claim:
        store.claims[(st.provider, st.key)] = folder.casefold()
        old = st.folder if st.folder.casefold() != folder.casefold() else ""
        return Claim(folder, old, _files(others, folder, old) | _combined_files(store, st))

    current = st.folder
    suffixed = re.fullmatch(re.escape(wanted) + r" \(\d+\)", current, re.IGNORECASE) is not None
    if suffixed or current.casefold() == wanted.casefold():
        rivals = [o for o in others if _holds(store, o, current)]
        if not rivals or (_holds(store, st, current)
                          and all(_seniority(st) < _seniority(o) for o in rivals)):
            return give(current if suffixed else wanted)

    try:
        with os.scandir(store.root) as it:
            on_disk = {e.name.casefold() for e in it}
    except OSError:
        on_disk = set()
    # A playlist seen for the first time may have files from before records
    # existed (or before they were lost), under the plain name or a suffixed one.
    candidates = [wanted]
    while candidates[-1].casefold() in on_disk or not free(candidates[-1]):
        candidates.append(f"{wanted} ({len(candidates) + 1})")
    counts = [(matches(c), c) for c in candidates if c.casefold() in on_disk and free(c)]
    best = max(counts, key=lambda c: c[0], default=(0, ""))
    if best[0]:
        return give(best[1])
    return give(wanted if free(wanted) else candidates[-1])
