"""What kind of page a link leads to, told from its address alone (#305).

Somebody pastes what they have open: a channel, their Liked Songs, a page of playlists.
Some of those can never be read, and "didn't answer, the next run checks it" is no help
with that. Others are everything somebody ever put online, which nobody should start on
by accident.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from src.utils import provider_for

_NOT_A_PLAYLIST = "There is no playlist on this page. Open the playlist itself, and paste its link."
_A_LIST_OF_LISTS = "This page is a list of playlists. Open one of them, and paste its link."

_CHANNEL = re.compile(r"^/(?:@[^/]+|(?:channel|c|user)/[^/]+)(?:/(\w+))?/?$")
_LISTS_ON_A_CHANNEL = {"playlists", "releases", "podcasts", "courses"}
_NO_SONGS_ON_A_CHANNEL = {"community", "posts", "about", "store", "search", "channels", "membership"}
_ALL_OF_A_USER = {"", "tracks", "likes", "reposts", "popular-tracks", "spotlight"}
# Pages of SoundCloud's own, where a user's name would be
_SOUNDCLOUDS = {"discover", "stream", "feed", "search", "charts", "upload", "messages", "notifications",
                "settings", "pages", "people", "library"}


def cant_read(url: str) -> str:
    """Why this can never be a playlist here, in a sentence. "" when it may be one."""
    at = urlparse(url)
    path = at.path.rstrip("/")
    parts = path.lower().strip("/").split("/")
    provider = provider_for(url)
    if provider == "youtube":
        listed = parse_qs(at.query).get("list", [""])[0]
        if listed in ("LL", "LM", "WL"):
            return ("YouTube shows this list only to you. Put its songs in a playlist of your own, "
                    "make that Unlisted, and paste its link.")
        if listed:
            return ""
        channel = _CHANNEL.match(path)
        tab = (channel[1] or "").lower() if channel else ""
        if tab in _LISTS_ON_A_CHANNEL:
            return _A_LIST_OF_LISTS
        if tab in _NO_SONGS_ON_A_CHANNEL or parts[0] in ("results", "feed", "hashtag", "gaming", "premium", ""):
            return _NOT_A_PLAYLIST
    elif provider == "soundcloud":
        if parts[0] == "you":
            return ("This address shows each person their own page. Paste the one with your name in it, "
                    "like soundcloud.com/your-name/likes.")
        if parts[1:] in (["sets"], ["albums"]):
            return _A_LIST_OF_LISTS
        if parts[0] in _SOUNDCLOUDS and "sets" not in parts:
            return _NOT_A_PLAYLIST
        if parts[1:] in (["followers"], ["following"], ["comments"]):
            return _NOT_A_PLAYLIST
    elif provider == "applemusic":
        if "library" in parts:
            return ("Only you can open this link. In the Music app, choose Share and then Copy Link "
                    "on the playlist, and paste that.")
        if "artist" in parts:
            return "Apple Music’s artist pages can’t be read. Paste the link of an album or a playlist."
        if not {"playlist", "album", "song"} & set(parts):
            return _NOT_A_PLAYLIST
    elif provider == "spotify":
        if "collection" in parts:
            return ("Spotify shows Liked Songs only to you, so this link doesn’t work for anybody else. "
                    "On the Links tab, “Spotify Liked Songs” brings them in from a file.")
        if {"show", "episode"} & set(parts):
            return "This is a podcast, and only music can be downloaded."
        if not {"playlist", "album", "artist", "track"} & set(parts):
            return _NOT_A_PLAYLIST
    return ""


def is_mix(url: str) -> bool:
    """A YouTube Mix. It can be read, but it never ends and is another one each time, so every
    run would move its songs out and fetch others. YouTube Music's own playlists start alike."""
    listed = parse_qs(urlparse(url).query).get("list", [""])[0]
    return provider_for(url) == "youtube" and listed.startswith("RD") and not listed.startswith("RDCLAK")


def why_not(url: str) -> str:
    """The same as cant_read, and what is better not added either."""
    if is_mix(url):
        one = " For only this video, leave out “&list=” and what follows." if "v=" in url else ""
        return ("This is a Mix, and YouTube makes up another one each time. "
                f"Save it as a playlist first, and paste that link.{one}")
    return cant_read(url)


def is_everything(url: str) -> bool:
    """A channel, a user or an artist: all they ever put online, and what they add later."""
    at = urlparse(url)
    provider = provider_for(url)
    parts = at.path.lower().strip("/").split("/")
    if provider == "youtube":
        return "list=" not in at.query and _CHANNEL.match(at.path) is not None
    if provider == "soundcloud":
        return parts[0] not in _SOUNDCLOUDS and len(parts) == 1 or len(parts) == 2 and parts[1] in _ALL_OF_A_USER
    return provider == "spotify" and "artist" in parts


def videos_of(url: str) -> str:
    """The Videos tab of a channel whose first page this is, else "". That page has no videos:
    yt-dlp gives its tabs, Videos and Shorts, which counted as two songs."""
    at = urlparse(url)
    channel = _CHANNEL.match(at.path)
    if provider_for(url) != "youtube" or "list=" in at.query or channel is None:
        return ""
    home = (channel[1] or "").lower()
    if home not in ("", "featured"):
        return ""
    path = at.path.rstrip("/")
    return at._replace(path=f"{path[:-len(home)].rstrip('/') if home else path}/videos", query="").geturl()


_LIST = re.compile(r"soundcloud\.com/[^/?]+/(?:sets|albums)/|youtube\.com/(?:playlist\?|@|channel/|c/|user/)")


def is_list(entry: dict[str, Any]) -> bool:
    """Is this entry of a page a playlist itself? Taken for a song, all of it came down as
    that one song: the likes of a SoundCloud user have sets in them, a channel its tabs."""
    return (entry.get("_type") in ("playlist", "multi_video") or "entries" in entry
            or str(entry.get("ie_key") or "") in ("YoutubeTab", "YoutubePlaylist", "SoundcloudSet")
            or _LIST.search(str(entry.get("url") or "")) is not None)
