import logging
import os
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadCancelled

from src.downloaders import sponsorblock
from src.downloaders.sponsorblock import open_ydl
from src.downloaders.ytdlp_engine import EngineProfile, YtDlpEngine, classify, with_cookies
from src.layout import real_place, ytdlp_cache
from src.match import Candidate, Scored, Want, best
from src.ratelimit import AdaptiveRateLimiter
from src.settings import Audio, Lane, read_env
from src.tools import deno_path

# One cookie in a cookies.txt: domain, subdomains, path, https, expiry, name, value.
_COOKIE = re.compile(r"(?:#HttpOnly_)?\.?(?:[\w-]+\.)*youtube\.com(?:\t[^\t]*){3}\t\d*(?:\.\d+)?(?:\t[^\t]*){2}", re.I)


def youtube_cookies(output_dir: Path, logger: logging.Logger | None = None) -> str:
    """The YouTube cookies in the file YOUTUBE_COOKIES names, for videos that
    want a signed-in, grown-up viewer. "" when there are none.

    Only YouTube's lines: an export often has every site's, and yt-dlp prints a
    line it can't read, value and all. A relative path is looked for in the
    downloads folder too, the one place both Docker containers can see.
    """
    wanted = os.getenv("YOUTUBE_COOKIES", "").strip()
    if not wanted:
        return ""
    why = "there is no such file"
    for path in (Path(wanted).expanduser(), real_place(output_dir) / wanted):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as e:
            why = f"it can't be read ({type(e).__name__})"
            break
        lines = [line for line in text.splitlines() if _COOKIE.fullmatch(line)]
        if lines:
            return "\n".join(["# Netscape HTTP Cookie File", *lines, ""])
        why = "it has no YouTube cookies in cookies.txt format"
        break
    if logger is not None:
        logger.warning(f"⚠️ YOUTUBE_COOKIES is set to {wanted}, but {why}. Going on without")
    return ""


def youtube_args(audio: Audio, logger: logging.Logger | None = None) -> list[str]:
    """yt-dlp flags for a song from YouTube — the playlists, and the fallback
    search below."""
    # yt-dlp needs a JS runtime for YouTube's challenge — without one every
    # request is HTTP 403. Point it at the venv's deno explicitly, since the
    # venv's Scripts directory is only on PATH when activated.
    deno = deno_path()
    if not deno and logger is not None:
        logger.warning("⚠️ deno not found — YouTube downloads will likely fail with HTTP 403. "
                       "Install it with `pip install deno`.")
    return [
        *audio.ytdlp_args,
        "--embed-thumbnail", "--embed-metadata",
        "--js-runtimes", f"deno:{deno}" if deno else "deno",
        "--retries", "5",
        "--extractor-retries", "1",
        *(sponsorblock.ARGS if read_env("YOUTUBE_SPONSORBLOCK") else []),
    ]


class YouTubeDownloader:
    """YouTube playlists through the in-process yt-dlp engine.

    Same options and filenames as the old `yt-dlp` subprocess, but tracks now
    download several at a time instead of strictly one after another, under a
    shared limiter that backs off when YouTube starts asking whether we're a bot.
    """

    OUTTMPL = "%(playlist_title)s/%(playlist_index)02d %(uploader)s - %(title)s.%(ext)s"

    def __init__(self, output_dir: Path, logger: logging.Logger, audio: Audio | None = None) -> None:
        self.output_dir = output_dir
        self.logger = logger
        self.audio = audio or Audio()

    def profile(self, lane: Lane, limiter: AdaptiveRateLimiter) -> EngineProfile:
        return EngineProfile(
            provider="youtube", uses_track_tag=True, ydl_args=youtube_args(self.audio, self.logger),
            outtmpl=self.OUTTMPL, workers=lane.workers, limiter=limiter,
            max_attempts=read_env("YOUTUBE_MAX_ATTEMPTS"), cookies=youtube_cookies(self.output_dir),
            own_opts=read_env("YOUTUBE_YTDLP_OPTS"),
        )


class _Quiet:
    """yt-dlp logger that keeps the fallback's chatter out of the console;
    failures still arrive as exceptions."""

    def debug(self, msg: str) -> None:
        pass

    info = warning = error = debug


