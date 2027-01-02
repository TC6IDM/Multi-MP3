"""The playlist page's "Send to iPhone" (#384): looks at the phone, says what would change, and does it.

rustunes does the talking to the phone (our fork of it: it can make playlists, and takes a library that CopyTrans
has written to). Each step is one run of that program, which prints what it does as JSON. What is on the phone
and what has to change is src/on_phone.py's.

Nothing is written before a person has seen what it would be (`look`, then `send` with the number of that look).
Songs go over in groups, and what arrived is noted after each: Stop waits for the group in hand, because a
transfer that is cut off half way has to be settled on the phone first. A song is only ever deleted from the
phone when its better copy is there, or when the person ticked the box that names it.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import psutil
from mutagen import MutagenError

from src import on_phone
from src.layout import phone_file
from src.maintenance import in_docker
from src.naming import plain_name
from src.on_phone import Library, OnPhone, Plan, Song
from src.songfile import read_tag, write_tags
from src.state import PlaylistState, StateStore
from src.tools import rustunes_command, rustunes_env, rustunes_path, subprocess_env

_logger = logging.getLogger("multi-mp3")
_AT_ONCE = 50                       # the whole library is read around each group: most of the time went there (#400)
_SIZE_AT_ONCE = 200 * 1024 * 1024   # Stop waits for the group in hand
MAX_SIZE = 64 * 1024 * 1024         # rustunes refuses a longer file
_SPARE = 200 * 1024 * 1024          # a phone without any room left is no good to anybody
_LOOKED_FOR = 600.0                 # seconds a look is somebody's, before an update by itself may go first
_AGAIN = 5.0                        # seconds before a reading that failed is tried once more
_LOOK_LIMIT = 300.0                 # seconds. Only for looking: a transfer is never killed
_NOT_FOUND = ("No iPhone found. Plug it into the computer Multi-MP3 runs on and unlock it."
              + (" This needs Apple Devices or iTunes on that computer." if sys.platform == "win32" else ""))
NO_SERVICE = ("This computer has nothing to talk to an iPhone with yet. Get Apple’s free app “Apple Devices” from the "
               "Microsoft Store, open it with the iPhone plugged in, and try again.")
# The program of Apple's that puts music on a phone here. rustunes keeps the library number it finds on the phone, so
# that program takes the phone for its own, and its next sync can delete what we sent (#389: read in the code of Apple
# Devices, and seen there once; not tried with the Finder)
APPLES_OWN = "the Finder" if sys.platform == "darwin" else "Apple Devices"
_NEVER = ("No computer has put music on this iPhone yet, and Multi-MP3 can’t be the first. Sync some music onto it "
          f"once with {APPLES_OWN}, then try again.")
# What rustunes says, in the words of somebody with a phone and a cable. The first that fits
_LOCKED = "The iPhone is locked. Unlock it, keep its screen on, and try again."
_NO_TRUST = "The iPhone doesn’t trust this computer yet. Unlock it, tap Trust, and try again."
_WHY = (
    (r"itunesprefs is not on|rustunes init", _NEVER),
    (r"no iphone|no paired iphone|no device|bad device", _NOT_FOUND),
    (r"pairing|not paired|trust", _NO_TRUST),
    (r"locked|passcode|went to sleep", _LOCKED),
    (r"timed? ?out|disconnect|connection|broken pipe|reset by peer",
     "The connection to the iPhone was lost. Plug it in again and press the button: it goes on where it was."),
    (r"another rustunes run", "The iPhone is being updated already. Wait until that is done."),
    (r"capture|evidence", "The iPhone was busy with its music. Wait a moment and press the button again."),
    (r"no space|not enough space|disk full", "The iPhone is full. Make some room on it and try again."),
)


class PhoneError(Exception):
    """Says in a sentence why it didn't work."""


class NoRecordError(PhoneError):
    """rustunes has no record of this phone yet, and adds nothing to it without."""


class SharedArtistError(PhoneError):
    """Other songs on the phone have this song's artist, so it can't get another one."""


