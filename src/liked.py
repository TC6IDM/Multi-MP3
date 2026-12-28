"""Spotify's Liked Songs, brought in from a file (#314).

Only the person themselves can open that list, so there is no link to give spotdl. Two
files have the songs: the data Spotify sends everybody who asks (YourLibrary.json, in a
zip), and a CSV from Exportify. Spotify's also holds albums, shows and bans: only the
songs are read, and the file itself is never written anywhere.

What is kept (`layout.liked_file`) is the list, and it stands in for the playlist's page:
the Spotify lane hands it to spotdl as a file of songs, which spotdl takes in place of a
link. A newer file adds to it. Songs it hasn't got only leave when the person says so:
some tools stop at 500 songs, and nothing in their file tells.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from src.layout import cache_file, liked_file
from src.utils import provider_for, write_safely

URL = "https://open.spotify.com/collection/tracks"      # where Spotify shows them, to their owner
NAME = "Liked Songs"
MOST_BYTES = 30_000_000         # 10,000 songs are 2 MB from Spotify, 6 MB from Exportify

_TRACK = re.compile(r"(?:spotify:track:|https://open\.spotify\.com/(?:intl-\w+/)?track/)([A-Za-z0-9]{22})(?:\?.*)?")
_LOCAL = "spotify:local:"       # a file of their own, which Spotify only plays
_DAMAGED = "This file is damaged or only half there. Download it again."
# Exportify's two versions, and what others call them
_COLUMNS = {
    "name": ("track name", "title", "song", "name"),
    "artists": ("artist name(s)", "artist names", "artist name", "artists", "artist"),
    "ms": ("track duration (ms)", "duration (ms)", "duration_ms"),
    "added": ("added at",),
}
# spotdl's Song has to be given all of these. One that is null it looks up at Spotify.
_SPOTDLS = ("name", "artists", "artist", "genres", "disc_number", "disc_count", "album_name", "album_artist",
            "duration", "year", "date", "track_number", "tracks_count", "song_id", "explicit", "publisher", "url",
            "isrc", "cover_url", "copyright_text")


class FileError(ValueError):
    """Why this file can't be used, in a sentence for the page."""


@dataclass
class Found:
    songs: list[dict[str, Any]]     # id, name, artists, seconds, added
    unread: int = 0                 # lines that are no song we can tell
    local: int = 0


def is_liked(url: str) -> bool:
    return provider_for(url) == "spotify" and urlparse(url).path.rstrip("/") == "/collection/tracks"


# ── The file ─────────────────────────────────────────────────────────


def read(data: bytes) -> Found:
    if data[:4] == b"PK\x03\x04":
        data = _from_zip(data)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise FileError("This isn’t a file with songs. Choose the zip from Spotify, or a CSV.") from e
    found = _from_spotify(text) if text.lstrip()[:1] in ("{", "[") else _from_csv(text)
    once = {s["id"]: s for s in reversed(found.songs)}
    if not once:
        raise FileError("There are no Spotify songs in this file.")
    if all(s["added"] for s in found.songs):
        found.songs.sort(key=lambda s: s["added"])
    found.songs = [s for s in found.songs if once.pop(s["id"], None)]
    return found


def _from_zip(data: bytes) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            inside = next((i for i in z.infolist() if i.filename.rsplit("/", 1)[-1] == "YourLibrary.json"), None)
            if inside is None:
                raise FileError("There is no YourLibrary.json in this zip. "
                                "What to ask Spotify for is “Account data”, not the streaming history.")
            with z.open(inside) as f:
                text = f.read(MOST_BYTES + 1)       # the size a zip gives for it can be made up
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OSError) as e:
        raise FileError(_DAMAGED) from e
    if len(text) > MOST_BYTES:
        raise FileError(f"The list in this zip is over {MOST_BYTES // 1_000_000} MB, which is too much.")
    return text


def _from_spotify(text: str) -> Found:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise FileError(_DAMAGED) from e
    tracks = data.get("tracks") if isinstance(data, dict) else None
    if not isinstance(tracks, list):
        raise FileError("There are no liked songs in this file. The one to choose is YourLibrary.json.")
    found = Found([])
    for t in tracks:
        t = t if isinstance(t, dict) else {}
        _add(found, str(t.get("uri") or ""), str(t.get("track") or ""), [str(t.get("artist") or "")])
    return found


