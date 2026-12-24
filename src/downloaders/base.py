import json
import logging
import os
import re
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from logging import Logger
from pathlib import Path
from typing import Any

import psutil
from yt_dlp.utils import DownloadCancelled

from src.downloaders.youtube import YouTubeMatcher
from src.layout import ERRORS_DIR
from src.match import Scored, Want
from src.settings import Audio
from src.songfile import RECOVERING, fit_name
from src.utils import subprocess_env

# High-frequency subprocess output that must never reach the SSE stream.
# Progress ticks arrive many times per second per download; forwarding them
# floods the browser and freezes the log pane.
_NOISE = re.compile(
    r'\[download\]\s+\d+\.?\d*%'          # yt-dlp percentage ticks
    r'|ETA\s+\d'                           # ETA updates
    r'|\d+\.?\d*(?:Ki|Mi|Gi)?B/s'          # transfer-rate updates
    r'|frame=\s*\d+'                       # ffmpeg progress
    r'|size=\s*\d+'                        # ffmpeg size updates
    r'|\r'                                 # carriage-return redraws
)

# What a line about one song has in it. Its title can look like any of the above.
_ABOUT_A_SONG = ('Downloaded "', "open.spotify.com/track/", "No results found for song:")

# spotdl_runner.py prints the playlist's song list on one line behind this.
SONGS_MARKER = "@@MULTIMP3_SONGS@@"
GONE_MARKER = "@@MULTIMP3_GONE@@"       # Spotify has no such playlist (any more)
GONE = 404                              # the "exit code" of a run that ended that way

# A subprocess that prints nothing for this long is wedged. This replaces a flat
# one-hour cap on the whole run, which a large Spotify playlist could exceed
# while working perfectly.
IDLE_TIMEOUT = 15 * 60

# How long Stop waits for a song list that is being answered (on_songs).
PREPARE_TIMEOUT = 30.0

# How long the last output may take to come through once the tool has ended.
LINGER_TIMEOUT = 10.0


# How spotdl reports a failed song, in its output and in its --save-errors file:
#   https://open.spotify.com/track/<id> - AudioProviderError: ...
# The link is the only reliable way to tell which song it was. The " - " has to
# be there: other lines name a track's link without anything having failed.
_SPOTDL_FAIL = re.compile(r"https?://open\.spotify\.com/track/([A-Za-z0-9]+)\S*\s*-\s*(.+)")


def _children(pid: int) -> dict[int, psutil.Process]:
    try:
        return {p.pid: p for p in psutil.Process(pid).children(recursive=True)}
    except psutil.Error:
        return {}


def _left_by(pid: int, started: float) -> dict[int, psutil.Process]:
    """The children of a process that has ended. Windows still knows whose they
    were; elsewhere only _children() taken while it ran can tell. Slow (a second
    or so), so only for when something is known to be left."""
    found = {}
    for p in psutil.process_iter():
        with suppress(psutil.Error):
            if p.ppid() == pid and p.create_time() >= started - 1:      # a number can be used again
                found[p.pid] = p
                found.update(_children(p.pid))
    return found


def _names(processes: list[psutil.Process]) -> str:
    names = set()
    for p in processes:
        with suppress(psutil.Error):
            names.add(p.name())
    return ", ".join(sorted(names))


class SearchError(Exception):
    """YouTube didn't answer a recovery search. Says nothing about the song."""


