"""Where things sit under downloads/, besides the playlists' own folders.

One name, one place: the cleanup, the web page and both download lanes have to
agree on them. The table in CLAUDE.md ("downloads/ layout") says what each one
is for, and tests/test_layout.py holds the two together. Renaming one leaves
what earlier runs put there behind.
"""

from __future__ import annotations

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

# Under PARTIAL_DIR, beside the engine's folder per provider. What is in here
# can be the only copy of a song: never cleaned up.
SET_ASIDE = "spotify-set-aside"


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


def web_file(output_dir: Path, name: str) -> Path:
    return output_dir / WEB_DIR / name
