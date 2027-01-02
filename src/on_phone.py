"""Which of our songs and playlists are on an iPhone, and what a second send has to change (#383).

One file for each phone, downloads/.state/iphone-<hash>.json: the number each song has there, and each
playlist's number and songs. It only counts as far as the phone agrees. A song whose number the phone no
longer lists isn't there, so a phone that was erased, or another one, starts again by itself. And before a
song is sent it is looked for on the phone by title, artist and length: whatever CopyTrans put there, or a
send that was cut off before we noted it, is taken over instead of sent a second time.

Nothing here talks to a phone. `Library` is made from what rustunes prints, `OnPhone.plan` says what to do,
and whoever does it tells `arrived` and `settled` what went well.
"""

from __future__ import annotations

import hashlib
import json
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.layout import STATE_DIR, icon_for, phone_file
from src.match import tokens
from src.naming import known, plain_name, song_for
from src.songfile import audio_hash, read_tag, seconds
from src.state import PlaylistState
from src.utils import write_safely

_VERSION = 1
_SAME_LENGTH = 2.0      # seconds, as between two playlists (src/dedupe.py)


# ── What the phone has ──────────────────────────────────────────────────


@dataclass(frozen=True)
class PhoneSong:
    id: str
    title: str
    artist: str
    seconds: float


@dataclass(frozen=True)
class PhoneList:
    id: str
    name: str
    songs: tuple[str, ...]
    can_change: bool = True
    cover: str = ""                 # the number of its own one; "" when the phone makes one of its songs'


@dataclass
class Library:
    songs: dict[str, PhoneSong]
    lists: dict[str, PhoneList]
    covers: bool = False            # can this rustunes give a playlist its cover, and each song of one album its own?

    def __post_init__(self) -> None:
        self._by_title: dict[str, list[PhoneSong]] = {}
        for s in self.songs.values():
            self._by_title.setdefault(plain_name(s.title), []).append(s)

    @classmethod
    def read(cls, tracks: dict[str, Any], playlists: dict[str, Any]) -> Library:
        """From `library list --json` and `playlist list --json`. A song that is only in the cloud isn't there."""
        songs = {t["id"]: PhoneSong(t["id"], str(t.get("title") or ""), str(t.get("artist") or ""),
                                    (t.get("duration_ms") or 0) / 1000)
                 for t in tracks["data"]["tracks"] if not (t.get("availability") or {}).get("placeholder")}
        lists = {p["playlist_id"]: PhoneList(p["playlist_id"], str(p.get("name") or ""), tuple(p["track_ids"]),
                                             bool(p.get("can_change")), str(p.get("cover") or ""))
                 for p in playlists["playlists"]}
        return cls(songs, lists, bool(playlists.get("covers")))

    def find(self, title: str, artist: str, path: Path) -> list[PhoneSong]:
        """The ones that are this song, the closest in length first."""
        words = set(tokens(artist))
        named = [s for s in self._by_title.get(plain_name(title), []) if title and _same_artist(words, s.artist)]
        length = seconds(path) if named else None
        if length is None:
            return []
        near = [(abs(s.seconds - length), s.id) for s in named if abs(s.seconds - length) <= _SAME_LENGTH]
        return [self.songs[id_] for _, id_ in sorted(near)]


def _same_artist(words: set[str], other: str) -> bool:
    """ "A" and "A, B" are one song's, tagged by two programs. Without an artist, title and length have to do."""
    others = set(tokens(other))
    return words <= others or others <= words


# ── What a send would do ────────────────────────────────────────────────


@dataclass
class Song:
    key: str                    # the same in every playlist
    title: str
    artist: str
    path: Path
    size: int
    stamp: list[Any]            # changes whenever the file does
    phone: str = ""             # its number there; "" when it isn't
    audio: str = ""             # only when it had to be looked at


