"""Per-playlist progress records: which tracks are done and which are still to do.

One small JSON file per playlist under downloads/.state/<provider>/. Every
downloader consults it before fetching anything and updates it as each track
finishes, so a run that dies halfway — a rate limit, a crash, Cancel — leaves an
exact record of what is left, and the next run starts from there without
spending a single request on what it already has.

Before this, only SoundCloud had anything like it (yt-dlp download archives of
track ids under .archive/). YouTube and Spotify kept nothing between runs, and
nothing anywhere could say "45 tracks still to go".
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from src.layout import ARCHIVE_DIR, STATE_DIR
from src.models import NO_REASON, PROVIDERS
from src.reach import folder_is_there
from src.utils import write_safely

PENDING = "pending"
DONE = "done"
FAILED = "failed"
# Gone from the source (404, private, geo-blocked, a Spotify local file). Not
# retried on later runs — every retry would cost a request for nothing — until
# the playlist is reset.
UNAVAILABLE = "unavailable"
# The person said not to bother (#40): a song that fails every time drowns out the new
# failures. Not counted anywhere, and only the playlist's page takes it back.
IGNORED = "ignored"
# Nothing left to do: a run neither downloads these nor touches their files.
# Whatever decides what to skip, set aside or record has to agree on this.
SETTLED = (DONE, UNAVAILABLE, IGNORED)
STATUSES = (PENDING, DONE, FAILED, UNAVAILABLE, IGNORED)

_VERSION = 1
# Seconds between two saves of one record while its tracks come in one after another.
# Every track used to write the whole record: 15 ms with 1,000 songs, with the lock
# held, and four times that for a playlist twice as long (#76).
SAVE_EVERY = 1.0
_KEEP_DAMAGED = 3       # damaged records kept per playlist
_LOG = logging.getLogger("multi_mp3")


_APPLE_ID = re.compile(r"/(playlist|album|song)/(?:[^/]+/)?([\w.-]+)/?$")


def playlist_key(provider: str, link: str) -> str:
    """Stable file-name-safe key for one playlist link.

    Keyed on the part of the URL that names the playlist, so share-link noise
    (?si=, utm_*) and SoundCloud's ?secret_token= don't strand a playlist with
    a second record. For SoundCloud this is byte-for-byte the scheme the old
    .archive/ files used, which is what lets those be imported.
    """
    parsed = urlparse(link)
    if provider == "youtube":
        # watch?v=…&list=… URLs all have the path "watch"; the list id is the
        # only thing that tells two playlists apart.
        query = parse_qs(parsed.query)
        if query.get("list"):
            basis = f"list/{query['list'][0]}"
        elif query.get("v"):
            basis = f"video/{query['v'][0]}"
        else:
            basis = parsed.path.strip("/")
    elif provider == "soundcloud":
        basis = parsed.path.strip("/").lower()
    elif provider == "applemusic" and (found := _APPLE_ID.search(parsed.path)):
        # Its name is in there too, and changes with the playlist's; the country is
        # that of whoever shared it. ?i= is one song of the album.
        basis = "/".join([*found.groups(), *parse_qs(parsed.query).get("i", [])[:1]])
    else:
        # Spotify ids are case-sensitive base62, so no lower-casing here.
        basis = parsed.path.strip("/")
    slug = re.sub(r"[^a-z0-9]+", "-", basis.lower()).strip("-") or "playlist"
    digest = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:8]
    return f"{slug[:60]}-{digest}"


def read_legacy_archive(path: Path) -> set[str]:
    """Track ids from a yt-dlp download archive ("soundcloud 123456" lines)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    ids = set()
    for line in lines:
        parts = line.split()
        if len(parts) >= 2:
            ids.add(parts[-1])
    return ids


class RecordError(Exception):
    """A progress record that can't be used as it is, and mustn't be written over."""


class RecordSaveError(RecordError):
    """A record that couldn't be written: what happens from here on is forgotten."""


