"""Can we still get at the folder with the songs, and at the internet?

A network drive drops out, and every file on it looks deleted: all of a playlist's
songs would have been downloaded again. The router restarts, and every song left in a
run failed one by one. And a drive in another box has its own clock (#307).
"""

from __future__ import annotations

import logging
import os
import re
import socket
import tempfile
import threading
import time
from pathlib import Path
from typing import Protocol
from urllib.request import getproxies

# What "no connection at all" looks like, from Python, curl and Windows. A service that
# is down, or slow, says something else.
_OFFLINE = re.compile(r"getaddrinfo failed|failed to resolve|name resolution|could not resolve|"
                      r"name or service not known|nodename nor servname|no address associated|"
                      r"network is (?:unreachable|down)|no route to host|winerror 100(?:50|51|65)|errno 11001", re.I)
# One of them answering is enough: a network can block a service
_HOSTS = ("www.youtube.com", "soundcloud.com", "open.spotify.com")
_LOOK_EVERY = 10.0
PATIENCE = 300.0            # seconds: a router that restarts, or a laptop between two networks

ONLINE, BACK, AWAY = "online", "back", "away"
NO_INTERNET = "No internet connection"


class _Stop(Protocol):
    def is_set(self) -> bool: ...
    def wait(self, timeout: float) -> bool: ...


def folder_is_there(folder: Path) -> bool:
    """Can the folder be read? A drive that dropped out can't, whatever is asked of it."""
    try:
        with os.scandir(folder) as entries:
            next(entries, None)
        return True
    except OSError:
        return False


def disk_time(folder: Path) -> float:
    """What time it is for the files in this folder. On a network drive that is the
    other computer's clock, and comparing its files with ours called new songs old."""
    try:
        with tempfile.TemporaryFile(dir=folder) as f:
            f.write(b"?")
            f.flush()
            return os.fstat(f.fileno()).st_mtime
    except OSError:
        return time.time()


def looks_offline(why: str) -> bool:
    return _OFFLINE.search(why) is not None


def is_online() -> bool:
    if getproxies().get("https"):
        return True                 # only the proxy could tell
    for host in _HOSTS:
        try:
            socket.create_connection((host, 443), timeout=5).close()
            return True
        except OSError:
            continue
    return False


class Internet:
    """One for all lanes of a run, so that an outage is said once and waited for once."""

    def __init__(self, logger: logging.Logger, patience: float = PATIENCE) -> None:
        self.logger = logger
        self.patience = patience
        self._lock = threading.Lock()
        self._gave_up = False

    def is_away(self) -> bool:
        """Still nothing, after waiting for it once?"""
        return self._gave_up and not is_online()

    def outage(self, stop: _Stop) -> str:
        """Something couldn't be reached. ONLINE: that wasn't the connection. BACK: it was,
        so ask again. AWAY: it still is (or Stop was pressed), so leave the rest to do."""
        with self._lock:
            if stop.is_set():
                return AWAY
            if is_online():
                self._gave_up = False
                return ONLINE
            if self._gave_up:
                return AWAY
            until = time.monotonic() + self.patience
            if self.patience:
                self.logger.warning(f"📡 {NO_INTERNET}. Waiting up to {max(1, round(self.patience / 60))} min for it")
            while (left := until - time.monotonic()) > 0:
                if stop.wait(min(_LOOK_EVERY, left)):
                    return AWAY
                if is_online():
                    self.logger.info("📡 The internet is back. Carrying on")
                    return BACK
            self._gave_up = True
            self.logger.error(f"🛑 {NO_INTERNET}, so this run stops here. "
                              f"Everything not downloaded yet is still to do: run again once it is back")
            return AWAY
