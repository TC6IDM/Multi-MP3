"""Song files as the app sees them: which files are songs, how one is replaced, and their tags.

Two containers, one vocabulary. Tags are named by their ID3 frame everywhere
(TIT2 title, TSOT sort title, …), because that is what the records and plans
have always used; an .m4a keeps the same values in MP4 atoms, the ones the
iPhone test used (#16: title, artist, album, cover and the sort title's order
all came through CopyTrans into Apple Music).
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any

from src.layout import real_place

# What a downloaded song can be. A playlist may hold both: changing the format
# never converts or re-downloads what is already there.
SONG_SUFFIXES = (".mp3", ".m4a")
MEDIA_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4"}
# "(0001) Title.m4a" now; "0001 Uploader - Title.mp3" from earlier versions. The
# space matters: without it "24K Magic.mp3" was song number 24.
NUMBER_PREFIX = re.compile(r"^\s*\(?(\d+)\)?\s")

_ATOMS = {
    "TIT2": "\xa9nam", "TPE1": "\xa9ART", "TALB": "\xa9alb", "TPE2": "aART",
    "TRCK": "trkn", "TPOS": "disk", "TSOT": "sonm", "USLT": "\xa9lyr",
}
_FREEFORM = "----:com.apple.iTunes:"


def is_song(path: Path) -> bool:
    return path.suffix.lower() in SONG_SUFFIXES


# ── Files on their way somewhere ────────────────────────────────────────

# Every rewrite goes to a hidden file beside the real one and is swapped in when
# complete. A crash can leave one behind: half a copy of something that is still
# there, so maintenance.cleanup deletes whatever temp_files() finds.
FINISHING = ".finishing"        # tags and volume (finisher.finish_file)
COPYING = ".copying"            # a copy into another playlist or folder
RECOVERING = ".recovering"      # a YouTube search's download, with yt-dlp's own endings after it
# Not one of them: a song parked while two swap names (tidy_playlist). It is the
# only copy there is, so nothing may ever sweep it.
PARKED_PREFIX = ".tidy-"


# Windows refuses a path of 260 characters or more: with a long playlist name in
# front of it, a long song name failed as "file not found" (#74). A PC can have
# that limit switched off, but the programs that open the songs may still have it.
PATH_LIMIT = 259 if os.name == "nt" else None
# Kept free after the name: what the longest temporary one adds, a search's
# ".recovering" and yt-dlp's endings. "_removed\\" and " (2)" need less.
_SPARE = 30
_SHORTEST = 24          # "(0001) " and enough of a title to recognise


def _width(text: str) -> int:
    """How long Windows finds it: an emoji counts as two."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _room(folder: Path) -> int | None:
    """The longest a song's name, without its ending, can be in this folder."""
    return None if PATH_LIMIT is None else PATH_LIMIT - _SPARE - len(".m4a") - _width(str(real_place(folder)))


def fit_name(stem: str, folder: Path) -> str:
    """A song's name, without its ending, cut to what fits in `folder`."""
    room = _room(folder)
    if room is None or _width(stem) <= room:
        return stem
    while _width(stem) > max(room, _SHORTEST):
        stem = stem[:-1]
    return stem.rstrip(" .")


def too_long(folder: Path) -> bool:
    """Is there no room left for any song's name in this folder?"""
    room = _room(folder)
    return room is not None and room < _SHORTEST


def temp_path(path: Path, suffix: str) -> Path:
    return path.with_name(f".{path.name}{suffix}")


def temp_files(output_dir: Path) -> list[Path]:
    """Leftover temp files in the playlist folders."""
    found: list[Path] = []
    for pattern in (f"*/.*{FINISHING}", f"*/.*{COPYING}", f"*/.*{RECOVERING}.*"):
        found += [p for p in output_dir.glob(pattern) if not p.name.startswith(PARKED_PREFIX)]
    return found


def replace_file(tmp: Path, path: Path, attempts: int = 5) -> None:
    """os.replace, retried: Windows refuses while a player has the file open."""
    for attempt in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.3 * (attempt + 1))


