"""Songs somebody picked another video for while the run is still going (#356).

A pick waits until the other songs of its playlist are done, and then it is downloaded by the
run itself: its records are in the run's memory, so nothing else may write them (that is why
the page's other buttons for one song are refused until the run is over). One at a time, in
the order they were picked, at the pace of the service each is on.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from src.chosen import what_went_wrong
from src.downloaders.ytdlp_engine import classify
from src.models import CODE_OK
from src.state import PENDING, UNAVAILABLE, PlaylistState, playlist_key
from src.tui import DownloadProgress


@dataclass
class Pick:
    records: list[PlaylistState]    # the playlist's, the run's own copy first
    key: str
    url: str                        # what was picked
    title: str                      # and what that is called
    link: str                       # the playlist, as the page knows it

    @property
    def place(self) -> tuple[str, str]:
        return self.records[0].provider, self.records[0].key


class InLine:
    def __init__(self, fetch: Callable[[Pick], None], progress: DownloadProgress, logger: logging.Logger,
                 cancel: threading.Event) -> None:
        self._fetch = fetch
        self.progress = progress
        self.logger = logger
        self.cancel = cancel
        self._cond = threading.Condition()
        self._picks: list[Pick] = []
        self._going: set[tuple[str, str]] = set()       # playlists with songs of their own still to come
        self._thread: threading.Thread | None = None
        self._last_call = False         # every lane has ended: whatever is here now, and no more
        self._closed = False
        self.completed: set[tuple[str, str]] = set()    # playlists that have every song because of a pick

    def _tell(self, pick: Pick, event: str, **data: Any) -> None:
        self.progress.track_progress(pick.records[0].provider, pick.link, event, {"key": pick.key, **data})

    # ── From the lanes ───────────────────────────────────────────────

    def expect(self, provider: str, links: Iterable[str]) -> None:
        with self._cond:
            self._going |= {(provider, playlist_key(provider, link)) for link in links}

    def ended(self, provider: str, link: str) -> None:
        """This playlist's own songs are done: its picks can go."""
        with self._cond:
            self._going.discard((provider, playlist_key(provider, link)))
            self._cond.notify_all()

    # ── From the page ────────────────────────────────────────────────

    def add(self, pick: Pick) -> bool:
        """False when the run is over, or being stopped."""
        with self._cond:
            if self._closed or self.cancel.is_set():
                return False
            # The last one somebody picked for a song is the one it gets
            self._picks = [p for p in self._picks if (p.place, p.key) != (pick.place, pick.key)]
            self._tell(pick, "track_waiting", title=pick.title)     # before its turn can come
            self._picks.append(pick)
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="in-line", daemon=True)
                self._thread.start()
            self._cond.notify_all()
        return True

    # ── The downloads ────────────────────────────────────────────────

    def close(self) -> None:
        """Every lane has ended. Waits for the picks; after Stop they are kept for the next run."""
        with self._cond:
            self._last_call = True
            self._closed = self._thread is None
            self._cond.notify_all()
        while self._thread is not None and self._thread.is_alive():
            self._thread.join(0.5)          # in slices: see Coordinator.process_all
        with self._cond:
            self._closed = True
            left, self._picks = self._picks, []
        for pick in left:
            self._keep(pick)

    def _next(self) -> Pick | None:
        with self._cond:
            while not self.cancel.is_set():
                for pick in self._picks:
                    if self._last_call or pick.place not in self._going:
                        self._picks.remove(pick)
                        return pick
                if self._last_call:
                    self._closed = True     # under the lock, so no pick can come in after this
                    return None
                self._cond.wait(0.5)
        return None

    def _work(self) -> None:
        while (pick := self._next()) is not None:
            try:
                self._one(pick)
            except Exception as e:          # the others still get their turn
                self.logger.error(f"💥 Couldn't download a song you picked: {e}")

    def _one(self, pick: Pick) -> None:
        st = pick.records[0]
        t = st.track(pick.key) or {}
        name = t.get("title") or "a song"
        self._tell(pick, "track_picked", title=pick.title)
        for last in (False, True):
            try:
                self._fetch(pick)
                break
            except Exception as e:
                kind = classify(e).kind
                if kind == "cancelled":
                    self._keep(pick)
                    return
                # The limiter waits its cooldown out before it lets the second try go
                if kind == "rate_limited" and not last:
                    continue
                why = f"The one you picked didn’t work. {what_went_wrong(e, pick.url)}"
                self.logger.warning(f"⚠️ {name}: {why} ({pick.url}: {e})")
                was = t.get("status")
                for record in pick.records:
                    record.note(pick.key, error=why)
                    record.save()
                self._tell(pick, "track_failed", error=why, unavailable=was == UNAVAILABLE)
                return
        self.logger.info(f"✅ {name}: from the one you picked, “{pick.title or pick.url}”")
        self._tell(pick, "track_complete", match=(st.track(pick.key) or {}).get("match"))
        summary = st.summary()
        if summary["left"] == 0:
            self.completed.add(pick.place)
            self.progress.link_complete(st.provider, pick.link, summary["name"], CODE_OK)

    def _keep(self, pick: Pick) -> None:
        """Stopped before its turn: the next run gets the song from there (src/chosen.py)."""
        for record in pick.records:
            record.note(pick.key, chosen=pick.url)
            record.mark(pick.key, PENDING, error="", save=False)
            record.save()
