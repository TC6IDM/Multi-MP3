"""The iPhone is brought up to date by itself when it is plugged in (#390), once somebody switched that on for it.

A thread asks Apple's own service on this computer which iPhones are on a cable, every ten seconds and only while a
switch is on. What it then does, and what it leaves to a person, is `IPhone.bring_up_to_date`'s: it adds songs and
puts playlists in order, and deletes nothing.

It waits for a download, and for CopyTrans. A phone that is locked or doesn't trust this computer yet is asked again
until it answers. Once a phone is up to date it is left alone until it is plugged in again, or a download was running:
that may have brought new songs.
"""

from __future__ import annotations

import json
import logging
import plistlib
import socket
import struct
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any
from xml.parsers.expat import ExpatError

from src import iphone, on_phone
from src.iphone import BusyError, IPhone, NotReadyError, PhoneError
from src.layout import phone_file, web_file
from src.maintenance import in_docker
from src.utils import write_safely

_logger = logging.getLogger("multi-mp3")
_FILE = "iphone.json"
_EVERY = 10.0
_RARELY = 60.0              # a phone that charges on the desk all night stays locked
_PATIENCE = 6               # how often it is asked at the quick pace
_TRIES = 3                  # a lost connection, say. Then it waits for the next time it is plugged in
_DOWNLOADING = "It starts when the download is done."


def _service() -> socket.socket:
    if sys.platform == "win32":
        return socket.create_connection(("127.0.0.1", 27015), timeout=3)
    there = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    there.settimeout(3)
    try:
        there.connect("/var/run/usbmuxd")
    except OSError:
        there.close()
        raise
    return there


def _exactly(there: socket.socket, size: int) -> bytes:
    got = b""
    while len(got) < size:
        more = there.recv(size - len(got))
        if not more:
            raise OSError("the service hung up")
        got += more
    return got


def connected() -> set[str] | None:
    """The iPhones on a cable, without asking them anything. None: nothing on this computer can tell."""
    ask = plistlib.dumps({"MessageType": "ListDevices", "ClientVersionString": "multi-mp3", "ProgName": "multi-mp3"})
    try:
        with _service() as there:
            there.sendall(struct.pack("<IIII", 16 + len(ask), 1, 8, 1) + ask)
            size = struct.unpack("<I", _exactly(there, 16)[:4])[0]
            said = plistlib.loads(_exactly(there, max(0, min(size, 1 << 20) - 16)))
        phones = [d["Properties"] for d in said["DeviceList"]]
        # One that is only on the same Wi-Fi is listed too
        return {str(p["SerialNumber"]) for p in phones if p.get("ConnectionType", "USB") == "USB"}
    except (OSError, ValueError, ExpatError, KeyError, TypeError, AttributeError):
        return None


def _songs(n: int) -> str:
    return "1 song" if n == 1 else f"{n} songs"


def in_words(did: dict[str, Any]) -> str:
    """What an update did, in a sentence or two."""
    if did.get("error"):
        return str(did["error"])
    said = []
    if did.get("lists"):
        said.append(f"{_songs(did['sent'])} went over." if did.get("sent") else "The playlists were put in order.")
    if did.get("refused"):
        said.append(f"The iPhone didn’t take {_songs(len(did['refused']))}.")
    for name in did.get("full") or []:
        said.append(f"There isn’t enough room on it for the new songs of “{name}”.")
    for name in did.get("missing") or []:
        said.append(f"“{name}” was left as it is: some of its songs are missing on this computer.")
    return " ".join(said) or "Everything was up to date."


