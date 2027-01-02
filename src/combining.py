"""Making the files follow which playlists are combined (src/combined.py, #386).

Every playlist keeps its own record, and every song on it its own file, so nothing here ever
decides about another playlist's. The lanes know nothing of it either: a new song lands in its
playlist's own folder, as always. Before the first download and after the last one, `settle`
gives each song its place in the combination and moves its file there:

    <combination>/(0007) Song.m4a       the playlists' songs, one playlist after the other
    .doubles/<playlist>/(0003) Song.m4a a song that one of the others has already: in the
                                        combination once, and here for when it is taken apart
    <playlist>/(0003) Song.m4a          where it all goes back to then

Renames only, so combining a downloaded library takes a moment and no download. What will be
moved is written down first: a run that is cut off half way left songs that no record could
find, and those would have been downloaded again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

from src.combined import CombinedError, combinations, write
from src.dedupe import same_song
from src.folders import usable_folder
from src.layout import DOUBLES_DIR, combining_file, playlist_file
from src.naming import plan_for_file, safe_filename, title_counts
from src.playlist_file import drop_if_empty, write_combined, write_playlist
from src.reach import folder_is_there
from src.songfile import PARKED_PREFIX
from src.state import DONE, IGNORED, PlaylistState, RecordError, StateStore, folder_key
from src.tidy import beside, free_name, is_its
from src.utils import write_safely

LIMIT = 100
_lock = Lock()

Owner = tuple[str, str, str]        # service, playlist, song


# ── The list ────────────────────────────────────────────────────────────

def save(store: StateStore, name: str, was: str | None, playlists: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Combine these playlists, in this order, or change the combination that was called `was`.
    Moves nothing yet. Returns all of them, as they are now."""
    name = " ".join(name.split())
    if not name:
        raise CombinedError("Give it a name.")
    playlists = list(dict.fromkeys(playlists))
    if len(playlists) < 2:
        raise CombinedError("Choose at least two playlists.")
    with _lock:
        now = combinations(store.root)
        mine = next((c for c in now if c["name"] == was), None)
        others = [c for c in now if c is not mine]
        if was is not None and mine is None:
            raise CombinedError(f"“{was}” isn’t there any more. Reload the page.")
        if any(c["name"].casefold() == name.casefold() for c in others):
            raise CombinedError(f"There is already a combined playlist called “{name}”.")
        for c in others:
            for p in c["playlists"]:
                if (p["provider"], p["key"]) in playlists:
                    known = store.summary(p["provider"], p["key"]) or {}
                    raise CombinedError(f"“{known.get('name') or p['key']}” is part of “{c['name']}” already. "
                                        "A playlist can only be in one.")
        if len(others) >= LIMIT:
            raise CombinedError(f"{LIMIT} combined playlists is the most there can be.")
        folder = mine["folder"] if mine and mine["name"] == name else _folder_for(store, name, others, mine)
        write(store.root, [*others, {"name": name, "folder": folder,
                                     "playlists": [{"provider": p, "key": k} for p, k in playlists]}])
        return combinations(store.root)


def delete(store: StateStore, name: str) -> list[dict[str, Any]]:
    """Take a combination apart. Its songs go back to their own folders with the next settle."""
    with _lock:
        now = combinations(store.root)
        left = [c for c in now if c["name"] != name]
        if len(left) != len(now):
            write(store.root, left)
        return left


def _folder_for(store: StateStore, name: str, others: list[dict[str, Any]], mine: dict[str, Any] | None) -> str:
    """A folder nobody has. Two playlists called "Chill" are combined as "Chill" too, and one
    of them has that folder until its songs have moved."""
    taken = {folder_key(s["folder"]) for s in store.summaries()} | {folder_key(c["folder"]) for c in others}
    with suppress(OSError):
        taken |= {folder_key(n) for n in os.listdir(store.root)}
    if mine:
        taken.discard(folder_key(mine["folder"]))
    wanted = usable_folder(safe_filename(name) or "Playlists", store.root)
    candidate, n = wanted, 1
    while folder_key(candidate) in taken:
        candidate = f"{wanted} (combined{f' {n}' if n > 1 else ''})"
        n += 1
    return candidate


# ── Who gets which place ────────────────────────────────────────────────

@dataclass
class _Song:
    """One song of a combination, and everybody who has it."""
    of: list[tuple[PlaylistState, dict[str, Any]]]

    def shown(self) -> tuple[PlaylistState, dict[str, Any]]:
        """Whose file is in the combination: the first that is downloaded."""
        def has_file(one: tuple[PlaylistState, dict[str, Any]]) -> bool:
            path = one[0].file_path(one[1])
            return path is not None and path.is_file()
        there = [one for one in self.of if has_file(one)]
        return next((one for one in there if one[1].get("status") == DONE), (there or self.of)[0])