def song_suffix(name: str | Path | None) -> str:
    """The suffix a song keeps when it is renamed; .mp3 when there is no file yet."""
    suffix = Path(name).suffix.lower() if name else ""
    return suffix if suffix in SONG_SUFFIXES else ".mp3"


def _is_mp4(path: Path) -> bool:
    """By content, not by name: tags are written to temp files
    (".Song.m4a.finishing"), whose suffix says nothing."""
    try:
        with path.open("rb") as f:
            return f.read(8)[4:] == b"ftyp"
    except OSError:
        return False


# ── MP4 atoms ───────────────────────────────────────────────────────────

def _atom(frame_id: str) -> str:
    return _FREEFORM + frame_id[5:] if frame_id.startswith("TXXX:") else _ATOMS[frame_id]


def _atom_text(atom: str, values: Any) -> str:
    if not values:
        return ""
    if atom in ("trkn", "disk"):
        number, total = values[0]
        return f"{number}/{total}" if total else str(number)
    if atom.startswith(_FREEFORM):
        return bytes(values[0]).decode("utf-8", "replace")
    return "/".join(str(v) for v in values)


def _atom_value(atom: str, text: str) -> list[Any]:
    from mutagen.mp4 import MP4FreeForm

    if atom in ("trkn", "disk"):
        number, _, total = text.partition("/")
        return [(int(number), int(total or 0))]
    if atom.startswith(_FREEFORM):
        return [MP4FreeForm(text.encode("utf-8"))]
    return [text]


# ── Reading and writing ─────────────────────────────────────────────────

def _id3_text(frame: Any) -> str:
    if frame.FrameID == "USLT":
        return str(frame.text)          # one text, where the others have a list
    return "/".join(str(x) for x in getattr(frame, "text", []) or [])


def _reader(path: Path) -> Any:
    """frame id → its text ("" if absent). Raises if the file has no readable tags."""
    if _is_mp4(path):
        from mutagen.mp4 import MP4

        atoms: Any = MP4(path).tags or {}
        return lambda frame_id: _atom_text(_atom(frame_id), atoms.get(_atom(frame_id)))
    from mutagen.id3 import ID3

    id3 = ID3(path, translate=False)
    return lambda frame_id: _id3_text(frames[0]) if (frames := id3.getall(frame_id)) else ""


def read_tag(path: Path, frame_id: str) -> str:
    try:
        return str(_reader(path)(frame_id))
    except Exception:
        return ""


def seconds(path: Path) -> float | None:
    """How long the song in this file is."""
    try:
        info: Any
        if _is_mp4(path):
            from mutagen.mp4 import MP4

            info = MP4(path).info
        else:
            from mutagen.mp3 import MP3

            info = MP3(path).info
        return float(info.length) or None
    except Exception:
        return None


def audio_hash(path: Path) -> str:
    """The same for two files with the same audio, whatever their tags and cover. All of it when the file
    can't be made out, so a change is then always seen."""
    size = path.stat().st_size
    parts: list[tuple[int, int]] = []           # (from, to)
    with path.open("rb") as f:
        if _is_mp4(path):
            at = 0
            while at + 8 <= size:
                f.seek(at)
                head = f.read(16)
                length, start = int.from_bytes(head[:4], "big"), 8
                if length == 1:
                    length, start = int.from_bytes(head[8:16], "big"), 16
                end = size if length == 0 else at + length
                if end < at + start or end > size:
                    parts = []
                    break
                if head[4:8] == b"mdat":
                    parts.append((at + start, end))
                at = end
        else:
            head = f.read(10)
            begin = 0
            if head[:3] == b"ID3" and len(head) == 10:
                begin = 10 + sum((b & 0x7F) << s for b, s in zip(head[6:], (21, 14, 7, 0), strict=True))
            f.seek(max(0, size - 128))
            end = size - 128 if f.read(3) == b"TAG" else size
            if begin < end:
                parts.append((begin, end))
        said = hashlib.sha256()
        for begin, end in parts or [(0, size)]:
            f.seek(begin)
            left = end - begin
            while left > 0 and (some := f.read(min(left, 1 << 20))):
                said.update(some)
                left -= len(some)
    return said.hexdigest()[:16]


