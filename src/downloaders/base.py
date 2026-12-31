import json
import os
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

from src.downloaders.spotdl_output import GONE_MARKER, SONGS_MARKER, SpotdlOutput
from src.downloaders.youtube import YouTubeMatcher
from src.layout import ERRORS_DIR
from src.settings import Audio
from src.tools import subprocess_env

# The "exit codes" of a run that ended in a way of its own
GONE = 404
REFUSED = 429                           # stopped, because YouTube refuses its songs
SIGN_IN = 401                           # the same, and there is an account to try them with

# A subprocess that prints nothing for this long is wedged. This replaces a flat
# one-hour cap on the whole run, which a large Spotify playlist could exceed
# while working perfectly.
IDLE_TIMEOUT = 15 * 60

# How long Stop waits for a song list that is being answered (on_songs).
PREPARE_TIMEOUT = 30.0

# How long the last output may take to come through once the tool has ended.
LINGER_TIMEOUT = 10.0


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
                  on_songs: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None,
                  env: dict[str, str] | None = None) -> tuple[int, Path]:
        """Run a downloader subprocess, parsing its output for progress.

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

        stats: dict[str, Any] = {"last_output": time.monotonic()}
        output = SpotdlOutput()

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

        proc: subprocess.Popen[str] | None = None
        reader: threading.Thread | None = None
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
                    stats["last_output"] = time.monotonic()     # it was waiting for us
                if proc.stdin is not None:
                    try:
                        proc.stdin.write(json.dumps(reply) + "\n")
                        proc.stdin.flush()
                        proc.stdin.close()
                    except OSError:
                        pass

            log_debug = self.logger.debug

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
                if output.is_noise(line):
                    log_debug(line)
                    return

                # Subprocess output goes to file/console at DEBUG so the
                # INFO-level SSE handler doesn't duplicate it — the web UI
                # receives it via cb("log") routed to the owning playlist.
                log_debug(line)
                output.watch(line)
                if not cb:
                    return
                cb("log", {"line": line[:400]})
                if (news := output.parse(line)) is not None:
                    cb(*news)

            def _reader(pipe: Any) -> None:
                # Whatever one line does, the rest must be read: see safely().
                try:
                    for raw in iter(pipe.readline, ''):
                        if stats.get("abandoned"):
                            return
                        stats["last_output"] = time.monotonic()
                        try:
                            _read_line(raw.rstrip('\n'))
                        except Exception as e:
                            self.logger.warning(f"⚠️ {name}: couldn't make sense of a line of output ({e}): "
                                                f"{raw[:200]!r}")
                finally:
                    # Here too: one that ends after the run gave up on it has nobody else to do it
                    with suppress(OSError):
                        pipe.close()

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
                if output.turned_away:
                    self._kill_process_tree(proc)
                    reader.join(timeout=5)
                    return REFUSED, errors_file
                if time.monotonic() - stats["last_output"] > IDLE_TIMEOUT and not stats.get("preparing"):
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
            if output.turned_away:              # it was at its last songs
                return REFUSED, errors_file
            rc = proc.returncode
            if output.errors:
                self.logger.warning(f"⚠️ {name}: {output.errors} track(s) failed — last: {output.last_error}")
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
        finally:
            # Unless somebody is still reading it: closing would wait for them (#92)
            if proc is not None and (reader is None or not reader.is_alive()):
                for pipe in (proc.stdin, proc.stdout):
                    if pipe is not None:
                        with suppress(OSError):
                            pipe.close()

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