class PluggedIn:
    """One for the server."""

    def __init__(self, phone: IPhone) -> None:
        self.phone = phone
        self.waiting = ""                       # why it hasn't started yet, for the page
        self._done: set[str] = set()            # on the cable, and nothing to do for it until something changes
        self._tries = 0
        self._next = 0.0
        self._at = ""                           # the phone in hand
        self._name = ""
        self._trouble = ""                      # said once: when it gives up, or the cable came out
        self.tell: Callable[[str, str], None] | None = None     # a message by the clock: src/desktop.py
        self._file = threading.Lock()
        self._over = threading.Event()

    # ── The switches ────────────────────────────────────────────────────

    @staticmethod
    def _read(output_dir: Path) -> dict[str, dict[str, Any]]:
        with suppress(OSError, ValueError):
            kept = json.loads(web_file(output_dir, _FILE).read_text(encoding="utf-8"))
            if isinstance(kept, dict):
                return {k: v for k, v in kept.items() if isinstance(v, dict)}
        return {}

    def _note(self, output_dir: Path, which: str, **what: Any) -> None:
        with self._file:
            kept = self._read(output_dir)
            kept.setdefault(which, {}).update(what)
            web_file(output_dir, _FILE).parent.mkdir(parents=True, exist_ok=True)
            write_safely(web_file(output_dir, _FILE), json.dumps(kept, ensure_ascii=False).encode("utf-8"))

    def about(self, output_dir: Path) -> dict[str, Any]:
        """Every iPhone something was sent to, its switch, how the last time went, and what it asks."""
        kept = self._read(output_dir)
        phones = []
        for which, record in on_phone.phones(output_dir).items():
            mine = kept.get(which, {})
            did = mine.get("did")
            phones.append({"id": which, "name": record.name or "iPhone", "on": bool(mine.get("on")),
                           "at": mine.get("at"), "said": in_words(did) if isinstance(did, dict) else "",
                           "failed": bool(isinstance(did, dict) and did.get("error")),
                           "left": sorted(record.left.values())})
        return {"can": iphone.available(), "why": iphone.IN_DOCKER if in_docker() else "",
                "waiting": self.waiting, "phones": phones}

    def switch(self, output_dir: Path, which: str, on: bool) -> None:
        if which not in on_phone.phones(output_dir):
            raise PhoneError("Send a playlist to that iPhone first. From then on it can be updated by itself.")
        self._note(output_dir, which, on=on)
        self._again()

    def _again(self) -> None:
        self._done.clear()
        self._tries, self._next, self.waiting = 0, 0.0, ""

    # ── Looking ─────────────────────────────────────────────────────────

    def watch(self, output_dir: Callable[[], Path], busy: Callable[[], bool]) -> None:
        self._over = over = threading.Event()

        def go() -> None:
            while not over.wait(_EVERY):
                try:
                    self.look(output_dir(), busy)
                except Exception:       # or it would be off until the next start, with the switch on
                    _logger.exception("💥 iPhone, by itself")

        threading.Thread(target=go, name="plugged-in", daemon=True).start()

    def close(self) -> None:
        self._over.set()

    def look(self, output_dir: Path, busy: Callable[[], bool]) -> None:
        """One look: is there a phone to bring up to date, and is this the moment?"""
        on = {which for which, kept in self._read(output_dir).items() if kept.get("on")}
        if not on or not iphone.available():
            self.waiting = ""
            return
        here = connected()
        if not here:
            self._say_trouble()
            self._again()
            self.waiting = iphone.NO_SERVICE if here is None else ""
            return
        if busy():
            self._again()
            self.waiting = _DOWNLOADING
            return
        self._done &= here
        if here <= self._done:
            self.waiting = ""
            return
        if time.monotonic() < self._next:
            return
        if other := iphone.other_program():
            self.waiting = other
            return
        self._at = self._name = ""
        try:
            whole = True
            for number, name in iphone.phones_there():
                which = phone_file(output_dir, number).stem
                if which in on:
                    whole = self._update(output_dir, which, number, name, lambda: not busy()) and whole
            self._tries, self.waiting, self._trouble = 0, "", ""
            if whole:
                self._done |= here
        except BusyError:
            self.waiting = ""           # somebody is at it by hand
        except NotReadyError as e:
            self._tries += 1
            self._next = time.monotonic() + (0 if self._tries < _PATIENCE else _RARELY)
            self.waiting = str(e)
        except (PhoneError, OSError) as e:
            self._failed(output_dir, here, e)

    def _update(self, output_dir: Path, which: str, number: str, name: str, go_on: Callable[[], bool]) -> bool:
        _logger.info("⏳ iPhone: plugged in, looking for new songs")
        self.waiting, self._at, self._name = "", which, name
        before = self._read(output_dir).get(which, {}).get("did") or {}
        did = self.phone.bring_up_to_date(output_dir, number, name, go_on)
        if did["lists"] or did["full"] or did["missing"] or before.get("error"):
            self._note(output_dir, which, at=time.time(), did=did)
            self._say(name, in_words(did), list(on_phone.phones(output_dir)[which].left.values()), did)
        _logger.info(f"✅ iPhone: {in_words(did)}")
        return bool(did["whole"] or did["stopped"])         # Stop means stop, until it is plugged in again

    def _say(self, name: str, text: str, left: list[str], did: dict[str, Any]) -> None:
        if not self.tell:
            return
        if left:
            text += f" {_songs(len(left))} left the playlists here. Click to choose."
            self.tell(f"Delete {_songs(len(left))} from {name}?", text)
        elif did["full"] or did["missing"] or did["refused"]:
            self.tell(f"{name} didn’t get everything", text)
        else:
            self.tell(f"{name} is up to date", f"{text} You can unplug it." if did["whole"] else text)

    def _say_trouble(self) -> None:
        if self._trouble and self.tell:
            self.tell(*self._trouble.split("\n", 1))
        self._trouble = ""

    def _failed(self, output_dir: Path, here: set[str], e: Exception) -> None:
        """A file that was renamed meanwhile, or the cable. What arrived is on record, so the next try goes on."""
        self._tries += 1
        _logger.warning(f"⚠️ iPhone, by itself: {e}")
        why = str(e) if isinstance(e, PhoneError) else "A song couldn’t be read. The log has the details."
        if self._at:
            self._note(output_dir, self._at, at=time.time(), did={"error": why})
            self._trouble = f"{self._name} wasn’t updated\n{why}"
        if self._tries >= _TRIES:
            self._say_trouble()
            self._tries = 0
            self._done |= here
