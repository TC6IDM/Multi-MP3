"""Where things sit under downloads/, besides the playlists' own folders.

One name, one place: the cleanup, the web page and both download lanes have to
agree on them. The table in CLAUDE.md ("downloads/ layout") says what each one
is for, and tests/test_layout.py holds the two together. Renaming one leaves
what earlier runs put there behind.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

REMOVED_DIR = "_removed"            # songs that left their playlist, by folder
STATE_DIR = ".state"
ARCHIVE_DIR = ".archive"
CACHE_DIR = ".cache"
PARTIAL_DIR = ".partial"
METADATA_DIR = ".metadata"
ICONS_DIR = ".icons"
ERRORS_DIR = ".errors"
WEB_DIR = ".web"
DOUBLES_DIR = ".doubles"             # songs a combination has from another of its playlists

# Under PARTIAL_DIR, beside the engine's folder per provider. What is in here
# can be the only copy of a song: never cleaned up.
SET_ASIDE = "spotify-set-aside"


# A dry run works on a copy of the downloads folder, with empty files for songs
# (src/preview.py). Which folder that copy stands for, for what depends on the real
# one: how long a song's name may be, and a cookies.txt that isn't copied.
_stands_for: dict[Path, Path] = {}


@contextmanager
def standing_for(copy: Path, real: Path) -> Iterator[None]:
    _stands_for[copy] = real
    try:
        yield
    finally:
        del _stands_for[copy]


def real_place(path: Path) -> Path:
    for copy, real in list(_stands_for.items()):
        if path.is_relative_to(copy):
            return real / path.relative_to(copy)
    return path


def cache_file(output_dir: Path, name: str) -> Path:
    return output_dir / CACHE_DIR / name


def ytdlp_cache(output_dir: Path) -> str:
    """yt-dlp's own cache. The engine and the YouTube search share it."""
    return str(cache_file(output_dir.resolve(), "yt-dlp"))


def staging(output_dir: Path, provider: str) -> Path:
    """Where the engine downloads, before a finished file is moved into place."""
    return output_dir / PARTIAL_DIR / provider


def set_aside(output_dir: Path, key: str) -> Path:
    return output_dir / PARTIAL_DIR / SET_ASIDE / key


def icon_for(output_dir: Path, folder: str) -> Path:
    """A playlist's cover. A folder can be nested; its last part names the picture."""
    return output_dir / ICONS_DIR / f"{Path(folder).name}.jpg"


def metadata_for(output_dir: Path, name: str) -> Path:
    return output_dir / METADATA_DIR / f"{name}.json"


def playlist_file(output_dir: Path, folder: str) -> Path:
    """A playlist's .m3u8, beside its folder."""
    return output_dir / f"{folder}.m3u8"


def liked_file(output_dir: Path) -> Path:
    """The songs of Spotify's Liked Songs, from the file a person brought in (src/liked.py)."""
    return output_dir / STATE_DIR / "liked-songs.json"


def phone_file(output_dir: Path, phone: str) -> Path:
    """What is on this iPhone (src/on_phone.py). Its number identifies somebody's device, so only a hash of it."""
    return output_dir / STATE_DIR / f"iphone-{hashlib.sha256(phone.encode()).hexdigest()[:12]}.json"


def combining_file(output_dir: Path) -> Path:
    """What is being moved for a combination, until every record knows (src/combining.py)."""
    return output_dir / STATE_DIR / "combining.json"


def web_file(output_dir: Path, name: str) -> Path:
    return output_dir / WEB_DIR / name