class YouTubeMatcher:
    """Finds a song on YouTube when its own source can't deliver it.

    Used for SoundCloud tracks that SoundCloud only streams encrypted (DRM),
    uploads that are gone or blocked at the source, and Spotify tracks whose
    YouTube video spotdl picked wouldn't download. One search request returns
    up to RESULTS candidates; src/match.py decides which, if any, is the song.

    Every search and download takes its turn with YouTube's own lane, through
    the same limiter. Three SoundCloud workers searching at will on top of that
    lane made YouTube refuse both (#65).
    """

    RESULTS = 10
    # After this many cooldowns in a row, stop asking: a SoundCloud worker
    # waiting for YouTube isn't downloading anything.
    GIVE_UP_AFTER = 3

    def __init__(self, output_dir: Path, cancel: threading.Event | None = None,
                 audio: Audio | None = None, limiter: AdaptiveRateLimiter | None = None) -> None:
        self.cancel = cancel or threading.Event()
        self.limiter = limiter
        self._cookies = youtube_cookies(output_dir)
        args = youtube_args(audio or Audio()) + ["--no-playlist"]
        self._params: dict[str, Any] = {**yt_dlp.parse_options(args).ydl_opts, **read_env("YOUTUBE_YTDLP_OPTS")}
        self._params.update({
            "cachedir": ytdlp_cache(output_dir),
            "logger": _Quiet(), "quiet": True, "no_warnings": True, "noprogress": True,
            "ignoreerrors": False, "overwrites": True, "outtmpl_na_placeholder": "",
            "progress_hooks": [self._progress_hook],
        })

    def _progress_hook(self, d: dict[str, Any]) -> None:
        if self.cancel.is_set():
            raise DownloadCancelled("Cancelled")

    @contextmanager
    def turn(self) -> Iterator[None]:
        """Around one request: waits for its turn, and tells the limiter how it went."""
        if self.limiter is None:
            yield
            return
        if self.limiter.consecutive_hits >= self.GIVE_UP_AFTER:
            raise RuntimeError("YouTube keeps refusing — the next run tries again")
        if not self.limiter.acquire(self.cancel):
            raise DownloadCancelled("Cancelled")
        issued = self.limiter.stamp()
        try:
            yield
        except Exception as e:
            f = classify(e)
            if f.kind == "rate_limited":
                self.limiter.on_rate_limited(f.retry_after, issued_at=issued, reason=f.message)
            raise
        self.limiter.on_success()

    def find(self, want: Want, exclude: set[str] | None = None) -> tuple[Scored | None, Scored | None]:
        """(the match to download or None, the closest candidate). One search
        request, and a few more only while nothing close is found (Want.queries).

        `exclude`: video ids not to offer — a blocked YouTube video turns up in
        a search for its own title.
        """
        params = {**self._params, "extract_flat": "in_playlist", "skip_download": True,
                  "postprocessors": [], "progress_hooks": []}
        candidates: dict[str, Candidate] = {}
        found, closest = None, None
        for query in want.queries:
            with self.turn(), yt_dlp.YoutubeDL(with_cookies(params, self._cookies)) as ydl:
                info = ydl.extract_info(f"ytsearch{self.RESULTS}:{query}", download=False) or {}
            for e in info.get("entries") or []:
                c = Candidate.from_entry(e) if e else None
                if c is not None and c.id not in (exclude or set()):
                    candidates.setdefault(c.id or c.url, c)
            found, closest = best(want, list(candidates.values()))
            if found is not None:
                break
        return found, closest

    def download(self, url: str, folder: Path, stem: str) -> Path | None:
        """Download `url` as `folder/stem` plus the format's suffix; the file, or
        None if none appeared."""
        folder.mkdir(parents=True, exist_ok=True)
        params = {**self._params, "paths": {"home": str(folder)},
                  "outtmpl": {"default": f"{stem.replace('%', '%%')}.%(ext)s"}}    # a song can be "100%"
        with self.turn(), open_ydl(with_cookies(params, self._cookies)) as ydl:
            info = ydl.extract_info(url, download=True)
        path = YtDlpEngine._final_path(info)
        return path if path is not None and path.is_file() else None