class ChangingError(PhoneError):
    """The phone wrote its library just while that was copied."""


class BusyError(PhoneError):
    """The phone is being looked at, or written to."""


class NotReadyError(PhoneError):
    """Somebody has to pick the phone up first: plug it in, unlock it, or tap Trust."""


IN_DOCKER = ("Docker can’t reach an iPhone. Use the Multi-MP3 app on the computer the iPhone is plugged into, "
             "with the same songs folder.")
# The set-up brings rustunes along (#382), but nothing has been sent to a real phone with it yet (#381). Until then
# only somebody who names the program themselves (RUSTUNES_BIN) has the button, and Docker has no app to point at
_IN_THE_APPS = False


def available() -> bool:
    return not in_docker() and rustunes_command() is not None and bool(_IN_THE_APPS or os.getenv("RUSTUNES_BIN"))


def offered() -> bool:
    """Does the page have the button? In Docker it only says where to go."""
    return available() or (in_docker() and _IN_THE_APPS)


def _plain(error: dict[str, Any]) -> str:
    said = " ".join([str(error.get("message") or ""), *map(str, error.get("causes") or [])])
    for pattern, why in _WHY:
        if re.search(pattern, said, re.I):
            return why
    return f"The iPhone couldn’t be used: {str(error.get('message') or 'no reason given')[:300]}"


def _run(*args: str, say: Callable[[dict[str, Any]], None] | None = None,
         limit: float | None = None) -> dict[str, dict[str, Any]]:
    """Runs rustunes and returns its reports by kind. Once more when the phone wrote its library just while that was
    copied (twice on 2027-01-02, both right after a change), but only what does no harm twice: a
    second "create" could make a second playlist."""
    try:
        return _run_once(*args, say=say, limit=limit)
    except ChangingError:
        if args[:2] in (("playlist", "create"),) or args[0] == "delete":
            raise
        _logger.info("🔁 iPhone: it was busy with its music, so this is tried once more")
        time.sleep(_AGAIN)
        return _run_once(*args, say=say, limit=limit)


