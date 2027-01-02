"""Making a playlist's folder match its record.

tidy_playlist renames files to what src/naming.py says they are called, moves
songs that left the source playlist into _removed/, and puts back any that return.
Nothing here deletes a song, but for replace_superseded: the old copy of one that
was downloaded again.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from src.layout import REMOVED_DIR
from src.naming import SEPARATOR, clean_title, known, plain_name, plain_text, plan_for, plan_for_file, title_counts
from src.songfile import COPYING, NUMBER_PREFIX, PARKED_PREFIX, is_song, temp_path, too_long
from src.state import DONE, PENDING, PlaylistState


@dataclass
class TidyReport:
    renamed: int = 0
    removed: int = 0       # songs that left the playlist, moved into _removed/
    restored: int = 0      # songs back in the playlist, moved out of _removed/
    swept: int = 0         # stray numbered files no track owns, into _removed/
    separated: int = 0     # files another playlist owns too, copied out of its folder
    out: list[str] = field(default_factory=list)       # the names of what was moved into _removed/

    def note(self) -> str:
        parts = []
        if self.renamed:
            parts.append(f"renamed {self.renamed}")
        if self.separated:
            parts.append(f"copied {self.separated} shared with another playlist")
        if self.removed or self.swept:
            parts.append(f"moved {self.removed + self.swept} no longer in the playlist to {REMOVED_DIR}/")
        if self.restored:
            parts.append(f"put back {self.restored} that returned")
        return ", ".join(parts)


def free_name(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(2, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"no free name for {path.name}")


def beside(path: Path, wanted: Path) -> bool:
    """Does this file have the name free_name gives when `wanted` is taken?"""
    return (path.parent == wanted.parent and path.suffix == wanted.suffix
            and re.fullmatch(re.escape(wanted.stem) + r" \(\d+\)", path.stem) is not None)


def _spelling(name: str) -> str:
    """What two names have in common that some disks take for one: capitals, and on a Mac
    also "é" as one letter or as an "e" and an accent."""
    return unicodedata.normalize("NFD", name).casefold()


def _respelled(path: Path, target: Path) -> bool:
    """Is `target` this same file, only with other capitals or accents? Windows says it exists
    then, and so do a Mac and a Windows folder in Docker, where resolve() can't tell. A song
    with accents was its own stray copy on a Mac, and went to _removed/."""
    if path.parent != target.parent or _spelling(path.name) != _spelling(target.name):
        return False
    try:
        return target.exists() and target.name not in os.listdir(target.parent)
    except OSError:
        return False


def _move(src: Path, dst: Path) -> Path:
    """Rename without ever replacing an existing file."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst = free_name(dst)
    os.rename(src, dst)        # unlike os.replace, refuses to overwrite on Windows
    return dst


def numbered_files(folder: Path) -> list[Path]:
    """Every "(0001) …" / "0001 …" song in a folder (not just one per number)."""
    try:
        return sorted(p for p in folder.iterdir()
                      if is_song(p) and not p.name.startswith(".")
                      and NUMBER_PREFIX.match(p.name))
    except OSError:
        return []


class _Name(NamedTuple):
    """A title or a file's name, ready to compare with many others."""
    norm: str                   # letters and digits only
    words: str                  # the same, with a space between words
    parts: frozenset[str]       # what is between the dashes: "Go - Artist" → go, artist


def _name(text: str) -> _Name:
    plain = plain_text(text)
    words = re.sub(r"[\W_]+", " ", plain).strip()
    return _Name(words.replace(" ", ""), words,
                 frozenset(re.sub(r"[\W_]+", "", part) for part in SEPARATOR.split(plain)))


# A name with fewer letters than this is inside half of all others: "Go" is in "Gold"
_SHORT = 5


def _within(name: _Name, other: _Name) -> bool:
    """Is this name in the other one? A short one only as words of its own."""
    if len(name.norm) >= _SHORT:
        return name.norm in other.norm
    return bool(name.norm) and (name.norm in other.parts or f" {name.words} " in f" {other.words} ")


