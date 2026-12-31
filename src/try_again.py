"""One missing song, tried again at once from its own row, without a run (#293).

"Try again" used to mark the song and start a run of its whole playlist: every other
song still to do came along, and the answer was somewhere in the Live tab.

It is looked for where a run would look: at its own service first, and on YouTube when
that has none to give. A service that refuses is left alone until its cooldown is over,
whatever is pressed meanwhile (each press is a new Coordinator, whose limiter knows
nothing of the last one), and the song's record stays as it was.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src import to_check
from src.downloaders.youtube import YouTubeMatcher
from src.downloaders.ytdlp_engine import PLACEHOLDER, Failure, YtDlpEngine, classify
from src.layout import staging
from src.models import PROVIDER_LABELS
from src.naming import plan_for
from src.ratelimit import AdaptiveRateLimiter
from src.state import FAILED, UNAVAILABLE, PlaylistState

# A refusal without a cooldown of its own (a 403): not at once again either.
LEAST_WAIT = 60.0
_until: dict[str, float] = {}       # provider → when it may be asked again


class StillMissingError(RuntimeError):
    """Looked for and not found. Says so in a sentence for the page; `error` is for the record."""

    def __init__(self, sentence: str, error: str, drm: bool = False) -> None:
        super().__init__(sentence)
        self.error, self.drm = error, drm


class RefusedError(RuntimeError):
    """The service wants to be left alone for now: that says nothing about the song."""

    def __init__(self, provider: str) -> None:
        minutes = max(1, math.ceil((_until.get(provider, 0) - time.monotonic()) / 60))
        self.when = f"Try again in {minutes} minute{'' if minutes == 1 else 's'}."
        super().__init__(f"{PROVIDER_LABELS[provider]} is refusing downloads for now, so this try doesn’t count. "
                         f"{self.when}")


def refused(provider: str, seconds: float) -> RefusedError:
    _until[provider] = time.monotonic() + max(seconds, LEAST_WAIT)
    return RefusedError(provider)


def ask_first(provider: str) -> None:
    """Raises RefusedError while the service is still to be left alone."""
    if time.monotonic() < _until.get(provider, 0):
        raise RefusedError(provider)


def may_ask(provider: str) -> None:
    """Something changed that the refusal was about, such as who asks (src/youtube_account.py)."""
    _until.pop(provider, None)


def own_link(provider: str, t: dict[str, Any]) -> str | None:
    """Where the song's own service has it. The record keeps the id, not the address. None for
    Apple Music and Spotify: their songs always come from YouTube."""
    song = str(t.get("id") or "")
    if provider == "youtube" and re.fullmatch(r"[\w-]{11}", song):
        return f"https://www.youtube.com/watch?v={song}"
    if provider == "soundcloud" and song.isdigit():
        return f"https://api.soundcloud.com/tracks/{song}"
    return None


def look_for(st: PlaylistState, key: str, engine: Callable[[str], YtDlpEngine],
             matcher: YouTubeMatcher) -> tuple[Path, dict[str, Any]]:
    """The song, in staging, and what its record is to keep about it. Raises StillMissingError, or
    RefusedError, or whatever else went wrong."""
    t = st.track(key)
    if t is None or not st.folder:
        raise LookupError(key)
    stem = re.sub(r"[^\w-]+", "_", f"{st.key[-8:]}-{key}")[:80]
    gone = Failure("drm", "DRM protected") if t.get("drm") else Failure("search", "")
    link = own_link(st.provider, t)
    if link and not t.get("drm"):
        its_own = engine(st.provider)
        try:
            staged, info = asked(st.provider, its_own.p.limiter, lambda: its_own.fetch_one(link, stem))
            return staged, its_own.song_meta(info)
        except (RefusedError, OSError):
            raise
        except Exception as e:
            gone = classify(e)
            if gone.kind not in ("unavailable", "drm"):
                raise
    return _from_youtube(st, t, gone, matcher, stem)


def _from_youtube(st: PlaylistState, t: dict[str, Any], gone: Failure, matcher: YouTubeMatcher,
                  stem: str) -> tuple[Path, dict[str, Any]]:
    label = PROVIDER_LABELS[st.provider]
    drm = {"drm": True} if gone.kind == "drm" else {}

    def missing(miss: str) -> StillMissingError:
        first = {"drm": f"{label} only streams it encrypted, and there is ",
                 "unavailable": f"It is gone at {label}, and there is "}.get(gone.kind, "There is ")
        why = {"drm": f"Encrypted on {label} (DRM), and ", "unavailable": f"{gone.message[:150]}, and "}
        return StillMissingError(f"{first}{miss}.", f"{why.get(gone.kind, '')}{miss}", bool(drm))

    want = to_check.song_wanted(st.provider, t)
    if not want.title or PLACEHOLDER.match(want.title) or not plan_for(st, t).name:
        raise missing("no name to search YouTube for")
    exclude = (to_check.refused(t) | {str(t.get("id") or "")}) - {""}
    found, closest = asked("youtube", matcher.limiter, lambda: matcher.find(want, exclude=exclude))
    if found is None:
        st.note(t["key"], close=to_check.worth_asking(closest))
        raise missing(f"no sure match on YouTube (closest: {closest.describe()})" if closest
                      else "nothing for it on YouTube")
    try:
        staged = asked("youtube", matcher.limiter, lambda: matcher.download(
            found.candidate.url, staging(st.root, "youtube") / "try-again", stem))
    except Exception as e:
        if isinstance(e, RefusedError | OSError) or classify(e).kind not in ("unavailable", "drm"):
            raise
        staged = None
    if staged is None:
        raise missing("a match on YouTube that can’t be downloaded")
    return staged, {"match": found.record(), **drm}


def look_around(st: PlaylistState, key: str, matcher: YouTubeMatcher) -> list[dict[str, Any]]:
    """What YouTube has that is closest to a missing song, for a person to pick from on the Live tab
    (#356): one search, and nothing downloaded or written down. A sure match is among them, because
    a song can also have failed for another reason."""
    t = st.track(key) or {}
    want = to_check.song_wanted(st.provider, t)
    if not want.title or PLACEHOLDER.match(want.title):
        return []
    exclude = to_check.refused(t)
    if st.provider == "youtube" and t.get("status") == UNAVAILABLE:
        exclude = exclude | {str(t.get("id") or "")}        # its own video, which is gone
    paused = matcher.limiter.snapshot()["paused_for"] if matcher.limiter else 0
    if paused:
        raise refused("youtube", paused)        # or the page would hang until the run's cooldown is over
    _, closest = asked("youtube", matcher.limiter, lambda: matcher.find(want, exclude=exclude))
    return to_check.kept(closest) if closest else []


def asked(provider: str, limiter: AdaptiveRateLimiter | None, get: Callable[[], Any]) -> Any:
    """One thing asked of a service, unless it is still to be left alone."""
    ask_first(provider)
    try:
        return get()
    except Exception as e:
        # SoundCloud says 403 for a rate limit as well
        if classify(e).kind in ("rate_limited", "forbidden"):
            raise refused(provider, limiter.snapshot()["paused_for"] if limiter else 0) from e
        raise


def note_failure(records: list[PlaylistState], key: str, e: Exception) -> None:
    """The try is over and the song still isn't there: its records say why."""
    failure = classify(e)
    if isinstance(e, RefusedError | OSError) or failure.kind in ("cancelled", "full"):
        return
    close = (records[0].track(key) or {}).get("close")
    for st in records:
        # One that was given up on stays so: a run asks for it once a week, not every time
        was = (st.track(key) or {}).get("status")
        if isinstance(e, StillMissingError) and e.drm:
            st.note(key, drm=True)
        if close is not None:
            st.note(key, close=close)
        st.mark(key, UNAVAILABLE if was == UNAVAILABLE else FAILED,
                error=e.error if isinstance(e, StillMissingError) else failure.message, save=False)
        st.save()
