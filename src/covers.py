"""The picture each playlist has in the Library, and the one a song has at its own service."""

from __future__ import annotations

import base64
import logging
import threading
from contextlib import suppress
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from src.layout import icon_for
from src.state import PlaylistState
from src.utils import BROWSER_UA

MAX_BYTES = 5_000_000


_TYPES = {b"\xff\xd8\xff": "jpeg", b"\x89PNG": "png", b"RIFF": "webp"}


def _fetch(url: str) -> bytes:
    """Raises when there is no picture, or it is too big."""
    with urlopen(Request(url, headers={"User-Agent": BROWSER_UA}), timeout=15) as resp:
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"more than {MAX_BYTES // 1_000_000} MB")
    return bytes(data)


def _kind(data: bytes) -> str:
    return next((kind for start, kind in _TYPES.items() if data.startswith(start)), "")


def which_picture(url: str) -> str:
    """The same for one picture each time. Only the path says which it is: YouTube signs the rest anew."""
    with suppress(ValueError):
        return urlsplit(url).path
    return url


def song_cover(url: str, logger: logging.Logger) -> bytes | None:
    """A song's own cover, to put in its file (src/finisher.py). Only JPEG and PNG:
    an .m4a has no place for a WebP. None when it can't be had. Never raises."""
    try:
        if urlsplit(url).scheme != "https":
            return None
        data = _fetch(url)
    except Exception as e:
        logger.debug(f"Cover fetch failed: {e}")
        return None
    return data if _kind(data) in ("jpeg", "png") else None


def as_data_uri(url: str | None, logger: logging.Logger) -> str:
    """A picture the page can show without asking another site for it, or "". For a
    playlist that has no folder yet. Never raises."""
    if not url or urlsplit(url).scheme != "https":
        return ""
    try:
        data = _fetch(url)
    except Exception as e:
        logger.debug(f"Cover fetch failed: {e}")
        return ""
    kind = _kind(data)
    return f"data:image/{kind};base64,{base64.b64encode(data).decode()}" if kind else ""


def save_cover(st: PlaylistState, url: str | None, logger: logging.Logger,
               cancel: threading.Event | None = None) -> None:
    """Fetch a playlist's cover: once, and again when the source shows another one.
    One CDN request, not an API call.

    It can take the whole 15 s on a slow network, so call it when nothing is
    waiting for it. Never raises: a run is worth more than its picture.
    """
    if not url or not st.folder or (cancel is not None and cancel.is_set()):
        return
    picture = which_picture(url)
    if urlsplit(url).scheme != "https":         # every provider's are; urlopen would open a file:// as well
        logger.debug(f"Not fetching a cover from {url}")
        return
    target = icon_for(st.root, st.folder)
    if target.exists() and st.cover in ("", picture):
        if not st.cover:                # from before the record knew: taken for the one there is
            st.note_cover(picture)
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        data = _fetch(url)
        # In one step: half a picture from a cut write would be kept for good.
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        st.note_cover(picture)
    except Exception as e:
        logger.debug(f"Cover fetch failed: {e}")