def tags_differ(path: Path, tags: dict[str, str]) -> bool:
    try:
        read = _reader(path)
    except Exception:
        return bool(tags)
    return any(read(frame_id) != value for frame_id, value in tags.items())


def write_tags(path: Path, tags: dict[str, str]) -> None:
    """Set these tags, leaving every other one (artwork included) alone."""
    if _is_mp4(path):
        _write_mp4(path, tags)
    else:
        _write_id3(path, tags)


def read_cover(path: Path) -> bytes | None:
    """The picture in this file. None when it has none, or can't be read."""
    try:
        if _is_mp4(path):
            from mutagen.mp4 import MP4

            atoms: Any = MP4(path).tags or {}
            return bytes(atoms["covr"][0]) if atoms.get("covr") else None
        from mutagen.id3 import ID3

        pictures = ID3(path, translate=False).getall("APIC")
        return bytes(pictures[0].data) if pictures else None
    except Exception:
        return None


def write_cover(path: Path, picture: bytes) -> None:
    """Make this JPEG or PNG the song's only picture, leaving every other tag alone."""
    jpeg = picture.startswith(b"\xff\xd8\xff")
    if _is_mp4(path):
        from mutagen.mp4 import MP4, MP4Cover

        mp4: Any = MP4(path)
        if mp4.tags is None:
            mp4.add_tags()
        mp4.tags["covr"] = [MP4Cover(picture, MP4Cover.FORMAT_JPEG if jpeg else MP4Cover.FORMAT_PNG)]
        mp4.save()
        return
    from mutagen.id3 import APIC

    id3, version = _open_id3(path)
    id3.delall("APIC")
    # encoding 0 (Latin-1), the one every version of the tag has; 3: the front cover
    id3.add(APIC(encoding=0, mime="image/jpeg" if jpeg else "image/png", type=3, desc="", data=picture))
    id3.save(path, v2_version=version)


def _write_mp4(path: Path, tags: dict[str, str]) -> None:
    from mutagen.mp4 import MP4

    mp4: Any = MP4(path)
    if mp4.tags is None:
        mp4.add_tags()
    for frame_id, value in tags.items():
        atom = _atom(frame_id)
        if value:
            mp4.tags[atom] = _atom_value(atom, value)
        else:
            mp4.tags.pop(atom, None)
    mp4.save()


def _open_id3(path: Path) -> tuple[Any, int]:
    """The tags, and the version to save them in: their own. The library is ID3v2.3, which is what
    iTunes writes, and iTunes puts its sort title (TSOT) in v2.3 tags too —
    but mutagen's v2.3 conversion strips TSOT as v2.4-only, so tags are read
    untranslated and written back as they came.
    """
    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        id3 = ID3(path, translate=False)
        version = 4 if id3.version >= (2, 4, 0) else 3
        if id3.version < (2, 3, 0):
            id3, version = ID3(path), 4      # v2.2 frames can't be written as v2.3
    except ID3NoHeaderError:
        id3, version = ID3(), 3
    return id3, version


def _write_id3(path: Path, tags: dict[str, str]) -> None:
    from mutagen.id3 import TXXX, USLT, Frames

    id3, version = _open_id3(path)
    for frame_id, value in tags.items():
        id3.delall(frame_id)
        if not value:
            continue
        if frame_id.startswith("TXXX:"):
            id3.add(TXXX(encoding=3, desc=frame_id[5:], text=[value]))
        elif frame_id == "USLT":
            id3.add(USLT(encoding=3, lang="XXX", desc="", text=value))      # XXX: language not said
        else:
            id3.add(Frames[frame_id](encoding=3, text=[value]))
    id3.save(path, v2_version=version)