class _Known:
    """The songs so far, to find the one that another playlist has too."""

    def __init__(self) -> None:
        self._ids: dict[tuple[str, str], _Song] = {}
        self._by_length: dict[int, list[_Song]] = {}

    @staticmethod
    def _names(st: PlaylistState, t: dict[str, Any]) -> list[tuple[str, str]]:
        """What says for sure which recording it is."""
        names = [(st.provider, str(t["id"]))] if t.get("id") else []
        if t.get("spotify_id"):         # a copy of Spotify's (#50)
            names.append(("spotify", str(t["spotify_id"])))
        if video := re.search(r"[?&]v=([\w-]{11})", str((t.get("match") or {}).get("url") or "")):
            names.append(("youtube", video[1]))
        return names

    def add(self, song: _Song) -> None:
        for st, t in song.of:
            for name in self._names(st, t):
                self._ids.setdefault(name, song)
            self._by_length.setdefault(round((t.get("duration_ms") or 0) / 1000), []).append(song)

    def find(self, st: PlaylistState, t: dict[str, Any]) -> _Song | None:
        for name in self._names(st, t):
            if name in self._ids:
                return self._ids[name]
        length = round((t.get("duration_ms") or 0) / 1000)
        if not length:
            return None
        return next((song for seconds in (length, length - 1, length + 1, length - 2, length + 2)
                     for song in self._by_length.get(seconds, [])
                     if same_song(song.of[0][0].provider, song.of[0][1], st.provider, t)), None)


def songs_of(members: list[PlaylistState]) -> list[_Song]:
    """The combination's songs in order. One that is in two of the playlists is there once, at its
    first place. Twice in one playlist is how somebody made that playlist, so that stays."""
    songs: list[_Song] = []
    known = _Known()
    for st in members:
        new = []
        for t in st.ordered():
            if t.get("status") == IGNORED:
                continue
            if (song := known.find(st, t)) is not None:
                song.of.append((st, t))
            else:
                new.append(_Song([(st, t)]))
        for song in new:
            known.add(song)
        songs += new
    return songs


# ── Moving files ────────────────────────────────────────────────────────

@dataclass
class _Move:
    """One file, as paths under the downloads folder. `by`: where it waits while another
    one leaves the name it gets."""
    src: str
    dst: str
    by: str = ""
    owners: list[Owner] = field(default_factory=list)


def _keep(root: Path, moves: list[_Move], landing: bool) -> None:
    write_safely(combining_file(root), json.dumps(
        {"landing": landing, "moves": [asdict(m) for m in moves]}, ensure_ascii=False).encode("utf-8"))


def _rename(root: Path, src: str, dst: str) -> bool:
    """Never over another file, which only Windows would refuse by itself."""
    target = root / dst
    if target.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(root / src, target)
    return True


def _home(root: Path, m: _Move) -> str:
    """Back from under its hidden name, when its new one can't be had."""
    spot = free_name(root / m.src)
    os.rename(root / m.by, spot)
    return spot.relative_to(root).as_posix()


def _carry_out(root: Path, moves: list[_Move], warn: Callable[[str], None]) -> dict[str, str]:
    """Where each file is now, by where it was."""
    _keep(root, moves, landing=False)
    now = {m.src: m.src for m in moves}
    ready = []
    for m in moves:
        try:
            if m.by:
                os.rename(root / m.src, root / m.by)
                now[m.src] = m.by
            ready.append(m)
        except OSError as e:
            warn(f"⚠️ Couldn't move {Path(m.src).name}: {e}. The next run tries again")
    _keep(root, ready, landing=True)
    for m in sorted(ready, key=lambda m: bool(m.by)):       # first the ones that are in nobody's way
        try:
            if _rename(root, now[m.src], m.dst):
                now[m.src] = m.dst
                continue
            why = "another file has its name"
        except OSError as e:
            why = str(e)
        warn(f"⚠️ Couldn't move {Path(m.src).name}: {why}. The next run tries again")
        if m.by:
            with suppress(OSError):
                now[m.src] = m.dst = _home(root, m)
                m.by = ""
                _keep(root, ready, landing=True)        # or its new name is looked at for it
    return now


def _where(root: Path, m: _Move, landing: bool) -> str:
    """Where a run that was cut off left this file. Nobody else can be at `dst`: it was free, or
    the file there had to leave before this one came out from under its hidden name."""
    if m.by and (root / m.by).is_file():
        return m.by
    if m.by and not landing:
        return m.src
    return m.dst if (root / m.dst).is_file() else m.src


def _out_of_hiding(root: Path, m: _Move) -> str:
    try:
        return m.dst if _rename(root, m.by, m.dst) else _home(root, m)
    except OSError:
        return m.by             # open somewhere. It is on record under this name, and the next run moves it