class _Files:
    """Files by pieces of their names, so that a title is only compared with those it can fit.

    Every title with every file was fine for 460 songs. With 5,000 whose numbers had all
    moved by one it took 37 seconds, several times a run, while spotdl waited (#306).
    """

    def __init__(self, stems: dict[Path, _Name]) -> None:
        self.stems = stems
        self._with: dict[str, set[Path]] = {}           # five letters → the names they are in
        self._from: dict[str, set[Path]] = {}           # … the names that start with them
        self._short = {p for p, s in stems.items() if len(s.norm) < _SHORT}
        for path, stem in stems.items():
            for piece in _pieces(stem.norm):
                self._with.setdefault(piece, set()).add(path)
            if len(stem.norm) >= _SHORT:
                self._from.setdefault(stem.norm[:_SHORT], set()).add(path)

    def fitting(self, keys: tuple[_Name, _Name]) -> list[Path]:
        """Every file whose name fits this title, as _fits says."""
        want, clean = keys
        if len(want.norm) < _SHORT or 0 < len(clean.norm) < _SHORT:
            maybe = set(self.stems)                     # a word of its own, or no letters at all
        else:
            maybe = set(self._short)
            for name in (want, clean):                  # a name that has it has all its pieces
                maybe |= min((self._with.get(p, set()) for p in _pieces(name.norm)), key=len, default=set())
            for piece in _pieces(want.norm):            # or it has the name
                maybe |= self._from.get(piece, set())
        return [p for p in maybe if _fits(self.stems[p], keys)]


def _pieces(text: str) -> set[str]:
    return {text[i:i + _SHORT] for i in range(len(text) - _SHORT + 1)}


def _stem_key(path: Path) -> _Name:
    return _name(NUMBER_PREFIX.sub("", path.stem + " ", count=1))


def _title_keys(title: str) -> tuple[_Name, _Name]:
    title = known(title)
    return _name(title), _name(clean_title(title)[0] if title else "")


def _fits(stem: _Name, keys: tuple[_Name, _Name]) -> bool:
    # One song called "Go" used to fit nearly every file, so nothing that had
    # left the playlist was ever moved to _removed/ (#123).
    want, clean = keys
    if not want.norm:
        return True
    return _within(want, stem) or (len(stem.norm) >= 4 and _within(stem, want)) or _within(clean, stem)


def name_matches(path: Path, title: str) -> bool:
    """Could this file be this song, going by its name? An unknown title can't
    rule anything out. Works for every naming this app has used: "(0005) Clean
    Title", "005 Title - Artist" (spotdl), "0005 Uploader - Raw Title"."""
    return _fits(_stem_key(path), _title_keys(title))


def _names(t: dict[str, Any]) -> list[str]:
    """What a track's file can be called after: the source's title, the one somebody typed
    (#295), and the one typed before that, while the file couldn't be renamed."""
    return [str(t.get("title") or ""), *(str(t[k]) for k in ("my_title", "my_title_was") if t.get(k))]


def is_its(path: Path, t: dict[str, Any]) -> bool:
    return any(name_matches(path, name) for name in _names(t))


def to_its_name(path: Path, name: str) -> Path:
    """One file by itself renamed, never over another. Returns where it is now."""
    target = path.with_name(name)
    if path.name == name or beside(path, target):
        return path
    if _respelled(path, target):
        os.rename(path, target)
        return target
    return _move(path, target)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def match_files(folder: Path, tracks: list[dict[str, Any]], number_key: str = "index",
                exclude: set[Path] | None = None) -> dict[str, Path]:
    """Which numbered file in `folder` belongs to which track.

    By number when the file's name also fits the track's title; then, for
    tracks still without one, by title alone where exactly one unclaimed file
    fits. Earlier versions matched on the number only, which hands a file to
    whatever song has since moved into its position — harmless while names
    were left alone, but tidying would now retitle that file as the wrong song.
    """
    files = [p for p in numbered_files(folder) if not exclude or p not in exclude]
    # Once per file and per title, not once per pair: 500 songs in a new order
    # took 5 seconds, several times per run, while spotdl waited (#106).
    stems = {p: _stem_key(p) for p in files}
    titles = {str(t["key"]): [_title_keys(name) for name in _names(t)] for t in tracks}
    by_number: dict[int, list[Path]] = {}
    for p in files:
        m = NUMBER_PREFIX.match(p.name)
        if m:
            by_number.setdefault(int(m.group(1)), []).append(p)
    claimed: set[Path] = set()
    found: dict[str, Path] = {}
    left: _Files | None = None
    for t in tracks:
        n = t.get(number_key)
        if n is None:
            continue
        fits = [p for p in by_number.get(int(n), []) if p not in claimed
                and any(_fits(stems[p], k) for k in titles[str(t["key"])])]
        if fits:
            best = max(fits, key=_mtime)
            found[str(t["key"])] = best
            claimed.add(best)
    for t in tracks:
        key = str(t["key"])
        if key in found or t.get(number_key) is None or not plain_name(str(t.get("title") or "")):
            continue
        if left is None:
            left = _Files({p: stem for p, stem in stems.items() if p not in claimed})
        only = {p for k in titles[key] for p in left.fitting(k)} - claimed
        if len(only) == 1:
            found[key] = only.pop()
            claimed.add(found[key])
    return found


