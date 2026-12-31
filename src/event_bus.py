"""Thread-safe, replayable event log bridging download threads to SSE streams.

asyncio.Queue is NOT thread-safe — calling put_nowait() from a worker thread
corrupts the event loop's internal future state and causes hangs/crashes.
This bus uses plain lists + a threading.Lock (safe from any thread).

It used to be a queue that the one SSE connection drained, so refreshing the
browser mid-run lost everything already sent — and closing the tab closed the
bus, so even reconnecting got nothing. Now every event gets a sequence number
and stays in the log; each reader keeps its own cursor:

  * a fresh page replays from 0 and rebuilds the whole Live tab exactly,
  * EventSource's automatic reconnect sends Last-Event-ID and resumes where
    it dropped, with no duplicates,
  * any number of tabs can watch the same run.

Two lanes:
  * control — lifecycle/state events (link.*, track.progress, job.*). Kept in
    full (up to a generous cap): replaying them is how the UI rebuilds state.
    Past the cap the oldest go, but for those the state is made of: see _pin.
  * bulk    — log lines. Only the most recent few hundred are kept.
Which type goes where is src/events.py's to say.
"""

from __future__ import annotations

import json
import threading
from bisect import bisect_right
from collections.abc import Callable
from typing import Any

from src.events import (
    JOB_ENDED,
    JOB_STARTED,
    LINK_COMPLETE,
    LINK_METADATA,
    LINK_STARTED,
    LOG_EVENTS,
    TRACK_PROGRESS,
)

# (sequence number, payload, what it is the latest word on: see _pin)
_Item = tuple[int, str, tuple[Any, ...] | None]


def _pin(kind: str, seq: int, data: dict[str, Any]) -> tuple[Any, ...] | None:
    """What this event is the latest word on, or None if a replay can do without it.

    Trimming used to take the oldest events whatever they were. Those are
    job.started and the track lists, so on the longest runs a refreshed page had
    no playlists to put the rest in (#156). How each song ended is kept for the
    same reason: without it, a finished one is back at "To do".
    """
    if kind == JOB_STARTED or kind in JOB_ENDED.values():
        return (kind,)
    if kind in (LINK_STARTED, LINK_METADATA, LINK_COMPLETE):
        return (kind, data.get("link"))
    if kind == TRACK_PROGRESS and data.get("event") in ("track_complete", "track_failed"):
        # spotdl gives only a title, and a playlist can hold two songs of one title
        return (kind, data.get("link"), data.get("index") or data.get("key") or f"#{seq}")
    return None


class _Lane:
    def __init__(self, cap: int) -> None:
        self.cap = cap
        self.seqs: list[int] = []
        self.items: list[_Item] = []

    def append(self, item: _Item) -> list[_Item]:
        """Add an event. Returns the ones that had to go for it."""
        self.seqs.append(item[0])
        self.items.append(item)
        # Trim in chunks rather than per event, so a long run isn't paying for
        # a list shift on every push.
        excess = len(self.items) - self.cap
        if excess <= self.cap // 10:
            return []
        gone = self.items[:excess]
        del self.seqs[:excess]
        del self.items[:excess]
        return gone

    def after(self, seq: int, limit: int) -> list[_Item]:
        start = bisect_right(self.seqs, seq)
        return self.items[start:start + limit]


class EventBus:
    """Bounded, thread-safe, replayable two-lane event log."""

    def __init__(self, maxlen: int = 60_000, log_maxlen: int = 600) -> None:
        self._control = _Lane(maxlen)
        self._bulk = _Lane(log_maxlen)
        # Trimmed from the control lane but still needed, each under its own number
        self._pinned: dict[tuple[Any, ...], _Item] = {}
        self._lock = threading.Lock()
        self._seq = 0
        self._closed = False
        self._dropped = 0

    def push(self, kind: str, /, **data: Any) -> None:
        """Append an event of one of the types in src/events.py. Safe to call from any thread."""
        payload = json.dumps({"type": kind, **data})
        with self._lock:
            if self._closed:
                return
            self._seq += 1
            if kind in LOG_EVENTS:
                self._dropped += len(self._bulk.append((self._seq, payload, None)))
                return
            # A type nobody listed is kept: the page may be waiting for it.
            gone = self._control.append((self._seq, payload, _pin(kind, self._seq, data)))
            if gone:
                before = len(self._pinned)
                self._pinned.update({item[2]: item for item in gone if item[2] is not None})
                self._dropped += len(gone) - (len(self._pinned) - before)

    def add_before_end(self, kind: str, /, end: Callable[[dict[str, Any]], None] | None = None, **data: Any) -> None:
        """One more event for a run that is over: a song that was missing then, and was downloaded from
        the Live tab since (#356). A page that is opened after it replays the run with the song in it.
        It goes before the last event, because a page stops listening there. `end` may change what
        that one says, the counts."""
        with self._lock:
            if not self._closed or not self._control.items:
                return
            seq, last, pin = self._control.items[-1]
            if pin is None or pin[0] not in JOB_ENDED.values():
                return
            said = json.loads(last)
            if end is not None:
                end(said)
            self._seq = seq + 1
            self._control.items[-1] = (seq, json.dumps({"type": kind, **data}), _pin(kind, seq, data))
            self._control.append((self._seq, json.dumps(said), pin))

    def read(self, after: int = 0, limit: int = 500) -> list[tuple[int, str]]:
        """Events with a sequence number above `after`, oldest first.

        Control and log events come back interleaved in the order they were
        pushed, so a replay is indistinguishable from having watched live.
        """
        with self._lock:
            found = self._control.after(after, limit) + self._bulk.after(after, limit)
            if self._pinned and after < self._control.seqs[0]:
                found += [item for item in self._pinned.values() if item[0] > after]
        found.sort(key=lambda item: item[0])
        return [(seq, payload) for seq, payload, _ in found[:limit]]

    @property
    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def close(self) -> None:
        """No more events will be pushed. Reading still works (for replays)."""
        with self._lock:
            self._closed = True

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def dropped(self) -> int:
        with self._lock:
            return self._dropped

    def __len__(self) -> int:
        with self._lock:
            return len(self._pinned) + len(self._control.items) + len(self._bulk.items)
