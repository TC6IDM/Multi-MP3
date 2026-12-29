"""Rich-based progress display for Multi-MP3."""

from __future__ import annotations

from typing import Any

try:
    from rich.console import Console
    from rich.markup import escape
    from rich.progress import (
        BarColumn,
        MofNCompleteColumn,
        Progress,
        SpinnerColumn,
        TaskID,
        TextColumn,
        TimeElapsedColumn,
        TimeRemainingColumn,
    )
    _RICH_AVAILABLE = True
except ImportError:
    _RICH_AVAILABLE = False


class DownloadProgress:
    """Progress display using Rich. Falls back to no-op if rich is not installed."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled and _RICH_AVAILABLE
        self._console: Console | None = None
        self._progress: Progress | None = None
        self._tasks: dict[str, TaskID] = {}
        self._names: dict[tuple[str, str], str] = {}    # (provider, link) → the playlist's name
        self._doing: dict[str, str] = {}                # provider → the song it is at
        self._pace: dict[str, str] = {}

        if self.enabled:
            self._console = Console()
            self._progress = Progress(
                SpinnerColumn(),
                TextColumn("[bold blue]{task.description}"),
                BarColumn(bar_width=40),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                TimeRemainingColumn(),
                console=self._console,
            )

    def start(self) -> None:
        if self._progress:
            self._progress.start()

    def stop(self) -> None:
        if self._progress:
            self._progress.stop()

    def link_started(self, provider: str, link: str, name: str, total_tracks: int = 0,
                     queued: bool = False) -> None:
        """Called when a link is resolved (queued=True) and again when its first
        track starts downloading."""
        self._names[(provider, link)] = name

    def provider_status(self, provider: str, kind: str, data: dict[str, Any]) -> None:
        """Rate-limiter news for a provider lane ("rate" or "cooldown")."""
        if data.get("rate") is not None:
            self._pace[provider] = f"{data['rate']:g} tracks/min"
            self._describe(provider)
        if kind == "cooldown" and self._console:
            self._console.print(
                f"[yellow]⏳ {provider}: cooling down {data.get('seconds')}s, "
                f"then {data.get('rate')} tracks/min[/]")

    def youtube_refused(self, linked: bool) -> None:
        """YouTube refuses a guest, and there is no account to go on with. The log says it too."""

    def link_complete(self, provider: str, link: str, name: str, code: int) -> None:
        """Called when a single link finishes downloading. No-op in CLI TUI."""
        pass

    def track_progress(self, provider: str, link: str, event: str, data: dict[str, Any]) -> None:
        """Per-track news. The bar's text says which song its provider is at."""
        if event == "track" and data.get("current"):
            self._doing[provider] = f"{self._names.get((provider, link), '')} #{data['current']} of {data.get('total')}"
        elif event == "searching" and data.get("query"):
            self._doing[provider] = str(data["query"])
        else:
            return
        self._describe(provider)

    def _describe(self, provider: str) -> None:
        if self._progress is None:
            return
        for name, task_id in self._tasks.items():
            if name.split(" ")[0] == provider:
                # A line of its own: behind the name it left no room for the count and
                # the time in a terminal of 80 columns.
                now = [p for p in (self._doing.get(provider, "").strip()[:45], self._pace.get(provider, "")) if p]
                # Escaped: "[FREE DL]" in a title is no colour
                self._progress.update(task_id, description=f"[cyan]{escape(name)}[/]\n  {escape(' · '.join(now))}")

    def link_metadata(self, provider: str, link: str, tracks: list[dict[str, Any]]) -> None:
        """Provide the full track list for a playlist (e.g. from Spotify API). No-op in CLI TUI."""
        pass

    def __enter__(self) -> DownloadProgress:
        self.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.stop()

    def add_task(self, name: str, total: int = 1) -> str:
        """Add a task to the progress bar. Returns a task_id string."""
        if self._progress:
            task_id = self._progress.add_task(f"[cyan]{name}", total=total, completed=0)
            self._tasks[name] = task_id
            return name
        return name

    def advance(self, name: str) -> None:
        """Mark one item complete for the named task."""
        if self._progress and name in self._tasks:
            self._progress.advance(self._tasks[name])