class _Records:
    """The records to write to: this run's own copies, and the others read from the disk."""

    def __init__(self, store: StateStore) -> None:
        self.store = store
        self._open = {(st.provider, st.key): st for st in store.opened()}
        self.changed: set[tuple[str, str]] = set()

    def get(self, provider: str, key: str) -> PlaylistState | None:
        if (provider, key) not in self._open:
            st = self.store.load(provider, key)
            if st is None:
                return None
            self._open[provider, key] = st
        return self._open[provider, key]

    def note(self, st: PlaylistState, key: str, **fields: Any) -> None:
        t = st.track(key) or {}
        if any(t.get(k) != v for k, v in fields.items()):
            st.note(key, **fields)
            self.changed.add((st.provider, st.key))

    def moved(self, owners: Iterable[Owner], src: str, now: str) -> None:
        for provider, key, track in owners:
            st = self.get(provider, key)
            # Only where the record still names the old place: the one that was saved before a
            # crash can have this very name by right
            if st is not None and (st.track(track) or {}).get("file") == src:
                self.note(st, track, file=now)

    def save(self) -> None:
        for one in sorted(self.changed):
            self._open[one].save()
        self.changed.clear()


def _finish_what_was_cut_off(records: _Records, on_move: Callable[[Path, Path], None] | None) -> list[_Move]:
    root = records.store.root
    note = combining_file(root)
    if not note.is_file():
        return []
    try:
        kept = json.loads(note.read_text(encoding="utf-8"))
        landing = bool(kept["landing"])
        moves = [_Move(**{**m, "owners": [(str(p), str(k), str(t)) for p, k, t in m["owners"]]})
                 for m in kept["moves"]]
    except (ValueError, TypeError, KeyError):
        moves, landing = [], False          # it is written whole or not at all: not one of ours
    # All of them are found before any is moved: a file that is put in place now would be
    # taken for the one that had that name
    for m, now in [(m, _where(root, m, landing)) for m in moves]:
        if m.by and now == m.by:
            now = _out_of_hiding(root, m)
        if now != m.src and (root / now).is_file():
            records.moved(m.owners, m.src, now)
            if on_move:
                on_move(root / m.src, root / now)
    records.save()
    note.unlink(missing_ok=True)
    return moves


def _free(root: Path, wanted: Path, taken: set[str], leaving: set[str]) -> Path:
    def is_free(path: Path) -> bool:
        spelled = str(path).casefold()
        return spelled not in taken and (spelled in leaving or not path.exists())
    if is_free(wanted):
        return wanted
    return next(p for n in range(2, 10_000)
                if is_free(p := wanted.with_name(f"{wanted.stem} ({n}){wanted.suffix}")))


def _plan_moves(records: _Records, goes: list[tuple[PlaylistState, dict[str, Any], Path]]) -> list[_Move]:
    """Every file that isn't where it belongs. `goes`: each song with the folder it belongs in."""
    root = records.store.root
    owners: dict[str, list[Owner]] = {}         # also a playlist's second record, under another link
    for st in records.store.everyone():
        for t in st.ordered():
            if t.get("file"):
                owners.setdefault(str(t["file"]), []).append((st.provider, st.key, t["key"]))
    titles = {(st.provider, st.key): title_counts(st) for st, _, _ in goes}
    wants: dict[str, tuple[Path, Path]] = {}
    for st, t, folder in goes:
        path = st.file_path(t)
        if path is None or str(t["file"]) in wants or not path.is_file():
            continue
        hidden = path.name.startswith(PARKED_PREFIX)        # the name it should get was open in a player
        name = plan_for_file(st, t, titles[st.provider, st.key]).name if hidden or is_its(path, t) else None
        wants[str(t["file"])] = path, folder / (name or path.name)
    todo = {file: (path, target) for file, (path, target) in wants.items()
            if path != target and not (beside(path, target) and target.exists())}
    leaving = {str(path).casefold() for path, _ in todo.values()}
    taken: set[str] = set()
    moves = []
    for file, (path, target) in todo.items():
        dst = _free(root, target, taken, leaving)
        taken.add(str(dst).casefold())
        parked = ""
        if dst.exists():
            name = hashlib.sha1(file.encode("utf-8", "surrogatepass")).hexdigest()[:10]
            parked = path.with_name(f"{PARKED_PREFIX}c{name}{path.suffix}").relative_to(root).as_posix()
        moves.append(_Move(file, dst.relative_to(root).as_posix(), parked, owners.get(file, [])))
    return moves


# ── All of it ───────────────────────────────────────────────────────────

