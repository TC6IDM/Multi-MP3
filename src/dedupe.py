"""Download each track once, however many playlists it's in.

A track already downloaded for one playlist is *copied* into the next playlist
that contains it, instead of being fetched again — no request, no rate-limit
budget, no waiting. It is a copy rather than a hard link on purpose: every file
carries its playlist position in its tags (the sort title, and for SoundCloud
and YouTube the album and track number too), so each playlist's copy gets its
own tags. A hard link would share one set of tags between both playlists, and
whichever was tagged last would be wrong in the other when imported into Apple
Music.

A song that a Spotify playlist has is also copied into the SoundCloud and YouTube
playlists that have it (#50). There the ids say nothing, so the title, the artist
and the length all have to agree, and any doubt means downloading it. Never the
other way round: Spotify's has the real album and cover, an upload's hasn't. The
copy then gets the cover its own playlist's service has for the song, like every
file that came from elsewhere (#396, src/finisher.py).
"""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path
from typing import Any

from mutagen import MutagenError

from src.match import Candidate, Want, score, tokens, wanted
from src.naming import NAMES_ITS_SONGS, known, plain_name, plan_for, song_for, uploader_name
from src.songfile import COPYING, is_song, replace_file, temp_path, write_tags
from src.state import DONE, PlaylistState, StateStore
from src.tidy import replace_superseded

# The same recording is as long everywhere, give or take a second of silence. An
# upload with another intro is another edit, maybe on purpose.
_SAME_LENGTH = 2
# Out of 1. A perfect title and length without the artist is 0.85, and with one word too many 0.89.
_SURE = 0.95


class DoneIndex:
    """(provider, track id) → a downloaded file, across every playlist record."""

    def __init__(self, store: StateStore) -> None:
        self._lock = threading.Lock()
        self._files: dict[tuple[str, str], Path] = {}
        # The same the other way around. Every rename used to look through all of
        # the library's songs, and the first tidy renames them all (#77).
        self._ids: dict[Path, set[tuple[str, str]]] = {}
        # Which video a song came from, for the ones our own YouTube search found (#39)
        self._matches: dict[tuple[str, str], dict[str, Any]] = {}
        # What somebody typed for a song (#295), for the copies of it
        self._typed: dict[tuple[str, str], dict[str, str]] = {}
        # Spotify's songs by their length in seconds, to compare an upload with a few and not with all
        self._songs: dict[int, dict[str, tuple[Want, set[str]]]] = {}
        for st in store.everyone():
            self.add_all(st)

    def add_all(self, st: PlaylistState) -> None:
        """Every song this playlist has."""
        for t in st.ordered():
            if t.get("id") and (typed := {k: t[k] for k in ("my_title", "my_artist") if t.get(k)}):
                with self._lock:
                    self._typed.setdefault((st.provider, str(t["id"])), typed)
            path = st.file_path(t) if t.get("status") == DONE else None
            if path is not None and path.is_file():
                self.add(st.provider, t.get("id"), path, t.get("match"))
                if st.provider == "spotify":
                    self._add_song(t)

    def _add_song(self, t: dict[str, Any]) -> None:
        title, artists = known(str(t.get("title") or "")), [str(a) for a in t.get("artists") or [] if a]
        length = (t.get("duration_ms") or 0) / 1000
        if title and artists and length and t.get("id"):
            want = Want(title, artists, length, explicit=bool(t.get("explicit")))
            with self._lock:
                self._songs.setdefault(round(length), {})[str(t["id"])] = want, set(tokens(title))

    def find_song(self, t: dict[str, Any]) -> tuple[str, Path] | None:
        """(its id, the file) of the Spotify song that this upload surely is."""
        length = (t.get("duration_ms") or 0) / 1000
        if not length or not t.get("title"):
            return None
        upload = Candidate("", str(t["title"]), ", ".join(str(a) for a in t.get("artists") or [] if a), length)
        words = set(tokens(upload.title))
        with self._lock:                # scoring is slow, so only the ones with a word in common
            near = [(song_id, want) for s in range(round(length) - _SAME_LENGTH, round(length) + _SAME_LENGTH + 1)
                    for song_id, (want, its) in self._songs.get(s, {}).items() if its & words]
        sure = [(found, song_id) for song_id, want in near if (found := score(want, upload).score) >= _SURE]
        for _, song_id in sorted(sure, reverse=True):
            path = self.find("spotify", song_id)
            if path is not None:
                return song_id, path
        return None

    def find(self, provider: str, track_id: str | None, not_in: Path | None = None) -> Path | None:
        """A copy of this track that isn't already in `not_in` (the target folder)."""
        if not track_id:
            return None
        with self._lock:
            path = self._files.get((provider, str(track_id)))
        if path is None or not path.is_file():
            return None
        if not_in is not None and path.parent.resolve() == not_in.resolve():
            return None
        return path

    def add(self, provider: str, track_id: str | None, path: Path, match: dict[str, Any] | None = None) -> None:
        key = (provider, str(track_id))
        with self._lock:
            if track_id and self._files.setdefault(key, path) == path:
                self._ids.setdefault(path, set()).add(key)
                self._matches.pop(key, None)
                if match:
                    self._matches[key] = match

    def match_of(self, provider: str, track_id: str | None) -> dict[str, Any] | None:
        with self._lock:
            return self._matches.get((provider, str(track_id)))

    def typed_for(self, provider: str, track_id: str | None) -> dict[str, str]:
        with self._lock:
            return dict(self._typed.get((provider, str(track_id)), {}))

    def drop(self, provider: str, track_id: str | None, path: Path) -> None:
        """Stop trusting a source that could not be copied or retagged (#72).

        Only that file: when the copy failed because tidying had just renamed
        the source, the index already knows its new name, and that one is fine."""
        key = (provider, str(track_id))
        with self._lock:
            if track_id and self._files.get(key) == path:
                del self._files[key]
                self._ids[path].discard(key)

    def moved(self, old: Path, new: Path) -> None:
        """Follow a file that was renamed or moved (tidying, _removed/)."""
        with self._lock:
            keys = self._ids.pop(old, set())
            self._files.update(dict.fromkeys(keys, new))
            if keys:
                self._ids.setdefault(new, set()).update(keys)

    def __len__(self) -> int:
        return len(self._files)


