"""Is a song we found on YouTube really that song? AcoustID knows by listening (#46).

src/match.py goes by title, length and artist, so a sped-up edit cut to the right
length, or a re-upload with a skit in it, gets through. AcoustID (https://acoustid.org)
is a free, open collection of audio fingerprints and the recordings they belong to. It
is sent the fingerprint and the length, never the music.

It only ever raises a doubt: the file stays, and somebody has to listen. Much of
SoundCloud isn't in there, and then there is no verdict.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from src.match import Candidate, Want, fold, named_in, score, wanted
from src.tools import subprocess_env

_LOOKUP = "https://api.acoustid.org/v2/lookup"
_TIMEOUT = 15
_PAUSE = 0.5            # between two questions: they ask for 3 a second at most
_GIVE_UP = 3            # tries in a row without an answer, and the rest of the run goes without
_SURE = 0.8             # how alike AcoustID finds the two fingerprints, 0 to 1

SAME, OTHER, UNKNOWN = "same", "other", "unknown"


def _keys() -> tuple[str, str]:
    """The application's key and the person's own. A lookup needs both from 2027 on."""
    return os.getenv("ACOUSTID_KEY", "").strip(), os.getenv("ACOUSTID_USER_KEY", "").strip()


def trouble() -> str:
    """Why songs aren't checked although somebody set it up, or ""."""
    app, user = _keys()
    if not app and not user:
        return ""
    if not (app and user):
        missing = "ACOUSTID_USER_KEY" if app else "ACOUSTID_KEY"
        return f"{missing} isn't set. AcoustID needs both keys, so songs found on YouTube aren't checked."
    if not shutil.which("fpcalc"):
        return ("fpcalc isn't installed, so songs found on YouTube aren't checked with AcoustID. "
                "The README says how to get it.")
    return ""


def enabled() -> bool:
    return any(_keys()) and not trouble()


def fingerprint(path: Path) -> tuple[int, str]:
    """(length in seconds, fingerprint) of a song. Raises OSError or ValueError."""
    try:
        done = subprocess.run(["fpcalc", "-json", str(path)], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=120, env=subprocess_env())
    except subprocess.TimeoutExpired as e:
        raise OSError("fpcalc took longer than 2 minutes") from e
    if done.returncode:
        why = done.stderr.decode("utf-8", "replace").strip()
        raise ValueError(why[:200] or f"fpcalc ended with {done.returncode}")
    said = json.loads(done.stdout)
    return round(float(said["duration"])), str(said["fingerprint"])


def verdict(want: Want, results: list[Any], channel: str = "") -> dict[str, str]:
    """What AcoustID's answer means for the song we wanted: {"verdict": …, "as": "Artist - Title"}.
    `channel`: whose upload it is."""
    names = []
    for r in results:
        if isinstance(r, dict) and float(r.get("score") or 0) >= _SURE:
            for rec in r.get("recordings") or []:
                by = ", ".join(a["name"] for a in rec.get("artists") or [] if a.get("name"))
                if rec.get("title"):
                    names.append((by, rec["title"]))
    # People fill it, and a recording can be there under several names: one that fits is enough
    if any(_fits(want, artist, title) for artist, title in names):
        return {"verdict": SAME}
    # "宇多田ヒカル" is Utada Hikaru, and nobody here can tell
    if not names or any(fold(title).isascii() != fold(want.title).isascii() for _, title in names):
        return {"verdict": UNKNOWN}
    # IN PARALLEL's "GET ON IT", from their own channel, was "Grinderman - Get It On" to
    # AcoustID (#287). They know their song better. Another song or version of theirs is a doubt.
    if _own_channel(want, channel) and not any(named_in(a, by) for a in want.artists for by, _ in names):
        return {"verdict": UNKNOWN}
    return {"verdict": OTHER, "as": " - ".join(filter(None, names[0]))[:200]}


def _own_channel(want: Want, channel: str) -> bool:
    name = fold(channel).removesuffix(" - topic").replace(" ", "").removesuffix("vevo")
    return bool(name) and name in {fold(a).replace(" ", "") for a in want.artists}


def _fits(want: Want, artist: str, title: str) -> bool:
    # No lengths: an album's version can be a little longer
    asked = Want(want.title, want.artists, by_uploader=want.by_uploader)
    differs = score(asked, Candidate("", f"{artist} - {title}" if artist else title)).differs
    if differs == "artist":
        return want.by_uploader             # its producer or a label, as often as not
    return not differs or differs == "title" and named_in(title, want.title)


class Recogniser:
    """Asked by the Finisher's threads. One per run."""

    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger
        self._lock = threading.Lock()       # one question at a time
        self._asked = 0.0
        self._unanswered = 0

    def for_track(self, provider: str, t: dict[str, Any], path: Path) -> dict[str, str] | None:
        """For the Finisher: a track on record, and its file. None to ask again next run."""
        if self._unanswered >= _GIVE_UP:
            return None
        want = wanted(provider, t)
        if not want.title:
            return None
        try:
            length, print_ = fingerprint(path)
        except (OSError, ValueError, KeyError) as e:
            self.logger.debug(f"No fingerprint of {path.name}: {e}")
            return None if isinstance(e, OSError) else {"verdict": UNKNOWN}
        try:
            with self._lock:
                if self._unanswered >= _GIVE_UP:
                    return None
                time.sleep(max(0.0, self._asked + _PAUSE - time.monotonic()))
                try:
                    results = self._ask(length, print_)
                    self._unanswered = 0
                finally:
                    self._asked = time.monotonic()
        except HTTPError as e:
            # A wrong key stays wrong, and "too many requests" only gets worse
            self._stop(_GIVE_UP if e.code < 500 else 1, _reason(e))
            return None
        except (OSError, ValueError) as e:          # URLError is an OSError, bad JSON a ValueError
            self._stop(1, str(e))
            return None
        return verdict(want, results, str((t.get("match") or {}).get("channel") or ""))

    def _stop(self, tries: int, why: str) -> None:
        with self._lock:
            was, self._unanswered = self._unanswered, self._unanswered + tries
        if was < _GIVE_UP <= was + tries:
            self.logger.warning(f"⚠️ Songs found on YouTube aren't checked for now, AcoustID says: {why}. "
                                f"The next run tries again")

    def _ask(self, length: int, print_: str) -> list[Any]:
        app, user = _keys()
        body = gzip.compress(urlencode({"meta": "recordings", "duration": length, "fingerprint": print_}).encode())
        # The keys in headers, as they ask: an address ends up in logs
        request = Request(_LOOKUP, data=body, headers={
            "Acoustid-App-Key": app, "Acoustid-User-Key": user, "Content-Encoding": "gzip",
            "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "song-check/1.0"})
        with urlopen(request, timeout=_TIMEOUT) as resp:
            said = json.loads(resp.read(5_000_000))
        if not isinstance(said, dict) or said.get("status") != "ok" or not isinstance(said.get("results"), list):
            raise ValueError("an answer that makes no sense")
        return list(said["results"])


def _reason(e: HTTPError) -> str:
    """AcoustID's own words for it, which name the key that is wrong."""
    try:
        return str(json.loads(e.read(10_000))["error"]["message"])[:200]
    except (OSError, ValueError, KeyError, TypeError):
        return f"HTTP {e.code}"