def _in_removed(path: Path, root: Path) -> bool:
    try:
        return path.resolve().relative_to(root.resolve()).parts[:1] == (REMOVED_DIR,)
    except ValueError:
        return False


def _copy(src: Path, dst: Path) -> Path:
    """Copy without ever replacing an existing file, or leaving half of one."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = temp_path(dst, COPYING)
    try:
        shutil.copy2(src, tmp)
        return _move(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _parked_stem(key: str) -> str:
    return PARKED_PREFIX + hashlib.sha1(key.encode()).hexdigest()[:10]


def _reclaim_parked(st: PlaylistState, folder: Path, foreign: set[Path], warn: Any) -> None:
    """Give files a run left behind in the middle of a swap back to their tracks.

    They sit under a hidden name that nothing else looks at: not the web page,
    not match_files, not the cleanup. The name says which track it is, and the
    usual renaming does the rest.
    """
    try:
        strays = [p for p in folder.iterdir() if p.name.startswith(PARKED_PREFIX) and is_song(p)]
    except OSError:
        return
    if not strays:
        return
    left = {_parked_stem(key): (key, r) for key, r in st.removed().items()}
    by_stem = left | {_parked_stem(t["key"]): (t["key"], t) for t in st.ordered()}
    for path in strays:
        key, t = by_stem.get(path.stem, ("", {}))
        if not key or path in foreign or st.file_path(t) == path:
            continue            # not ours, or on record already
        own = st.file_path(t)
        if own is not None and own.is_file():
            continue            # it has a file: the one fetched again since
        if st.track(key) is None:
            st.note_removed(key, file=path)
        else:
            if not t.get("file"):       # heal() took it for deleted (a reset keeps the name)
                st.mark(key, DONE, save=False)
            st.note(key, file=path)
        warn(f"⚠️ {t.get('title') or path.name} was left under a temporary name by a run that was cut off. "
             f"It gets its own name back")


def tidy_playlist(st: PlaylistState, *, since: float, shared_folder: bool = False,
                  on_move: Any = None, logger: logging.Logger | None = None,
                  foreign: set[Path] | None = None, came_from: str = "") -> TidyReport:
    """Make a playlist's folder match its record. Fast: renames only.

      - done tracks get their "(0001) Title.mp3" name (and follow the playlist
        when tracks move position);
      - songs that left the source playlist move to _removed/<folder>/, and
        come back if they're added again;
      - numbered songs no track owns — songs removed before this existed — join
        them, so the folder holds exactly the playlist. Skipped for a folder
        another playlist shares, and never touches a file written since
        `since` (this run's own downloads).

    In a shared folder no file this record doesn't own is ever moved: where one
    has the name a song of ours should get, ours gets a free name beside it.

    `foreign` are files other playlists own (src/folders.py): left alone, and
    copied rather than moved where this record points at one too. `came_from`
    is the folder this playlist shared until now; its files there move out.

    `on_move(old, new)` hears about every move (the duplicate index follows).
    """
    foreign = foreign or set()
    report = TidyReport()
    if not st.folder:
        return report
    root = st.root
    folder = root / st.folder
    removed_dir = root / REMOVED_DIR / Path(st.folder).name

    def moved(old: Path, new: Path) -> None:
        if on_move is not None:
            on_move(old, new)

    def warn(msg: str) -> None:
        if logger:
            logger.warning(msg)

    if too_long(folder):
        warn(f"⚠️ {st.folder}: this playlist's name is so long that Windows may refuse its songs' files. "
             f"A shorter path to the downloads folder (OUTPUT_DIR) makes room")
    _reclaim_parked(st, folder, foreign, warn)

    # Songs that left the playlist.
    for key, r in st.removed().items():
        path = st.file_path(r)
        if path is None or not path.is_file() or _in_removed(path, root) or path in foreign:
            continue
        try:
            name = path.name
            if name.startswith(PARKED_PREFIX):
                name = plan_for(st, r).name or f"Track{path.suffix}"
            new = _move(path, removed_dir / name)
        except OSError as e:
            warn(f"⚠️ Couldn't move {path.name} to {REMOVED_DIR}/: {e}")
            continue
        st.note_removed(key, file=new)
        moved(path, new)
        report.removed += 1
        report.out.append(name)

    number_key = "file_index" if st.provider == "spotify" else "index"
    tracks = st.ordered()

    # Done tracks whose file went missing from the record: a rename recorded
    # just before a crash, or a SoundCloud track an old archive vouched for
    # without saying which file it was. Claimed back by number and title.
    owned = {p for t in tracks if (p := st.file_path(t)) is not None}
    orphans = [t for t in tracks if t.get("status") == DONE
               and not ((p := st.file_path(t)) is not None and p.is_file())]
    for place in (folder, root / came_from if came_from else None):
        if not orphans or place is None:
            break
        for key, path in match_files(place, orphans, number_key, exclude=owned | foreign).items():
            st.note(key, file=path)
        tracks = st.ordered()
        orphans = [t for t in tracks if t["key"] in {o["key"] for o in orphans}
                   and not ((p := st.file_path(t)) is not None and p.is_file())]

    # Tracks this record pairs with another playlist's file, from when the two
    # shared a folder. A done one gets its own copy below. One that is to be
    # downloaded, or is really some other song, lets go of it: replacing "its"
    # old copy would delete the other playlist's.
    for t in tracks:
        path = st.file_path(t)
        if path is None or path not in foreign:
            continue
        done = t.get("status") == DONE
        if done and is_its(path, t):
            continue
        st.note(t["key"], file="")
        if done:
            st.mark(t["key"], PENDING, save=False)
    tracks = st.ordered()

    # Done tracks: the right name, in the right folder.
    moves: list[tuple[str, Path, Path]] = []
    titles = title_counts(st)
    try:
        spelled = set(os.listdir(folder))
    except OSError:
        spelled = set()
    combined = bool(st.combined)
    for t in tracks:
        if t.get("status") != DONE or combined and (t.get("place") or t.get("double")):
            continue            # in the folder of a combination, which src/combining.py sees to
        path = st.file_path(t)
        if path is None or not path.is_file():
            continue
        plan = plan_for_file(st, t, titles)
        if path.name == plan.name and path.name in spelled and str(path.parent) == str(folder):
            continue            # nearly every song. Asking Windows for its real path took 13 s for 5,000 (#306)
        returning = _in_removed(path, root)
        if plan.name:
            target = folder / plan.name
        elif returning or (came_from and path.parent == root / came_from):
            target = folder / path.name
        else:
            continue
        if path.resolve() == target.resolve() and (
                path.resolve().name == target.name or path in foreign or path.is_symlink()):
            continue            # resolve() has the name as it is on the disk, capitals and all
        parked_before = path.name.startswith(PARKED_PREFIX)     # by a run that ended mid-swap
        if not returning and not parked_before and not is_its(path, t):
            # The record pairs this track with a file named after some other
            # song. Retitling it would only make the mix-up permanent.
            if logger:
                logger.debug(f"Not renaming {path.name}: it doesn't look like {t.get('title')!r}")
            continue
        moves.append((t["key"], path, target))

    # A move into a name that another move is about to vacate (tracks that
    # swapped places) parks first under a name nothing else uses, and lands
    # after the others have moved out of its way. So does a song that only gets
    # other capitals: its new name is taken, by itself (#124).
    sources = {src.resolve() for _, src, _ in moves if src not in foreign} if any(
        dst.exists() for _, _, dst in moves) else set()
    direct: list[tuple[str, Path, Path]] = []
    parked: list[tuple[str, Path, Path]] = []
    homes: dict[str, Path] = {}         # what a parked file was called
    for key, src, dst in moves:
        if src not in foreign and dst.exists() and (dst.resolve() in sources or _respelled(src, dst)):
            try:
                spot = _move(src, src.with_name(f"{_parked_stem(key)}{src.suffix}"))
            except OSError as e:
                warn(f"⚠️ Couldn't rename {src.name}: {e}")
                continue
            st.note(key, file=spot)
            homes[key] = src
            parked.append((key, spot, dst))
        else:
            direct.append((key, src, dst))
    if parked:
        st.save()       # or a crash right here leaves the record naming files that aren't there

    def go_home(key: str, spot: Path) -> None:
        """The name it should get can't be had: never leave it under a hidden one (#121)."""
        if key not in homes:
            return
        try:
            st.note(key, file=_move(spot, homes[key]))
        except OSError as e:
            warn(f"⚠️ Couldn't rename {spot.name} back to {homes[key].name}: {e}. The next run tries again")

    for key, src, dst in direct + parked:
        if dst.exists() and dst.resolve() != src.resolve():
            if st.owner_of(dst) is not None:
                go_home(key, src)
                continue           # another track's file: leave both alone
            if shared_folder or dst in foreign:
                # It can be the other playlist's song. Moving it to _removed/
                # made that one download it again, every run (#122). Ours goes
                # beside it, as "(0003) Song (2)", and stays there.
                if src not in foreign and beside(src, dst):
                    continue
            else:
                try:               # a stray copy: out of the way, not deleted
                    stray = _move(dst, removed_dir / dst.name)
                    moved(dst, stray)
                    report.swept += 1
                    report.out.append(dst.name)
                except OSError as e:
                    warn(f"⚠️ Couldn't move {dst.name} out of the way: {e}")
                    go_home(key, src)
                    continue
        try:
            new = _copy(src, dst) if src in foreign else _move(src, dst)
        except OSError as e:
            warn(f"⚠️ Couldn't rename {homes.get(key, src).name}: {e}")
            go_home(key, src)
            continue
        if src in foreign:
            st.note(key, file=new, tagged=None)     # it carries the other playlist's tags
            report.separated += 1
            continue
        st.note(key, file=new)
        moved(src, new)
        if _in_removed(src, root):
            report.restored += 1
        else:
            report.renamed += 1

    # Numbered files that aren't any track's, and don't even look like one:
    # songs that left the playlist before _removed/ existed.
    if not shared_folder and not st.is_new:
        owned = {p for t in st.ordered() if (p := st.file_path(t)) is not None}
        loose = [path for path in numbered_files(folder) if not (
            path in owned or path in foreign or _mtime(path) >= since or _mtime(path) == 0.0)]
        ours = _Files({path: _stem_key(path) for path in loose})
        fits = {p for t in tracks if loose for name in _names(t) if plain_name(name)
                for p in ours.fitting(_title_keys(name))}
        for path in loose:
            if path in fits:
                continue
            try:
                new = _move(path, removed_dir / path.name)
            except OSError as e:
                warn(f"⚠️ Couldn't move {path.name} to {REMOVED_DIR}/: {e}")
                continue
            moved(path, new)
            report.swept += 1
            report.out.append(path.name)
    if parked or report.renamed or report.removed or report.restored or report.swept or report.separated:
        st.save()
    return report


def replace_superseded(st: PlaylistState, key: str, new: Path) -> None:
    """After a re-download landed under a new name, delete the old copy it
    replaces — unless some other track has since claimed that file."""
    t = st.track(key)
    old = st.file_path(t) if t else None
    if old is None or not old.is_file():
        return
    try:
        # A Mac has two paths for one file that only differ in capitals or accents:
        # by those, the song that was just downloaded is its own old copy
        if old.resolve() == new.resolve() or old.samefile(new):
            return
    except OSError:
        return
    owner = st.owner_of(old)
    if owner is not None and owner != key:
        return
    try:
        old.unlink()
    except OSError:
        pass
