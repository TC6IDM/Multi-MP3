"""Bringing a song's file up to date: its tags, its lyrics, its cover and an even volume.

finish_file does one file, in a single atomic rewrite. The Finisher is a pool
that does them in the background, so that downloads don't wait for it. What the
tags should be is naming.py's to say, and how loud, loudness.py's.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src import aac, loudness
from src.covers import which_picture
from src.naming import plan_for_file, title_counts
from src.settings import read_env
from src.songfile import (
    FINISHING,
    read_cover,
    read_tag,
    replace_file,
    tags_differ,
    temp_path,
    write_cover,
    write_tags,
)
from src.state import DONE, PlaylistState


@dataclass
class Finished:
    gain: int | None        # 1.5 dB steps applied (None: volume not looked at)
    changed: bool
    problem: str = ""       # why the volume couldn't be measured (tried again next run)
    target: float | None = None     # the loudness it was levelled to


@contextmanager
def _rewritten(path: Path, before: os.stat_result) -> Iterator[Path]:
    """A file to write the new version of this song in. Swapped in when the
    block ends well and the song is still as it was `before`."""
    tmp = temp_path(path, FINISHING)
    try:
        yield tmp
        now = path.stat()
        if (now.st_mtime_ns, now.st_size) != (before.st_mtime_ns, before.st_size):
            raise OSError("the file changed while it was being finished")
        replace_file(tmp, path)
        # Keep the download date: it's what Explorer and the phone sort by.
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    finally:
        tmp.unlink(missing_ok=True)


def _in_memory(path: Path) -> bytearray:
    """The whole file, once. bytearray(read_bytes()) holds it twice while it
    copies, which for four long mixes at a time was gigabytes (#134)."""
    buf = bytearray(path.stat().st_size)
    with path.open("rb") as f:
        size = f.readinto(buf)
    del buf[size:]
    return buf


def finish_file(path: Path, tags: dict[str, str], *, level: bool,
                target: float = loudness.DEFAULT_TARGET_LUFS, stopped: Callable[[], bool] | None = None,
                cover: bytes | None = None) -> Finished:
    """Bring one song's tags and volume up to date in a single atomic rewrite.

    The new version is built next to the file and swapped in only when it is
    complete — and, if the volume changed, only once ffmpeg confirms it
    decodes exactly as much louder or quieter as intended. A song levelled to
    another target starts from the volume it has now. Raises StoppedError, with
    the file as it was, once `stopped` says so while the volume is being measured.
    `cover` takes the place of the picture in the file; None leaves that one.
    """
    gain = loudness.read_gain(path)
    was = None if gain is None else loudness.read_target(path)
    need_level = level and was != target
    new_cover = cover if cover and cover != read_cover(path) else None
    if not need_level and not new_cover and not tags_differ(path, tags):
        return Finished(gain, False, target=was)

    before = path.stat()
    measured, problem = None, ""
    if need_level:
        try:
            measured = loudness.measure(path, stopped=stopped)
        except loudness.MeasureError as e:
            # The tags still go in, but no new gain: unmarked, it is tried again.
            need_level, problem = False, str(e)
            if not new_cover and not tags_differ(path, tags):
                return Finished(gain, False, problem, was)
    applied, all_tags, buf = 0, dict(tags), bytearray()
    if need_level:
        try:
            if measured:
                buf = _in_memory(path)
                applied = loudness.shift_gain(buf, loudness.plan_steps(measured, target))
            mark = loudness.gain_text((gain or 0) + applied, measured, target=target)
        except aac.UnsupportedError as e:
            # A kind of AAC nobody serves today. Marked, or it would be
            # measured again on every run to no effect.
            mark = loudness.gain_text(gain or 0, None, f"left as is: {e}", target)
        all_tags[f"TXXX:{loudness.GAIN_TAG}"] = mark
    with _rewritten(path, before) as tmp:
        if applied:
            tmp.write_bytes(buf)
        else:
            shutil.copyfile(path, tmp)          # only the tags change: the audio needn't be in memory
        del buf
        if applied and measured is not None:
            after = loudness.measure(tmp, stopped=stopped)        # a MeasureError leaves the file as it was
            expected = measured.lufs + applied * loudness.STEP_DB
            if after is None or abs(after.lufs - expected) > 1.0:
                # Never seen, but if it happens the file keeps its volume —
                # and is marked, so it isn't tried again every run.
                shutil.copyfile(path, tmp)
                applied = 0
                all_tags[f"TXXX:{loudness.GAIN_TAG}"] = \
                    loudness.gain_text(gain or 0, None, "left as is: level check failed", target)
        write_tags(tmp, all_tags)
        if new_cover:
            write_cover(tmp, new_cover)
    if need_level:
        gain, was = (gain or 0) + applied, target
    return Finished(gain, True, problem, was)


def unlevel_file(path: Path) -> bool:
    """Give a song the volume it was downloaded with, and take the mark off.
    False if levelling never changed it. Raises if it can't be done exactly."""
    gain = loudness.read_gain(path)
    if not gain:
        return False
    before = path.stat()
    buf = _in_memory(path)
    if loudness.shift_gain(buf, -gain) != -gain:
        raise OSError("its volume can't be turned back by as much as it was changed")
    with _rewritten(path, before) as tmp:
        tmp.write_bytes(buf)
        write_tags(tmp, {f"TXXX:{loudness.GAIN_TAG}": ""})
    return True


# ── Finishing in the background ─────────────────────────────────────────

def default_workers() -> int:
    return int(read_env("LEVEL_WORKERS"))


# A song that couldn't be finished gets this many runs, and then waits until its
# file or what it should get changes: a broken one cost a full measurement every run.
MAX_TRIES = 3
# Asks for a song's lyrics (src/lyrics.py): provider, track, file
Lyrics = Callable[[str, dict[str, Any], Path], str | None]
# Asks whether a file is the song it should be (src/acoustid.py): the same
Listen = Callable[[str, dict[str, Any], Path], dict[str, str] | None]
# Fetches a picture by its address (src/covers.py)
Covers = Callable[[str], bytes | None]
_LOOKUP_WAIT = 60.0
_WARNINGS = 5                   # failures told one by one; a full disk would tell thousands


def _passes(e: Exception) -> bool:
    """Is it the moment's fault, not the file's? Open in a player, a full disk."""
    return isinstance(e, OSError) or any(isinstance(a, OSError) for a in (e.__cause__, *e.args))


def _own_cover(t: dict[str, Any]) -> str:
    """Where the playlist's own service has this song's cover, when the file came from somewhere else: a search
    of YouTube, a link a person gave, Spotify's copy of it. A song found on YouTube showed a frame of the music
    video (#396). "": its own cover is in the file already, or nobody knows it."""
    return str(t.get("cover_url") or "") if t.get("match") or t.get("spotify_id") else ""


class Finisher:
    """Writes tags and levels volume for finished tracks, off the download path.

    Downloads don't wait for it, and a run only waits at the very end. The
    first run after this was added has the whole existing library to get
    through once (well under a second a song); Stop leaves the rest for the
    next run, since each track records what was last applied to it.
    """

    def __init__(self, logger: logging.Logger, cancel: threading.Event | None = None,
                 level: bool | None = None, workers: int | None = None, lyrics: Lyrics | None = None,
                 listen: Listen | None = None, covers: Covers | None = None) -> None:
        self.logger = logger
        self.lyrics = lyrics
        self.listen = listen
        self.covers = covers
        self._closing: float | None = None      # since when the run waits for nothing but this
        self.cancel = cancel or threading.Event()
        wanted = loudness.enabled() if level is None else level
        self.level = wanted and bool(shutil.which("ffmpeg"))
        if wanted and not self.level:
            logger.warning("⚠️ ffmpeg isn't on PATH, so songs are tagged but their volume isn't evened out. "
                           "Once it's there, the next run catches up.")
        self.target = loudness.target_lufs()
        self._pool = ThreadPoolExecutor(max_workers=workers or default_workers(),
                                        thread_name_prefix="finish")
        self._lock = threading.Lock()
        self._round = 0
        self._queued: set[tuple[int, str, str, str]] = set()
        self._futures: list[Future[None]] = []
        self.done = 0
        self.levelled = 0
        self.sung = 0           # got their lyrics
        self.doubted = 0        # another song than the one we wanted, it seems
        self.failed = 0
        self.unmeasured = 0
        self._skipped = 0       # queued, but gone or no longer done when its turn came
        self._told = 0
        self._announced = False
        self._last_report = time.monotonic()

    def needs(self, st: PlaylistState, t: dict[str, Any], titles: Counter[str] | None = None) -> bool:
        if t.get("status") != DONE or not t.get("file"):
            return False
        unlevelled = self.level and (t.get("gain") is None or self.target != (
            loudness.DEFAULT_TARGET_LUFS if t.get("target") is None else t["target"]))
        wordless = self.lyrics is not None and t.get("lyrics") is None
        lacking = unlevelled or wordless or self._unheard(t) or self._miscovered(t)
        if not lacking and t.get("tagged") == plan_for_file(st, t, titles).sig:
            return False
        stuck = t.get("stuck")
        return not (stuck and stuck["tries"] >= MAX_TRIES and stuck["on"] == self._attempt(st, t, titles))

    def _unheard(self, t: dict[str, Any]) -> bool:
        """Found by searching YouTube, and nobody has listened whether it is the song."""
        match = t.get("match") or {}
        # One from a link a person gave (src/chosen.py) isn't questioned
        return self.listen is not None and bool(match) and not match.get("heard") and not match.get("by_hand")

    def _miscovered(self, t: dict[str, Any]) -> bool:
        """Is there another picture in the file than the song's own? `cover` says which one went in."""
        url = _own_cover(t)
        return self.covers is not None and bool(url) and t.get("cover") != which_picture(url)

    def _attempt(self, st: PlaylistState, t: dict[str, Any], titles: Counter[str] | None) -> str:
        """What a try was about: this file, as it is now, with these tags and this volume."""
        path = st.file_path(t)
        level = self.target if self.level else ""
        return f"{path.stat().st_mtime_ns if path and path.is_file() else 0} {plan_for_file(st, t, titles).sig} {level}"

    def _trouble(self, st: PlaylistState, t: dict[str, Any], titles: Counter[str] | None,
                 what: str, why: str, *, count: bool = True) -> None:
        """Say what went wrong with a song, and keep count of its tries."""
        end = "The next run tries again"
        if count:
            on, stuck = self._attempt(st, t, titles), t.get("stuck") or {}
            tries = stuck.get("tries", 0) + 1 if stuck.get("on") == on else 1
            st.note(t["key"], stuck={"tries": tries, "on": on})
            if tries >= MAX_TRIES:
                end = f"That was try {tries}, so it is left as it is until the file changes"
        with self._lock:
            self._told += 1
            told = self._told
        if told <= _WARNINGS:
            self.logger.warning(f"⚠️ {what}: {why.rstrip('.')}. {end}")
        else:
            self.logger.debug(f"{what}: {why}")

    def submit(self, st: PlaylistState, key: str, titles: Counter[str] | None = None) -> None:
        if self.cancel.is_set():
            return
        ident = (self._round, st.provider, st.key, key)
        with self._lock:
            if ident in self._queued:
                return
            self._queued.add(ident)
            self._futures.append(self._pool.submit(self._run, st, key, titles))

    def submit_playlist(self, st: PlaylistState) -> int:
        titles = title_counts(st)
        todo = [t for t in st.ordered() if self.needs(st, t, titles)]
        if len(todo) > 20 and not self._announced:
            self._announced = True
            what = "tagging and levelling the volume of" if self.level else "tagging"
            self.logger.info(f"🎚️ {what.capitalize()} existing files in the background — "
                             f"a one-off for the library, new downloads after that")
        for t in todo:
            self.submit(st, t["key"], titles)
        return len(todo)

    def _run(self, st: PlaylistState, key: str, titles: Counter[str] | None = None) -> None:
        if self.cancel.is_set():
            return
        t = st.track(key)
        path = st.file_path(t) if t and t.get("status") == DONE else None
        if t is None or path is None or not path.is_file():
            with self._lock:
                self._skipped += 1
            return
        try:
            plan = plan_for_file(st, t, titles)
            words, tags = self._lyrics_for(st, t, path), dict(plan.tags)
            if words:
                tags["USLT"] = words
            cover = self._cover_for(t)
            result = finish_file(path, tags, level=self.level, target=self.target,
                                 stopped=self.cancel.is_set, cover=cover)
        except loudness.StoppedError:
            return                      # as if its turn had never come
        except Exception as e:
            with self._lock:
                self.failed += 1
            # Never out of here: nobody looks at what a thread of the pool raises
            with suppress(Exception):
                self._trouble(st, t, titles, f"Couldn't bring {path.name} up to date", str(e) or type(e).__name__,
                              count=not _passes(e))
            return
        st.note(key, tagged=plan.sig, gain=result.gain, target=result.target)
        if words is not None:
            st.note(key, lyrics=bool(words))
        if cover:
            st.note(key, cover=which_picture(_own_cover(t)))
        if result.problem:
            self._trouble(st, t, titles, f"Couldn't measure the volume of {path.name}", result.problem)
        elif t.get("stuck"):
            st.note(key, stuck=None)
        with suppress(Exception):       # the song itself is done, whatever happens here
            self._hear(st, t, path)
        with self._lock:
            self.done += 1
            if result.gain:
                self.levelled += 1
            if words:
                self.sung += 1
            if result.problem:
                self.unmeasured += 1
            report = time.monotonic() - self._last_report > 30
            if report:
                self._last_report = time.monotonic()
            left = len(self._queued) - self.done - self.failed - self._skipped
        if report and left > 0:
            self.logger.info(f"🎚️ {self.done} files tagged/levelled, {left} to go")

    def _lyrics_for(self, st: PlaylistState, t: dict[str, Any], path: Path) -> str | None:
        """Lyrics to write; "" when the song has none, or has them; None to ask again next run.

        A library from before this has thousands of songs to ask about. The run doesn't
        wait for those: once it has nothing else to do, they get another minute.
        """
        if self.lyrics is None or t.get("lyrics") is not None:
            return None
        own = read_tag(path, "USLT")
        if own:
            return own                  # a copy of a song that has them, or spotdl's from before
        return None if self._late() else self.lyrics(st.provider, t, path)

    def _cover_for(self, t: dict[str, Any]) -> bytes | None:
        """The picture to put in; None to leave the one that is there. One that couldn't be fetched isn't
        noted, so the next run asks again."""
        if self.covers is None or not self._miscovered(t) or self._late():
            return None
        return self.covers(_own_cover(t))

    def _late(self) -> bool:
        return self._closing is not None and time.monotonic() - self._closing > _LOOKUP_WAIT

    def _hear(self, st: PlaylistState, t: dict[str, Any], path: Path) -> None:
        """Note on the match whether it is the song. A doubt is all it is, so the file stays."""
        if self.listen is None or not self._unheard(t) or self._late() or self.cancel.is_set():
            return
        heard = self.listen(st.provider, t, path)
        if heard is None:
            return
        st.note(t["key"], match={**t["match"], "heard": heard})
        if heard.get("as"):
            with self._lock:
                self.doubted += 1
            self.logger.warning(f"🔎 {path.name} in {st.folder} may be the wrong song: it sounds like "
                                f"“{heard['as']}”. The file stays. Listen to it to be sure")

    def catch_up(self) -> None:
        """Wait until nothing is being written, and go on after that. The files can be moved then
        (src/combining.py), and a song can have its turn again under its new number."""
        while pending := [f for f in self._futures if not f.done()]:        # after Stop, each ends at once
            wait(pending, timeout=0.25)
        with self._lock:
            self._round += 1

    def close(self) -> None:
        """Wait for everything queued (or, after Stop, only what's running)."""
        self._closing = self._closing or time.monotonic()
        if self.cancel.is_set():
            self._pool.shutdown(wait=True, cancel_futures=True)
        else:
            while True:
                with self._lock:
                    pending = [f for f in self._futures if not f.done()]
                if not pending or self.cancel.is_set():
                    break
                wait(pending, timeout=0.25)     # not for good: Stop has to be noticed
            self._pool.shutdown(wait=True, cancel_futures=self.cancel.is_set())
        left = len(self._queued) - self.done - self.failed - self._skipped
        if self.done or self.failed:
            msg = f"🎚️ Tags and volume brought up to date on {self.done} file(s)"
            if self.level:
                msg += f" ({self.levelled} turned up or down)"
            if self.sung:
                msg += f" · {self.sung} with lyrics"
            if self.doubted:
                msg += f" · {self.doubted} may be the wrong song"
            if self.unmeasured:
                msg += f" · {self.unmeasured} couldn't be measured"
            if self.failed:
                msg += f" · {self.failed} couldn't be finished"
            if left > 0:
                msg += f" · {left} left for next run"
            self.logger.info(msg)