@dataclass
class Plan:
    playlist: str               # ours: "<provider>:<key>"
    name: str
    on_phone: str = ""          # the playlist's number there; "" makes a new one
    rename: bool = False
    songs: list[Song] = field(default_factory=list)         # all of ours, in order
    send: list[Song] = field(default_factory=list)
    replace: list[Song] = field(default_factory=list)       # other audio: `phone` is the old one's number
    retag: list[Song] = field(default_factory=list)         # another title or artist
    kept: list[str] = field(default_factory=list)           # put in there by somebody else: they stay, after ours
    taken_out: list[str] = field(default_factory=list)      # ours once; out of the list, but not off the phone
    also_in: list[str] = field(default_factory=list)        # other playlists there with a song that is replaced
    reorder: bool = False
    picture: Path | None = None     # the cover it has here, when the one there may be ours to set
    cover: str = ""                 # which picture that is
    new_cover: bool = False         # the phone hasn't got it

    @property
    def size(self) -> int:
        return sum(s.size for s in self.send + self.replace)

    @property
    def state(self) -> str:
        """One of: new, changed, same."""
        if not self.on_phone:
            return "new"
        return "changed" if (self.send or self.replace or self.retag or self.taken_out
                             or self.reorder or self.rename or self.new_cover) else "same"

    def order(self, arrived: dict[str, str] | None = None) -> list[str]:
        """The playlist's songs by their numbers on the phone; `arrived` has the new ones, by song key.
        One that didn't make it is left out, and a replaced one is then still the old one."""
        ids = [(arrived or {}).get(s.key) or s.phone for s in self.songs]
        return list(dict.fromkeys([i for i in ids if i] + self.kept))


def song_key(st: PlaylistState, t: dict[str, Any]) -> str:
    if t.get("spotify_id"):         # copied in from a Spotify playlist (#50), so it is that very file
        return f"spotify:{t['spotify_id']}"
    return f"{st.provider}:{t['id']}" if t.get("id") else f"{st.provider}:{st.key}:{t['key']}"