class UnreachableError(RecordSaveError):
    """The folder with the songs is gone for now: a network drive that dropped out."""


def folder_key(folder: str) -> str:
    """Two folder names with one key can be one folder on disk: to Windows, "Gym",
    "gym" and "Gym " often are."""
    return folder.rstrip(" .").casefold()


def _backup_of(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def _parse_record(path: Path) -> dict[str, Any] | None:
    """What a record file holds, or None if it is damaged."""
    for attempt in range(5):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            break
        except ValueError:
            return None
        except OSError as e:
            # Not damaged, only out of reach: starting a new record now would
            # overwrite a good one.
            if attempt == 4:
                raise RecordError(f"can't read the progress record {path.name}: {e}") from e
            time.sleep(0.05 * (attempt + 1))
    if not isinstance(data, dict) or not isinstance(data.get("tracks"), dict):
        return None
    version = data.get("version", _VERSION)
    if isinstance(version, int) and version > _VERSION:
        raise RecordError(f"the progress record {path.name} was made by a newer Multi-MP3. Update this copy to use it")
    return data


def _read_record(path: Path, logger: logging.Logger) -> dict[str, Any] | None:
    """The record at `path`, or None if there isn't one.

    A damaged one used to be replaced without a word, and with it went what the
    files on disk can't tell: which songs are gone for good, which came from
    YouTube, what a reset asked for (#68). Now it is kept under another name,
    and the copy from before its last save takes its place.
    """
    if not path.is_file():
        return None
    data = _parse_record(path)
    if data is not None:
        return data
    aside = path.with_name(f"{path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    with suppress(OSError):
        path.replace(aside)
        for old in sorted(path.parent.glob(f"{path.name}.corrupt-*"))[:-_KEEP_DAMAGED]:
            old.unlink(missing_ok=True)
    backup = _backup_of(path)
    data = _parse_record(backup) if backup.is_file() else None
    if data is None:
        logger.warning(f"⚠️ The progress record {path.name} is damaged and has no good copy. "
                       f"Starting a new one from the files on disk; the old one is kept as {aside.name}")
        return None
    with suppress(OSError):         # the next save writes it anyway
        write_safely(path, backup.read_bytes())
    logger.warning(f"⚠️ The progress record {path.name} was damaged, so the copy from just before its last "
                   f"save is used. The damaged one is kept as {aside.name}")
    return data


def _by_occurrence(old: dict[str, dict[str, Any]], keys: list[str]) -> dict[str, dict[str, Any]]:
    """The record's tracks, with a key from before key_for ("<id>#37", for place 37)
    changed into the one that the same song has now."""
    left = {k for k in old if "#" in k} - set(keys)
    renamed: dict[str, str] = {}
    for key in keys:
        track_id, mark, _ = key.rpartition("#")
        if not mark or key in old:
            continue
        places = sorted((int(k[len(track_id) + 1:]), k) for k in left
                        if k.startswith(f"{track_id}#") and k[len(track_id) + 1:].isdigit())
        if places:
            left.discard(places[0][1])
            renamed[places[0][1]] = key
    return {renamed.get(k, k): t for k, t in old.items()} if renamed else old


def key_for(track_id: str, seen: set[str]) -> str:
    """A track's key: its id, and "<id>#2" for the second time it is in the playlist.
    That number was the place in the playlist, so moving a song that is in there
    twice made it a new one: downloaded again, and its file off to _removed/ (#73)."""
    key, n = track_id, 1
    while key in seen:
        n += 1
        key = f"{track_id}#{n}"
    seen.add(key)
    return key


class PlaylistState:
    """The record for one playlist. Thread-safe; every mutation is saved."""

    def __init__(self, path: Path, root: Path, provider: str, key: str, url: str = "",
                 logger: logging.Logger = _LOG) -> None:
        self.path = path
        self.root = root
        self._lock = threading.RLock()
        self._writing = threading.Lock()        # taken before _lock, never while holding it
        self._saved_at = float("-inf")
        self._later: threading.Timer | None = None
        now = time.time()
        self.data: dict[str, Any] = {
            "version": _VERSION, "provider": provider, "key": key, "url": url,
            "name": "", "folder": "", "total": 0, "reset_at": None,
            "created_at": now, "updated_at": now, "tracks": {},
        }
        # True until a record has been read from disk. A playlist seen for the
        # first time is seeded from whatever is already downloaded; a reset one
        # deliberately is not (see reset()).
        self.is_new = True
        self._had: set[str] | None = None       # what was downloaded when this run read the playlist
        self.left: list[dict[str, Any]] = []    # the songs that had a file and left the playlist in this run
        loaded = _read_record(path, logger)
        if loaded is not None:
            self.data.update(loaded)
            self.is_new = False
        if url:
            self.data["url"] = url

    # ── Read ────────────────────────────────────────────────────────────

    @property
    def provider(self) -> str:
        return str(self.data.get("provider", ""))

    @property
    def key(self) -> str:
        return str(self.data.get("key", ""))

    @property
    def folder(self) -> str:
        return str(self.data.get("folder", ""))

    def track(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            t = self.data["tracks"].get(key)
            return dict(t, key=key) if t else None

    def ordered(self) -> list[dict[str, Any]]:
        """Tracks in playlist order, each with its key included."""
        with self._lock:
            items = [dict(t, key=k) for k, t in self.data["tracks"].items()]
        return sorted(items, key=lambda t: t.get("index") or 0)

    def file_path(self, track: dict[str, Any]) -> Path | None:
        rel = track.get("file") or ""
        return self.root / rel if rel else None

    def owner_of(self, path: Path) -> str | None:
        """The track whose file this is, if any."""
        rel = self._rel(path)
        with self._lock:
            for k, t in self.data["tracks"].items():
                if t.get("file") == rel:
                    return str(k)
        return None

    def new_songs(self) -> list[dict[str, Any]]:
        """The songs this run added, in playlist order. None before heal() has looked at the files."""
        if self._had is None:
            return []
        return [t for t in self.ordered() if t.get("status") == DONE and t["key"] not in self._had]

    def removed(self) -> dict[str, dict[str, Any]]:
        """Tracks that left the source playlist, with where their file went."""
        with self._lock:
            return {k: dict(t) for k, t in (self.data.get("removed") or {}).items()}

    def summary(self) -> dict[str, Any]:
        with self._lock:
            counts = {s: 0 for s in STATUSES}
            doubted = 0
            for t in self.data["tracks"].values():
                status = t.get("status", PENDING)
                counts[status if status in counts else PENDING] += 1
                doubted += status == DONE and bool(((t.get("match") or {}).get("heard") or {}).get("as"))
            total = len(self.data["tracks"]) - counts[IGNORED]
            return {
                "provider": self.provider, "key": self.key,
                "url": self.data.get("url", ""), "name": self.data.get("name", ""),
                "folder": self.folder, "total": total,
                "done": counts[DONE], "failed": counts[FAILED],
                "unavailable": counts[UNAVAILABLE], "pending": counts[PENDING], "ignored": counts[IGNORED],
                # "left" is what a re-run would actually try to fetch.
                "left": counts[PENDING] + counts[FAILED],
                "doubted": doubted,         # may be another song (src/acoustid.py)
                "removed": len(self.data.get("removed") or {}),
                "updated_at": self.data.get("updated_at"),
                # When its newest song came in. Every run changes the one above, and a
                # song that fails again each night is no change either (#290).
                "changed_at": max((t.get("updated_at") or 0 for t in self.data["tracks"].values()
                                   if t.get("status") == DONE), default=0),
                "reset_at": self.data.get("reset_at"),
                "gone_at": self.gone_at,
                "combined": self.combined.get("folder") or "",      # where its songs are, when not in its own
            }

    @property
    def gone_at(self) -> float | None:
        """When the playlist turned out to be deleted or private at the source.
        Runs then skip it instead of failing on it for good (#38)."""
        return self.data.get("gone_at")

    @property
    def cover(self) -> str:
        """Which picture .icons/ has for the playlist, or "" if nobody wrote it down."""
        return str(self.data.get("cover") or "")

    @property
    def combined(self) -> dict[str, Any]:
        """The combination whose folder its songs are in: name, folder, album_artist (src/combining.py)."""
        return dict(self.data.get("combined") or {})

    def note_combined(self, now: dict[str, Any] | None) -> None:
        """The caller saves."""
        with self._lock:
            if now:
                self.data["combined"] = now
            else:
                self.data.pop("combined", None)

    def note_cover(self, picture: str) -> None:
        with self._lock:
            self.data["cover"] = picture
            self.save()

    def look_again(self) -> None:
        """Let the next run ask the source, even if the playlist was gone."""
        with self._lock:
            self.data.pop("gone_at", None)

    # ── Write ───────────────────────────────────────────────────────────

    def update_meta(self, **fields: Any) -> None:
        with self._lock:
            for k, v in fields.items():
                if v not in (None, ""):
                    self.data[k] = v
            self.data["updated_at"] = time.time()

    def sync_tracks(self, entries: Iterable[dict[str, Any]]) -> list[str]:
        """Make the record match the playlist as it is now. Returns the keys
        of tracks that left it.

        Status carries over for tracks still in the playlist. A track that left
        moves to the record's "removed" list along with its file (which the tidy
        step moves into _removed/), and comes straight back — file and all, no
        download — if it's added again. Titles only ever improve: a resolve
        that comes back without them (SoundCloud stubs) keeps the ones a
        previous run learned.
        """
        entries = list(entries)
        with self._lock:
            old = self.data["tracks"]
            if not entries and old:
                # A playlist doesn't empty itself between runs nearly as often
                # as a resolve comes back blank; don't move a whole folder for it.
                return []
            removed: dict[str, dict[str, Any]] = self.data.setdefault("removed", {})
            fresh: dict[str, dict[str, Any]] = {}
            old = _by_occurrence(old, [str(e["key"]) for e in entries])
            for e in entries:
                key = str(e["key"])
                t = dict(old.get(key) or removed.pop(key, None) or {
                    "status": PENDING, "file": "", "error": "", "attempts": 0,
                    "title": "", "artists": [], "updated_at": None,
                })
                t.pop("removed_at", None)
                t["index"] = e.get("index")
                if e.get("id"):
                    t["id"] = str(e["id"])
                if e.get("title"):
                    t["title"] = e["title"]
                if e.get("artists"):
                    t["artists"] = list(e["artists"])
                if e.get("local"):
                    t["local"] = True
                # Provider extras: the source URL (Spotify's skip list is by
                # URL), the expected length (spots files cut off mid-write),
                # the number in the filename when it isn't the playlist
                # position (albums use the album track number), whether the
                # song swears (a recovered one mustn't be the clean cut), and
                # what else Spotify says that names the recording. And where its
                # cover is ("": asked, it has none), for a file from elsewhere (#396).
                for extra in ("url", "duration_ms", "file_index", "explicit", "disc", "isrc", "year", "cover_url"):
                    if e.get(extra) is not None:
                        t[extra] = e[extra]
                fresh[key] = t
            self.data.pop("gone_at", None)      # it's there (again)
            now = time.time()
            gone = [k for k in old if k not in fresh]
            for k in gone:
                # Only tracks with something on disk are worth remembering.
                if old[k].get("file"):
                    removed[k] = dict(old[k], removed_at=now)
            self.left += [dict(old[k]) for k in gone if old[k].get("file")]
            self.data["tracks"] = fresh
            self.data["total"] = len(fresh)
            self.data["updated_at"] = now
            return gone

    def mark(self, key: str, status: str, *, file: Path | str | None = None,
             error: str | None = None, title: str | None = None, save: bool = True,
             **extra: Any) -> None:
        """Set a track's status. `extra` fields (e.g. tagged=, gain=) are
        stored alongside, for a file that was finished before being recorded."""
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        with self._lock:
            t = self.data["tracks"].get(key)
            if t is None:
                return
            t["status"] = status
            if status == DONE:
                t["error"] = ""
                t.pop("refresh", None)
                if file:
                    t["file"] = self._rel(file)
                    # A new file: its tags and volume haven't been seen to yet,
                    # and it came from the source unless `match=` says YouTube.
                    t.pop("tagged", None)
                    t.pop("gain", None)
                    t.pop("target", None)
                    t.pop("lyrics", None)
                    t.pop("cover", None)
                    t.pop("spotify_id", None)
                    t.pop("match", None)
                    t.pop("close", None)
            elif status == FAILED:
                t["attempts"] = int(t.get("attempts") or 0) + 1
                t["error"] = (error or NO_REASON)[:300]
            elif status == UNAVAILABLE:
                t["error"] = (error or "Not available")[:300]
            elif status == PENDING and error is not None:
                t["error"] = error[:300]
            if title:
                t["title"] = title
            # After the pops above: these are the new file's own values.
            t.update(extra)
            now = time.time()
            t["updated_at"] = now
            self.data["updated_at"] = now
        if save:
            self._save_soon()

    def note(self, key: str, **fields: Any) -> None:
        """Set bookkeeping fields on a track (no status change). The caller saves.

        `file=` re-points the track at a renamed or moved file.
        """
        self._note(self.data["tracks"], key, fields)

    def note_removed(self, key: str, **fields: Any) -> None:
        """The same, for a track that left the playlist."""
        self._note(self.data.get("removed") or {}, key, fields)

    def forget_removed(self, keys: Iterable[str]) -> None:
        """Their files were deleted from _removed/. The caller saves."""
        with self._lock:
            for key in keys:
                (self.data.get("removed") or {}).pop(key, None)

    def _note(self, tracks: dict[str, dict[str, Any]], key: str, fields: dict[str, Any]) -> None:
        with self._lock:
            t = tracks.get(key)
            if t is not None:
                t.update({k: self._rel(v) if k == "file" and v else v for k, v in fields.items()})

    def heal(self) -> int:
        """Send done tracks whose file has since been deleted back to pending.

        Replaces the old advice to delete an .archive/ file by hand: deleting
        the file is now enough to have it fetched again. The caller saves.

        A run calls this once it has read the playlist, before it fetches anything.
        So what is downloaded here is what it had, and the rest is new (#195). A
        playlist under two links comes by twice: the first time counts.
        """
        healed = 0
        with self._lock:
            done = [t for t in self.data["tracks"].values() if t.get("status") == DONE]
            missing = [t for t in done if not self._has_file(t)]
            if missing:
                # Every file of a network drive that drops out looks deleted: the whole playlist
                # would be fetched again (#307). So the drive has to be there, before and after.
                self._must_be_there()
                missing = [t for t in missing if not self._has_file(t)]
                self._must_be_there()
            for t in missing:
                t["status"] = PENDING
                t["file"] = ""
                healed += 1
            if self._had is None:
                self._had = {k for k, t in self.data["tracks"].items() if t.get("status") == DONE}
        return healed

    def _has_file(self, t: dict[str, Any]) -> bool:
        path = self.file_path(t)
        try:
            return path is None or path.exists()
        except OSError:         # before Python 3.14 some of what a lost drive says gets through
            return False

    def _must_be_there(self) -> None:
        """Raises UnreachableError when our own record can't be seen either."""
        with suppress(OSError):
            if folder_is_there(self.root) and (self.is_new or self.path.is_file()):
                return
        raise UnreachableError(f"couldn't reach the folder with your songs ({self.root})")

    def reset(self) -> None:
        """Forget every track's progress so the next run re-downloads it all.

        The record itself is kept (with reset_at stamped) rather than deleted:
        a missing record means "first sight" and would be re-seeded from the
        MP3s on disk, quietly undoing the reset. Existing files stay where they
        are and are overwritten track by track as the re-download succeeds —
        which is why each track still remembers its old file: a replacement
        under a new name can then take the old copy's place instead of
        leaving it behind as a duplicate.

        `refresh` marks each track until it is downloaded again: a reset used
        to be answered by copying the song in from another playlist that had
        it, so a song that lives in two playlists was never refreshed.
        """
        with self._lock:
            self.data.pop("gone_at", None)
            for t in self.data["tracks"].values():
                if t.get("status") != IGNORED:
                    t.update(status=PENDING, error="", attempts=0, updated_at=None, refresh=True)
            now = time.time()
            self.data["reset_at"] = now
            self.data["updated_at"] = now
        self.save()

    def _save_soon(self) -> None:
        """Save now, or when the last save was moments ago, once that is SAVE_EVERY
        seconds past. A run that is killed loses that second at most: its songs are
        on the disk, and the next run finds them there or downloads them again."""
        with self._lock:
            wait = self._saved_at + SAVE_EVERY - time.monotonic()
            if wait > 0:
                if self._later is None:
                    # Not a daemon: a program that ends waits for it
                    self._later = threading.Timer(wait, self._save_later)
                    self._later.start()
                return
        self.save()

    def _save_later(self) -> None:
        try:
            self.save()
        except RecordSaveError as e:
            # There is nobody to tell in this thread. The next track's save is due at
            # once, and that one reports it.
            _LOG.debug(f"Saving later failed: {e}")

    def save(self) -> None:
        with self._writing:
            with self._lock:
                if self._later is not None:
                    self._later.cancel()
                    self._later = None
                data = json.dumps(self.data, ensure_ascii=False).encode("utf-8")
            # Written without the lock: other workers can go on meanwhile
            self._keep_backup()
            try:
                write_safely(self.path, data)
            except OSError as e:
                # Not only "is the folder there": another worker can have made an empty one in
                # its place since, and this said that the disk was full
                self._must_be_there()
                raise RecordSaveError(f"couldn't save the progress of {self.data.get('name') or self.key}: {e}") from e
            self.is_new = False
            self._saved_at = time.monotonic()

    def _keep_backup(self) -> None:
        """The record as it is now, for _read_record. A second name for the same
        file costs nothing: the save puts a new file in the first name's place."""
        if not self.path.is_file():
            return
        backup = _backup_of(self.path)
        try:
            backup.unlink(missing_ok=True)
            os.link(self.path, backup)
        except OSError:                     # exFAT and some mounts have no links
            with suppress(OSError):
                shutil.copyfile(self.path, backup)

    def _rel(self, file: Path | str) -> str:
        p = Path(file)
        try:
            return p.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return p.as_posix()


# Each record's summary, and what its file was when it was read. The Links tab asks
# for one per link at every click on a switch, and each used to parse every track
# of every playlist: 200 ms with 60 playlists of 200 songs (#161). A save puts a
# new file in the old one's place, so the file number changes with every one.
_summaries: dict[Path, tuple[tuple[int, int, int], dict[str, Any]]] = {}


def _file_id(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


class StateStore:
    """All playlist records under one output directory."""

    def __init__(self, output_dir: Path, logger: logging.Logger = _LOG) -> None:
        self.logger = logger
        self.root = output_dir.resolve()
        self.dir = self.root / STATE_DIR
        self._open: dict[tuple[str, str], PlaylistState] = {}
        # Records nobody here opened, as everyone() read them, and what their file was then.
        self._others: dict[Path, tuple[tuple[int, int, int], PlaylistState | None]] = {}
        self._lock = threading.Lock()
        # Which folder each playlist was given in this run (src/folders.py).
        self.claims: dict[tuple[str, str], str] = {}
        self.folder_lock = threading.RLock()

    def path_for(self, provider: str, key: str) -> Path:
        return self.dir / provider / f"{key}.json"

    def legacy_archive(self, key: str) -> Path:
        """Where the pre-records SoundCloud archive for this key lived."""
        return self.root / ARCHIVE_DIR / f"{key}.txt"

    def open(self, provider: str, link: str) -> PlaylistState:
        """The record for a link, shared by everything in this run that asks."""
        key = playlist_key(provider, link)
        with self._lock:
            st = self._open.get((provider, key))
            if st is None:
                st = PlaylistState(self.path_for(provider, key), self.root, provider, key, link, self.logger)
                self._open[(provider, key)] = st
            return st

    def opened(self) -> list[PlaylistState]:
        """Records touched by this store instance (i.e. this run)."""
        with self._lock:
            return list(self._open.values())

    def load(self, provider: str, key: str) -> PlaylistState | None:
        if not re.fullmatch(r"[a-z0-9-]+", key) or provider not in PROVIDERS:
            return None
        path = self.path_for(provider, key)
        if not path.is_file():
            return None
        return self._saved(path, provider, key)

    def _saved(self, path: Path, provider: str, key: str) -> PlaylistState | None:
        try:
            return PlaylistState(path, self.root, provider, key, logger=self.logger)
        except RecordError as e:
            self.logger.warning(f"⚠️ Left out of the library for now: {e}")
            return None

    def _files(self) -> list[Path]:
        return sorted(self.dir.glob("*/*.json")) if self.dir.is_dir() else []

    def all(self) -> list[PlaylistState]:
        states = (self._saved(path, path.parent.name, path.stem) for path in self._files())
        return [st for st in states if st is not None and not st.is_new]

    def summary(self, provider: str, key: str) -> dict[str, Any] | None:
        """load(…).summary(), without reading a record that hasn't changed since the last time."""
        path = self.path_for(provider, key)
        try:
            # Before reading: a save in between then only means reading it once more.
            seen = _file_id(path)
        except OSError:
            _summaries.pop(path, None)
            return None
        known = _summaries.get(path)
        if known is None or known[0] != seen:
            st = self._saved(path, provider, key)
            if st is None or st.is_new:
                return None
            known = _summaries[path] = (seen, st.summary())
        return dict(known[1])       # the callers add to it

    def summaries(self) -> list[dict[str, Any]]:
        """Every record's summary."""
        found = (self.summary(path.parent.name, path.stem) for path in self._files())
        return [s for s in found if s is not None]

    def everyone(self) -> list[PlaylistState]:
        """Every record: this run's own copies, which can be ahead of the disk,
        and the rest as saved. Those are only to be read: the next caller gets them too.

        Each playlist of a run asks for this three times. With 61 playlists of 1,000
        songs, reading them all took a second every time (#77)."""
        with self._lock:
            live = dict(self._open)
        found = list(live.values())
        for path in self._files():
            if (path.parent.name, path.stem) in live:
                continue
            try:
                seen = _file_id(path)
            except OSError:
                continue
            known = self._others.get(path)
            if known is None or known[0] != seen:
                st = self._saved(path, path.parent.name, path.stem)
                known = self._others[path] = (seen, None if st is None or st.is_new else st)
            if known[1] is not None:
                found.append(known[1])
        return found

    def shares_folder(self, st: PlaylistState) -> bool:
        """Does another playlist's record use this playlist's folder too?
        (One playlist saved under two links, or a second playlist of the same
        name that hasn't run since src/folders.py began to separate them.)
        Tidying then leaves files it doesn't know about alone — they may be the
        other playlist's."""
        folder = folder_key(st.folder)
        if not folder:
            return False
        return any(folder_key(o.folder) == folder and (o.provider, o.key) != (st.provider, st.key)
                   for o in self.everyone())

    def reset(self, targets: list[tuple[str, str]] | None = None) -> int:
        """Reset the given (provider, key) records, or every record. Returns how many.
        "Every" leaves out the ones that are gone: nothing could download them again."""
        states = [st for st in self.all() if not st.gone_at] if targets is None else [
            st for st in (self.load(p, k) for p, k in targets) if st is not None
        ]
        for st in states:
            st.reset()
        return len(states)
