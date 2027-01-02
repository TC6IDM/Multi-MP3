"""yt-dlp as a library: SoundCloud and YouTube through one rate-limited worker pool per provider.

Before this, each playlist was a separate scdl / yt-dlp subprocess walking its
tracks one by one, pacing itself with fixed sleeps and blind to every other
playlist in the run. That design couldn't be both fast and safe: in parallel
the processes multiplied the request rate past SoundCloud's limit; serially the
fixed sleeps idled while a single track downloaded and converted.

Here each provider gets one queue fed by all of its playlists, N worker threads
draining it, and one AdaptiveRateLimiter deciding when the next track may
start. Downloads and ffmpeg conversions overlap while the request rate stays
inside a single shared budget, and the instant the source pushes back every
worker pauses together.

Per playlist:
  1. resolve   — one flat playlist extraction (no per-track requests)
  2. reconcile — the state record says which tracks are done; those cost nothing
  3. queue     — everything else goes to the provider's workers
  4. record    — each finished track is written to the record immediately
  5. finish    — named "(0001) Title.mp3" (or .m4a), tagged and levelled (src/finisher.py)
"""

from __future__ import annotations

import collections
import contextlib
import io
import json
import logging
import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yt_dlp
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadCancelled

from src import health, loudness, to_check
from src.covers import save_cover
from src.dedupe import DoneIndex, copy_duplicate
from src.downloaders.sponsorblock import open_ydl
from src.finisher import Finisher, finish_file
from src.folders import claim_folder, is_foreign, usable_folder
from src.lanes import Planned, from_youtube, known_playlist, log_end, log_start, show_gone, ui_tracks, with_known
from src.layout import metadata_for, staging, ytdlp_cache
from src.link_kinds import cant_read, is_everything, is_list, videos_of
from src.links import once_each
from src.match import wanted
from src.models import (
    CODE_CANCELLED,
    CODE_FAILED,
    CODE_GONE,
    CODE_OK,
    CODE_PARTIAL,
    PROVIDER_LABELS,
    LinkResult,
)
from src.naming import plan_for
from src.playlist_file import write_playlist
from src.ratelimit import AdaptiveRateLimiter
from src.reach import AWAY, NO_INTERNET, ONLINE, Internet, disk_time, folder_is_there, looks_offline
from src.songfile import replace_file
from src.state import (
    DONE,
    FAILED,
    PENDING,
    UNAVAILABLE,
    PlaylistState,
    RecordSaveError,
    StateStore,
    UnreachableError,
    key_for,
    read_legacy_archive,
)
from src.tidy import TidyReport, free_name, match_files, replace_superseded, tidy_playlist
from src.tui import DownloadProgress
from src.utils import disk_is_full

if TYPE_CHECKING:
    from src.downloaders.youtube import YouTubeMatcher
    from src.youtube_account import Account

# ── Failure classification ──────────────────────────────────────────────

@dataclass
class Failure:
    # rate_limited — the source is pushing back; pause everything and retry
    # forbidden    — 401/403; on SoundCloud a stale client_id or a rate limit
    # unavailable  — gone at the source; retrying can't help
    # drm          — the source only streams it encrypted (SoundCloud does this
    #                to label releases); retrying can't help either
    # blocked      — downloaded, but its old file can't be replaced (Windows
    #                locks one that is open in a player); only that is retried
    # later        — not out yet (a premiere, a livestream): the next run asks again
    # error        — anything else; retried a few times, then recorded failed
    # search       — its source has nothing to download (Apple Music): it was
    #                always going to be searched for on YouTube
    # full         — no room on the disk: the lane stops, and the track stays pending
    # away         — the folder with the songs can't be reached: the same
    # cancelled    — Cancel was pressed mid-track; the track stays pending
    kind: str
    message: str
    retry_after: float | None = None


_RATE_MARKERS = (
    "http error 429", "too many requests", "rate limit", "rate-limit",
    "not a bot",                                   # YouTube's bot wall is its rate limit
    "this content isn't available, try again later",
)
_UNAVAILABLE_MARKERS = (
    "http error 404", "http error 410", "video unavailable", "this video is unavailable",
    "private video", "has been removed", "not available in your country",
    "geo restrict", "geo-restrict", "blocked it in your country", "copyright",
    "account associated with this video has been terminated", "members-only",
    "join this channel", "confirm your age", "this track is not available",
    "track was not found", "video is not available", "content is not available", "not available in your",
)
# "This video is not available yet" was taken for one that is gone, and a song that
# came out the week after was left out for good (#80).
_NOT_YET = re.compile(r"not available yet|\bpremier|\blive event\b|\blive ?stream(?! recording)|not currently live")


# Two or three requests: YouTube gives 30 videos at a time, SoundCloud 200 songs
PEEK_MOST = 100
# Bytes. Less room than one song and its cover need while they are put together
FULL_BELOW = 20_000_000

# What there is to read when a whole playlist is deleted or private. Narrower than
# the markers above: it is skipped from then on.
_GONE = re.compile(r"http error (?:404|410)\b|\bdoes not exist\b|\bplaylist is private\b", re.I)


def _retry_after(headers: Any) -> float | None:
    try:
        raw = headers.get("Retry-After") if headers else None
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None   # an HTTP-date; the default cooldown schedule is fine


def classify(exc: BaseException) -> Failure:
    """Decide what a yt-dlp failure means for the run."""
    # Without the colours yt-dlp gives its errors in a terminal: "[0;31mERROR:" was in a song's reason (#366)
    message = re.sub(r"\x1b\[[\d;]*m", "", str(exc))
    message = re.sub(r"^ERROR:\s*", "", message).strip() or exc.__class__.__name__
    # yt-dlp's bug-report boilerplate filled the 300 characters a record keeps
    # for the reason, and pushed what the YouTube fallback found off the end.
    message = re.sub(r";?\s*please report this issue on\b.*$", "", message, flags=re.I | re.S).strip() or message
    if disk_is_full(exc):
        return Failure("full", message)
    status, headers = None, None
    # The HTTP status is the most reliable signal, but yt-dlp wraps it:
    # DownloadError(exc_info) → ExtractorError(.cause) → HTTPError.
    stack: list[Any] = [exc]
    seen = set()
    while stack:
        e = stack.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        if isinstance(e, DownloadCancelled):
            return Failure("cancelled", message)
        if isinstance(e, HTTPError):
            status = getattr(e, "status", None)
            headers = getattr(getattr(e, "response", None), "headers", None)
            break
        stack.extend([getattr(e, "cause", None), e.__cause__, e.__context__])
        exc_info = getattr(e, "exc_info", None)
        if isinstance(exc_info, tuple) and len(exc_info) > 1:
            stack.append(exc_info[1])

    low = message.lower()
    if "not a bot" in low:                          # what it advises is for a command line
        message = "YouTube refuses this connection for now: it asks to confirm that you’re not a bot"
    if status == 429 or any(m in low for m in _RATE_MARKERS):
        return Failure("rate_limited", message, _retry_after(headers))
    if status in (401, 403) or "http error 403" in low or "http error 401" in low:
        return Failure("forbidden", message)
    if "drm protected" in low or "drm-protected" in low:
        return Failure("drm", message)
    if "requested format" in low:
        return Failure("error", message)   # "Requested format is not available" isn't the track being gone
    if _NOT_YET.search(low):
        return Failure("later", message)
    if status in (404, 410) or any(m in low for m in _UNAVAILABLE_MARKERS):
        return Failure("unavailable", message)
    return Failure("error", message)


# ── Provider profile ────────────────────────────────────────────────────