def _from_csv(text: str) -> Found:
    try:
        # strict: a file that ends in the middle of a quoted name is an error
        rows = [r for r in csv.reader(io.StringIO(text, newline=""), strict=True) if r]
    except csv.Error as e:
        raise FileError(_DAMAGED) from e
    head = [h.strip().lower() for h in rows[0]] if rows else []
    at = {what: next((head.index(n) for n in names if n in head), None) for what, names in _COLUMNS.items()}
    link = next((i for r in rows[1:] for i, cell in enumerate(r) if _TRACK.fullmatch(cell.strip())), None)
    if link is None:
        raise FileError("There are no Spotify songs in this file. It needs a column with each song’s Spotify link.")
    if at["name"] is None:
        raise FileError("There is no column “Track Name” in this file. Set Exportify to English, and export it again.")
    if len(rows[-1]) < len(head):
        raise FileError(_DAMAGED)
    found = Found([])
    for r in rows[1:]:
        def cell(what: str, r: list[str] = r) -> str:
            i = at[what]
            return r[i].strip() if i is not None else ""
        if len(r) != len(head):
            found.unread += 1
            continue
        ms = cell("ms")
        _add(found, r[link].strip(), cell("name"), _artists(cell("artists")),
             int(ms) / 1000 if ms.isdecimal() else None, cell("added"))
    return found


def _artists(cell: str) -> list[str]:
    """Exportify's one version puts ";" between them, the other "," and a backslash
    before a comma that belongs to a name."""
    return [a.replace("\\,", ",").strip() for a in (cell.split(";") if ";" in cell else re.split(r"(?<!\\),", cell))]


def _add(found: Found, link: str, name: str, artists: list[str],
         seconds: float | None = None, added: str = "") -> None:
    track = _TRACK.fullmatch(link)
    if link.startswith(_LOCAL):
        found.local += 1
    elif track is None or not name.strip():
        found.unread += 1
    else:
        found.songs.append({"id": track[1], "name": name.strip(), "artists": [a for a in artists if a],
                            "seconds": seconds, "added": added})


# ── The list we keep ─────────────────────────────────────────────────


def songs(output_dir: Path) -> list[dict[str, Any]]:
    try:
        return list(json.loads(liked_file(output_dir).read_text(encoding="utf-8"))["songs"])
    except (OSError, ValueError, KeyError, TypeError):
        return []


def bring_in(output_dir: Path, data: bytes, *, save: bool, drop: bool) -> dict[str, Any]:
    """What this file adds to the list, for the page to show. `save`: and add it.
    `drop`: the songs it hasn't got leave the list."""
    found = read(data)
    known = {s["id"]: s for s in songs(output_dir)}
    there = {s["id"]: s for s in found.songs}
    gone = [s for i, s in known.items() if i not in there]
    drop = drop and not found.unread        # the song it hasn't got may be the line we can't read
    if save:
        write_safely(liked_file(output_dir), json.dumps(
            {"songs": _merged(known, there, drop)}, ensure_ascii=False, indent=1).encode())
    return {"url": URL, "name": NAME, "songs": len(there), "new": sum(i not in known for i in there),
            "known": len(known), "gone": len(gone), "gone_names": [s["name"] for s in gone[:3]],
            "unread": found.unread, "local": found.local}


def _merged(known: dict[str, dict[str, Any]], there: dict[str, dict[str, Any]], drop: bool) -> list[dict[str, Any]]:
    """The place in here is the song's number, so it is the oldest like first: a new one
    gets the next number, and no other file is renamed and copied to the phone again.
    Spotify's own file has neither dates nor an order. With that, each keeps its place."""
    out = [{**s, **{k: v for k, v in there.get(i, {}).items() if v}}
           for i, s in known.items() if i in there or not drop]
    out += [s for i, s in there.items() if i not in known]
    if all(s["added"] for s in there.values()):
        out.sort(key=lambda s: str(s.get("added") or ""))
    return out


# ── For a run ────────────────────────────────────────────────────────


def listing(output_dir: Path) -> list[dict[str, Any]]:
    """The songs as spotdl_runner.py would list a playlist's."""
    kept = songs(output_dir)
    return [{"name": s["name"], "artists": s.get("artists") or [], "song_id": s["id"],
             "url": f"https://open.spotify.com/track/{s['id']}", "duration": s.get("seconds"),
             "list_name": NAME, "list_url": URL, "list_position": i, "list_length": len(kept)}
            for i, s in enumerate(kept, 1)]


def query_file(output_dir: Path, listed: list[dict[str, Any]]) -> Path:
    """The same for spotdl to read, which takes a .spotdl file where a link would go. Without
    artists and length: it keeps what it is given, and Spotify's own are complete."""
    given = ("name", "song_id", "url", "list_name", "list_url", "list_position", "list_length")
    path = cache_file(output_dir, "liked-songs.spotdl").resolve()       # spotdl runs in another folder
    write_safely(path, json.dumps([{**dict.fromkeys(_SPOTDLS), **{k: s[k] for k in given}} for s in listed]).encode())
    return path
