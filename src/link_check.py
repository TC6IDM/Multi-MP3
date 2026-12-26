"""What is behind a link before it is added: its name, how many songs, whose, and the cover (#33).

A private playlist or a typo was found out minutes into a run, between the real
failures. One request for each link, and nothing is written down.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from src import liked
from src.coordinator import ENGINE_DOWNLOADERS
from src.covers import as_data_uri
from src.downloaders.ytdlp_engine import YtDlpEngine, classify, is_gone
from src.link_kinds import is_everything, why_not
from src.links import LinkEntry
from src.models import ENGINE_PROVIDERS, PROVIDER_LABELS
from src.ratelimit import AdaptiveRateLimiter
from src.settings import lane
from src.state import StateStore
from src.tui import DownloadProgress

# Of a pasted list, the first ones. SoundCloud allows about 600 requests in ten minutes.
MOST = 8
AT_ONCE = 3

_KIND = re.compile(r"/(album|artist|track|song)s?/", re.IGNORECASE)


def check(found: list[LinkEntry], output_dir: Path, logger: logging.Logger, running: bool) -> list[dict[str, Any]]:
    """For each link its `state`: "found" (with name, songs, by and cover), "gone", "unfit"
    when it leads to no playlist at all, or "later" when nobody was asked or nobody answered.
    `why` says it in a sentence. `all`: everything of a channel, a user or an artist, which
    the page asks about once more (#305)."""
    def one(at: int) -> dict[str, Any]:
        return {**look(at), "all": is_everything(found[at].url)}

    def look(at: int) -> dict[str, Any]:
        e = found[at]
        label = PROVIDER_LABELS[e.provider]
        if liked.is_liked(e.url) and (songs := liked.songs(output_dir)):
            return {"state": "found", "name": liked.NAME, "songs": len(songs), "more": False, "by": "", "cover": ""}
        if why := why_not(e.url):
            return {"state": "unfit", "name": "Not a playlist", "why": why}
        if e.provider == "spotify" and is_everything(e.url):
            return _later(e, "Every album and single of this artist, often hundreds of songs. "
                             "They come with the first run.")
        if e.provider not in ENGINE_PROVIDERS:
            return _later(e, "Its name and songs come with the first run.")
        if at >= MOST:
            return _later(e, f"Only the first {MOST} links are checked. The first run checks this one.")
        if running and e.provider == "soundcloud":
            # It blocks who asks too much, and the run needs what it allows
            return _later(e, "Not checked while a run is going, to spare SoundCloud. The next run checks it.")
        try:
            return _look(e, output_dir, logger)
        except Exception as error:
            f = classify(error)
            logger.info(f"🔎 Couldn't check {e.url}: {f.message[:300]}")
            if is_gone(f):
                return {"state": "gone", "name": "Nothing at this link",
                        "why": f"{label} has no playlist here. It was deleted, is private, or the link is wrong."}
            return _later(e, f"{label} didn’t answer, so nobody knows yet. The first run checks it.")

    with ThreadPoolExecutor(max_workers=AT_ONCE, thread_name_prefix="check") as pool:
        return list(pool.map(one, range(len(found))))


def _later(e: LinkEntry, why: str) -> dict[str, Any]:
    kind = _KIND.search(e.url)
    what = {"track": "song"}.get(kind[1].lower(), kind[1].lower()) if kind else "playlist"
    return {"state": "later", "name": f"{PROVIDER_LABELS[e.provider]} {what}", "why": why}


def _look(e: LinkEntry, output_dir: Path, logger: logging.Logger) -> dict[str, Any]:
    pace = lane("youtube" if e.provider == "applemusic" else e.provider)     # Apple Music has none of its own
    limiter = AdaptiveRateLimiter(e.provider, rate=pace.rate, min_rate=pace.min_rate, max_rate=pace.max_rate)
    profile = ENGINE_DOWNLOADERS[e.provider](output_dir, logger).profile(pace, limiter)
    engine = YtDlpEngine(profile, output_dir, logger, StateStore(output_dir), DownloadProgress(enabled=False))
    seen = engine.peek(e.url)
    if is_everything(e.url) and not seen.songs:
        return {"state": "unfit", "name": " ".join(seen.name.split()), "why": "There are no songs on this page."}
    return {"state": "found", "name": " ".join(seen.name.split()), "songs": seen.songs, "more": seen.more,
            "by": seen.by, "cover": as_data_uri(seen.cover_url, logger)}