def same_song(provider: str, t: dict[str, Any], other_provider: str, other: dict[str, Any]) -> bool:
    """Are these surely one recording, on two services? By title, artist and length, as find_song does.
    Two uploads on one service are two, whatever they are called: somebody chose between them."""
    length, its = ((one.get("duration_ms") or 0) / 1000 for one in (t, other))
    if provider == other_provider or not length or not its or abs(length - its) > _SAME_LENGTH:
        return False
    if provider not in NAMES_ITS_SONGS and other_provider in NAMES_ITS_SONGS:
        provider, t, other_provider, other, length, its = other_provider, other, provider, t, its, length
    title, artist = song_for(provider, t)
    its_title, its_artist = song_for(other_provider, other)
    if not known(title) or not known(its_title):
        return False
    if provider in NAMES_ITS_SONGS:
        if not set(tokens(title)) & set(tokens(str(other.get("title") or ""))):
            return False                # scoring is slow
        upload = Candidate("", str(other["title"]), ", ".join(str(a) for a in other.get("artists") or [] if a), its)
        return score(wanted(provider, t, length), upload).score >= _SURE
    # Two uploads: neither says for sure what it is, so both have to say the same
    artist, its_artist = (plain_name(a or uploader_name(str(next(iter(one.get("artists") or []), ""))))
                          for a, one in ((artist, t), (its_artist, other)))
    return bool(artist) and artist == its_artist and plain_name(title) == plain_name(its_title)


def find_copy(index: DoneIndex, st: PlaylistState, t: dict[str, Any], folder: str) -> tuple[str, Any, Path] | None:
    """Where this track can be copied from: (the service, its id there, the file).
    None when it has to be downloaded."""
    if not folder or t.get("refresh") or t.get("chosen"):
        # refresh: reset, so download it, don't copy the old one in. chosen: somebody gave it a
        # link of its own, because it was the wrong song (src/chosen.py)
        return None
    source, source_id = st.provider, t.get("id")
    double = (st.combined and t.get("double")) or {}
    if double.get("file") and double["provider"] in (source, "spotify") and (st.root / double["file"]).is_file():
        # A playlist it is combined with has it, so nobody sees this one: no download for that.
        # Not an upload for Spotify's, which has the real album and cover (see above).
        return double["provider"], double["id"], st.root / double["file"]
    src = index.find(source, source_id, not_in=st.root / folder)
    if src is None:
        # The song can be in this very playlist a second time
        src = index.find(source, source_id)
        if src is None or st.owner_of(src) in (None, t["key"]):
            other = index.find_song(t) if source != "spotify" else None
            if other is None:
                return None
            source, (source_id, src) = "spotify", other
    return source, source_id, src


def copy_duplicate(index: DoneIndex, st: PlaylistState, t: dict[str, Any], folder: str,
                   logger: logging.Logger, save: bool = True) -> tuple[Path, Path] | None:
    """Copy a track in from another playlist that already has it, and record it
    done. No request, so no rate-limit budget spent. Returns (the file it was
    copied from, the copy), or None when it has to be downloaded.

    How much of the tags changes is plan_for's to say: spotdl tags songs with
    their real album, so there only the name and the sort title are this
    playlist's own.
    """
    found = find_copy(index, st, t, folder)
    if found is None:
        return None
    source, source_id, src = found
    target_dir = st.root / folder
    # A song from a YouTube search is one in every playlist: it is marked there, and tagged as one
    match = index.match_of(source, source_id)
    extra: dict[str, Any] = {"match": dict(match)} if match else {}
    if t.get("my_title") is None and t.get("my_artist") is None:
        extra |= index.typed_for(source, source_id)
    plan = plan_for(st, {**t, **extra}, suffix=src.suffix)      # copied in the format it has
    if target_dir / (plan.name or src.name) == src:
        return None
    try:
        # The playlist is one album here, so no "disc 2" of the album it came from
        tags = {**plan.tags, "TPOS": ""} if source != st.provider else plan.tags
        dst = copy_track(src, target_dir / (plan.name or src.name), tags)
    except Exception as e:                # whatever it is, the song can still be downloaded (#72)
        index.drop(source, source_id, src)
        logger.warning(f"⚠️ Couldn't copy {src.name}, downloading instead: {e}")
        return None
    replace_superseded(st, t["key"], dst)
    # Which song it is a copy of, for whoever wonders why it isn't the upload
    if source != st.provider:
        extra["spotify_id"] = source_id
    st.mark(t["key"], DONE, file=dst, save=save, tagged=plan.sig, **extra)
    return src, dst


def copy_track(src: Path, dst: Path, tags: dict[str, str] | None = None) -> Path:
    """Copy a downloaded track into place, retagged for its new playlist.

    Written to a temporary name and swapped in, so an existing (stale) file at
    the destination is only replaced by a complete copy.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = temp_path(dst, COPYING)
    try:
        shutil.copy2(src, tmp)
        if is_song(src) and tags:
            try:
                write_tags(tmp, tags)
            except MutagenError as e:
                # A damaged source. The callers skip a copy that fails with an
                # OSError and download the song instead.
                raise OSError(f"couldn't tag the copy: {e}") from e
        replace_file(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return dst
