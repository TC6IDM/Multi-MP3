"""Apple's Music app on a Mac gets the new songs by itself (#338).

Each playlist has one of the same name in Music. After a run the songs that are new here are
added to it, in order. With the Finder's "Automatically sync when this iPhone is connected",
plugging in the phone is then all that is left. Off until somebody switches it on: Music keeps
a copy of its own of every song, and macOS asks whether we may control it.

What was given once is never given again, so a song that somebody deletes in Music stays away,
and so does a playlist. Nothing is ever deleted there by us.

Music sometimes takes a song without an error and without the song (#353): in 9 of 25 tries with three
songs one never showed up. Only its answer tells, because there is no track in it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

from src import combined_page
from src.layout import web_file
from src.maintenance import in_docker
from src.naming import plan_for, title_counts
from src.state import DONE, PlaylistState, StateStore
from src.tools import subprocess_env
from src.utils import write_safely

_FILE = "music-app.json"
_AT_ONCE = 20           # songs in one go: what is in is noted after each
_GONE = "gone"
_SURE = "sure"          # "given" has only songs that really went in
_logger = logging.getLogger("multi-mp3")
_Ours = dict[str, tuple[Path, dict[str, str]]]          # a playlist's songs in order: the file, and its tags

# Names come in as arguments, never as part of the script. The lists come back as blocks
# with a form feed between them, one line for each song.
SCRIPT = """
on run argv
    set what to item 1 of argv
    set AppleScript's text item delimiters to linefeed
    set apart to character id 12
    if what is "add" then
        set answers to ""
        repeat with i from 3 to count of argv
            set answers to answers & addSong(item i of argv, item 2 of argv) & linefeed
        end repeat
        return answers
    end if
    with timeout of 900 seconds
        tell application "Music"
            if what is "open" then
                set known to item 2 of argv
                set called to item 3 of argv
                if known is not "" then
                    set found to (every user playlist whose persistent ID is known)
                    if (count of found) is 0 then return "gone"
                    return persistent ID of item 1 of found
                end if
                set found to (every user playlist whose name is called and smart is false)
                if (count of found) > 0 then return persistent ID of item 1 of found
                return persistent ID of (make new user playlist with properties {name:called})
            end if
            set p to first user playlist whose persistent ID is (item 2 of argv)
            if what is "list" then
                if (count of tracks of p) is 0 then return ""
                set a to (persistent ID of every track of p) as text
                set b to (name of every track of p) as text
                set c to (artist of every track of p) as text
                set d to (sort name of every track of p) as text
                return a & apart & b & apart & c & apart & d
            end if
            if what is "sort" then
                repeat with i from 3 to count of argv by 2
                    try
                        set t to first track of p whose persistent ID is (item i of argv)
                        set sort name of t to (item (i + 1) of argv)
                    end try
                end repeat
                return ""
            end if
        end tell
    end timeout
end run

-- By itself: with the loop over the files inside the tell, Music took them for something of its own
on addSong(thePath, theList)
    try
        set theFile to (POSIX file thePath) as alias
        repeat 5 times
            with timeout of 900 seconds
                tell application "Music"
                    set t to add theFile to (first user playlist whose persistent ID is theList)
                    try
                        get persistent ID of t
                        return "1"
                    on error number why
                        -- -2753: there is no t, so nothing went in. Anything else: it did, and mustn't go in twice
                        if why is not -2753 then return "1"
                    end try
                end tell
            end timeout
            delay 1
        end repeat
        return "0 Music left it out"
    on error number why
        return "0 " & why
    end try
end addSong
"""


class MusicError(Exception):
    """Says in a sentence why Music couldn't be told."""


def can() -> bool:
    return sys.platform == "darwin" and not in_docker()


def _tell(*args: str) -> str:
    try:
        done = subprocess.run(["osascript", "-", *args], input=SCRIPT, capture_output=True, text=True,
                              encoding="utf-8", timeout=960, env=subprocess_env())
    except subprocess.TimeoutExpired as e:
        raise MusicError("The Music app didn't answer.") from e
    except OSError as e:
        raise MusicError(f"The Music app couldn't be asked: {e.strerror or e}") from e
    if done.returncode:
        if "-1743" in done.stderr:
            raise MusicError("macOS doesn't let Multi-MP3 control Music. Allow it in System Settings, under "
                             "Privacy & Security, Automation, and switch this on again.")
        raise MusicError(f"The Music app said: {done.stderr.strip()[-200:] or done.returncode}")
    return done.stdout.removesuffix("\n")