@dataclass
class EngineProfile:
    """Everything provider-specific the engine needs."""
    provider: str
    ydl_args: list[str]                 # yt-dlp CLI flags, parsed by yt-dlp itself
    outtmpl: str                        # relative to the output dir; first segment is the folder
    workers: int
    limiter: AdaptiveRateLimiter
    max_attempts: int = 3
    # SoundCloud answers a rate limit with 403 as often as 429.
    forbidden_is_rate_limit: bool = False
    # Import pre-records yt-dlp download archives (.archive/<key>.txt).
    legacy_archive: bool = False
    # yt-dlp's `track` names the real song (YouTube Music's own data). On
    # SoundCloud it is only the upload title again.
    uses_track_tag: bool = False
    # Give up on the lane after this many back-to-back cooldowns (~35 min with
    # the default 60/180/600s schedule) instead of waiting forever.
    give_up_after: int = 5
    # How often one track may pause the whole lane. A track that is refused
    # again after that is the problem itself, not our speed.
    pauses_per_track: int = 2
    # Seconds before a failed track's second and third try. The last one of a
    # playlist used to have all its tries within seconds of each other (#81).
    retry_waits: tuple[float, ...] = (30, 120)
    account: Account | None = None      # the sign-in YouTube gets, and when (src/youtube_account.py)
    own_opts: dict[str, Any] = field(default_factory=dict)      # the owner's, from *_YTDLP_OPTS
    # For a source yt-dlp can't download from: this reads the playlist instead of
    # yt-dlp, and every song is searched for on YouTube.
    read_playlist: Callable[[str], dict[str, Any]] | None = None
    before_run: Callable[[YtDlpEngine], None] | None = None
    refresh_auth: Callable[[YtDlpEngine], bool] | None = None
    backfill: Callable[[YtDlpEngine, list[dict[str, Any]]], None] | None = None

    @property
    def label(self) -> str:
        return PROVIDER_LABELS.get(self.provider, self.provider)


@dataclass(frozen=True)
class Peek:
    """What a playlist says about itself."""
    name: str
    songs: int | None           # None: it doesn't say
    by: str
    cover_url: str | None
    more: bool = False          # at least so many songs: it goes on


def is_gone(f: Failure) -> bool:
    """Does the source say there is no such playlist (any more)?"""
    return f.kind in ("unavailable", "error") and _GONE.search(f.message) is not None


def with_cookies(params: dict[str, Any], cookies: str) -> dict[str, Any]:
    """Options for one YoutubeDL, with its own copy of the cookies. Given a file,
    yt-dlp writes it anew each time an instance closes: with several workers that
    would end up mangling the owner's own export."""
    return {**params, "cookiefile": io.StringIO(cookies)} if cookies else params


# ── Internals ───────────────────────────────────────────────────────────

class _AnyEvent:
    """Quacks like threading.Event; set when any of its events is."""

    def __init__(self, *events: threading.Event) -> None:
        self._events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self._events)

    def wait(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not self.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(0.25, left))
        return True


# Unavailable tracks are asked for once more after this long.
RECHECK_DAYS = 7


class _WorkQueue:
    """Deque + condition. Requeues go to the front so a playlist finishes in order.

    Closing doesn't end it while a worker still holds an item, because that
    item may come back (a rate-limited track is requeued, not dropped).
    """

    def __init__(self) -> None:
        self._items: collections.deque[Any] = collections.deque()
        self._later: list[tuple[float, Any]] = []       # (not before, item)
        self._cond = threading.Condition()
        self._closed = False
        self._in_flight = 0

    def put(self, item: Any, front: bool = False, wait: float = 0) -> None:
        """`wait`: seconds before anyone gets it."""
        with self._cond:
            if wait > 0:
                self._later.append((time.monotonic() + wait, item))
            elif front:
                self._items.appendleft(item)
            else:
                self._items.append(item)
            self._cond.notify()

    def get(self, stopping: Callable[[], bool]) -> Any | None:
        with self._cond:
            while True:
                if stopping():
                    return None
                now = time.monotonic()
                self._items.extend(item for due, item in self._later if due <= now)
                self._later = [(due, item) for due, item in self._later if due > now]
                if self._items:
                    self._in_flight += 1
                    return self._items.popleft()
                if self._closed and self._in_flight == 0 and not self._later:
                    return None
                self._cond.wait(0.5)

    def done(self) -> None:
        with self._cond:
            self._in_flight -= 1
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def drain(self) -> list[Any]:
        with self._cond:
            items = [*self._items, *(item for _, item in self._later)]
            self._items.clear()
            self._later.clear()
            return items


@dataclass
class _Playlist:
    link: str
    position: int
    state: PlaylistState | None = None
    name: str = ""
    folder: str = ""
    total: int = 0
    extra: dict[str, Any] = field(default_factory=dict)
    info: dict[str, Any] = field(default_factory=dict)
    cover_url: str | None = None
    remaining: int = 0
    enqueued_all: bool = False
    started: bool = False
    finished: bool = False
    code: int = CODE_OK
    error: str = ""
    gone: bool = False              # deleted or private at the source
    foreign: set[Path] = field(default_factory=set)     # files in its folder that other playlists own
    tidied: TidyReport | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class _Ready:
    """A song that only has to be moved into its playlist folder."""
    staged: Path
    target: Path | None
    record: dict[str, Any]          # what its record gets, besides "done"


@dataclass
class _Track:
    pl: _Playlist
    key: str
    index: int
    entry: dict[str, Any]
    attempts: int = 0
    rate_hits: int = 0      # times this track was answered with a rate limit
    miss: str = ""          # why the YouTube fallback didn't find it
    gone: Failure | None = None     # its source can't deliver it: only YouTube is left to ask
    ready: _Ready | None = None     # downloaded and finished: only its place is still taken
    offline: bool = False   # the YouTube fallback couldn't be reached: no connection
    recheck: bool = False   # unavailable for RECHECK_DAYS: one request, to see if it still is
    signed_in: bool = False     # YouTube refused a guest: the linked account asks (src/youtube_account.py)


STAGE_FIELD = "multimp3_stage"      # our own field in yt-dlp's file name template
SONG_ARTISTS = "multimp3_artists"   # and in a read_playlist's entry: the song's own artists, not an uploader

# YouTube's stand-ins for videos it no longer shows: nothing to search for.
PLACEHOLDER = re.compile(r"^\[(?:deleted|private|unavailable) video\]$", re.I)


# What YouTube shows for a video that is gone; and a WebP can't go in a song's file (src/covers.py)
_NO_COVER = re.compile(r"/no_thumbnail|\.webp(?:\?|$)")


def _cover_of(provider: str, entry: dict[str, Any]) -> str | None:
    """Where the song's own service has its cover, when the playlist says so. Not for SoundCloud, where it
    can be the uploader's portrait: that one is looked up with the titles (soundcloud.py)."""
    if provider == "soundcloud":
        return None
    shown = [t for t in entry.get("thumbnails") or [] if t.get("url") and not _NO_COVER.search(t["url"])]
    biggest: dict[str, Any] = max(shown, key=lambda t: t.get("width") or 0, default={})
    return entry.get("thumbnail") or biggest.get("url")


def to_look_up(t: dict[str, Any]) -> bool:
    """Is there something the playlist didn't say about this song (backfill)? Its cover only counts when the
    file came from elsewhere: asking for a whole library's would cost SoundCloud's budget for nothing."""
    return (not t.get("title") or t.get("duration_ms") is None
            or bool(t.get("matched")) and t.get("cover_url") is None)


def _sentence(miss: str) -> str:
    return miss[:1].upper() + miss[1:] or "Not found on YouTube"


class _YdlLogger:
    """Sends yt-dlp's chatter to the log pane of the playlist being worked on."""

    _SKIP = re.compile(r"^\[debug\]|^\[download\]\s+\d+(\.\d+)?%|ETA\s+\d")

    def __init__(self, engine: YtDlpEngine) -> None:
        self._engine = engine

    def debug(self, msg: str) -> None:
        self._line(msg)

    def info(self, msg: str) -> None:
        self._line(msg)

    def warning(self, msg: str) -> None:
        self._line(f"WARNING: {msg}")

    def error(self, msg: str) -> None:
        self._line(msg)

    def _line(self, msg: str) -> None:
        if not msg or self._SKIP.search(msg):
            return
        pl = getattr(self._engine._tls, "playlist", None)
        if pl is not None:
            self._engine._log(pl, msg)
        else:
            self._engine.logger.debug(msg)


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


# ── Engine ──────────────────────────────────────────────────────────────