class OnPhone:
    def __init__(self, output_dir: Path, phone: str) -> None:
        self._read(phone_file(output_dir, phone))

    def _read(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.songs: dict[str, dict[str, Any]] = {}
        self.playlists: dict[str, dict[str, Any]] = {}
        self.name = ""                      # what the phone calls itself
        self.left: dict[str, str] = {}      # number -> title: out of our playlists while nobody looked (#390)
        # A damaged one costs nothing: the songs are found on the phone by their names
        with suppress(OSError, ValueError, AttributeError):
            kept = json.loads(self.path.read_text(encoding="utf-8"))
            songs, playlists = kept.get("songs"), kept.get("playlists")
            if isinstance(songs, dict) and isinstance(playlists, dict):
                self.songs = {k: v for k, v in songs.items() if isinstance(v, dict) and v.get("id")}
                self.playlists = {k: v for k, v in playlists.items() if isinstance(v, dict) and v.get("id")}
                self.name = str(kept.get("name") or "")
                left = kept.get("left")
                self.left = {str(k): str(v) for k, v in left.items()} if isinstance(left, dict) else {}

    # ── Looking ─────────────────────────────────────────────────────────

    def plan(self, st: PlaylistState, library: Library) -> Plan:
        """What it takes to have this playlist on the phone as it is here. Only reads."""
        me = f"{st.provider}:{st.key}"
        name = _name(st)
        there = self._playlist(me, name, library)
        self._forget(library)
        plan = Plan(me, name, on_phone=there.id if there else "", rename=bool(there and there.name != name))
        self._cover(plan, st, there, library)
        inside = set(there.songs) if there else set()
        taken = {k["id"]: key for key, k in self.songs.items()}
        seen: set[str] = set()
        for t in st.ordered():
            # Not by its status: after a reset every song is still to do, with its old file in place until the
            # new one comes. An update in between would have emptied the playlist on the phone
            path = st.file_path(t)
            key = song_key(st, t)
            if path is None or key in seen:
                continue
            try:
                at = path.stat()
            except OSError:
                continue
            seen.add(key)
            title, artist = song_for(st.provider, t)
            artist = artist or ", ".join(str(a) for a in t.get("artists") or [] if a)
            # Levelling and tagging keep a file's time (src/finisher.py), so what they noted counts too
            song = Song(key, known(title), known(artist), path, at.st_size,
                        [at.st_mtime_ns, at.st_size, t.get("tagged"), t.get("gain")])
            self._place(plan, song, me, t, library, inside, taken)
        ours, before = plan.order(), set(self.playlists.get(me, {}).get("songs") or [])
        if there:
            left = [i for i in there.songs if i not in set(ours)]
            plan.taken_out = [i for i in left if i in before]
            plan.kept = [i for i in left if i not in before]
            plan.reorder = plan.order() != list(there.songs)
        old = {s.phone for s in plan.replace}
        plan.also_in = [p.id for p in library.lists.values() if p.id != plan.on_phone and old & set(p.songs)]
        return plan

    def _cover(self, plan: Plan, st: PlaylistState, there: PhoneList | None, library: Library) -> None:
        """One that somebody put on the playlist there themselves stays, and so does none if they took ours off."""
        noted = self.playlists.get(plan.playlist, {})
        sent, number = noted.get("cover"), noted.get("cover_there")
        if not library.covers or (there and there.cover and there.cover != number):
            return
        picture = icon_for(st.root, st.folder)
        with suppress(OSError):
            plan.cover = hashlib.sha256(picture.read_bytes()).hexdigest()[:16]
            plan.picture = picture
            plan.new_cover = plan.cover != sent

    def _forget(self, library: Library) -> None:
        """What the phone no longer lists isn't there. On disk it stays until something is noted."""
        with self._lock:
            self.songs = {k: s for k, s in self.songs.items() if s["id"] in library.songs}
            self.playlists = {k: p for k, p in self.playlists.items() if p["id"] in library.lists}
            self.left = {i: title for i, title in self.left.items() if i in library.songs}

    def _playlist(self, me: str, name: str, library: Library) -> PhoneList | None:
        known_as = library.lists.get(str(self.playlists.get(me, {}).get("id")))
        if known_as is not None and known_as.can_change:
            return known_as
        others = {p["id"] for key, p in self.playlists.items() if key != me}
        named = [p for p in library.lists.values() if p.name == name and p.can_change and p.id not in others]
        return named[0] if len(named) == 1 else None        # two of them: no telling which

    def _place(self, plan: Plan, song: Song, me: str, t: dict[str, Any], library: Library,
               inside: set[str], taken: dict[str, str]) -> None:
        plan.songs.append(song)
        on_record = self.songs.get(song.key)
        if on_record is None or (inside and on_record["id"] not in inside):
            # CopyTrans sent a song once for each playlist, so this one can have a copy of its own. With the
            # other playlist's it would be in here twice
            free = [s.id for s in library.find(song.title, song.artist, song.path)
                    if taken.get(s.id, song.key) == song.key]
            own = [i for i in free if i in inside]
            if own or (on_record is None and free):
                song.phone = (own or free)[0]
                taken[song.phone] = song.key
                return
        if on_record is None:
            plan.send.append(song)
            return
        song.phone = on_record["id"]
        # It has one title and one sound there, and each playlist here can have its own. The one it was
        # sent from decides, and one where somebody asked for something else
        asked = t.get("my_title") or t.get("my_artist") or t.get("chosen")
        if on_record.get("stamp") == song.stamp or not (asked or on_record.get("from") == me):
            return
        song.audio = audio_hash(song.path)
        if song.audio != on_record.get("audio"):
            plan.replace.append(song)
        elif _tags(song) != [on_record.get("title"), on_record.get("artist")]:
            plan.retag.append(song)

    # ── Noting ──────────────────────────────────────────────────────────

    def arrived(self, plan: Plan, song: Song, phone_id: str) -> None:
        """This song is on the phone now as it is here: sent, replaced or retagged. Noted at once, because
        the cable can come out at the next one."""
        with self._lock:
            self._note(plan, song, phone_id)
            self._save()

    def missing_here(self, st: PlaylistState) -> list[str]:
        """Songs of this playlist that went to the phone and have no file here now: a drive that is half there, a
        file somebody moved. They didn't leave the playlist, and only a person can tell that they may go there too."""
        sent = set(self.playlists.get(f"{st.provider}:{st.key}", {}).get("keys") or [])
        return [str(t.get("title") or "") for t in st.ordered() if song_key(st, t) in sent
                and not ((f := st.file_path(t)) and f.is_file())]

    def left_over(self, library: Library) -> dict[str, str]:
        """What left our playlists while nobody looked, and is in no playlist there: to keep or to delete."""
        inside = {i for p in library.lists.values() for i in p.songs}
        return {i: title for i, title in self.left.items() if i in library.songs and i not in inside}

    def answered(self, left: dict[str, str]) -> None:
        """These are still to be asked about; the others were kept, deleted, or are in a playlist again."""
        with self._lock:
            if left != self.left:
                self.left = left
                self._save()

    def settled(self, plan: Plan, playlist_id: str, songs: list[str], ask: dict[str, str] | None = None,
                cover: str = "") -> None:
        """The playlist is on the phone, with these songs. Also for a plan with nothing to do: the songs that
        were found there by name are then known by their number. `ask`: what left it, to ask a person about later.
        `cover`: the number there of the plan's picture, if that went with it.
        Noted together, or a cable that came out in between would have them forgotten."""
        undone = {s.key for s in plan.send + plan.replace + plan.retag}
        with self._lock:
            for s in plan.songs:
                if not s.phone or s.key in undone:
                    continue
                # Looked at again and the same after all (another number in its name), or found by its name
                found = self.songs.get(s.key, {}).get("id") != s.phone
                if s.audio or (found and not self._elsewhere(s.key, plan.playlist)):
                    self._note(plan, s, s.phone)
            kept = set(plan.kept)
            here = set(songs)
            before = self.playlists.get(plan.playlist, {})
            self.playlists[plan.playlist] = {
                "id": playlist_id, "name": plan.name, "songs": [i for i in songs if i not in kept],
                # A song's number can be another playlist's copy, so its key says what is in this one
                "keys": [s.key for s in plan.songs
                         if s.phone in here or self.songs.get(s.key, {}).get("id") in here]}
            covered: dict[str, Any] = {"cover": plan.cover, "cover_there": cover} if cover else {
                k: before[k] for k in ("cover", "cover_there") if k in before}
            self.playlists[plan.playlist].update(covered)
            self.left.update(ask or {})
            self._save()

    def _elsewhere(self, key: str, playlist: str) -> bool:
        """On record with the copy that another playlist on the phone has: both stay as they are."""
        number = self.songs.get(key, {}).get("id")
        return any(number in (p.get("songs") or []) for k, p in self.playlists.items() if k != playlist)

    def _note(self, plan: Plan, song: Song, phone_id: str) -> None:
        title, artist = _tags(song)
        self.songs[song.key] = {"id": phone_id, "from": plan.playlist, "title": title, "artist": artist,
                                "audio": song.audio or audio_hash(song.path), "stamp": song.stamp}

    def _save(self) -> None:
        said = {"version": _VERSION, "name": self.name, "songs": self.songs, "playlists": self.playlists,
                "left": self.left}
        write_safely(self.path, json.dumps(said, ensure_ascii=False).encode("utf-8"))


def phones(output_dir: Path) -> dict[str, OnPhone]:
    """Every iPhone something was sent to, by the name of its file."""
    found = {}
    for path in sorted((output_dir / STATE_DIR).glob("iphone-*.json")):
        found[path.stem] = record = OnPhone.__new__(OnPhone)
        record._read(path)
    return found


def since_last_time(output_dir: Path, st: PlaylistState) -> str:
    """ "" when this playlist isn't on the iPhone we sent to last, else "same" or "changed". Without asking the
    phone, which mostly isn't plugged in, so it only knows what we did."""
    notes = []
    for path in (output_dir / STATE_DIR).glob("iphone-*.json"):
        with suppress(OSError):
            notes.append((path.stat().st_mtime, path))
    if not notes:
        return ""
    record = OnPhone.__new__(OnPhone)
    record._read(max(notes)[1])
    on_phone = record.playlists.get(f"{st.provider}:{st.key}")
    if on_phone is None:
        return ""
    keys = dict.fromkeys(song_key(st, t) for t in st.ordered() if (f := st.file_path(t)) and f.is_file())
    return "same" if list(keys) == on_phone.get("keys") and on_phone.get("name") == _name(st) else "changed"


def _name(st: PlaylistState) -> str:
    return " ".join(str(st.data.get("name") or Path(st.folder).name).split())


def _tags(song: Song) -> list[str]:
    """What the file says, because that is what the phone gets."""
    return [read_tag(song.path, "TIT2") or song.title, read_tag(song.path, "TPE1") or song.artist]