def _listed(playlist: str) -> list[tuple[str, str, str, str]]:
    """(id, name, artist, sort name) of each song in it."""
    said = _tell("list", playlist)
    blocks = [b.split("\n") for b in said.split("\f")] if said else []
    # A name with a line break in it would shift all after it: then nothing is known about any
    if len(blocks) != 4 or len({len(b) for b in blocks}) != 1:
        return []
    return list(zip(*blocks, strict=True))


def _song(title: str, artist: str) -> tuple[str, str]:
    return title.casefold().strip(), artist.casefold().strip()


class MusicApp:
    def __init__(self) -> None:
        self.running = False
        self.said = ""
        self.error = ""
        self._one = threading.Lock()        # for as long as Music takes, which can be waiting for somebody's yes
        self._file = threading.Lock()
        self._stop = threading.Event()

    # ── What we know ────────────────────────────────────────────────────

    @staticmethod
    def _read(output_dir: Path) -> dict[str, Any]:
        with suppress(OSError, ValueError):
            kept = json.loads(web_file(output_dir, _FILE).read_text(encoding="utf-8"))
            if isinstance(kept, dict) and isinstance(kept.get("playlists"), dict):
                return kept
        return {"on": False, "playlists": {}}

    def _write(self, output_dir: Path, kept: dict[str, Any], on: bool | None = None) -> None:
        with self._file:                    # the switch may have been turned meanwhile
            kept["on"] = bool(self._read(output_dir).get("on")) if on is None else on
            write_safely(web_file(output_dir, _FILE), json.dumps(kept, ensure_ascii=False).encode("utf-8"))

    def about(self, output_dir: Path) -> dict[str, Any]:
        return {"can": can(), "on": bool(self._read(output_dir).get("on")), "running": self.running,
                "said": self.said, "error": self.error}

    def switch(self, output_dir: Path, on: bool) -> None:
        kept = self._read(output_dir)
        if on:                          # a playlist deleted in Music may come back now
            kept["playlists"] = {k: p for k, p in kept["playlists"].items() if not p.get(_GONE)}
            self._stop.clear()
        else:
            self._stop.set()            # one that is going on ends after the songs in hand
        self._write(output_dir, kept, on)
        self.said = self.error = ""

    # ── Giving Music the songs ──────────────────────────────────────────

    def start(self, output_dir: Path) -> None:
        """After a run, and when it is switched on. Never holds anything up."""
        if can() and self._read(output_dir).get("on"):
            threading.Thread(target=self.sync, args=(output_dir,), name="music-app", daemon=True).start()

    def sync(self, output_dir: Path) -> None:
        with self._one:
            self.running, self.said, self.error = True, "", ""
            songs = lists = 0
            try:
                kept = self._read(output_dir)
                for which, name, ours in _lists(StateStore(output_dir), kept["playlists"]):
                    if self._stop.is_set():
                        return
                    added = self._playlist(output_dir, kept, which, name, ours)
                    songs, lists = songs + added, lists + bool(added)
                self.said = f"{songs} new song{'s' * (songs != 1)} went into {lists} playlist{'s' * (lists != 1)}." \
                    if songs else "Music has every song."
                if songs:
                    _logger.info(f"✅ Music app: {self.said}")
            except (MusicError, OSError) as e:
                self.error = str(e)
                _logger.warning(f"⚠️ Music app: {e}")
            finally:
                self.running = False

    def _playlist(self, output_dir: Path, kept: dict[str, Any], which: str, name: str, ours: _Ours) -> int:
        known = kept["playlists"].setdefault(which, {"id": "", "given": []})
        given = set(known["given"])
        as_it_was = known.get(_SURE) and set(ours) <= given and known.get("sorted") == _order(ours)
        if known.get(_GONE) or not ours or (known["id"] and as_it_was):
            return 0
        playlist = _tell("open", known["id"], name)
        if playlist == _GONE:
            known[_GONE] = True
            self._write(output_dir, kept)
            return 0
        if not known["id"]:
            # One that somebody made or imported before: what is in it isn't given again
            there = Counter(_song(n, a) for _, n, a, _ in _listed(playlist))
            for key, (_, tags) in ours.items():
                song = _song(tags.get("TIT2", ""), tags.get("TPE1", ""))
                if there[song]:
                    there[song] -= 1
                    given.add(key)
            known.update({"id": playlist, "given": sorted(given), _SURE: True})
            self._write(output_dir, kept)
        elif not known.get(_SURE):
            # Up to 2.1.3 a song that Music left out was noted as given. Looked at once, and only when Music
            # lists something: no answer isn't an empty playlist
            if has := {_song(n, a) for _, n, a, _ in _listed(playlist)}:
                given -= {key for key, (_, tags) in ours.items()
                          if _song(tags.get("TIT2", ""), tags.get("TPE1", "")) not in has}
            known.update({"given": sorted(given), _SURE: True})
            self._write(output_dir, kept)
        new = [key for key in ours if key not in given]
        added = 0
        for i in range(0, len(new), _AT_ONCE):
            if self._stop.is_set():
                return added
            some = new[i:i + _AT_ONCE]
            went = _tell("add", playlist, *(str(ours[key][0].resolve()) for key in some)).split("\n")
            given.update(key for key, ok in zip(some, went, strict=False) if ok == "1")
            if no := [ok for ok in went if ok.startswith("0")]:
                _logger.warning(f"⚠️ Music app: {len(no)} of {name} didn't go in ({no[0][2:]}). "
                                f"The next run tries again")
            added += went.count("1")
            known["given"] = sorted(given)
            self._write(output_dir, kept)
        self._sort(playlist, ours)
        known["sorted"] = _order(ours)
        self._write(output_dir, kept)
        return added

    @staticmethod
    def _sort(playlist: str, ours: _Ours) -> None:
        """A new song at the top moves all the others down, and Music has the numbers they came with."""
        want: dict[tuple[str, str], str] = {}
        twice = Counter(_song(tags.get("TIT2", ""), tags.get("TPE1", "")) for _, tags in ours.values())
        for _, tags in ours.values():
            song = _song(tags.get("TIT2", ""), tags.get("TPE1", ""))
            if tags.get("TSOT") and twice[song] == 1:
                want[song] = tags["TSOT"]
        wrong = [x for id_, name, artist, sort in _listed(playlist)
                 if (new := want.get(_song(name, artist))) and new != sort for x in (id_, new)]
        for i in range(0, len(wrong), 200):
            _tell("sort", playlist, *wrong[i:i + 200])