def _run_once(*args: str, say: Callable[[dict[str, Any]], None] | None = None,
              limit: float | None = None) -> dict[str, dict[str, Any]]:
    command = rustunes_command()
    if command is None:
        raise PhoneError("The part of Multi-MP3 that talks to an iPhone isn’t here.")
    reports: dict[str, dict[str, Any]] = {}
    result: dict[str, Any] | None = None
    held: set[str] = set()
    try:
        proc = subprocess.Popen([*command, *args, "--message-format", "json"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                errors="replace", env=rustunes_env(),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        raise PhoneError(f"The program that talks to the iPhone didn’t start: {e.strerror or e}") from e
    heard, over = time.monotonic(), threading.Event()

    def watch() -> None:
        # Of silence, not in all: the first look at a phone with 3.7 GB of music took longer than five minutes
        while limit and not over.wait(min(limit / 4, 5)):
            if time.monotonic() - heard > limit:
                proc.kill()

    if limit:
        threading.Thread(target=watch, name="iphone-clock", daemon=True).start()
    try:
        with proc:
            assert proc.stdout is not None
            for line in proc.stdout:
                heard = time.monotonic()
                try:
                    said = json.loads(line)
                except ValueError:
                    continue
                if said.get("type") == "report":
                    reports[str(said.get("kind"))] = said.get("report") or {}
                elif said.get("type") == "result":
                    result = said
                elif said.get("type") == "progress" and say:
                    say(said)
                elif said.get("code") == "sync_blocked":
                    held |= {str(h.get("code")) for h in said.get("holds") or []}
    finally:
        over.set()
    if result is None:
        raise PhoneError("The iPhone didn’t answer. Unlock it, unplug it and plug it in again.")
    if not result.get("ok"):
        if result.get("outcome") == "blocked":
            why = "The iPhone isn’t ready for new songs. Open the Music app on it once, then try again."
            raise NoRecordError(why) if "mp3_journal_required" in held else PhoneError(why)
        error = result.get("error") or {}
        why = _plain(error)
        _logger.warning(f"⚠️ iPhone: {args[0]} {args[1]}: {error.get('message')}: {error.get('causes')}")
        if any(re.search("changed across capture|premature EOF", str(c)) for c in error.get("causes") or []):
            raise ChangingError(why)
        if any("artist group" in str(c) for c in error.get("causes") or []):
            raise SharedArtistError(why)
        raise NotReadyError(why) if why in (_NOT_FOUND, _NO_TRUST, _LOCKED) else PhoneError(why)
    return reports


def phones_there() -> list[tuple[str, str]]:
    """The number and the name of each iPhone that answers."""
    found = _run("device", "list", "--json", limit=_LOOK_LIMIT).get("devices", {}).get("devices") or []
    if not found:
        raise NotReadyError(_NOT_FOUND)
    return [(str(p["udid"]), str(p.get("name") or "iPhone")) for p in found]


def other_program() -> str | None:
    """CopyTrans and this at the same time would write into one library."""
    for p in psutil.process_iter(["name"]):
        if "copytrans" in str(p.info["name"] or "").casefold():
            return "CopyTrans is open. Close it first: two programs can’t change the iPhone’s music at once."
    return None


def _service_is_there() -> bool:
    """Apple's own service, which every program reaches an iPhone through. Part of macOS; on Windows it comes with
    Apple Devices or iTunes, and without it rustunes only says after 15 seconds that there was no answer."""
    if sys.platform != "win32":
        return True
    try:
        socket.create_connection(("127.0.0.1", 27015), timeout=3).close()
    except OSError:
        return False
    return True


# ── The copy that is sent ───────────────────────────────────────────────


def _has_chapters(path: Path) -> bool:
    """YouTube's chapters are a second, written track in an .m4a, and rustunes takes only one with sound alone."""
    with path.open("rb") as f:
        size, at = path.stat().st_size, 0
        while at + 8 <= size:
            f.seek(at)
            head = f.read(16)
            length = int.from_bytes(head[:4], "big")
            if length == 1:
                length = int.from_bytes(head[8:16], "big")
            length = length or size - at
            if head[4:8] == b"moov":
                f.seek(at)
                moov = f.read(length)
                return b"chpl" in moov or re.search(rb"hdlr.{8}text", moov, re.S) is not None
            if length < 8:
                break
            at += length
    return False


def _staged(song: Song, to: Path, playlist: str) -> Path:
    """A copy to send. Its order on the phone is the playlist's own, so the number goes out of the sort title:
    a song can be the 3rd in one playlist and the 40th in another, and the phone has it once. rustunes leaves
    out a song without a title, an artist or an album, and some uploads have none."""
    if song.path.suffix.casefold() == ".m4a" and _has_chapters(song.path):
        _without_chapters(song.path, to)
    else:
        shutil.copyfile(song.path, to)
    title = read_tag(to, "TIT2") or song.title
    tags = {"TSOT": title}
    for frame, instead in (("TIT2", title), ("TPE1", song.artist or "Unknown Artist"), ("TALB", playlist)):
        if not read_tag(to, frame):
            tags[frame] = instead
    try:
        write_tags(to, tags)
    except MutagenError as e:       # one damaged file held up its whole playlist
        _logger.warning(f"⚠️ {song.path.name}: its tags can't be changed, so it is sent as it is ({e})")
    return to


def _without_chapters(path: Path, to: Path) -> None:
    from mutagen.mp4 import MP4

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise PhoneError("ffmpeg isn’t here, and it is needed to send this playlist.")
    done = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-c", "copy",
                           "-map_metadata", "-1", "-map_chapters", "-1", "-f", "ipod", str(to)],
                          capture_output=True, timeout=300, env=subprocess_env(),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        raise PhoneError(f"“{path.stem}” couldn’t be made ready for the iPhone.")
    # ffmpeg leaves out the tags it has no name for, and the sort title is one
    new = MP4(to)
    if new.tags is None:
        new.add_tags()
    tags: dict[str, Any] = dict(MP4(path).tags or {})
    for name, value in tags.items():
        new[name] = value
    new.save()


# ── Looking and sending ─────────────────────────────────────────────────


class IPhone:
    """One for the server: there is one cable."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._busy = False
        self._said: dict[str, Any] = {"state": "idle"}
        self._looked: tuple[str, Path, str, Plan, Library, list[str]] | None = None
        self._looked_at = 0.0

    @property
    def busy(self) -> bool:
        return self._busy

    def close(self, wait: float) -> None:
        """The server is closing. The songs in hand arrive first: a transfer that is cut off has to be settled on
        the phone, and what arrived wouldn't be on record."""
        self.stop()
        until = time.monotonic() + wait
        while self._busy and time.monotonic() < until:
            time.sleep(0.1)

    def about(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._said)

    def _say(self, **said: Any) -> None:
        with self._lock:
            self._said = said

    def _claim(self, **said: Any) -> None:
        with self._lock:
            if self._busy:
                raise BusyError("The iPhone is busy with another playlist. Wait until it is done.")
            self._busy = True
            self._said = said
        self._stop.clear()

    def _start(self, work: Callable[[], None], **said: Any) -> None:
        self._claim(**said)

        def go() -> None:
            try:
                work()
            except PhoneError as e:
                _logger.warning(f"⚠️ iPhone: {e}")
                self._say(**self._where(said), state="failed", error=str(e))
            except Exception as e:
                # The page would wait for an answer for good
                _logger.exception("💥 iPhone")
                gone = isinstance(e, FileNotFoundError)
                self._say(**self._where(said), state="failed", error="A song was renamed meanwhile. Look again."
                          if gone else "Something went wrong here. The log has the details.")
            finally:
                with self._lock:
                    self._busy = False

        threading.Thread(target=go, name="iphone", daemon=True).start()

    @staticmethod
    def _where(said: dict[str, Any]) -> dict[str, Any]:
        return {k: said[k] for k in ("folder", "name") if k in said}

    def _reading(self, said: dict[str, Any]) -> None:
        """The first time rustunes meets a phone it reads every song on it, whatever it was asked."""
        if said.get("phase") == "index_audio" and not (said.get("current") or {}).get("reused") and said.get("total"):
            with self._lock:
                self._said["reading"] = int(100 * (said.get("done") or 0) / said["total"])

    def stop(self) -> None:
        """After the songs in hand."""
        self._stop.set()
        with self._lock:
            if self._said.get("state") == "sending":
                self._said["stopping"] = True

    def forget(self) -> None:
        """Somebody has read it, or doesn't want it after all."""
        with self._lock:
            if not self._busy:
                self._said, self._looked = {"state": "idle"}, None

    def look(self, output_dir: Path, folder: str, st: PlaylistState) -> None:
        """What would change on the phone. Only reads."""
        if other := other_program():
            raise PhoneError(other)
        name = str(st.data.get("name") or folder)
        where = {"folder": folder, "name": name}

        def work() -> None:
            self._looked = None
            if not _service_is_there():
                raise PhoneError(NO_SERVICE)
            phones = phones_there()
            if len(phones) > 1:
                raise PhoneError("More than one iPhone is plugged in. Unplug all but the one these songs are for.")
            phone, called = phones[0]
            free = self._free(phone)
            library = _library(phone, self._reading)
            record = OnPhone(output_dir, phone)
            plan = record.plan(st, library)
            if not plan.songs:
                raise PhoneError("No song of this playlist is downloaded yet, so there is nothing to send.")
            too_big = [s for s in plan.send + plan.replace if s.size > MAX_SIZE]
            plan.send = [s for s in plan.send if s not in too_big]
            plan.replace = [s for s in plan.replace if s not in too_big]
            elsewhere = {i for p in library.lists.values() if p.id != plan.on_phone for i in p.songs}
            leaving = [i for i in plan.taken_out if i not in elsewhere and i in library.songs]
            number = uuid.uuid4().hex
            self._looked_at = time.monotonic()
            self._looked = (number, output_dir, phone, plan, library, leaving)
            self._say(**where, state="ready", look=number, change=plan.state,
                      phone=called, songs=len(plan.songs),
                      add=_titles(plan.send), replace=_titles(plan.replace), retag=_titles(plan.retag),
                      out=[library.songs[i].title for i in plan.taken_out if i in library.songs],
                      leaving=[library.songs[i].title for i in leaving], kept=len(plan.kept),
                      too_big=_titles(too_big), size=plan.size, free=free,
                      cover=plan.new_cover,
                      beside="" if record.playlists else APPLES_OWN,      # nothing of ours is on it (any more)
                      fits=free is None or not plan.size or plan.size + _SPARE <= free)

        self._start(work, **where, state="looking")

    @staticmethod
    def _free(phone: str) -> int | None:
        """None when the phone doesn't say: rustunes then refuses what doesn't fit."""
        with suppress(PhoneError):
            said = _run("device", "info", "--domain", "com.apple.disk_usage", "--device", phone, limit=_LOOK_LIMIT)
            usage = said.get("lockdown_domain", {}).get("value") or {}
            free = usage.get("TotalDataAvailable", usage.get("AmountDataAvailable"))
            return free if isinstance(free, int) else None
        return None

    def send(self, look: str, delete: bool = False) -> None:
        """Do what that look said. `delete`: also take the songs that left the playlist off the phone."""
        if other := other_program():
            raise PhoneError(other)
        looked = self._looked
        if looked is None or looked[0] != look:
            raise PhoneError("The iPhone has been looked at again since. Check what would change, and send that.")
        about = self.about()
        if about.get("state") == "ready" and not about.get("fits"):
            raise PhoneError("There isn’t enough room on the iPhone for these songs.")
        _, output_dir, phone, plan, library, leaving = looked
        where = {"folder": about.get("folder"), "name": plan.name}
        total = len(plan.send) + len(plan.replace)

        def work() -> None:
            self._looked = None         # a second press would send it twice
            record = OnPhone(output_dir, phone)
            record.name = str(about.get("phone") or record.name)
            self._send(record, phone, plan, library, leaving if delete else [], where)

        self._start(work, **where, state="sending", done=0, total=total, title="", percent=0)

    # ── Without anybody looking (#390) ──────────────────────────────────

    def bring_up_to_date(self, output_dir: Path, phone: str, name: str,
                         go_on: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Every playlist that somebody sent to this phone before, as it is here now. Nobody has seen what it would
        do, so it deletes nothing: songs that left a playlist stay on the phone and are kept to ask about, and a
        better file of a song that is there waits for a press on the button, because its old copy would go.
        Returns what it did. `go_on` is asked before each playlist."""
        with self._lock:
            if self._said.get("state") == "ready" and time.monotonic() - self._looked_at < _LOOKED_FOR:
                raise BusyError("Somebody is looking at what would change on the iPhone.")
        did: dict[str, Any] = {"sent": 0, "lists": [], "refused": [], "better": 0, "missing": [], "full": [],
                               "whole": True, "stopped": False}
        self._claim(state="sending", by_itself=True, done=0, total=0, title="", percent=0)
        try:
            self._looked = None             # the phone is about to change under it
            record, store = OnPhone(output_dir, phone), StateStore(output_dir)
            record.name = name
            library = _library(phone)
            for playlist in list(record.playlists):
                if self._stop.is_set() or not go_on():
                    did["whole"] = False
                    break
                provider, _, key = playlist.partition(":")
                st = store.load(provider, key)
                if st is not None and self._one_by_itself(record, phone, st, library, did):
                    library = _library(phone)
            did["stopped"] = self._stop.is_set()
            record.answered(record.left_over(library))
        finally:
            with self._lock:
                self._busy = False
                self._said = {"state": "idle"}
        return did

    def _one_by_itself(self, record: OnPhone, phone: str, st: PlaylistState, library: Library,
                       did: dict[str, Any]) -> bool:
        """Did it change something on the phone?"""
        if record.missing_here(st):
            did["missing"].append(str(st.data.get("name") or st.folder))
            return False
        plan = record.plan(st, library)
        if not plan.on_phone or not plan.songs:
            return False            # somebody deleted it there, so it doesn't come back by itself
        did["better"] += len(plan.replace)
        plan.send = [s for s in plan.send if s.size <= MAX_SIZE]
        if not (plan.send or plan.retag or plan.taken_out or plan.reorder or plan.rename or plan.new_cover):
            return False
        size = sum(s.size for s in plan.send)
        free = self._free(phone) if size else None
        if free is not None and size + _SPARE > free:
            did["full"].append(plan.name)
            return False
        where = {"folder": st.folder, "name": plan.name, "by_itself": True}
        self._say(**where, state="sending", done=0, total=len(plan.send), title="", percent=0)
        left = {i: library.songs[i].title for i in plan.taken_out if i in library.songs}
        self._send(record, phone, plan, library, [], where, better=False, ask=left)
        done = self.about()
        did["sent"] += done["sent"]
        did["refused"] += done["refused"]
        did["lists"].append(plan.name)
        return True

    def answer(self, output_dir: Path, which: str, delete: bool) -> None:
        """Keep or delete what left the playlists meanwhile. Only what is in no playlist there by now."""
        record = on_phone.phones(output_dir).get(which)
        if record is None:
            raise PhoneError("Nothing was sent to that iPhone yet.")
        if not delete:
            with self._lock:
                if self._busy:
                    raise BusyError("The iPhone is being updated. Wait until it is done.")
            record.answered({})
            return
        if other := other_program():
            raise PhoneError(other)

        def work() -> None:
            phone = next((p for p, _ in phones_there() if phone_file(output_dir, p).stem == which), None)
            if phone is None:
                raise NotReadyError(_NOT_FOUND)
            now = OnPhone(output_dir, phone)
            gone = now.left_over(_library(phone))
            if gone:
                _run("delete", *gone, "--yes", "--device", phone)
            now.answered({})
            self._say(state="deleted", deleted=list(gone.values()))
            _logger.info(f"✅ iPhone: {len(gone)} songs deleted that had left their playlists")

        self._start(work, state="deleting")

    def _send(self, record: OnPhone, phone: str, plan: Plan, library: Library, leaving: list[str],
              where: dict[str, Any], better: bool = True, ask: dict[str, str] | None = None) -> None:
        todo = plan.send + (plan.replace if better else [])
        arrived: dict[str, str] = {}
        refused: list[str] = []
        size, sent = max(1, sum(s.size for s in todo)), 0
        start = 0
        for some in _groups(todo):
            if self._stop.is_set():
                break
            before = set(library.songs)
            told: dict[str, str] = {}
            with tempfile.TemporaryDirectory(prefix="multi-mp3-iphone-") as tmp:
                names = {}
                for i, s in enumerate(some):
                    path = _staged(s, Path(tmp) / f"{start + i + 1:04d}{s.path.suffix}", plan.name)
                    names[path.name] = s

                def say(p: dict[str, Any], names: dict[str, Song] = names, start: int = start,
                        sent: int = sent, told: dict[str, str] = told) -> None:
                    if p.get("phase") != "insert":
                        return
                    now = p.get("current") or {}
                    song = names.get(Path(str(now.get("path") or "")).name)
                    if song and now.get("track_id"):
                        told[song.key] = str(now["track_id"])
                    with self._lock:
                        self._said.update(done=start + int(p.get("done") or 0),
                                          percent=min(99, round(100 * (sent + (p.get("bytes_done") or 0)) / size)))
                        if song:
                            self._said["title"] = song.title

                said = self._push(rustunes_path(Path(tmp).resolve()), phone, say, library.covers).get("sync", {})
            library = _library(phone)
            for s in some:
                number = self._its_number(library, s, told.get(s.key), before, set(arrived.values()))
                if number:
                    arrived[s.key] = number
                    record.arrived(plan, s, number)
                else:
                    refused.append(s.title)
            for left_out in said.get("skipped") or []:
                _logger.warning(f"⚠️ iPhone: {left_out.get('path')} was left out: {left_out.get('reason')}")
            if bare := said.get("covers_left_out"):
                _logger.warning(f"⚠️ iPhone: {bare} songs went over without their cover")
            sent += sum(s.size for s in some)
            with self._lock:
                self._said.update(done=start + len(some), percent=min(99, round(100 * sent / size)))
            start += len(some)

        with self._lock:
            self._said.update(title="", finishing=True)
        order = plan.order(arrived)
        there = library.lists.get(plan.on_phone)
        playlist, covered = plan.on_phone, ""
        if order and (there is None or list(there.songs) != order or plan.rename or plan.new_cover):
            playlist, covered = self._write_playlist(phone, plan.on_phone, plan.name, order, rename=plan.rename,
                                                     picture=plan.picture)
        # The better copy takes the old one's place in the other playlists too, or they would lose the song
        instead = {s.phone: arrived[s.key] for s in plan.replace if s.key in arrived}
        for list_id in plan.also_in:
            other = library.lists.get(list_id)
            if other and other.can_change and instead.keys() & set(other.songs):
                self._write_playlist(phone, other.id, other.name, [instead.get(i, i) for i in other.songs])
        fixed = {i for p in library.lists.values() if not p.can_change for i in p.songs}
        gone = [i for i in instead if i not in fixed] + ([] if self._stop.is_set() else leaving)
        if gone:
            _run("delete", *gone, "--yes", "--device", phone)
        if playlist:
            record.settled(plan, playlist, order, ask, cover=covered)
        # Last: one that was refused held up the whole playlist
        same_artist = []
        for s in [] if self._stop.is_set() else plan.retag:
            if not self._retag(phone, s, library):
                same_artist.append(s.title)
            record.arrived(plan, s, s.phone)
        self._say(**where, state="done", sent=len(arrived), total=len(todo), songs=len(order),
                  refused=refused, same_artist=same_artist,
                  deleted=len(gone) - len(instead) if leaving and not self._stop.is_set() else 0,
                  stopped=self._stop.is_set() and len(arrived) + len(refused) < len(todo))
        _logger.info(f"✅ iPhone: {len(arrived)} of {len(todo)} songs sent for {plan.name}")

    @staticmethod
    def _retag(phone: str, song: Song, library: Library) -> bool:
        """The title and artist it has here. False when the artist there has to stay: the phone has each artist once,
        so another name for this song's would be another name for all of theirs, and rustunes refuses that."""
        title, artist = read_tag(song.path, "TIT2") or song.title, read_tag(song.path, "TPE1") or song.artist
        try:
            _run("metadata", "set", song.phone, "--title", title, *(["--artist", artist] if artist else []),
                 "--yes", "--device", phone)
        except SharedArtistError:
            there = library.songs.get(song.phone)
            if there is None or there.title != title:
                _run("metadata", "set", song.phone, "--title", title, "--yes", "--device", phone)
            return False
        return True

    def _push(self, folder: str, phone: str, say: Callable[[dict[str, Any]], None],
              covers: bool) -> dict[str, dict[str, Any]]:
        """The first time rustunes meets a phone with music on it, it reads all of that once, and keeps a record
        here. Only reads, but it took six minutes for 325 songs, so the page says what it is doing."""
        # A playlist's songs often have its name as their album, and without this only the first one's cover went over
        push = ("push", folder, *(["--song-covers"] if covers else []), "--device", phone)
        try:
            return _run(*push, say=say)
        except NoRecordError:
            _logger.info("⏳ iPhone: reading what is on it. This is needed once")
        with self._lock:
            self._said["reading"] = 0
        _run("pull", "--device", phone, say=self._reading)
        with self._lock:
            self._said.pop("reading", None)
        return _run(*push, say=say)

    @staticmethod
    def _its_number(library: Library, song: Song, told: str | None, before: set[str], others: set[str]) -> str | None:
        """Which song there is the one just sent. One that arrived and isn't recognised would go over again
        at the next press, so there are three ways: what rustunes said, name and length, and the name alone."""
        new = {i for i in library.songs if i not in before and i not in others}
        if told in new:
            return told
        found = [f.id for f in library.find(song.title, song.artist, song.path) if f.id not in others]
        if sure := [i for i in found if i in new]:
            return sure[0]
        called = [i for i in new if plain_name(library.songs[i].title) == plain_name(song.title)]
        if len(called) == 1:
            return called[0]
        # rustunes knows a song by its sound, and doesn't send one that was there under another number
        return next((i for i in found if i != song.phone), None)

    @staticmethod
    def _write_playlist(phone: str, list_id: str, name: str, songs: Iterable[str], rename: bool = False,
                        picture: Path | None = None) -> tuple[str, str]:
        """Its number there, and the picture's if that went along. That goes with every change, not only when it is
        a new one: nobody knows yet whether the phone keeps a cover that a change doesn't name (#397)."""
        # resolve(): a Mac's temporary folder is behind a link, and rustunes follows none
        with tempfile.TemporaryDirectory(prefix="multi-mp3-iphone-") as tmp:
            numbers = Path(tmp) / "songs.txt"
            numbers.write_text("\n".join(songs) + "\n", encoding="utf-8")
            what = ["update", list_id, *(["--rename", name] if rename else [])] if list_id else ["create", name]
            cover = _square(picture, Path(tmp) / "cover.jpg") if picture else None
            said = _run("playlist", *what, "--tracks-from", rustunes_path(numbers.resolve()),
                        *(["--cover", rustunes_path(cover.resolve())] if cover else []), "--yes", "--device", phone)
        wrote = said.get("playlist_write", {})
        return str(wrote.get("playlist_id") or list_id), str(wrote.get("cover") or "")


def _square(picture: Path, to: Path) -> Path | None:
    """The cover as the phone shows it: square, and a JPEG, whatever the service gave us (YouTube's are wide, and can
    be WebP). None when that doesn't work: the playlist is worth more than its picture."""
    if not (ffmpeg := shutil.which("ffmpeg")):
        return None
    with suppress(OSError, subprocess.SubprocessError):
        subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", str(picture), "-frames:v", "1", "-vf",
                        "crop='min(iw,ih)':'min(iw,ih)',scale=600:600", "-pix_fmt", "yuvj420p", "-q:v", "2", str(to)],
                       check=True, capture_output=True, env=subprocess_env(), timeout=60)
        return to
    _logger.warning(f"⚠️ iPhone: the cover {picture.name} can't be used, so the playlist goes without it")
    return None


def _library(phone: str, say: Callable[[dict[str, Any]], None] | None = None) -> Library:
    lists = _run("playlist", "list", "--json", "--device", phone, say=say, limit=_LOOK_LIMIT).get("playlists")
    # An older rustunes leaves the songs out, and each reading copies the phone's whole library
    tracks = {"data": lists} if lists and "tracks" in lists else _run(
        "library", "list", "--json", "--device", phone, say=say, limit=_LOOK_LIMIT).get("library_list")
    if tracks is None or lists is None:
        raise PhoneError("The iPhone didn’t say what is on it. Unplug it, plug it in again and try once more.")
    return Library.read(tracks, lists)


def _groups(songs: list[Song]) -> Iterator[list[Song]]:
    group: list[Song] = []
    for s in songs:
        if group and (len(group) == _AT_ONCE or sum(g.size for g in group) + s.size > _SIZE_AT_ONCE):
            yield group
            group = []
        group.append(s)
    if group:
        yield group


def _titles(songs: list[Song]) -> list[str]:
    return [s.title for s in songs]
