"""Job manager — runs one download job at a time, queues the rest, keeps history."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL
from src.songfile import replace_file

# How a job ends: these words are its status, its history entry and, as
# "job.<word>", its last event. The page has labels for each.
FINISHED = COMPLETED, PARTIAL, FAILED, CANCELLED = ("completed", "partial", "failed", "cancelled")
# A job whose server went away under it, given to it by the next server. It sends
# no event: nobody was left to send one.
INTERRUPTED = "interrupted"
OVER = (*FINISHED, INTERRUPTED)
# Runs that may wait behind the running one; past that it is a mistake or a script.
QUEUE_LIMIT = 10
# Jobs kept in the history file; older finished runs age out so the file does
# not grow forever (every job carries its full link list).
HISTORY_LIMIT = 200
logger = logging.getLogger(__name__)


def job_status(exit_code: int, cancelled: bool = False) -> str:
    """The word for how a run ended.

    What Stop cut short is "cancelled", not a failure. One that had fetched
    everything by the time Stop came is still complete (#154).
    """
    if cancelled and exit_code != CODE_OK:
        return CANCELLED
    return {CODE_OK: COMPLETED, CODE_PARTIAL: PARTIAL, CODE_CANCELLED: CANCELLED}.get(exit_code, FAILED)


@dataclass
class Job:
    job_id: str
    status: str     # "queued", "running", "cancelling", then one of OVER
    links: list[str] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    speed: str = "balanced"
    quality: str = ""       # "" = not chosen: AUDIO_QUALITY, else standard
    format: str = ""        # the same, with AUDIO_FORMAT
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
    new: int = 0            # downloaded by this run
    changes: list[dict[str, Any]] | None = None     # by playlist (src/run_report.py); None: a run from before that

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
        # Stop also holds back what is queued, until Start or Resume: the next run
        # used to begin at once, on the provider Stop was pressed to spare (#154).
        self._paused = False
        self._current_job_id: str | None = None
        self._cancel_event = threading.Event()
        self._history_path: Path | None = None
        self._history_write_lock = threading.Lock()

    @classmethod
    def start_over(cls, path: Path) -> None:
        """Another library, with a history of its own (#348). Only while nothing runs or waits: a job
        of the old one would be written into the new one's history."""
        with cls._lock:
            cls._instance = None
        cls().set_history_path(path)

    def set_history_path(self, path: Path) -> None:
        """Point at the history file and load it.

        The server calls this once at startup (lifespan). Requests must not:
        GET/POST /api/jobs used to call it every time, re-reading and re-parsing
        jobs.json on each request.
        """
        self._history_path = path
        self._load_history()

    def _load_history(self) -> None:
        if not self._history_path or not self._history_path.exists():
            return
        try:
            data = json.loads(self._history_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("expected a JSON list of jobs")
        except (OSError, ValueError) as exc:
            # This used to be swallowed (except: pass), so a corrupt history
            # vanished and the next save overwrote the only copy. Keep the bad
            # file for inspection and say why the History tab is empty.
            logger.warning(f"⚠️ Could not read job history {self._history_path}: {exc}")
            self._keep_bad_history()
            return
        known = {f.name for f in fields(Job)}
        with self._lock:
            for jd in data:
                if not isinstance(jd, dict) or not jd.get("job_id") or not jd.get("status"):
                    logger.warning("⚠️ Skipping a job history entry with no id or status")
                    continue
                try:
                    job = Job(**{k: v for k, v in jd.items() if k in known})
                except (TypeError, ValueError) as exc:
                    logger.warning(f"⚠️ Skipping malformed job history entry: {exc}")
                    continue
                # Never let a reload clobber a live job. A job saved as
                # queued/running by a server that has since stopped
                # will never run: say so.
                if job.job_id in self._jobs and self._jobs[job.job_id].status not in OVER:
                    continue
                if job.status not in OVER:
                    job.status = INTERRUPTED
                self._jobs[job.job_id] = job
            self._prune_history_locked()

    def _keep_bad_history(self) -> None:
        if not self._history_path:
            return
        bad = self._history_path.with_name(self._history_path.name + ".bad")
        try:
            os.replace(self._history_path, bad)
        except OSError as exc:
            logger.warning(f"⚠️ Could not keep corrupt job history as {bad.name}: {exc}")

    def _prune_history_locked(self) -> None:
        """Keep the newest HISTORY_LIMIT jobs; unfinished ones are never dropped."""
        if len(self._jobs) <= HISTORY_LIMIT:
            return
        keep = {j.job_id for j in self._jobs.values() if j.status not in OVER}
        if self._current_job_id:
            keep.add(self._current_job_id)
        others = sorted(
            (j for j in self._jobs.values() if j.job_id not in keep),
            key=lambda j: j.created_at, reverse=True,
        )
        keep.update(j.job_id for j in others[: max(0, HISTORY_LIMIT - len(keep))])
        for job_id in list(self._jobs):
            if job_id not in keep:
                del self._jobs[job_id]

    def _save_history(self) -> None:
        if not self._history_path:
            return
        # Hold the write lock across snapshot + write: two threads saving at
        # once used to write the same file outside the lock, and the older
        # snapshot could land last. The temp file makes the swap atomic, so a
        # crash mid-write leaves the previous jobs.json intact. Retried, because
        # Windows refuses to replace a file something has open (an antivirus
        # scan, an editor), and this save would be lost.
        with self._history_write_lock:
            with self._lock:
                self._prune_history_locked()
                data = [j.to_dict() for j in self._jobs.values()]
            tmp = self._history_path.with_name(self._history_path.name + ".tmp")
            try:
                self._history_path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
                replace_file(tmp, self._history_path, attempts=3)
            except Exception as exc:
                logger.warning(f"⚠️ Could not save job history {self._history_path}: {exc}")
                try:
                    tmp.unlink()
                except OSError:
                    pass

    @property
    def current_job_id(self) -> str | None:
        with self._lock:
            return self._current_job_id

    @property
    def cancel_event(self) -> threading.Event:
        return self._cancel_event

    @property
    def queue_paused(self) -> bool:
        with self._lock:
            return self._paused and bool(self._queue)

    def is_running(self) -> bool:
        with self._lock:
            return self._current_job_id is not None

    def queued(self) -> list[Job]:
        with self._lock:
            return [self._jobs[j] for j in self._queue if j in self._jobs]

    def same_job(self, links: list[str], providers: list[str], speed: str, quality: str, format: str) -> Job | None:
        """The running or queued job that would do exactly this, if there is one.

        A double click, or Start on the phone and the computer, made two: the
        second went over every playlist again when the first was done (#153).
        One that is being stopped doesn't count, or Start after Stop did nothing.
        """
        with self._lock:
            for job_id in (self._current_job_id, *self._queue):
                job = self._jobs.get(job_id) if job_id else None
                if (job is not None and job.status in ("running", "queued")
                        and set(job.links) == set(links) and set(job.providers) == set(providers)
                        and (job.speed, job.quality, job.format) == (speed, quality, format)):
                    return job
        return None

    def create_job(self, links: list[str], providers: list[str],
                   speed: str = "balanced", quality: str = "", format: str = "",
                   on_start: Callable[[Job], None] | None = None) -> Job:
        """A new job: running straight away if nothing is, otherwise queued.

        `on_start` sets up what a running job needs before anyone can see it running.
        Starting anything also lets a paused queue go on after it.
        """
        with self._lock:
            self._paused = False
            job = Job(
                job_id=uuid.uuid4().hex[:12],
                status="queued",
                links=links,
                providers=providers,
                speed=speed,
                quality=quality,
                format=format,
                created_at=time.time(),
            )
            self._jobs[job.job_id] = job
            if self._current_job_id is None:
                self._start(job, on_start)
            else:
                self._queue.append(job.job_id)
        # Now, not when it ends: a run the server didn't outlive was in no
        # history at all, and neither was anything queued behind it (#151).
        self._save_history()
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
        """Promote the next queued job, if nothing is running and Stop didn't pause the queue."""
        started = None
        with self._lock:
            if self._current_job_id is not None or self._paused:
                return None
            while self._queue and started is None:
                job = self._jobs.get(self._queue.popleft())
                if job is not None and job.status == "queued":
                    self._start(job, on_start)
                    started = job
        if started is not None:
            self._save_history()
        return started

    def last_ended(self) -> Job | None:
        """The run that ended last, from the history too. Never one that was dropped from the queue."""
        with self._lock:
            ended = [job for job in self._jobs.values() if job.status in OVER and job.started_at]
        return max(ended, key=lambda job: job.finished_at or job.started_at or 0, default=None)

    def resume_queue(self, first: str | None = None, on_start: Callable[[Job], None] | None = None) -> Job | None:
        """Let the queue go on, `first` at its head. Returns the job that started, if one could."""
        with self._lock:
            self._paused = False
            if first is not None and first in self._queue:
                self._queue.remove(first)
                self._queue.appendleft(first)
        return self.start_next(on_start)

    def queue_position(self, job_id: str) -> int:
        with self._lock:
            try:
                return list(self._queue).index(job_id) + 1
            except ValueError:
                return 0

    def complete_job(self, job_id: str, exit_code: int, counts: dict[str, int] | None = None,
                     changes: list[dict[str, Any]] | None = None) -> Job | None:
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
                job.new = int(counts.get("new", 0))
                job.changes = changes
                job.finished_at = max(time.time(), job.started_at or 0)      # a clock set back during the run
                self._current_job_id = None
                finished = job
        self._save_history()
        return finished

    def cancel_job(self, job_id: str | None = None) -> bool:
        """Stop the running job and pause the queue, or take a queued one off it.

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
                self._paused = True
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
        """The newest first, without what each changed: that is asked for one at a time."""
        with self._lock:
            return [{k: v for k, v in j.to_dict().items() if k != "changes"} for j in sorted(
                self._jobs.values(), key=lambda j: j.created_at, reverse=True
            )]