class YtDlpEngine:
    def __init__(self, profile: EngineProfile, output_dir: Path, logger: logging.Logger,
                 store: StateStore, progress: DownloadProgress,
                 cancel: threading.Event | None = None,
                 done_index: DoneIndex | None = None,
                 finisher: Finisher | None = None,
                 matcher: YouTubeMatcher | None = None,
                 chosen: Callable[[str, str], tuple[Path, dict[str, Any]]] | None = None,
                 internet: Internet | None = None,
                 ended: Callable[[str, str], None] | None = None) -> None:
        self.p = profile
        self.ended = ended              # told of each playlist that is over (src/in_line.py)
        self.internet = internet or Internet(logger)
        self.look_again = False         # ask for playlists that were gone, too
        # Tracks already downloaded for another playlist are copied, not fetched.
        self.done_index = done_index
        # Songs the source can't deliver (encrypted, gone, blocked) are looked
        # for on YouTube instead of being left out (_from_youtube).
        self.matcher = matcher
        # Songs a person gave a link for come from that link (src/chosen.py).
        self.chosen = chosen
        # Tags and volume for files that predate this run (new downloads are
        # finished by the worker before they're moved into place).
        self.finisher = finisher
        self.output_dir = output_dir.resolve()
        self.cachedir = ytdlp_cache(self.output_dir)
        # Workers download here and only move finished files into place (see
        # _promote) — never straight over an existing copy.
        self.staging = staging(self.output_dir, profile.provider)
        self.logger = logger
        self.store = store
        self.progress = progress
        self.cancel = cancel or threading.Event()
        # Set when the lane gives up (still rate-limited after repeated cooldowns).
        self._halt = threading.Event()
        self._stop = _AnyEvent(self.cancel, self._halt)
        self._tls = threading.local()
        self._generation = 0
        self._auth_lock = threading.Lock()
        self._auth_ok: bool | None = None       # None: no fresh credential asked for yet
        self._auth_at = 0.0
        self._lock = threading.Lock()
        self._params = self._build_params()
        self._task = ""
        self.run_started = time.time()
        # For health.py: did tracks fail far more than usual this run?
        self._downloaded = 0
        self._failures: list[str] = []

    @property
    def provider(self) -> str:
        return self.p.provider

    def _stopping(self) -> bool:
        return self._stop.is_set()

    # ── yt-dlp setup ─────────────────────────────────────────────────

    def _build_params(self) -> dict[str, Any]:
        """Options from yt-dlp's own CLI parser, so flags mean exactly what they
        mean on the command line, then the hooks a library caller needs."""
        opts: dict[str, Any] = dict(
            yt_dlp.parse_options(list(self.p.ydl_args) + ["-o", self.p.outtmpl]).ydl_opts)
        opts.update(self.p.own_opts)        # before ours, which the engine can't do without
        opts.update({
            "paths": {"home": str(self.staging)},
            "cachedir": str(self.cachedir),
            "logger": _YdlLogger(self),
            "progress_hooks": [self._progress_hook],
            "noprogress": True,
            # parse_options defaults to "only_download", which swallows download
            # errors — the engine has to see every failure to classify it.
            "ignoreerrors": False,
            "extract_flat": False,
            # Only tracks the record says aren't done reach a worker, so an
            # existing file there is stale — a reset, or a broken earlier
            # attempt — and must be replaced rather than skipped.
            "overwrites": True,
            # scdl used "" here; yt-dlp's default "NA" would rename tracks
            # whose uploader is missing.
            "outtmpl_na_placeholder": "",
        })
        return opts

    def _download_params(self) -> dict[str, Any]:
        """Each playlist downloads into a staging folder of its own. Two with one
        name, and the same song in the same place, wrote into one file (#75).

        The names in there are short, and only for in there: the playlist's name
        and the uploader's once more took the path past what Windows accepts (#74).
        Not --trim-filenames: it counts the folder too, so under a long playlist
        name every song came out with the same name."""
        outtmpl = dict(self._params["outtmpl"])
        outtmpl["default"] = f"%({STAGE_FIELD})s/%(playlist_index)04d %(title).80B.%(ext)s"
        return {**self._params, "outtmpl": outtmpl}

    def _resolve_params(self) -> dict[str, Any]:
        params: dict[str, Any] = dict(self._params)
        params.update({"extract_flat": "in_playlist", "skip_download": True,
                       # Folders are computed against the real output dir.
                       "paths": {"home": str(self.output_dir)},
                       "postprocessors": [], "progress_hooks": []})
        return params

    def _cookies(self, signed_in: bool = False) -> str:
        return self.p.account.cookies(signed_in) if self.p.account else ""

    def _signs_in(self, f: Failure, used: str) -> bool:
        """Is there an account to ask with now, after a refusal with the cookies `used` (#367)?"""
        return self.p.account is not None and self.p.account.again(f.message, used)

    def _ydl(self, cookies: str = "") -> yt_dlp.YoutubeDL:
        """This thread's YoutubeDL. Instances aren't thread-safe, so one each;
        rebuilt after an auth refresh so no extractor keeps a stale client id,
        and when it is somebody else who asks."""
        tls = self._tls
        generation = self._generation
        if getattr(tls, "made_for", None) != (generation, cookies):
            self._close_ydl()
            tls.ydl = open_ydl(with_cookies(self._download_params(), cookies))
            tls.made_for = (generation, cookies)
        ydl: yt_dlp.YoutubeDL = tls.ydl
        return ydl

    def _close_ydl(self) -> None:
        old = getattr(self._tls, "ydl", None)
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
            self._tls.ydl = None

    def _progress_hook(self, d: dict[str, Any]) -> None:
        # Raising here is how yt-dlp lets a caller abort mid-file.
        if self.cancel.is_set():
            raise DownloadCancelled("Cancelled")

    # ── Events ───────────────────────────────────────────────────────

    def _emit(self, pl: _Playlist, event: str, data: dict[str, Any]) -> None:
        self.progress.track_progress(self.provider, pl.link, event, data)

    def _log(self, pl: _Playlist, line: str) -> None:
        self.progress.track_progress(self.provider, pl.link, "log", {"line": line[:400]})

    # ── Run ──────────────────────────────────────────────────────────

    def _get_ready(self) -> None:
        if self.p.before_run:
            try:
                self.p.before_run(self)
            except Exception as e:
                self.logger.warning(f"{self.p.label} setup step failed: {e}")
        self.run_started = disk_time(self.output_dir)       # compared with file times

    def plan(self, links: list[str], tell: Callable[[Planned], None]) -> None:
        """A dry run: each playlist as run() starts on it, and nothing downloaded.
        It does change records and names, so only ever in a copy (src/preview.py)."""
        self._get_ready()
        for i, link in enumerate(once_each(self.provider, links, self.logger), 1):
            if self._stopping():
                return
            pl = _Playlist(link=link, position=i)
            self._tls.playlist = pl
            try:
                items = self._prepare(pl) or []
            except Exception as e:
                pl.error, items = str(e) or type(e).__name__, []
            finally:
                self._tls.playlist = None
            st = pl.state
            todo = [t for item in items if not item.recheck and st and (t := st.track(item.key))]
            tell(Planned(self.provider, link, pl.name, pl.gone, pl.error, st, pl.folder, todo,
                         again=sum(item.recheck for item in items), tidied=pl.tidied))

    def run(self, links: list[str]) -> list[LinkResult]:
        links = once_each(self.provider, links, self.logger)
        if not links:
            return []
        self._get_ready()
        self._task = f"{self.provider} ({len(links)} playlists)"
        self.progress.add_task(self._task, total=len(links))
        # Only one job runs at a time, so anything in staging is debris from an
        # interrupted run (.part files, unembedded thumbnails).
        shutil.rmtree(self.staging, ignore_errors=True)

        queue = _WorkQueue()
        playlists = [_Playlist(link=link, position=i) for i, link in enumerate(links, 1)]
        producer = threading.Thread(target=self._produce, args=(playlists, queue),
                                    name=f"{self.provider}-resolve", daemon=True)
        workers = [threading.Thread(target=self._work, args=(queue,),
                                    name=f"{self.provider}-dl-{n + 1}", daemon=True)
                   for n in range(max(1, self.p.workers))]
        try:
            producer.start()
            for w in workers:
                w.start()
            producer.join()
            for w in workers:
                w.join()
        finally:
            # Anything still queued — Cancel, or the lane gave up — simply stays
            # pending in its record; that's what the next run picks up.
            queue.drain()
            for pl in playlists:
                self._finish(pl)
        shutil.rmtree(self.staging, ignore_errors=True)
        health.record(self.output_dir, self.provider, self._downloaded, self._failures)
        return [LinkResult(self.provider, pl.link, pl.name or pl.link, pl.code, pl.position, len(links))
                for pl in playlists]

    def _produce(self, playlists: list[_Playlist], queue: _WorkQueue) -> None:
        """Resolve playlists one after another, feeding the queue as each lands,
        so the workers start on playlist 1 while playlist 2 is still resolving."""
        try:
            for pl in playlists:
                if self._stopping():
                    break
                self._tls.playlist = pl
                try:
                    items = self._prepare(pl)
                except Exception as e:
                    self.logger.error(f"💥 {self.p.label}: couldn't prepare {pl.link}: {e}")
                    pl.error = str(e)
                    items = None
                    if isinstance(e, RecordSaveError):
                        self._cant_record(e)
                finally:
                    self._tls.playlist = None
                if items is None:
                    self._finish(pl)
                    continue
                with pl.lock:
                    pl.remaining = len(items)
                for item in items:
                    queue.put(item)
                with pl.lock:
                    pl.enqueued_all = True
                    finish_now = pl.remaining <= 0
                if finish_now:
                    self._finish(pl)
                # Only now: it used to be fetched before the songs were queued,
                # and a slow picture kept the workers waiting for them.
                if pl.state is not None:
                    save_cover(pl.state, pl.cover_url, self.logger, self.cancel)
        finally:
            queue.close()

    # ── Resolve + reconcile ──────────────────────────────────────────

    def _resolve(self, pl: _Playlist) -> tuple[dict[str, Any], str] | None:
        if why := cant_read(pl.link):
            pl.error = why
            self.logger.error(f"❌ {self.p.label}: {pl.link}: {why}")
            self._log(pl, f"❌ {why}")
            return None
        attempts = 0        # that went wrong; a rate limit isn't one of them
        while not self._stopping():
            if not self.p.limiter.acquire(self._stop):
                return None
            issued, used = self.p.limiter.stamp(), self._cookies()
            try:
                with yt_dlp.YoutubeDL(with_cookies(self._resolve_params(), used)) as ydl:
                    info = (self.p.read_playlist(pl.link) if self.p.read_playlist
                            else self._extract(ydl, pl.link))
                    if not info:
                        raise RuntimeError("yt-dlp returned nothing for this link")
                    info = self._as_playlist(info, pl.link)
                    folder = self._folder_for(ydl, info)
                return info, folder
            except Exception as e:
                f = classify(e)
                if f.kind == "cancelled":
                    return None
                if f.kind == "rate_limited" and self._signs_in(f, used):
                    continue
                limited = self._as_rate_limit(pl, f, issued)
                if limited is None:
                    continue
                f = limited
                if f.kind == "rate_limited":
                    self._rate_limited(pl, f, issued)
                    continue
                if is_gone(f):
                    pl.gone = True
                    pl.error = f.message
                    return None
                if f.kind == "error" and looks_offline(f.message):
                    how = self.internet.outage(self._stop)
                    if how == AWAY:
                        pl.error = NO_INTERNET
                        self._halt.set()
                        return None
                    if how != ONLINE:
                        continue
                attempts += 1
                if f.kind == "error" and attempts < self.p.max_attempts:
                    self._log(pl, f"🔁 Couldn't read the playlist ({f.message[:150]}) — retrying")
                    self._stop.wait(5 * attempts)
                    continue
                pl.error = f.message
                self.logger.error(f"❌ {self.p.label}: couldn't read {pl.link}: {f.message[:300]}")
                self._log(pl, f"❌ Couldn't read the playlist: {f.message[:300]}")
                return None
        return None

    @staticmethod
    def _extract(ydl: yt_dlp.YoutubeDL, link: str) -> dict[str, Any] | None:
        """What is on the page: of a YouTube channel's first page, the videos (#305)."""
        info: dict[str, Any] | None
        if videos := videos_of(link):
            try:
                info = ydl.extract_info(videos, download=False)
                return info
            except yt_dlp.utils.YoutubeDLError as e:
                # An artist's "- Topic" channel has no tabs, and its first page is its songs
                if "does not have a videos tab" not in str(e):
                    raise
        info = ydl.extract_info(link, download=False)
        return info

    def peek(self, link: str) -> Peek:
        """A look at a playlist before it is added (src/link_check.py): asked for once,
        with only its first song, and nothing recorded. A channel's or a user's page never
        says how many it has, so there the first PEEK_MOST are counted. Raises what yt-dlp raises."""
        if self.p.before_run:
            self.p.before_run(self)
        try:
            info = self._peek(link)
        except Exception as e:
            # SoundCloud says 403 to an old client id too
            if classify(e).kind != "forbidden" or not self.p.refresh_auth or not self.p.refresh_auth(self):
                raise
            info = self._peek(link)
        pl = _Playlist(link=link, position=1)
        self._describe(pl, info, 0)
        by = info.get("uploader") or info.get("channel") or ""
        # The smallest that is big enough. The one for the Library can be SoundCloud's original, 2 MB
        small = [t for t in info.get("thumbnails") or [] if t.get("url") and (t.get("width") or 0) >= 120]
        cover = min(small, key=lambda t: t["width"])["url"] if small else pl.cover_url
        if not is_everything(link):
            return Peek(pl.name, info.get("playlist_count") or None, str(by), cover)
        entries = info.get("entries") or []
        songs = sum(1 for e in entries if e and not is_list(e))
        return Peek(pl.name, songs or None, str(by), cover, more=len(entries) >= PEEK_MOST)

    def fetch_one(self, url: str, name: str) -> tuple[Path, dict[str, Any]]:
        """One song by its own link, into staging: the file, and what yt-dlp knows about
        it (src/chosen.py). Raises what yt-dlp raises."""
        if self.p.before_run:
            self.p.before_run(self)
        try:
            return self._fetch_one(url, name)
        except Exception as e:
            if classify(e).kind != "forbidden" or not self.p.refresh_auth or not self.p.refresh_auth(self):
                raise
            return self._fetch_one(url, name)

    def _fetch_one(self, url: str, name: str, signed_in: bool = False) -> tuple[Path, dict[str, Any]]:
        if not self.p.limiter.acquire(self.cancel):
            raise DownloadCancelled("Cancelled")
        issued, used = self.p.limiter.stamp(), self._cookies(signed_in)
        # A short link can still turn out to be a set: then only its first song comes, and goes.
        # Not in self.staging: YouTube's lane empties that when it ends, and Spotify's or somebody
        # on the Live tab (src/in_line.py) can be downloading a song from YouTube right then.
        params = {**self._params, "noplaylist": True, "playlist_items": "1",
                  "paths": {"home": str(staging(self.output_dir, "chosen"))},
                  "outtmpl": {**self._params["outtmpl"], "default": f"{name.replace('%', '%%')}.%(ext)s"}}
        try:
            with open_ydl(with_cookies(params, used)) as ydl:
                info: dict[str, Any] = ydl.extract_info(url, download=True) or {}
        except Exception as e:
            f = classify(e)
            if self._signs_in(f, used):
                return self._fetch_one(url, name, signed_in=True)
            if f.kind == "rate_limited":
                self.p.limiter.on_rate_limited(f.retry_after, issued_at=issued, reason=f.message)
            raise
        self.p.limiter.on_success()
        if info.get("_type") in ("playlist", "multi_video"):
            raise RuntimeError("that link is a whole playlist, not one song")
        path = self._final_path(info)
        if path is None or not path.is_file():
            raise RuntimeError("yt-dlp finished without producing a file")
        return path, info

    def _peek(self, link: str) -> dict[str, Any]:
        if self.p.read_playlist:
            return self.p.read_playlist(link)
        first = f"1-{PEEK_MOST}" if is_everything(link) else "1"
        params = {**self._resolve_params(), "playlist_items": first}
        with yt_dlp.YoutubeDL(with_cookies(params, self._cookies())) as ydl:
            info = self._extract(ydl, link)
        if not info:
            raise RuntimeError("yt-dlp returned nothing for this link")
        if info.get("_type") not in ("playlist", "multi_video"):
            info = {**self._as_playlist(info, link), "playlist_count": 1}
        return info

    @staticmethod
    def _as_playlist(info: dict[str, Any], link: str) -> dict[str, Any]:
        """A single-track link is handled as a one-track playlist named after it."""
        if info.get("_type") in ("playlist", "multi_video"):
            return info
        entry = {
            "_type": "url", "url": info.get("webpage_url") or link,
            "id": info.get("id"), "title": info.get("title"),
            "uploader": info.get("uploader"), "ie_key": info.get("extractor_key"),
            "thumbnails": info.get("thumbnails"),
        }
        return {**info, "_type": "playlist", "entries": [entry]}

    def _folder_for(self, ydl: yt_dlp.YoutubeDL, info: dict[str, Any]) -> str:
        """The playlist's folder, computed by yt-dlp itself from the same output
        template — so it is byte-identical to what scdl and the old yt-dlp
        command produced, and existing downloads are found rather than refetched."""
        extra = yt_dlp.YoutubeDL._playlist_infodict(info, n_entries=len(info.get("entries") or []))
        sample = {**extra, "playlist_index": 1, "playlist_autonumber": 1,
                  "id": "x", "title": "x", "uploader": "x", "ext": "mp3"}
        path = Path(ydl.prepare_filename(sample))
        try:
            rel = path.resolve().parent.relative_to(self.output_dir)
        except ValueError:              # "..", and what Windows makes of "nul"
            return usable_folder(Path(str(info.get("title") or "")).name, self.output_dir)
        return usable_folder("" if str(rel) == "." else rel.as_posix(), self.output_dir)

    def _prepare(self, pl: _Playlist) -> list[_Track] | None:
        """Read the playlist, bring its record and folder up to date, and say
        which tracks are to be downloaded. None if it couldn't be read."""
        known = known_playlist(self.store, self.provider, pl.link)
        resolved = None
        if known is not None and known.gone_at and not self.look_again:
            pl.gone = True
        else:
            resolved = self._resolve(pl)
        if pl.gone:
            if known is not None:
                pl.name = show_gone(self.logger, self.progress, self.p.label, pl.link, known)
            else:
                # Never seen before: a wrong link as likely as a playlist that is gone.
                pl.gone = False
                message = f"no playlist at {pl.link}. It was deleted, is private, or the link is wrong"
                self.logger.error(f"❌ {self.p.label}: {message} ({pl.error[:300]})")
                self._log(pl, f"❌ There is {message}")
                pl.error = "There is no such playlist: deleted, private, or a wrong link"
        if resolved is None:
            return None
        info, folder = resolved
        st = pl.state = self.store.open(self.provider, pl.link)
        tracks = self._read_tracks(info, st)
        lists = sum(1 for e in info.get("entries") or [] if e and is_list(e))
        if lists:
            self._log(pl, f"📎 {lists} playlist(s) on this page are left out: only its songs are downloaded")
        missing = (info.get("playlist_count") or 0) - len(tracks) if self.p.read_playlist else 0
        if missing > 0:
            self.logger.warning(f"⚠️ {self.p.label}: {info.get('title')} has {missing} more song(s) than its page "
                                f"shows. Those can't be fetched yet")
            tracks = [{"entry": {"id": t.get("id")}, **t} for t in with_known(tracks, st.ordered(), numbered=True)]
        self._describe(pl, info, len(tracks))
        if self.p.backfill and any(map(to_look_up, tracks)):
            try:
                self.p.backfill(self, tracks)
            except Exception as e:
                self.logger.debug(f"Title backfill failed: {e}")

        if not tracks and st.ordered():
            # A blank answer far more often than a playlist someone emptied. The
            # record and the files stay as they are; there are no entries to
            # download from, so the unfinished ones wait too (they used to end
            # it with "couldn't prepare …: '2'").
            pl.error = f"{self.p.label} sent an empty playlist. Nothing was changed; run it again later"
            pl.folder = st.folder
            self._log(pl, f"⚠️ {pl.error}")
            self.progress.link_started(self.provider, pl.link, pl.name, st.summary()["total"], queued=True)
            self.progress.link_metadata(self.provider, pl.link, ui_tracks(st))
            return []
        note = self._open_record(pl, st, tracks, folder)
        items = self._work_items(pl, st, {t["key"]: t["entry"] for t in tracks})
        again = sum(item.recheck for item in items)
        if again:
            note += f" ({again} unavailable for a while: asking once more)"

        log_start(self.logger, self.p.label, pl.name, st, len(items), note)
        self.progress.link_started(self.provider, pl.link, pl.name, pl.total, queued=True)
        self.progress.link_metadata(self.provider, pl.link, ui_tracks(st))
        return items

    @staticmethod
    def _describe(pl: _Playlist, info: dict[str, Any], total: int) -> None:
        """What the playlist is called and shown with."""
        pl.extra = yt_dlp.YoutubeDL._playlist_infodict(info, n_entries=total)
        pl.name = str(info.get("title") or info.get("id") or pl.link)
        pl.total = total
        thumbs = [t for t in (info.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
        pl.cover_url = info.get("thumbnail") or (thumbs[-1]["url"] if thumbs else None)
        pl.info = {k: v for k, v in info.items()
                   if k not in ("entries", "requested_entries", "thumbnails") and not k.startswith("_")}

    @staticmethod
    def _read_tracks(info: dict[str, Any], st: PlaylistState) -> list[dict[str, Any]]:
        """The playlist's tracks in order, with what the record knows about each."""
        entries = info.get("entries") or []
        # yt-dlp leaves an empty entry for a track it couldn't read. Numbered
        # before those are dropped, or every song after one gets a number too low.
        numbers = info.get("requested_entries") or range(1, len(entries) + 1)
        tracks: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, entry in zip(numbers, entries):
            if not entry or is_list(entry):
                continue
            key = key_for(str(entry.get("id") or entry.get("url") or index), seen)
            artist = entry.get("uploader") or entry.get("channel") or ""
            known = st.track(key) or {}
            duration = entry.get("duration")
            artists = [a for a in entry.get(SONG_ARTISTS) or [artist] if a]
            tracks.append({
                "key": key, "index": int(index), "id": entry.get("id"),
                # Titles a previous run learned beat a stub with none.
                "title": entry.get("title") or known.get("title") or "",
                "artists": artists or known.get("artists") or [],
                "explicit": entry.get("explicit") if SONG_ARTISTS in entry else None,
                # What tells a YouTube match apart from a song of the same
                # name (src/match.py). 0 = asked, the source didn't say.
                "duration_ms": (int(duration * 1000) if isinstance(duration, (int, float)) and duration > 0
                                else known.get("duration_ms")),
                "cover_url": _cover_of(st.provider, entry) or known.get("cover_url"),
                "matched": bool(known.get("match")),        # only for to_look_up
                "entry": entry,
            })
        return tracks

    def _open_record(self, pl: _Playlist, st: PlaylistState, tracks: list[dict[str, Any]], folder: str) -> str:
        """Settle the playlist's folder, make the record match the playlist, and
        the files match the record. Returns what changed, for the log."""
        first_sight = st.is_new
        with self.store.folder_lock:
            claim = claim_folder(self.store, st, folder, [t["key"] for t in tracks],
                                 lambda f: len(match_files(self.output_dir / f, tracks)))
            pl.folder = claim.folder
            pl.foreign = claim.foreign
            if claim.folder != folder:
                self.logger.info(f"📁 Another playlist is already called {folder}: this one's folder is {claim.folder}")
            st.update_meta(name=pl.name, folder=pl.folder, url=pl.link,
                           album_artist=pl.extra.get("playlist_uploader"))
            st.sync_tracks(tracks)
            imported = self._seed(st, tracks, pl.folder, claim.foreign) if first_sight else 0
            tidied = tidy_playlist(st, since=self.run_started, shared_folder=self.store.shares_folder(st),
                                   on_move=self.done_index.moved if self.done_index else None,
                                   logger=self.logger, foreign=claim.foreign, came_from=claim.came_from)
            pl.tidied = tidied
            healed = st.heal()
            st.save()
        note = f" (found {imported} already downloaded)" if imported else ""
        if healed:
            note += f" ({healed} deleted since — fetching again)"
        if tidied.note():
            note += f" ({tidied.note()})"
        return note

    @staticmethod
    def _work_items(pl: _Playlist, st: PlaylistState, entries: dict[str, dict[str, Any]]) -> list[_Track]:
        """The tracks to download, in playlist order. With them the unavailable ones
        that nobody asked for in a while: some were private for a day, or blocked
        where a VPN was that evening, and stayed hidden until a reset (#81)."""
        long_ago = time.time() - RECHECK_DAYS * 86400
        return [_Track(pl=pl, key=t["key"], index=int(t.get("index") or 0), entry=entries[t["key"]],
                       recheck=t.get("status") == UNAVAILABLE)
                for t in st.ordered() if t.get("status", PENDING) in (PENDING, FAILED)
                or t.get("status") == UNAVAILABLE and (t.get("updated_at") or 0) < long_ago]

    def _seed(self, st: PlaylistState, tracks: list[dict[str, Any]], folder: str,
              foreign: set[Path] | None = None) -> int:
        """First sight of a playlist: count what earlier versions already
        downloaded as done, so switching to records doesn't refetch a library.
        Old SoundCloud archives say exactly which ids finished; otherwise a file
        numbered with the track's position — and named like it — is taken as it."""
        archived = read_legacy_archive(self.store.legacy_archive(st.key)) if self.p.legacy_archive else set()
        files = match_files(self.output_dir / folder, tracks, exclude=foreign) if folder else {}
        n = 0
        for t in tracks:
            path = files.get(t["key"])
            if path is not None or (t.get("id") and str(t["id"]) in archived):
                st.mark(t["key"], DONE, file=path, save=False)
                n += 1
        return n

    # ── Workers ──────────────────────────────────────────────────────

    def _work(self, queue: _WorkQueue) -> None:
        try:
            while True:
                item = queue.get(self._stopping)
                if item is None:
                    break
                try:
                    try:
                        self._process(item, queue)
                    except RecordSaveError:
                        raise
                    except Exception as e:
                        self.logger.error(f"💥 {self.p.label} worker crashed on {item.pl.name} #{item.index}: {e}")
                        self._record_failure(item, f"Internal error: {e}")
                except RecordSaveError as e:
                    self._cant_record(e)
                finally:
                    queue.done()
        finally:
            self._close_ydl()

    def _cant_record(self, e: RecordSaveError) -> None:
        """Stop the lane: whatever it downloads now would be downloaded again.

        A full disk used to end the workers one by one without a line in the
        log, or have a song that was already in place fetched again (#69).
        """
        if isinstance(e, UnreachableError):
            self._folder_away()
            return
        if not self._halt.is_set():
            self._halt.set()
            self.logger.error(f"🛑 {self.p.label} stops here: it {e}. Is the disk full, or does another program "
                              f"have the file open? Everything not downloaded yet is still to do: run again after.")

    def _failure(self, e: Exception) -> Failure:
        """classify, for a download. ffmpeg only says "Conversion failed!" when there is
        no room for the song, so an error nobody knows is checked against the disk."""
        f = classify(e)
        if f.kind == "error":
            if not folder_is_there(self.output_dir):
                return Failure("away", f.message)
            with contextlib.suppress(OSError):
                if shutil.disk_usage(self.output_dir).free < FULL_BELOW:
                    f.kind = "full"
        return f

    def _folder_away(self) -> None:
        """Stop the lane. A network drive dropped out: every song left would have failed
        three times, and been written down as failed once the drive was back (#307)."""
        if not self._halt.is_set():
            self._halt.set()
            self.logger.error(f"🛑 {self.p.label} stops here: the folder with your songs can't be reached "
                              f"({self.output_dir}). Is its drive connected? Everything not downloaded yet is "
                              f"still to do: run again once it is back.")

    def _no_internet(self) -> bool:
        """After a failure that looks like it: was it the connection? Waits for it a while,
        and stops the lane if it doesn't come back."""
        how = self.internet.outage(self._stop)
        if how == AWAY:
            self._halt.set()
        return how != ONLINE

    def _disk_full(self, why: str) -> None:
        """Stop the lane. Every song left used to be downloaded three times into a full
        disk and marked failed, and counted as a reason to update yt-dlp (#303)."""
        if not self._halt.is_set():
            self._halt.set()
            self.logger.error(f"🛑 {self.p.label} stops here: the disk with your songs on it is full ({why[:150]}). "
                              f"Make some room and run again: everything not downloaded yet is still to do.")

    def _start_playlist(self, pl: _Playlist) -> None:
        with pl.lock:
            if pl.started:
                return
            pl.started = True
        self.logger.info(f"\n{'=' * 60}")
        self.logger.info(f"[{self.provider.upper()} {pl.position}] {pl.name}")
        self.progress.link_started(self.provider, pl.link, pl.name, pl.total)

    def _process(self, item: _Track, queue: _WorkQueue) -> None:
        pl = item.pl
        if item.ready is not None:
            try:
                self._landed(item, self._place(item, item.ready))
            except OSError as e:
                self._blocked(item, e, queue)
            return
        known = (pl.state.track(item.key) if pl.state else None) or {}
        if known.get("chosen") and self.chosen is not None:
            self._from_link(item, str(known["chosen"]), queue)
            return
        if self._copy_duplicate(item):
            return
        if item.gone is None and known.get("drm") and self.matcher is not None:
            item.gone = Failure("drm", "DRM protected (seen on an earlier run)")
        if item.gone is None and self.p.read_playlist:
            item.gone = Failure("search", "")
        if item.gone is not None:
            # Asking the source again costs a request from its budget and gets
            # the same answer.
            self._start_playlist(pl)
            self._emit(pl, "track", {"current": item.index, "total": pl.total})
            self._handle_failure(item, item.gone, self.p.limiter.stamp(), queue)
            return
        if not self.p.limiter.acquire(self._stop):
            queue.put(item, front=True)
            return
        issued, used = self.p.limiter.stamp(), self._cookies(item.signed_in)
        self._start_playlist(pl)
        self._emit(pl, "track", {"current": item.index, "total": pl.total})
        self._tls.playlist = pl
        try:
            info = self._ydl(used).process_ie_result(
                dict(item.entry), download=True,
                # Exactly the context yt-dlp gives each entry when it walks a
                # playlist itself, so %(playlist)s / %(playlist_index)s in the
                # template come out as they always have.
                extra_info={**pl.extra, "playlist_index": item.index, "playlist_autonumber": item.index,
                            STAGE_FIELD: pl.state.key[-8:] if pl.state else "x"})
        except Exception as e:
            f = self._failure(e)
            if self._signs_in(f, used):
                item.signed_in = True
                self._log(pl, f"🔑 #{item.index}: YouTube refuses a guest — asking with the linked account")
                queue.put(item, front=True)
                return
            self._handle_failure(item, f, issued, queue)
            return
        finally:
            self._tls.playlist = None

        staged = self._final_path(info)
        if staged is None or not staged.is_file():
            self._handle_failure(item, Failure("error", "yt-dlp finished without producing a file"),
                                 issued, queue)
            return
        assert pl.state is not None
        pl.state.note(item.key, **self.song_meta(info))
        self.p.limiter.on_success()
        if self.p.account:
            self.p.account.worked(used)
        try:
            path = self._land(item, staged)
        except OSError as e:
            self._blocked(item, e, queue)
            return
        self._landed(item, path)

    def _from_link(self, item: _Track, url: str, queue: _WorkQueue) -> None:
        """The link a person gave for this song (#41), and nothing else when it fails:
        what the app would find by itself is what they didn't want."""
        pl = item.pl
        assert self.chosen is not None and pl.state is not None
        self._start_playlist(pl)
        self._emit(pl, "track", {"current": item.index, "total": pl.total})
        self._log(pl, f"🔗 #{item.index}: from the link chosen for it ({url})")
        try:
            staged, match = self.chosen(url, f"{pl.state.key[-8:]}-{item.key}")
            path = self._land(item, staged, match=match)
        except Exception as e:
            if isinstance(e, RecordSaveError):
                raise
            if item.ready is not None and isinstance(e, OSError):
                self._blocked(item, e, queue)
                return
            f = self._failure(e)
            if f.kind in ("cancelled", "full", "away") or looks_offline(f.message):
                self._handle_failure(item, f, 0.0, queue)
                return
            self._record_failure(item, f"The link chosen for it didn't work: {f.message}", breakage=False)
            return
        self._landed(item, path)

    def _landed(self, item: _Track, path: Path) -> None:
        match = item.ready.record.get("match") if item.ready else None
        self._emit(item.pl, "track_complete", {"index": item.index, "title": path.stem, **from_youtube(match)})
        self._track_finished(item.pl)

    def _blocked(self, item: _Track, e: OSError, queue: _WorkQueue) -> None:
        if not folder_is_there(self.output_dir):
            self._handle_failure(item, Failure("away", str(e)), 0.0, queue)
            return
        if disk_is_full(e):
            self._handle_failure(item, Failure("full", str(e)), 0.0, queue)
            return
        self._handle_failure(item, Failure("blocked", "Downloaded, but its old file couldn't be replaced, so that one "
                                           f"was kept. Close it in your player or CopyTrans and run again ({e})"),
                             0.0, queue)

    def _land(self, item: _Track, staged: Path, **record: Any) -> Path:
        """Tag, level and move a downloaded file into its playlist folder, and
        record the track done. Raises OSError if it can't be moved into place."""
        pl = item.pl
        assert pl.state is not None
        st = pl.state
        plan = plan_for(st, st.track(item.key) or {}, suffix=staged.suffix)
        finished = None
        try:
            # Tagged and levelled while still in staging, so the file that
            # lands in the playlist folder is already final.
            try:
                finished = finish_file(staged, plan.tags, level=bool(self.finisher and self.finisher.level),
                                       target=self.finisher.target if self.finisher else -14.0,
                                       stopped=self._stop.is_set)
            except loudness.StoppedError:       # it is downloaded, so keep it: the next run sees to the volume
                finished = finish_file(staged, plan.tags, level=False)
            if finished.problem:
                self._log(pl, f"⚠️ #{item.index}: couldn't measure its volume ({finished.problem}) — "
                              f"trying again next run")
        except Exception as e:
            self._log(pl, f"⚠️ #{item.index}: couldn't tag or level it ({e}) — keeping it as downloaded")
        # Never the staged path's own folder: that is the name yt-dlp gave it,
        # which another playlist may have (src/folders.py).
        target = (self.output_dir / pl.folder / (plan.name or staged.name)) if pl.folder else None
        if finished:
            record |= {"tagged": plan.sig, "gain": finished.gain, "target": finished.target}
        item.ready = _Ready(staged, target, record)
        item.recheck = False
        item.attempts = 0       # the download worked: what follows is a new thing to try
        return self._place(item, item.ready)

    def _place(self, item: _Track, ready: _Ready) -> Path:
        """The last step of _land. It can be tried again by itself: a file open in
        a player used to cost three whole downloads, all thrown away (#70)."""
        assert item.pl.state is not None
        st = item.pl.state
        target = ready.target
        if target is not None and is_foreign(target, item.pl.foreign):
            target = free_name(target)      # another playlist's song: beside it, never over it
        path = self._promote(ready.staged, target)
        # A re-download under a new name replaces the old copy, not joins it.
        replace_superseded(st, item.key, path)
        st.mark(item.key, DONE, file=path, **ready.record)
        if self.done_index is not None:
            self.done_index.add(self.provider, item.entry.get("id"), path, ready.record.get("match"))
        with self._lock:
            self._downloaded += 1
        return path

    def song_meta(self, info: dict[str, Any] | None) -> dict[str, Any]:
        """What the source says the song is, beyond the upload's title."""
        info = info or {}
        meta: dict[str, Any] = {}
        if info.get("title"):
            meta["title"] = str(info["title"])
        artists = info.get("artists") or ([info["artist"]] if info.get("artist") else [])
        artist = ", ".join(str(a) for a in artists if a)
        # YouTube's `track` is the song as YouTube Music / "Music in this
        # video" knows it. SoundCloud's is just the upload title again, but its
        # artist (from a label's publisher metadata) is real.
        if self.p.uses_track_tag and info.get("track"):
            meta["track_title"] = str(info["track"])
        if artist:
            meta["track_artist"] = artist
        return meta

    def _copy_duplicate(self, item: _Track) -> bool:
        """True if another playlist already has the track, which is now copied in."""
        pl = item.pl
        if self.done_index is None or pl.state is None:
            return False
        t = pl.state.track(item.key)
        copied = copy_duplicate(self.done_index, pl.state, t, pl.folder, self.logger) if t else None
        if copied is None:
            return False
        src, path = copied
        self._start_playlist(pl)
        self._log(pl, f"📎 #{item.index} already downloaded in {src.parent.name} — copied")
        self._emit(pl, "track_complete", {"index": item.index, "title": path.stem, "copied": True})
        self._track_finished(pl)
        return True

    def _promote(self, staged: Path, target: Path | None = None) -> Path:
        """Move a finished file from staging over its real location.

        Downloads land in a staging folder first because yt-dlp, told to
        overwrite, deletes the existing file *before* it starts downloading —
        so a cancelled or rate-limited re-download after a reset destroyed the
        old copy and left a .part in its place. Now the old file is only ever
        replaced, atomically, by a complete new one.
        """
        if target is None:
            try:
                rel = staged.resolve().relative_to(self.staging.resolve())
            except ValueError:
                return staged   # already outside staging; leave it where it is
            target = self.output_dir / Path(*rel.parts[1:])     # without the playlist's staging folder
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(staged, target)
        return target

    @staticmethod
    def _final_path(info: dict[str, Any] | None) -> Path | None:
        if not info:
            return None
        for d in reversed(info.get("requested_downloads") or []):
            fp = d.get("filepath") or d.get("_filename")
            if fp:
                return Path(fp)
        fp = info.get("filepath") or info.get("_filename")
        return Path(fp) if fp else None

    def _handle_failure(self, item: _Track, f: Failure, issued: float, queue: _WorkQueue) -> None:
        pl = item.pl
        if f.kind == "full":
            self._disk_full(f.message)
        if f.kind == "away":
            self._folder_away()
        if f.kind in ("cancelled", "full", "away") or (
                f.kind == "error" and looks_offline(f.message) and self._no_internet()):
            queue.put(item, front=True)
            return
        limited = self._as_rate_limit(pl, f, issued)
        if limited is None:
            queue.put(item, front=True)
            return
        f = limited
        if f.kind == "rate_limited":
            if self._stopping():
                queue.put(item, front=True)
                return
            # One track SoundCloud always answers with 403 used to come back to
            # the front after every cooldown: ~44 minutes of waiting, then the
            # lane gave up with most of the playlist untouched (#63).
            item.rate_hits += 1
            if item.rate_hits <= self.p.pauses_per_track:
                self._rate_limited(pl, f, issued)
                self._emit(pl, "track_retry", {"index": item.index})
                # Refused twice: let the other tracks show whether it's only this one
                queue.put(item, front=item.rate_hits == 1)
                return
            self._log(pl, f"⚠️ #{item.index} is refused every time — carrying on with the others")
        if f.kind == "unavailable" and item.recheck:
            # Still gone. One request is all it gets, and the reason stays as it was.
            assert pl.state is not None
            message = (pl.state.track(item.key) or {}).get("error") or f.message
            pl.state.mark(item.key, UNAVAILABLE, error=message)
            self._emit(pl, "track_failed", {"index": item.index, "error": message[:200], "unavailable": True})
            self._track_finished(pl)
            return
        if f.kind in ("unavailable", "drm", "search"):
            item.gone, item.offline = f, False
            try:
                found = self._from_youtube(item, f)
            except OSError as e:
                self._blocked(item, e, queue)
                return
            if found:
                return
            if self._stopping() or (item.offline and self._no_internet()):
                queue.put(item, front=True)   # stays to do, like any track Stop interrupts
                return
            if found is None:
                item.attempts += 1
                if item.attempts < self.p.max_attempts:
                    queue.put(item, wait=self._retry_wait(item))
                    return
            assert pl.state is not None
            miss = f", and {item.miss}" if item.miss else ""
            if f.kind == "drm":
                # Failed rather than unavailable, so the next run looks on
                # YouTube again — but never asks SoundCloud again (_process).
                message = f"Encrypted on {self.p.label} (DRM){miss}"
                pl.state.mark(item.key, FAILED, error=message, drm=True)
                self._emit(pl, "track_failed", {"index": item.index, "error": message[:200]})
            elif found is None:
                # Unavailable is for good. A YouTube that refused for an hour
                # hid songs that way which it does have (#65); failed ones get
                # another go on the next run.
                message = f"{f.message[:150]}{miss}" if f.message else _sentence(item.miss)
                pl.state.mark(item.key, FAILED, error=message)
                self._emit(pl, "track_failed", {"index": item.index, "error": message[:200]})
            else:
                message = f"{f.message[:150]}{miss}" if f.message else _sentence(item.miss)
                pl.state.mark(item.key, UNAVAILABLE, error=message)
                self._emit(pl, "track_failed", {"index": item.index, "error": message[:200],
                                                "unavailable": True})
            self._track_finished(pl)
            return
        if f.kind == "later":
            self._record_failure(item, f.message, breakage=False)
            return
        item.attempts += 1
        if item.attempts < self.p.max_attempts and not self._stopping() and not item.recheck:
            wait = self._retry_wait(item)
            self._log(pl, f"🔁 #{item.index} failed ({f.message[:150]}) — "
                          f"retry {item.attempts}/{self.p.max_attempts - 1} in {wait:.0f} s or later")
            queue.put(item, wait=wait)      # give whatever it was time to clear
            return
        self._record_failure(item, f.message, breakage=f.kind != "blocked")

    def _from_youtube(self, item: _Track, f: Failure) -> bool | None:
        """Find the song on YouTube when its source can't deliver it.

        SoundCloud streams many label releases encrypted only (13 of GYM
        BANGERS' 182 tracks: "This video is DRM protected"), and uploads get
        deleted or region-blocked. Those used to be left out. One search, scored
        by src/match.py; nothing is downloaded unless a result is clearly the
        same song. True if the track is now done, False if YouTube doesn't have
        it, None if YouTube couldn't tell us; item.miss then says why. Raises
        OSError if the song is here but its place is taken (item.ready).
        """
        pl = item.pl
        if self.matcher is None or pl.state is None or not pl.folder or self._stopping():
            return False
        t = pl.state.track(item.key) or {}
        ms = t.get("duration_ms")
        want = wanted(self.provider, t, ms / 1000 if ms else None)
        if not want.title or PLACEHOLDER.match(want.title) or not plan_for(pl.state, t).name:
            return False
        why = (f" is encrypted on {self.p.label} (DRM) —" if f.kind == "drm" else ":" if f.kind == "search"
               else f" isn't available on {self.p.label} —")
        if f.kind != "search":
            self._emit(pl, "track_retry", {"index": item.index})
        self._log(pl, f"🔎 #{item.index}{why} searching YouTube for “{want.query}”")
        try:
            own_id = str(item.entry.get("id") or "")
            found, closest = self.matcher.find(want, exclude=(to_check.refused(t) | {own_id}) - {""})
            if found is None:
                pl.state.note(item.key, close=to_check.worth_asking(closest))
                item.miss = (f"no sure match on YouTube (closest: {closest.describe()})" if closest
                             else "nothing for it on YouTube")
                self._log(pl, f"❌ #{item.index}: {item.miss}")
                return False
            self._log(pl, f"🎯 #{item.index}: {found.describe()} — {found.why}")
            staged = self.matcher.download(found.candidate.url, self.staging / "youtube-match",
                                           re.sub(r"[^\w-]+", "_", item.key)[:80])
            if staged is None:
                raise RuntimeError("yt-dlp finished without producing a file")
            path = self._land(item, staged, match=found.record(), **({"drm": True} if f.kind == "drm" else {}))
        except Exception as e:
            if isinstance(e, RecordSaveError) or (item.ready is not None and isinstance(e, OSError)):
                raise           # found and downloaded: nothing to do with YouTube
            failure = self._failure(e)
            item.offline = failure.kind == "error" and looks_offline(failure.message)
            if failure.kind == "full":
                self._disk_full(failure.message)
            elif failure.kind == "away":
                self._folder_away()
            elif failure.kind != "cancelled":
                item.miss = f"the YouTube match failed ({failure.message[:150]})"
                self._log(pl, f"❌ #{item.index}: {item.miss}")
            # The match being gone or encrypted itself is an answer. A refusal,
            # a dropped connection or a locked file isn't.
            return False if failure.kind in ("unavailable", "drm") else None
        self._log(pl, f"✅ #{item.index} downloaded from YouTube{'' if f.kind == 'search' else ' instead'}")
        self._landed(item, path)
        return True

    def _retry_wait(self, item: _Track) -> float:
        waits = self.p.retry_waits
        return waits[min(item.attempts, len(waits)) - 1] if waits else 0

    def _record_failure(self, item: _Track, message: str, breakage: bool = True) -> None:
        """`breakage`: counts towards the "update yt-dlp" advice (src/health.py)."""
        pl = item.pl
        if breakage:
            with self._lock:
                self._failures.append(message)
        if pl.state is not None:
            pl.state.mark(item.key, FAILED, error=message)
        self._emit(pl, "track_failed", {"index": item.index, "error": message[:200]})
        self._track_finished(pl)

    def _as_rate_limit(self, pl: _Playlist, f: Failure, issued: float) -> Failure | None:
        """What a refusal means here. SoundCloud says 403 when it rate-limits, but
        also when our client id has gone stale: None if there is a fresh one now,
        so just ask again. Anything else comes back as it was."""
        if f.kind != "forbidden" or not self.p.forbidden_is_rate_limit:
            return f
        return None if self._has_fresh_auth(pl, issued) else Failure("rate_limited", f.message)

    def _rate_limited(self, pl: _Playlist, f: Failure, issued: float) -> None:
        # Without a working client id everything is refused, however slow we go:
        # that says nothing about the speed the next run should start at.
        if not self.p.limiter.on_rate_limited(f.retry_after, issued_at=issued, reason=f.message,
                                              remember=self._auth_ok is not False):
            return   # another worker already started this cooldown
        snap = self.p.limiter.snapshot()
        msg = (f"⏳ {self.p.label} is rate-limiting — pausing all {self.p.label} downloads for "
               f"{snap['paused_for']:.0f}s, then continuing at {snap['rate']:.0f} tracks/min")
        self.logger.warning(msg)
        self._log(pl, msg)
        if snap["hits"] > self.p.give_up_after:
            self._halt.set()
            self.logger.error(
                f"🛑 {self.p.label} is still refusing after {snap['hits']} cooldowns — stopping. "
                f"Everything not downloaded yet is recorded as still to do; re-run later to "
                f"continue from exactly here.")

    def _has_fresh_auth(self, pl: _Playlist, issued: float) -> bool:
        """True if there is a newer credential than the one a request sent at
        `issued` used. A 403 is often just a stale client id; one is fetched per run.

        A stale id hits every worker at once. Only the first used to wait for the
        fresh one: the others called it a rate limit, which cost a pause of
        minutes and a halved speed that the next runs started from (#66).
        """
        if not self.p.refresh_auth:
            return False
        with self._auth_lock:       # the others wait here for the answer
            if self._auth_ok is not None:
                return self._auth_ok and issued <= self._auth_at
            self._log(pl, f"🔑 403 from {self.p.label} — retrying with a fresh client id")
            try:
                self._auth_ok = bool(self.p.refresh_auth(self))
            except Exception as e:
                self.logger.warning(f"{self.p.label} credential refresh failed: {e}")
                self._auth_ok = False
            if self._auth_ok:
                self._generation += 1
            self._auth_at = self.p.limiter.stamp()
            return self._auth_ok

    # ── Completion ───────────────────────────────────────────────────

    def _track_finished(self, pl: _Playlist) -> None:
        with pl.lock:
            pl.remaining -= 1
            finish = pl.enqueued_all and pl.remaining <= 0 and not pl.finished
        if finish:
            self._finish(pl)

    def _finish(self, pl: _Playlist) -> None:
        with pl.lock:
            if pl.finished:
                return
            pl.finished = True
        try:
            self._settle(pl)
        except Exception as e:
            pl.code = CODE_FAILED
            self.logger.error(f"💥 {self.p.label}: couldn't finish {pl.name or pl.link}: {e}")
        # Always: without it the page shows the playlist as downloading for good.
        self.progress.link_complete(self.provider, pl.link, pl.name or pl.link, pl.code)
        if self.ended is not None:
            self.ended(self.provider, pl.link)
        if self._task:
            self.progress.advance(self._task)

    def _settle(self, pl: _Playlist) -> None:
        """Save the record and work out how the playlist ended (pl.code)."""
        label = self.p.label
        if pl.gone:
            pl.code = CODE_GONE
        elif pl.state is None:
            # Never resolved: Cancel, the lane giving up before reaching it
            # (still to do — not a failure of this playlist), or a dead link.
            pl.code = (CODE_CANCELLED if self.cancel.is_set()
                       else CODE_PARTIAL if self._halt.is_set() else CODE_FAILED)
            pl.name = pl.name or pl.link.split("?")[0].rstrip("/").split("/")[-1]
        else:
            pl.state.save()
            if pl.error and not self.cancel.is_set():
                # Not "done", even with every known track here: nobody could
                # check the playlist this time.
                pl.code = CODE_FAILED
                self.logger.warning(f"⚠️ {label}: {pl.name} — {pl.error}")
            else:
                pl.code = log_end(self.logger, label, pl.name, pl.state, self.cancel.is_set())
            self._write_metadata(pl)
            write_playlist(pl.state, self.logger)
            if self.finisher is not None:
                self.finisher.submit_playlist(pl.state)

    def _write_metadata(self, pl: _Playlist) -> None:
        """Playlist info + the per-track record, in .metadata/ as before."""
        if pl.state is None:
            return
        name = Path(pl.folder).name if pl.folder else pl.name
        if not name:
            return
        path = metadata_for(self.output_dir, name)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = _jsonable({**pl.info, "tracks": pl.state.ordered()})
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except (OSError, ValueError) as e:
            self.logger.debug(f"Could not write metadata for {name}: {e}")