def settle(store: StateStore, logger: logging.Logger,
           on_move: Callable[[Path, Path], None] | None = None) -> list[PlaylistState]:
    """Put every song of a combination in its place, and those of one that was taken apart back.
    Returns the records of both, whose files can need other tags now. Not while anything else
    writes to them: call it with the lanes and the Finisher at rest."""
    root = store.root
    if not folder_is_there(root):
        return []                   # a drive that dropped out: every file would look gone (#307)
    records = _Records(store)
    cut_off = _finish_what_was_cut_off(records, on_move)
    wanted = combinations(root)
    marked = {(st.provider, st.key) for st in store.everyone() if st.combined}
    if not wanted and not marked and not cut_off:
        return []

    goes: list[tuple[PlaylistState, dict[str, Any], Path]] = []
    touched: dict[tuple[str, str], PlaylistState] = {}
    doubles: list[tuple[PlaylistState, str, PlaylistState, str]] = []
    together: list[tuple[dict[str, Any], list[tuple[PlaylistState, str]]]] = []
    for c in wanted:
        members = []
        its_playlists = [(p["provider"], p["key"]) for p in c["playlists"]]
        marked -= set(its_playlists)
        for one in its_playlists:
            st = records.get(*one)
            if st is not None:
                members.append(st)
            elif store.path_for(*one).is_file():
                # Without its songs, all the others would get new numbers
                logger.warning(f"⚠️ {c['name']} stays as it is for now: one of its playlists can't be read")
                break
        else:
            touched |= {(st.provider, st.key): st for st in members}
            artist = next((a for st in members if (a := st.data.get("album_artist"))), "")
            now = {"name": c["name"], "folder": c["folder"], **({"album_artist": artist} if artist else {})}
            for st in members:
                if st.combined != now:
                    st.note_combined(now)
                    records.changed.add((st.provider, st.key))
            in_it: list[tuple[PlaylistState, str]] = []
            together.append((c, in_it))
            for place, song in enumerate(songs_of(members), 1):
                shown, its = song.shown()
                in_it.append((shown, its["key"]))
                for st, t in song.of:
                    here = st is shown and t["key"] == its["key"]
                    if here or "place" in t:
                        records.note(st, t["key"], place=place if here else None)
                    if here:
                        records.note(st, t["key"], double=None)
                    else:
                        doubles.append((st, t["key"], shown, its["key"]))
                    goes.append((st, st.track(t["key"]) or t, root / (
                        c["folder"] if here else f"{DOUBLES_DIR}/{st.folder}")))

    for one in sorted(marked):              # taken apart, or taken out of one
        st = records.get(*one)
        if st is None:
            continue
        touched[one] = st
        st.note_combined(None)
        records.changed.add(one)
        for t in st.ordered():
            if "place" in t:
                records.note(st, t["key"], place=None)
            records.note(st, t["key"], double=None)
            goes.append((st, st.track(t["key"]) or t, root / st.folder))

    # A song's place comes before a double's own: one file can be both, for a playlist under two links
    goes.sort(key=lambda g: not (g[0].combined and g[1].get("place")))
    moves = _plan_moves(records, goes)
    if moves:
        now_at = _carry_out(root, moves, logger.warning)
        for m in moves:
            if (at := now_at[m.src]) != m.src:
                records.moved(m.owners, m.src, at)
                if on_move:
                    on_move(root / m.src, root / at)
    for st, key, shown, its_key in doubles:
        its = shown.track(its_key) or {}
        records.note(st, key, double={"provider": shown.provider, "id": its.get("id") or "",
                                      "file": its.get("file") or ""})
    records.save()

    for c, in_it in together:
        write_combined(root, c["folder"], c["name"],
                       [(st, song_now) for st, key in in_it if (song_now := st.track(key)) is not None], logger)
    for st in touched.values():
        if not st.combined:
            write_playlist(st, logger)
    for left in sorted({(root / m.src).parent for m in [*cut_off, *moves]}, key=lambda p: -len(p.parts)):
        _clear(root, left)
    combining_file(root).unlink(missing_ok=True)
    if moves:
        logger.info(f"🔗 Combined playlists: {len(moves)} song(s) moved to their place")
    return list(touched.values())


def _clear(root: Path, folder: Path) -> None:
    """A folder that every song has left, and its .m3u8. Anything else in there keeps it."""
    while folder != root and folder.is_relative_to(root):
        if folder.relative_to(root).parts[0] != DOUBLES_DIR:
            drop_if_empty(playlist_file(root, folder.relative_to(root).as_posix()))
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def settle_safely(store: StateStore, logger: logging.Logger,
                  on_move: Callable[[Path, Path], None] | None = None) -> list[PlaylistState]:
    """For a run, which goes on without it: the songs stay where they are until the next one."""
    try:
        with store.folder_lock:
            return settle(store, logger, on_move)
    except (CombinedError, OSError, RecordError) as e:
        logger.warning(f"⚠️ The combined playlists stay as they are for now: {e}")
        return []
