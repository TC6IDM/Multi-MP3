"""DownloadProgress for the web UI: sends each step to the run's EventBus, which the page reads over SSE.

Only what the page draws. The overall bar (add_task, advance, start, stop) is
the CLI's alone: its events used to be sent, stored and replayed here too, and
no page ever read them.
"""

from __future__ import annotations

import time
from typing import Any

from src import events
from src.event_bus import EventBus
from src.tui import DownloadProgress


class WebProgress(DownloadProgress):
    """DownloadProgress that emits structured JSON events for web SSE streaming."""

    def __init__(self, event_bus: EventBus | None = None) -> None:
        super().__init__(enabled=False)  # Never use rich in web mode
        self._bus = event_bus

    def _emit(self, event_type: str, data: dict[str, Any]) -> None:
        """Push a structured event to the bus. Safe from any thread."""
        if self._bus is None:
            return
        try:
            self._bus.push(event_type, **{"ts": time.time(), **data})
        except Exception:
            pass

    def link_started(self, provider: str, link: str, name: str, total_tracks: int = 0,
                     queued: bool = False) -> None:
        self._emit(events.LINK_STARTED, {
            "provider": provider,
            "link": link,
            "name": name or link.split("?")[0].split("/")[-1] or link,
            "total_tracks": total_tracks,
            # Resolved but waiting for a worker: the card learns its name and
            # size without claiming to be downloading yet.
            "queued": queued,
        })

    def provider_status(self, provider: str, kind: str, data: dict[str, Any]) -> None:
        # "provider.cooldown" drives the Live tab's countdown banner;
        # "provider.rate" keeps its tracks/min readout current.
        self._emit(events.PROVIDER[kind], {"provider": provider, **data})

    def youtube_refused(self, linked: bool) -> None:
        self._emit(events.YOUTUBE_REFUSED, {"linked": linked})

    def link_complete(self, provider: str, link: str, name: str, code: int) -> None:
        self._emit(events.LINK_COMPLETE, {
            "provider": provider,
            "link": link,
            "name": name,
            "code": code,
        })

    def track_progress(self, provider: str, link: str, event: str, data: dict[str, Any]) -> None:
        # Raw subprocess lines are disposable and high-volume, so they go out
        # under a separate type that the bus treats as sheddable. Everything
        # else here is real state (a track started/finished) and must not be
        # dropped under load, or the UI ends up stuck at e.g. 30/40.
        kind = events.TRACK_LOG if event == "log" else events.TRACK_PROGRESS
        self._emit(kind, {
            "provider": provider,
            "link": link,
            "event": event,
            **data,
        })

    def link_metadata(self, provider: str, link: str, tracks: list[dict[str, Any]]) -> None:
        self._emit(events.LINK_METADATA, {
            "provider": provider,
            "link": link,
            "tracks": tracks,
        })
