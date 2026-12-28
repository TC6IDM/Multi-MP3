"""A song from a link a person gave for it (#41): the app took the wrong version, or found none.

The link goes in the song's record (`chosen`), so a run that has to download the song
again takes it from there: not from its own service, not from a search, and not as a
copy of what another playlist has.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src import loudness
from src.downloaders.ytdlp_engine import YtDlpEngine, classify
from src.finisher import finish_file
from src.folders import foreign_files, is_foreign
from src.models import PROVIDER_LABELS
from src.naming import plan_for
from src.songfile import replace_file
from src.state import DONE, PlaylistState, StateStore
from src.tidy import free_name, replace_superseded
from src.utils import disk_is_full, provider_for

_YOUTUBE = re.compile(
    r"https?://(?:(?:www\.|m\.|music\.)?youtube\.com/(?:watch\?(?:[^\s#]*&)?v=|shorts/|live/|embed/)|youtu\.be/)"
    r"([\w-]{11})(?![\w-])\S*", re.IGNORECASE)
_SOUNDCLOUD = re.compile(
    r"https?://(?:(?:www|m)\.)?soundcloud\.com/([\w-]+)/([\w-]+)(?:/(s-\w+))?/?(?:[?#]\S*)?", re.IGNORECASE)
_SHORT = re.compile(r"https?://on\.soundcloud\.com/\w+", re.IGNORECASE)          # what the phone app shares
_A_LIST = re.compile(r"soundcloud\.com/[\w-]+/sets/|youtube\.com/playlist\?", re.IGNORECASE)
# soundcloud.com/somebody/likes is a list as well
_PAGES = {"sets", "tracks", "albums", "likes", "reposts", "popular-tracks", "following", "followers"}


class LinkError(ValueError):
    """Not a link to one song. Says so in a sentence."""


def song_link(text: str) -> str:
    """The link as the engine gets it, with nothing left in it but the song."""
    text = text.strip()
    if m := _YOUTUBE.fullmatch(text):
        return f"https://www.youtube.com/watch?v={m[1]}"
    m = _SOUNDCLOUD.fullmatch(text)
    if m and m[2].lower() not in _PAGES:
        secret = m[3] or next(iter(re.findall(r"secret_token=(s-\w+)", text)), "")
        return f"https://soundcloud.com/{m[1]}/{m[2]}" + (f"/{secret}" if secret else "")
    if _SHORT.fullmatch(text):
        return text
    raise LinkError("That is a whole playlist. Paste the link to one song." if m or _A_LIST.search(text)
                    else "Paste the link to a song on YouTube or SoundCloud.")


class ChosenLinks:
    """Downloads them, for the lanes and for the page, at the pace of the service each is on."""

    def __init__(self, engine: Callable[[str], YtDlpEngine], logger: logging.Logger) -> None:
        self._new_engine = engine
        self._engines: dict[str, YtDlpEngine] = {}
        self._lock = threading.Lock()
        self.logger = logger

    def download(self, url: str, name: str) -> tuple[Path, dict[str, Any]]:
        """The song, in staging, and what its record keeps about where it came from."""
        provider = provider_for(url) or ""
        with self._lock:
            if provider not in self._engines:
                self._engines[provider] = self._new_engine(provider)
            engine = self._engines[provider]
        path, info = engine.fetch_one(url, re.sub(r"[^\w-]+", "_", name)[:80])
        return path, {"url": str(info.get("webpage_url") or url), "title": str(info.get("title") or ""),
                      "channel": str(info.get("channel") or info.get("uploader") or ""), "by_hand": True}

    def put(self, store: StateStore, st: PlaylistState, key: str, url: str) -> Path:
        """Download the song and give it its place in the playlist. Until then nothing has
        changed: the file that was there stays when any of it fails."""
        t = st.track(key)
        if t is None or not st.folder:
            raise LookupError(key)
        staged, match = self.download(url, f"{st.key[-8:]}-{key}")
        return self.place(store, st, key, staged, {"match": match, "chosen": url})

    def place(self, store: StateStore, st: PlaylistState, key: str, staged: Path, keep: dict[str, Any]) -> Path:
        """Finish a song that is in staging and give it its place. `keep`: what its record keeps about it."""
        t = {k: v for k, v in (st.track(key) or {}).items() if k != "match"}
        plan = plan_for(st, {**t, **keep}, suffix=staged.suffix)
        done = dict(keep)
        try:
            finished = finish_file(staged, plan.tags, level=loudness.enabled(), target=loudness.target_lufs())
            done |= {"tagged": plan.sig, "gain": finished.gain, "target": finished.target}
        except Exception as e:          # the next run sees to it, like for any other song
            self.logger.warning(f"⚠️ {staged.name}: couldn't tag or level it ({e}) — keeping it as downloaded")
        target = st.root / st.folder / (plan.name or staged.name)
        if is_foreign(target, foreign_files(store, st)):
            target = free_name(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(staged, target)
        replace_superseded(st, key, target)
        st.mark(key, DONE, file=target, **done)
        return target


def what_went_wrong(e: Exception, url: str) -> str:
    """For the page: a sentence instead of yt-dlp's words."""
    if isinstance(e, LinkError):
        return str(e)
    label = PROVIDER_LABELS.get(provider_for(url) or "", "The site")
    if isinstance(e, OSError) and not isinstance(e, ConnectionError | TimeoutError) and e.filename \
            and not disk_is_full(e):
        return "It was downloaded, but the old file couldn’t be replaced. Is it open in a player or CopyTrans?"
    f = classify(e)
    return {"unavailable": "There is no song at that link: it was removed, is private, or the link is wrong.",
            "drm": f"{label} only streams that one encrypted, so it can’t be downloaded. Try another link.",
            "rate_limited": f"{label} is refusing downloads for now. Try again in a few minutes.",
            "forbidden": f"{label} refused. Try again in a few minutes, or another link.",
            "full": "The disk with your songs on it is full. Make some room and try again.",
            "cancelled": "Stopped.",
            }.get(f.kind) or f"It couldn’t be downloaded: {f.message[:200]}"
