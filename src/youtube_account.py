"""A YouTube account to download with when YouTube refuses a guest (#367).

Linked on System, by signing in in a window of its own (src/youtube_window.py) or with a cookies.txt.
It is used only when a guest is refused ("confirm you're not a bot", an age limit): the owner's pick,
because YouTube can block an account that downloads a lot. YOUTUBE_COOKIES (#52) goes before it, and is
used for every song, as it always was.

The cookies are a login. They are in one file in this user's own folder, never in the songs folder (which
can be a network drive), a log, a command line or an answer of the server.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from src.layout import real_place
from src.utils import write_safely

_HOME = Path.home() / ("AppData/Local/Multi-MP3" if sys.platform == "win32" else ".config/multi-mp3")
FILE = _HOME / "youtube-account.json"
# Refusals in a row, signed in, before the sign-in counts as no longer accepted
TOO_MANY = 3

# One cookie in a cookies.txt: domain, subdomains, path, https, expiry, name, value.
_COOKIE = re.compile(r"(?:#HttpOnly_)?\.?(?:[\w-]+\.)*youtube\.com(?:\t[^\t]*){3}\t\d*(?:\.\d+)?(?:\t[^\t]*){2}", re.I)
_BOT, _AGE = "not a bot", "confirm your age"


NOBODY = "Nobody was signed in to YouTube there. Sign in first, and then try again."


class AccountError(ValueError):
    """Says in a sentence why this can't be linked."""


def _youtubes(text: str) -> str:
    """Only YouTube's lines of a cookies.txt: an export often has every site's, and yt-dlp
    prints a line it can't read, value and all."""
    lines = [line for line in text.splitlines() if _COOKIE.fullmatch(line)]
    return "\n".join(["# Netscape HTTP Cookie File", *lines, ""]) if lines else ""


def youtube_cookies(output_dir: Path, logger: logging.Logger | None = None) -> str:
    """The YouTube cookies in the file YOUTUBE_COOKIES names, for videos that
    want a signed-in, grown-up viewer. "" when there are none.

    A relative path is looked for in the downloads folder too, the one place both
    Docker containers can see.
    """
    wanted = os.getenv("YOUTUBE_COOKIES", "").strip()
    if not wanted:
        return ""
    why = "there is no such file"
    for path in (Path(wanted).expanduser(), real_place(output_dir) / wanted):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as e:
            why = f"it can't be read ({type(e).__name__})"
            break
        if cookies := _youtubes(text):
            return cookies
        why = "it has no YouTube cookies in cookies.txt format"
        break
    if logger is not None:
        logger.warning(f"⚠️ YOUTUBE_COOKIES is set to {wanted}, but {why}. Going on without")
    return ""


# ── The linked account ──────────────────────────────────────────────────

def _read() -> dict[str, Any]:
    with suppress(OSError, ValueError):
        kept = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(kept, dict) and isinstance(kept.get("cookies"), str):
            return kept
    return {}


def _write(kept: dict[str, Any]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":                     # Windows keeps other users out of LOCALAPPDATA by itself
        FILE.parent.chmod(0o700)
    write_safely(FILE, json.dumps(kept).encode("utf-8"))
    if os.name != "nt":
        FILE.chmod(0o600)


def link(text: str) -> None:
    """Keep the YouTube sign-in in this cookies.txt. Raises AccountError when there is none in it."""
    cookies = _youtubes(text)
    if not cookies:
        raise AccountError("That file has no YouTube cookies in it. It has to be a cookies.txt, exported while "
                           "YouTube was open.")
    names = {line.split("\t")[5] for line in cookies.splitlines()[1:]}
    # What yt-dlp goes by. Everybody who opens YouTube gets cookies, also without an account
    if "LOGIN_INFO" not in names or not names & {"SAPISID", "__Secure-1PAPISID", "__Secure-3PAPISID"}:
        raise AccountError(NOBODY)
    try:
        _write({"linked": time.time(), "cookies": cookies})
    except OSError as e:
        raise AccountError(f"The sign-in couldn't be saved: {e.strerror or e}") from e


def unlink() -> None:
    FILE.unlink(missing_ok=True)


def about() -> dict[str, Any]:
    """For the page: is there one, since when, and does YouTube still take it. Never the cookies."""
    kept = _read()
    return {"linked": kept.get("linked"), "refused": bool(kept.get("refused"))}


def _usable() -> str:
    kept = _read()
    return "" if kept.get("refused") else str(kept.get("cookies") or "")


class Account:
    """Which sign-in YouTube gets, for one run. Shared by everything in it that asks YouTube."""

    def __init__(self, output_dir: Path, tell: Callable[[bool], None] | None = None) -> None:
        self._own = youtube_cookies(output_dir)
        self._tell = tell               # told once: YouTube refuses; is there an account?
        self._lock = threading.Lock()
        self._guest_refused = False
        self._refusals = 0
        self._told = False

    def cookies(self, signed_in: bool = False) -> str:
        """For the next request. "" is a guest. `signed_in`: this song needs the account (an age limit)."""
        if self._own:
            return self._own
        # Read each time: somebody can link an account while the run is going
        return _usable() if signed_in or self._guest_refused else ""

    def again(self, message: str, used: str, songs: int = 1) -> bool:
        """After a failure with the cookies `used`: is there a sign-in to try the same song with?
        `songs`: how many in a row failed that way."""
        bot = _BOT in message.lower()
        if self._own or not (bot or _AGE in message.lower()):
            return False
        with self._lock:
            usable = _usable()
            if bot and not used:
                self._guest_refused = True
            if usable and usable != used:
                return True
            if not bot:
                return False
            if used and usable:
                self._refusals += songs
                if self._refusals < TOO_MANY:
                    return False
                with suppress(OSError):
                    _write({**_read(), "refused": time.time()})
            first, self._told = not self._told, True
        if first and self._tell is not None:
            self._tell(bool(_read()))
        return False

    def worked(self, used: str) -> None:
        if used:
            self._refusals = 0