class BaseDownloader(ABC):
    """Shared plumbing for downloaders that drive an external tool (spotdl)."""

    def __init__(self, output_dir: Path, logger: Logger,
                 cancel: threading.Event | None = None, audio: Audio | None = None,
                 matcher: YouTubeMatcher | None = None):
        self.output_dir = output_dir
        self.logger = logger
        self.errors_dir = output_dir / ERRORS_DIR
        self.errors_dir.mkdir(parents=True, exist_ok=True)
        # The run's own event, so Cancel reaches running tools.
        self.cancel = cancel or threading.Event()
        self.audio = audio or Audio()
        self.matcher = matcher or YouTubeMatcher(output_dir, self.cancel, self.audio)

    @abstractmethod
    def download(self, link: str,
                 on_progress: Callable[[str, dict[str, Any]], None] | None = None
                 ) -> tuple[int, Path]:
        """Return (return_code, errors_file).

        `on_progress` is passed per call rather than stored on the instance so
        that one downloader can safely serve concurrent links.
        """
        raise NotImplementedError

    def _download(self, name: str, link: str, cmd: list[str],
                  _errors_file: Path | None = None,
                  on_progress: Callable[[str, dict[str, Any]], None] | None = None,
                  stats_out: dict[str, Any] | None = None,
                  on_songs: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None,
                  env: dict[str, str] | None = None) -> tuple[int, Path]:
        """Run a downloader subprocess, parsing its output for progress.

        `stats_out`, when given, IS the live stats dict the reader thread
        updates, so a caller can see how far a run got.

        `on_songs` answers spotdl_runner.py's handshake: it receives the song
        list the runner prints and returns the reply (which songs to skip, and a
        folder when it isn't the playlist's own name), which is written back on
        the child's stdin. If it raises, spotdl is told to stop: without a list
        of songs to skip it would fetch every one again, over the files that
        are there.
        """
        errors_file = _errors_file or (
            self.errors_dir / f"errors-{name}-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.txt")

        self.logger.info(f"🎵 {name}: {link.split('?')[0]}")
        self.logger.info(f"📁 → {self.output_dir}")

        stats: dict[str, Any] = stats_out if stats_out is not None else {}
        stats.update({"errors": 0, "last_error": "", "last_output": time.monotonic()})

        def safely(event: str, data: dict[str, Any]) -> None:
            """Progress is never worth a run. One exception in here used to end the
            thread that reads spotdl's output: spotdl then stood still on a full
            pipe until the idle timeout, which blamed spotdl for it (#94)."""
            assert on_progress is not None
            try:
                on_progress(event, data)
            except Exception as e:
                if not stats.get("progress_failed"):
                    stats["progress_failed"] = True
                    self.logger.warning(f"⚠️ {name}: the page couldn't be told about {event} "
                                        f"({type(e).__name__}: {e}). The run goes on")

        # Per-call callback keeps this instance safe for concurrent links
        cb = safely if on_progress is not None else None

        # spotdl titles can still arrive without a closing quote if any TUI
        # wrapping occurs, so the closing quote is optional and a trailing
        # "  module.py:123" suffix (Rich's log location column) is trimmed.
        # The title itself can have quotes in it: it ends at the one before the ":".
        re_spotdl_done = re.compile(r'Downloaded\s+"(.+?)(?:"(?::|\s*$|\s{2,})|\s{2,}\S+\.py:\d+|$)')
        re_spotdl_skip = re.compile(
            r'"([^"]*?)"\s+(?:is\s+)?already\s+(?:downloaded|exists)'
            r'|Skipping\s+(.+?)\s+\(file already exists\)'
        )
        re_spotdl_search = re.compile(r'Searching for\s+"([^"]*?)(?:"|\s{2,}\S+\.py:\d+|$)')
        # --simple-tui emits per-song status lines ("Artist - Title: Downloading")
        # and a running tally ("7/23 complete"). Deliberately excludes ": Done",
        # because spotdl also prints `Downloaded "..."` for the same track and
        # counting both would advance progress twice.
        re_spotdl_active = re.compile(
            r'^\s*(.+?):\s+(?:Searching for song|Getting audio meta|Downloading'
            r'|Embedding metadata|Converting)\s*$'
        )
        re_spotdl_tally = re.compile(r'^\s*(\d+)/(\d+)\s+complete\s*$')
        # spotdl also fails without ever naming a Spotify URL, e.g.
        #   LookupError: No results found for song: SHAKING - CARBONE
        # Here the song title is the only handle we get.
        re_spotdl_notfound = re.compile(
            r'(?:LookupError:\s*)?No results found for song:\s*(.+?)\s*$'
        )

        proc: subprocess.Popen[str] | None = None
        try:
            # deno's directory goes on PATH: spotdl's bundled yt-dlp looks it
            # up there for YouTube's JS challenge.
            proc = subprocess.Popen(cmd, env={**subprocess_env(), **(env or {})}, cwd=str(self.output_dir),
                                    stdin=subprocess.PIPE if on_songs else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace")

            def _refuse(why: str) -> None:
                stats["refused"] = True
                message = f"{why}. Nothing was downloaded"
                self.logger.error(f"💥 {message}: {link.split('?')[0]}")
                if cb:
                    cb("log", {"line": f"❌ {message}"})
                    cb("error", {"message": message})

            def _answer_songs(line: str) -> None:
                try:
                    songs = json.loads(line[len(SONGS_MARKER):].strip() or "[]")
                except ValueError as e:
                    _refuse(f"Couldn't read the song list from spotdl ({e})")
                    self._kill_process_tree(proc)
                    return
                stats["preparing"] = True
                try:
                    reply = on_songs(songs) if on_songs is not None else {"skip": []}
                except Exception as e:
                    _refuse(f"Couldn't prepare the track list ({e})")
                    # Answered all the same: an unanswered runner would wait forever.
                    reply = {"abort": True}
                finally:
                    stats["preparing"] = False
                if proc.stdin is not None:
                    try:
                        proc.stdin.write(json.dumps(reply) + "\n")
                        proc.stdin.flush()
                        proc.stdin.close()
                    except OSError:
                        pass

            # Hoist attribute lookups out of the loop — this runs once per
            # subprocess line, tens of thousands of times per playlist.
            debug_on = self.logger.isEnabledFor(logging.DEBUG)
            log_debug = self.logger.debug
            noise_search = _NOISE.search

            def _read_line(line: str) -> None:
                if not line:
                    return
                # Before every filter: a song list is one long line
                # that could contain anything, including "ETA 3".
                if line.startswith(SONGS_MARKER):
                    _answer_songs(line)
                    return
                if line.startswith(GONE_MARKER):
                    stats["gone"] = True
                    return
                # Nor may a song called "BETA 2" or "DEBUG" be taken for ffmpeg talking:
                # its row stayed at "downloading" for the rest of the run (#109).
                if not any(words in line for words in _ABOUT_A_SONG):
                    if 'DEBUG' in line or '[debug]' in line:
                        return
                    if noise_search(line):
                        if debug_on:
                            log_debug(line)
                        return

                # Subprocess output goes to file/console at DEBUG so the
                # INFO-level SSE handler doesn't duplicate it — the web UI
                # receives it via cb("log") routed to the owning playlist.
                if debug_on:
                    log_debug(line)
                if not cb:
                    return
                cb("log", {"line": line[:400]})

                # Checked before the completion patterns: a failure
                # line also contains a track URL and would otherwise be
                # misread as progress.
                m = _SPOTDL_FAIL.search(line)
                if m:
                    stats["errors"] += 1
                    stats["last_error"] = m.group(2).strip()[:200]
                    cb("track_failed", {"track_id": m.group(1),
                                        "error": m.group(2).strip()[:200]})
                    return
                m = re_spotdl_notfound.search(line)
                if m:
                    stats["errors"] += 1
                    cb("track_failed", {"title": m.group(1).strip(),
                                        "error": "No match found on YouTube"})
                    return
                m = re_spotdl_done.search(line)
                if m:
                    cb("track_complete", {"title": m.group(1).strip()})
                    return
                m = re_spotdl_skip.search(line)
                if m:
                    title = (m.group(1) or m.group(2) or "").strip()
                    cb("track_complete", {"title": title})
                    return
                m = re_spotdl_search.search(line)
                if m:
                    cb("searching", {"query": m.group(1).strip()})
                    return
                m = re_spotdl_tally.search(line)
                if m:
                    cb("tally", {"done": int(m.group(1)), "total": int(m.group(2))})
                    return
                m = re_spotdl_active.search(line)
                if m:
                    cb("searching", {"query": m.group(1).strip()})
                    return

            def _reader(pipe: Any) -> None:
                # Whatever one line does, the rest must be read: see safely().
                for raw in iter(pipe.readline, ''):
                    if stats.get("abandoned"):
                        return
                    stats["last_output"] = time.monotonic()
                    try:
                        _read_line(raw.rstrip('\n'))
                    except Exception as e:
                        self.logger.warning(f"⚠️ {name}: couldn't make sense of a line of output ({e}): {raw[:200]!r}")

            reader = threading.Thread(target=_reader, args=(proc.stdout,), daemon=True,
                                      name=f"reader-{name}")
            reader.start()

            # Poll rather than block, so Cancel and a wedged tool are noticed.
            family: dict[int, psutil.Process] = {}      # once it has ended, nobody can say what it started
            started, looked = time.time(), 0.0
            while True:
                try:
                    proc.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if time.monotonic() - looked > 5:
                    looked = time.monotonic()
                    family.update(_children(proc.pid))
                if self.cancel.is_set():
                    self._kill_process_tree(proc)
                    # Moving old files aside happens in that thread, and what comes next
                    # puts them back. Going on without it left songs in .partial (#105).
                    reader.join(timeout=PREPARE_TIMEOUT if stats.get("preparing") else 5)
                    self.logger.info(f"⏹️ {name} stopped (cancelled)")
                    return 130, errors_file
                if time.monotonic() - stats["last_output"] > IDLE_TIMEOUT:
                    self._kill_process_tree(proc)
                    reader.join(timeout=5)
                    self.logger.warning(f"⏰ {name} printed nothing for {IDLE_TIMEOUT // 60} min — stopped")
                    if cb:
                        cb("error", {"message": "stalled — no output for 15 min"})
                    return 1, errors_file

            reader.join(timeout=LINGER_TIMEOUT)
            if reader.is_alive():
                # A helper that outlived the tool still holds its output open, so
                # the end of it never comes. Waiting for that had no limit, and
                # Stop did nothing either (#92). Closing the pipe from here would
                # wait just the same: the reader is in the middle of a read.
                family.update(_left_by(proc.pid, started))
                left = [p for p in family.values() if p.is_running()]
                self.logger.warning(f"⚠️ {name} is done, but {_names(left) or 'something it started'} is still "
                                    f"running. Stopping that and carrying on")
                for p in left:
                    with suppress(psutil.Error):
                        p.kill()
                reader.join(timeout=5)
                stats["abandoned"] = True       # whatever it still reads is too late
            if stats.get("refused"):
                return 1, errors_file
            if stats.get("gone"):
                return GONE, errors_file
            rc = proc.returncode
            if stats["errors"]:
                self.logger.warning(f"⚠️ {name}: {stats['errors']} track(s) failed — last: {stats['last_error']}")
            if rc == 0:
                self.logger.info(f"✅ {name} complete")
            else:
                self.logger.warning(f"{name} exit code: {rc}")
            return rc, errors_file
        except Exception as e:
            self.logger.error(f"💥 {name} error: {e}")
            if proc is not None and proc.poll() is None:
                self._kill_process_tree(proc)     # nobody is watching it any more
            if cb:
                cb("error", {"message": str(e)})
            return 1, errors_file

    # Characters Windows forbids in filenames; spotdl strips these too, so
    # matching its behaviour keeps recovered files alongside the rest.
    _BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

    def search_and_download(self, title: str, artists: list[str],
                            playlist_dir: str, position: int | None = None,
                            padding: int = 2,
                            duration: float | None = None, explicit: bool = False,
                            on_log: Callable[[str], None] | None = None) -> tuple[Scored | None, str]:
        """Last-resort recovery for a single track.

        spotdl picks a YouTube match itself and gives up if that one URL fails,
        so a track can be unavailable purely because of the candidate it chose.
        Searching YouTube directly often finds a working alternative. This used
        to download the first result of `ytsearch1:` on trust; now ten results
        are scored against the song (src/match.py) and only a close one is used.

        Returns (the match that was downloaded, "") or (None, why not). Raises
        SearchError if YouTube couldn't be asked.
        """
        artist_str = ", ".join(a for a in artists if a)
        want = Want(title.strip(), [a for a in artists if a], duration, explicit=explicit)
        query = want.query
        if not query:
            return None, "no title to search for"

        stem = f"{title} - {artist_str}" if artist_str else title
        if position:
            stem = f"{position:0{padding}d} {stem}"
        out_dir = self.output_dir / playlist_dir
        stem = fit_name(self._BAD_FILENAME.sub("_", stem).strip(), out_dir.absolute())
        out_dir.mkdir(parents=True, exist_ok=True)
        # Downloaded under a temporary name and moved into place only when
        # complete, so neither a stale copy nor a half-written file can pass
        # for a recovered track.
        temp_stem = f".{stem}{RECOVERING}"

        # Retry chatter belongs to the playlist that owns the track, not the
        # global log, so it goes through on_log when one is supplied.
        def say(msg: str, warn: bool = False) -> None:
            if on_log:
                on_log(msg)
            else:
                (self.logger.warning if warn else self.logger.info)(msg)

        say(f"🔁 Retrying via YouTube search: {query}")
        try:
            found, closest = self.matcher.find(want)
        except DownloadCancelled:
            return None, "the run was stopped"
        except Exception as e:
            say(f"❌ YouTube search failed for {query}: {str(e)[:150]}", warn=True)
            raise SearchError(f"the YouTube search failed ({str(e)[:150]})") from e
        if found is None:
            why = (f"no close match on YouTube (closest: {closest.describe()})" if closest
                   else "nothing for it on YouTube")
            say(f"❌ {query}: {why}", warn=True)
            return None, why
        say(f"🎯 {found.describe()} — {found.why}")

        try:
            temp = self.matcher.download(found.candidate.url, out_dir, temp_stem)
            if temp is None:
                raise RuntimeError("yt-dlp finished without producing a file")
        except DownloadCancelled:
            self._remove_temp(out_dir, temp_stem)
            return None, "the run was stopped"
        except Exception as e:
            self._remove_temp(out_dir, temp_stem)
            say(f"❌ The YouTube match for {query} didn't download: {str(e)[:150]}", warn=True)
            return None, f"the YouTube match didn't download ({str(e)[:150]})"

        try:
            temp.replace(out_dir / f"{stem}{temp.suffix}")
        except OSError as e:
            say(f"❌ Couldn't move the recovered file into place: {e}", warn=True)
            return None, f"couldn't move it into place ({e})"
        finally:
            self._remove_temp(out_dir, temp_stem)
        say(f"✅ Recovered: {stem}")
        return found, ""

    @staticmethod
    def _remove_temp(folder: Path, temp_stem: str) -> None:
        """Delete a recovery attempt's leftovers (.part, thumbnail, …)."""
        try:
            for p in folder.iterdir():
                if p.name.startswith(temp_stem + "."):
                    p.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def failed_ids(errors_file: Path) -> list[str]:
        """Extract failed Spotify track ids from spotdl's --save-errors file.

        The file holds a timestamp line followed by one entry per failure:
          https://open.spotify.com/track/<id> - AudioProviderError: ...
        """
        return list(BaseDownloader._parse_spotdl_error_lines(errors_file))

    @staticmethod
    def _parse_spotdl_error_lines(errors_file: Path) -> dict[str, str]:
        """Failed Spotify track id → spotdl's error text, in file order."""
        if not errors_file or not errors_file.is_file():
            return {}
        found: dict[str, str] = {}
        try:
            for line in errors_file.read_text(encoding="utf-8", errors="replace").splitlines():
                m = _SPOTDL_FAIL.search(line)
                if m and m.group(1) not in found:
                    found[m.group(1)] = m.group(2).strip()[:300]
        except Exception:
            pass
        return found

    @staticmethod
    def _kill_process_tree(proc: subprocess.Popen) -> None:
        """Kill a process and everything it started (e.g. ffmpeg grandchildren).

        spotdl starts a new ffmpeg or yt-dlp all the time. One that began between
        listing the children and killing their parent lived on, and wrote its
        file into the playlist after the run had been settled (#93). So all of
        them are stopped first, parents before children, and only then killed.
        """
        family: dict[int, psutil.Process] = {}

        def freeze(p: psutil.Process) -> None:
            if p.pid in family:
                return
            family[p.pid] = p
            with suppress(psutil.Error):
                p.suspend()
            with suppress(psutil.Error):
                for child in p.children():
                    freeze(child)

        with suppress(psutil.Error):
            freeze(psutil.Process(proc.pid))
        for p in family.values():
            with suppress(psutil.Error):
                p.kill()
        _, alive = psutil.wait_procs(list(family.values()), timeout=5)
        if alive and os.name == "nt":
            for p in alive:
                with suppress(OSError, subprocess.SubprocessError):
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=10)
        with suppress(Exception):
            proc.kill()
            proc.wait(timeout=5)
