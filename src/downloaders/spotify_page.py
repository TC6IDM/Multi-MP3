"""A Spotify playlist's songs without spotdl, for when spotdl doesn't work (#48).

Spotify's embed page, the one other websites show in a frame, carries its songs as
JSON: one request, no login. Two things it can't do, both tried on real playlists:

  - It has the first 100 songs of a playlist (ten of an artist) and never says that
    there are more. So a song that isn't on it may well be in the playlist, and
    lanes.with_known() keeps every song the record has.
  - It has no album, disc or ISRC for a playlist's songs.
"""

from __future__ import annotations

import re
from typing import Any

from src.downloaders import page as web
from src.downloaders.page import PageError

SHOWN = 100                 # as many songs as the page has at most

_LINK = re.compile(r"\b(playlist|album|artist|track)[/:]([A-Za-z0-9]{22})\b")
# A no-break space comes after the comma between two artists. "Earth, Wind & Fire"
# has an ordinary one, and is one artist.
_NBSP = chr(0xA0)


def read_songs(link: str) -> list[dict[str, Any]]:
    """The songs of a Spotify link, as spotdl_runner.py would list them. Raises
    PageError, or OSError when Spotify can't be reached."""
    m = _LINK.search(link)
    if m is None:
        raise PageError("this isn't a link to a playlist, album, artist or song")
    kind, spotify_id = m.groups()
    return songs_from(web.fetch(f"https://open.spotify.com/embed/{kind}/{spotify_id}"), kind)


def songs_from(page: str, kind: str) -> list[dict[str, Any]]:
    try:
        props = web.script_json(page, 'id="__NEXT_DATA__"')["props"]["pageProps"]
        if props.get("status") == 404:      # the page itself still answers 200
            raise PageError("Spotify's public page doesn't have it either: it is private, gone, or the link is wrong")
        entity = props["state"]["data"]["entity"]
        songs = [_song(entity, entity, 1)] if kind == "track" else [
            _song(t, entity, i) for i, t in enumerate(entity["trackList"], 1)
            if t.get("entityType", "track") == "track"]         # a podcast's episode keeps its place, as with spotdl
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise PageError(f"Spotify's page looks different from before ({type(e).__name__}: {e})") from e
    if not songs:
        raise PageError("Spotify's page has no songs for it")
    return songs


def _song(t: dict[str, Any], entity: dict[str, Any], place: int) -> dict[str, Any]:
    by = [a["name"] for a in t["artists"]] if t.get("artists") else str(t.get("subtitle") or "").split("," + _NBSP)
    pictures = (entity.get("visualIdentity") or {}).get("image") or [{}]
    return {
        "name": str(t["title"]).replace(_NBSP, " ").strip(),
        "artists": [a.replace(_NBSP, " ").strip() for a in by if a.strip()],
        "song_id": str(t["uri"]).rsplit(":", 1)[-1],
        "url": f"https://open.spotify.com/track/{str(t['uri']).rsplit(':', 1)[-1]}",
        "duration": (t.get("duration") or 0) / 1000,
        "explicit": bool(t.get("isExplicit")),
        "list_name": str(entity.get("name") or ""),
        "list_position": place,
        "track_number": place,              # an album's; its discs count on from each other here
        "cover_url": pictures[0].get("url"),
    }
