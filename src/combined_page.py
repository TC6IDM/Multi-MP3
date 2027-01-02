"""What the pages say about combined playlists (#387): one line in Links, one in the Library, and one
page with a heading for each playlist in it. src/combined.py keeps the list, src/combining.py
makes the files follow it.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.combined import CombinedError, combinations
from src.combining import songs_of
from src.coordinator import Coordinator
from src.models import PROVIDER_LABELS
from src.playlist_page import Row
from src.state import DONE, FAILED, PENDING, UNAVAILABLE, PlaylistState, StateStore


def all_of_them(root: Path) -> list[dict[str, Any]]:
    """None when the list can't be read: its playlists are then shown one by one."""
    try:
        return combinations(root)
    except CombinedError:
        return []


def records(store: StateStore, c: dict[str, Any]) -> list[PlaylistState]:
    """Its playlists in order. One that never ran has no record yet."""
    found = (store.load(p["provider"], p["key"]) for p in c["playlists"])
    return [st for st in found if st is not None]


def with_folder(store: StateStore, folder: str) -> dict[str, Any] | None:
    """The combination this is the folder of."""
    return next((c for c in all_of_them(store.root) if c["folder"].casefold() == folder.casefold()), None)


def instead_of(store: StateStore, folder: str) -> str:
    """Where the songs of this playlist's own folder are now: a page somebody kept the address of."""
    its = [s for s in store.summaries() if s["folder"].casefold() == folder.casefold()]
    if not its or not all(s["combined"] for s in its):
        return ""
    return str(its[0]["combined"])


def look(store: StateStore, playlists: list[tuple[str, str]]) -> dict[str, int]:
    """How many songs these would be together, and how many are in more than one of them."""
    members = [st for one in dict.fromkeys(playlists) if (st := store.load(*one)) is not None]
    songs = songs_of(members)
    return {"songs": len(songs), "twice": sum(len(song.of) > 1 for song in songs)}


def about(store: StateStore, c: dict[str, Any]) -> dict[str, Any]:
    """One combination with its counts, named as a playlist's summary names them. A song that is in
    two of its playlists counts once."""
    members = {(st.provider, st.key): st for st in records(store, c)}
    status: Counter[str] = Counter(
        s if (s := song.shown()[1].get("status")) in (DONE, FAILED, UNAVAILABLE) else PENDING
        for song in songs_of(list(members.values())))
    summaries = {one: st.summary() for one, st in members.items()}
    parts = []
    for p in c["playlists"]:
        s = summaries.get((p["provider"], p["key"])) or {}
        parts.append({**p, **{k: s.get(k) or "" for k in ("name", "url", "folder")},
                      "total": s.get("total") or 0, "done": s.get("done") or 0, "gone_at": s.get("gone_at")})
    known = list(summaries.values())
    return {"name": c["name"], "folder": c["folder"], "parts": parts,
            "total": sum(status.values()), "done": status[DONE], "failed": status[FAILED],
            "unavailable": status[UNAVAILABLE], "pending": status[PENDING], "left": status[PENDING] + status[FAILED],
            "ignored": sum(s["ignored"] for s in known), "removed": sum(s["removed"] for s in known),
            "doubted": sum(s["doubted"] for s in known),
            "updated_at": max((s["updated_at"] or 0 for s in known), default=0),
            "changed_at": max((s["changed_at"] for s in known), default=0),
            "gone_at": max(s["gone_at"] for s in known) if known and all(s["gone_at"] for s in known) else None}


def by_playlist(rows: list[Row], members: list[PlaylistState]) -> tuple[list[Row], dict[int, list[dict[str, str]]]]:
    """The page's songs, playlist after playlist, and the headings by the row each stands above.

    A song that two of them have stands once, where the first of them has it, and its file can be
    the other one's: so the combination says whose heading it is under, not the file.
    """
    place = {(st.provider, st.key): n for n, st in enumerate(members)}
    under = {(st.provider, st.key, t["key"]): n for n, st in enumerate(members) for t in st.ordered()}
    elsewhere: Counter[int] = Counter()
    for song in songs_of(members):
        first = place[song.of[0][0].provider, song.of[0][0].key]
        for st, t in song.of:
            under[st.provider, st.key, t["key"]] = first
            elsewhere[place[st.provider, st.key]] += place[st.provider, st.key] != first
    last = max(len(members) - 1, 0)         # a file that no record knows goes at the end
    parts: list[list[Row]] = [[] for _ in members]
    for row in rows:
        parts[under.get((row.provider, row.playlist, row.key), last)].append(row)
    headings: dict[int, list[dict[str, str]]] = {}
    at = 0
    for n, (st, its) in enumerate(zip(members, parts)):
        count = f"{len(its)} song{'s' * (len(its) != 1)}" if its else "Nothing yet"
        if twice := elsewhere[n]:
            count = count if its else "No songs"
            count += f", {twice} more {'is' if twice == 1 else 'are'} under another playlist"
        headings.setdefault(at, []).append({
            "provider": st.provider, "service": PROVIDER_LABELS[st.provider],
            "name": str(st.data.get("name") or st.folder), "count": count})
        at += len(its)
    return [row for its in parts for row in its], headings


class PuttingInOrder:
    """The files follow a change on the page at once, without a run: the moves while the page
    waits, which takes a moment, and the new numbers in the tags after that."""

    def __init__(self) -> None:
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, run: Callable[[threading.Event], Coordinator]) -> None:
        """Returns once the files have moved. Not beside anything else that writes."""
        cancel, moved = threading.Event(), threading.Event()

        def work() -> None:
            try:
                run(cancel).combine(moved.set)
            except Exception as e:      # nobody waits for the tags: the next run does what is left
                logging.getLogger("multi-mp3").warning(f"⚠️ The combined playlists aren't all in order yet: {e}")
            finally:
                moved.set()

        self._cancel = cancel
        self._thread = threading.Thread(target=work, name="combining", daemon=True)
        self._thread.start()
        moved.wait()

    def stop(self, wait: float) -> None:
        """For a run, which does the rest itself, and for the end of the server."""
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(wait)
