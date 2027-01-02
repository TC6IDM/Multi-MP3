"""Apple Music playlists (#47): the list from the public page, every song from YouTube.

Apple's own streams are encrypted and never touched. The page a shared playlist opens
as carries the list as JSON: title, artists, length, and how many songs there are.
Each song is then searched for as if its source couldn't deliver it (YtDlpEngine._from_youtube).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from src.downloaders import page as web
from src.downloaders.page import PageError
from src.downloaders.ytdlp_engine import SONG_ARTISTS, EngineProfile
from src.ratelimit import AdaptiveRateLimiter
from src.settings import Audio, Lane

# The country and the name in the address are optional: only the id counts
_LINK = re.compile(r"music\.apple\.com/(?:([a-z]{2})/)?(playlist|album|song)/(?:[^/?#]+/)?"
                   r"(pl\.[\w.-]+|\d+)(?=[/?#]|$)", re.I)
_ONE_SONG = re.compile(r"[?&]i=(\d+)")
_LENGTH = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")      # PT4M34S


def read_playlist(link: str) -> dict[str, Any]:
    """The playlist, album or song at this link, in the form yt-dlp gives the engine."""
    m = _LINK.search(link)
    if m is None:
        raise PageError("only shared Apple Music playlists, albums and songs can be read. For a playlist of your own, "
                        "use Share > Copy Link in the Music app")
    country, kind, apple_id = (m[1] or "us").lower(), m[2].lower(), m[3]
    one = _ONE_SONG.search(link) if kind == "album" else None
    address = f"https://music.apple.com/{country}/{kind}/{apple_id}"
    page = web.fetch(address)
    try:
        info = _song_page(page, apple_id) if kind == "song" else _list_page(page, apple_id, one[1] if one else "")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
        raise PageError(f"Apple Music's page looks different from before ({type(e).__name__}: {e})") from e
    # What yt-dlp wants to know of any playlist
    return {**info, "extractor": "applemusic", "extractor_key": "AppleMusic", "webpage_url": address}


def _sections(page: str) -> list[dict[str, Any]]:
    return list(web.script_json(page, 'id="serialized-server-data"')["data"][0]["data"]["sections"])


def _list_page(page: str, apple_id: str, one: str) -> dict[str, Any]:
    sections = _sections(page)
    header = next(s for s in sections if s.get("itemKind") == "containerDetailHeaderLockup")["items"][0]
    # An album has a section for each of its discs
    entries = [_entry(t) for s in sections if s.get("itemKind") == "trackLockup" for t in s["items"]]
    if not apple_id.startswith("pl."):          # an album's songs have no picture each: it is the album's
        entries = [{**e, "thumbnail": e["thumbnail"] or _picture(header)} for e in entries]
    if one:
        entries = [e for e in entries if e["id"] == one]
    if not entries:
        raise PageError("Apple Music's page has no songs for it")
    return {
        "_type": "playlist", "id": one or apple_id, "title": entries[0]["title"] if one else str(header["title"]),
        "uploader": ", ".join(str(x["title"]) for x in header.get("subtitleLinks") or []) or None,
        "thumbnail": _picture(header), "entries": entries,
        "playlist_count": len(entries) if one else int(header.get("trackCount") or 0),
    }


def _entry(t: dict[str, Any]) -> dict[str, Any]:
    song = t["contentDescriptor"]
    return {
        "id": str(song["identifiers"]["storeAdamID"]), "url": song.get("url"), "title": str(t["title"]),
        # One by one. artistName has them as a text, "KAROL G, Judeline & rusowsky", which can't be taken apart
        SONG_ARTISTS: [str(x["title"]) for x in t.get("subtitleLinks") or []] or [str(t.get("artistName") or "")],
        "duration": (t.get("duration") or 0) / 1000, "explicit": bool(t.get("showExplicitBadge")),
        "thumbnail": _picture(t),
    }


def _song_page(page: str, apple_id: str) -> dict[str, Any]:
    song = next(s for s in _sections(page) if s.get("itemKind") == "songDetailHeader")["items"][0]
    said = web.script_json(page, 'type="application/ld+json"')      # only here it says how long the song is
    length = _LENGTH.fullmatch(str((said.get("audio") or {}).get("duration") or ""))
    hours, minutes, seconds = (int(x or 0) for x in length.groups()) if length else (0, 0, 0)
    entry = _entry({**song, "subtitleLinks": song.get("artistLinks"), "artistName": song.get("artists"),
                    "duration": (hours * 3600 + minutes * 60 + seconds) * 1000,
                    "contentDescriptor": {"identifiers": {"storeAdamID": apple_id}}})
    return {"_type": "playlist", "id": apple_id, "title": entry["title"], "thumbnail": _picture(song),
            "uploader": ", ".join(entry[SONG_ARTISTS]), "entries": [entry], "playlist_count": 1}


def _picture(item: dict[str, Any]) -> str | None:
    url = ((item.get("artwork") or {}).get("dictionary") or {}).get("url")
    return str(url).replace("{w}x{h}", "600x600").replace("{f}", "jpg") if url else None


class AppleMusicDownloader:
    """Apple Music playlists through the engine. yt-dlp itself never sees Apple Music."""

    OUTTMPL = "%(playlist)s/%(playlist_index)04d %(title)s.%(ext)s"

    def __init__(self, output_dir: Path, logger: logging.Logger, audio: Audio | None = None) -> None:
        self.audio = audio or Audio()

    def profile(self, lane: Lane, limiter: AdaptiveRateLimiter) -> EngineProfile:
        return EngineProfile(provider="applemusic", ydl_args=[], outtmpl=self.OUTTMPL, workers=lane.workers,
                             limiter=limiter, read_playlist=read_playlist)