def _lists(store: StateStore, kept: dict[str, Any]) -> Iterator[tuple[str, str, _Ours]]:
    """Every playlist with what it is noted under, its name there and its songs. Combined ones are
    one here too (#387), in place of the playlists they are made of."""
    def songs(st: PlaylistState) -> Iterator[tuple[dict[str, Any], Path, dict[str, str]]]:
        titles = title_counts(st)
        for t in st.ordered():
            path = st.file_path(t) if t.get("status") == DONE else None
            if path is not None and path.is_file():
                yield t, path, plan_for(st, t, titles=titles).tags

    combined = combined_page.all_of_them(store.root)
    now = {f"combined:{c['folder']}" for c in combined}
    for c in combined:
        its = [(t["place"], f"{st.provider}:{st.key}:{t['key']}", path, tags)
               for st in combined_page.records(store, c) for t, path, tags in songs(st) if t.get("place")]
        ours = {key: (path, tags) for _, key, path, tags in sorted(its, key=lambda s: s[0])}
        which = f"combined:{c['folder']}"
        if which not in kept:       # another name is another folder. It goes on with the playlist it has in Music
            if old := next((k for k, v in kept.items() if k.startswith("combined:") and k not in now
                            and set(v["given"]) & set(ours)), None):
                kept[which] = kept.pop(old)
        yield which, " ".join(c["name"].split()), ours
    parts = {(p["provider"], p["key"]) for c in combined for p in c["playlists"]}
    for st in store.all():
        if (st.provider, st.key) not in parts:
            name = " ".join(str(st.data.get("name") or Path(st.folder).name).split())
            yield f"{st.provider}:{st.key}", name, {t["key"]: (path, tags) for t, path, tags in songs(st)}


def _order(ours: _Ours) -> str:
    """Changes when a song gets another number or name."""
    return hashlib.sha1("\n".join(tags.get("TSOT", "") for _, tags in ours.values()).encode()).hexdigest()[:12]
