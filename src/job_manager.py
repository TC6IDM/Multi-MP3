"""Job manager — runs one download job at a time, queues the rest, keeps history."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL

# How a job ends: these words are its status, its history entry and, as
# "job.<word>", its last event. The page has labels for each.
FINISHED = COMPLETED, PARTIAL, FAILED, CANCELLED = ("completed", "partial", "failed", "cancelled")


def job_status(exit_code: int, cancelled: bool = False) -> str:
    """The word for how a run ended. Stop wins: what it cut short isn't a failure."""
    if cancelled:
        return CANCELLED
    return {CODE_OK: COMPLETED, CODE_PARTIAL: PARTIAL, CODE_CANCELLED: CANCELLED}.get(exit_code, FAILED)


@dataclass
class Job:
    job_id: str
    status: str     # "queued", "running", "cancelling", then one of FINISHED
    links: list[str] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    parallel: bool = False      # unread; goes with main.py's -p and the API's "parallel" (#163)
    speed: str = "balanced"
    quality: str = ""       # "" = not chosen: AUDIO_QUALITY, else standard
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    exit_code: int | None = None
    # Track counts across the run's playlists, from their progress records.
    done: int = 0
    failed: int = 0
    pending: int = 0
    unavailable: int = 0    # gone or blocked at the source: in the total, never fetched
    total: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


class JobManager:
    """Thread-safe singleton that manages the job lifecycle.

    Only one job downloads at a time — two at once would double the request
    rate the limiters are carefully managing. Starting another while one runs
    used to be refused (HTTP 409); now it waits its turn in a queue.
    """

    _instance: JobManager | None = None
    _lock = threading.Lock()
    _initialized: bool = False

    def __new__(cls) -> JobManager:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._queue: deque[str] = deque()
        self._current_job_id: str | None = None
        self._cancel_event = threading.Event()
        self._history_path: Path | None = None

    def set_history_path(self, path: Path) -> None:
        self._history_path = path
        self._load_history()

    def _load_history(self) -> None:
        if self._history_path and self._history_path.exists():
            try:
                data = json.loads(self._history_path.read_text(encoding="utf-8"))
                known = {f.name for f in fields(Job)}
                with self._lock:
                    for jd in data:
                        job = Job(**{k: v for k, v in jd.items() if k in known})
                        # Never let a reload clobber a live job. A job saved as
                        # queued/running by a server that has since stopped
                        # will never run: show it as cancelled.
                        if job.job_id in self._jobs and self._jobs[job.job_id].status not in FINISHED:
                            continue
                        if job.status not in FINISHED:
                            job.status = CANCELLED
                        self._jobs[job.job_id] = job
            except Exception:
                pass

    def _save_history(self) -> None:
        if self._history_path:
            try:
                self._history_path.parent.mkdir(parents=True, exist_ok=True)
                with self._lock:
                    data = [j.to_dict() for j in self._jobs.values()]
                self._history_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            except Exception:
                pass

    @property
    def current_job_id(self) -> str | None:
        with self._lock:
            return self._current_job_id

    @property
    def cancel_event(self) -> threading.Event:
        return self._cancel_event

    def is_running(self) -> bool:
        with self._lock:
            return self._current_job_id is not None

    def queued(self) -> list[Job]:
        with self._lock:
            return [self._jobs[j] for j in self._queue if j in self._jobs]

    def create_job(self, links: list[str], providers: list[str],
                   speed: str = "balanced", quality: str = "",
                   on_start: Callable[[Job], None] | None = None) -> Job:
        """A new job: running straight away if nothing is, otherwise queued.

        `on_start` sets up what a running job needs before anyone can see it running.
        """
        with self._lock:
            job = Job(
                job_id=uuid.uuid4().hex[:12],
                status="queued",
                links=links,
                providers=providers,
                parallel=speed != "careful",
                speed=speed,
                quality=quality,
                created_at=time.time(),
            )
            self._jobs[job.job_id] = job
            if self._current_job_id is None:
                self._start(job, on_start)
            else:
                self._queue.append(job.job_id)
        return job

    def _start(self, job: Job, on_start: Callable[[Job], None] | None) -> None:
        # Every job shares this one event: still set from the last job's Stop,
        # it would stop this one before its first track.
        self._cancel_event.clear()
        if on_start is not None:
            on_start(job)
        self._current_job_id = job.job_id
        job.status = "running"
        job.started_at = time.time()

    def start_next(self, on_start: Callable[[Job], None] | None = None) -> Job | None:
        """Promote the next queued job, if nothing is running."""
        with self._lock:
            if self._current_job_id is not None:
                return None
            while self._queue:
                job = self._jobs.get(self._queue.popleft())
                if job is not None and job.status == "queued":
                    self._start(job, on_start)
                    return job
        return None

    def queue_position(self, job_id: str) -> int:
        with self._lock:
            try:
                return list(self._queue).index(job_id) + 1
            except ValueError:
                return 0

    def complete_job(self, job_id: str, exit_code: int, counts: dict[str, int] | None = None) -> Job | None:
        """Called by the job's own thread once every download has stopped.

        Only the current job can end. A call for any other is ignored (None):
        it used to close whichever job was running at the time.
        """
        counts = counts or {}
        finished = None
        with self._lock:
            if job_id == self._current_job_id and job_id in self._jobs:
                job = self._jobs[job_id]
                job.status = job_status(exit_code, cancelled=self._cancel_event.is_set())
                job.exit_code = exit_code
                job.done = int(counts.get("done", 0))
                job.failed = int(counts.get("failed", 0))
                job.pending = int(counts.get("pending", 0))
                job.unavailable = int(counts.get("unavailable", 0))
                job.total = int(counts.get("total", 0))
                job.finished_at = time.time()
                self._current_job_id = None
                finished = job
        self._save_history()
        return finished

    def cancel_job(self, job_id: str | None = None) -> bool:
        """Stop the running job, or take a queued one off the queue.

        A running job stays current — status "cancelling" — until its thread
        has actually stopped and called complete_job(). Clearing it here, as
        this used to, let a second job start while the first still downloaded.
        """
        with self._lock:
            target = job_id or self._current_job_id
            if target is None or target not in self._jobs:
                return False
            job = self._jobs[target]
            if target == self._current_job_id:
                self._cancel_event.set()
                job.status = "cancelling"
            elif job.status == "queued":
                try:
                    self._queue.remove(target)
                except ValueError:
                    pass
                job.status = CANCELLED
                job.finished_at = time.time()
            else:
                return False
        self._save_history()
        return True

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def get_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [j.to_dict() for j in sorted(
                self._jobs.values(), key=lambda j: j.created_at, reverse=True
            )]
