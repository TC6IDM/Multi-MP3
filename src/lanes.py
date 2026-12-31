"""What every lane does the same way: the page's track list, and the lines a
playlist starts and ends with in the log. (Copying a song another playlist has
is dedupe.copy_duplicate; counting failures is health.record.)"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL
from src.state import DONE, FAILED, IGNORED, PENDING, UNAVAILABLE, PlaylistState, StateStore, playlist_key
from src.tidy import TidyReport
from src.tui import DownloadProgress


@dataclass
class Planned:
    """What a run would do for one playlist, from a lane's plan() (src/preview.py)."""
    provider: str
    link: str
    name: str
    gone: bool = False                  # at the source: a run skips it
    error: str = ""                     # why there is no telling
    st: PlaylistState | None = None     # the record as the run would have it before the first download
    folder: str = ""
    todo: list[dict[str, Any]] = field(default_factory=list)    # the songs it doesn't have
    again: int = 0                      # unavailable ones it would ask for once more
    tidied: TidyReport | None = None


def from_youtube(match: dict[str, Any] | None) -> dict[str, Any]:
    """What the page is told about a song that isn't its own service's: the video a search
    found for it, or the link a person gave (src/chosen.py), which nobody had to find."""
    if not match:
        return {}
    return {"match": match, **({} if match.get("by_hand") else {"recovered": True})}


def ui_tracks(st: PlaylistState, failed: str = "pending") -> list[dict[str, Any]]:
    """The track list the page shows. `failed` is what a song that failed counts
    as: "pending" at the start of a run that will try it again."""
    shown = {DONE: "downloaded", UNAVAILABLE: "unavailable", IGNORED: "ignored", FAILED: failed}
    rows = []
    for t in st.ordered():
        status = t.get("status", PENDING)
        rows.append({
            "num": t.get("index"), "title": t.get("title") or f"Track {t.get('index')}",
            "placeholder": not t.get("title"),  # the page replaces the made-up title when it learns the real one
            "artists": t.get("artists") or [], "id": t.get("id") or "", "key": t["key"],
            "status": shown.get(status, "pending"),
            "error": t.get("error") or "", "archived": status == DONE,
            **(from_youtube(t.get("match")) if status == DONE else {}),
        })
    return rows


def known_playlist(store: StateStore, provider: str, link: str) -> PlaylistState | None:
    """The record an earlier run left, without making it part of this run's totals."""
    st = store.load(provider, playlist_key(provider, link))
    return st if st is not None and st.ordered() else None


def show_gone(logger: logging.Logger, progress: DownloadProgress, label: str, link: str, st: PlaylistState) -> str:
    """Say that a playlist is gone at the source, and remember it. Returns its name."""
    s = st.summary()
    name = s["name"] or link
    if st.gone_at:
        since = time.strftime("%Y-%m-%d", time.localtime(st.gone_at))
        logger.info(f"⏭️ {label}: {name} — gone since {since}, so skipped. Its files are kept")
    else:
        st.update_meta(gone_at=time.time())
        st.save()
        logger.warning(f"⚠️ {label}: {name} is gone: deleted, or made private. Its files are kept, and runs skip it "
                       f"from now on. To look again, run it on its own, or press Check again in the Library")
    progress.link_started(st.provider, link, name, s["total"], queued=True)
    progress.link_metadata(st.provider, link, ui_tracks(st))
    return name


def log_start(logger: logging.Logger, label: str, name: str, st: PlaylistState, to_fetch: int, note: str) -> None:
    s = st.summary()
    logger.info(f"📋 {label}: {name} — {s['total']} tracks, {s['done']} done, {to_fetch} to fetch{note}")


def log_end(logger: logging.Logger, label: str, name: str, st: PlaylistState, cancelled: bool) -> int:
    """Say how a playlist ended. Returns its code."""
    s = st.summary()
    extra = f" · {s['unavailable']} unavailable" if s["unavailable"] else ""
    if s["left"] == 0:
        logger.info(f"✅ {label}: {name} — all {s['done']} tracks downloaded{extra}")
        return CODE_OK
    if cancelled:
        logger.info(f"⏹️ {label}: {name} — stopped at {s['done']}/{s['total']}, {s['left']} still to do")
        return CODE_CANCELLED
    logger.warning(f"⚠️ {label}: {name} — {s['done']}/{s['total']} done · {s['failed']} failed · "
                   f"{s['pending']} still to do{extra}. Re-run to continue from here.")
    return CODE_PARTIAL


def with_known(tracks: list[dict[str, Any]], known: list[dict[str, Any]], numbered: bool) -> list[dict[str, Any]]:
    """A service's own web page doesn't always show the whole playlist. Its tracks,
    and after them those the record has and the page hasn't. Some of these may have
    left the playlist, but nobody can tell: taking them for gone would sweep every
    song the page leaves out into _removed/. `numbered`: files are numbered by
    place (a playlist)."""
    on_record = {t["key"]: t for t in known}
    out = []
    for t in tracks:
        old = on_record.pop(t["key"], None)
        if old is not None and not numbered:        # the record has the real track number and disc
            t = {**t, **{f: old[f] for f in ("file_index", "disc") if old.get(f) is not None}}
        out.append(t)
    place = max((t["index"] for t in out), default=0)
    for t in on_record.values():
        place = max(place + 1, int(t.get("index") or 0))        # where it was, if that is still free
        out.append({**t, "index": place, "num": place, "file_index": place if numbered else t.get("file_index")})
    return out
