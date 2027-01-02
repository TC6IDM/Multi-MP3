"""The Spotify lane: every Spotify link of a run, through spotdl.

The counterpart of YtDlpEngine. spotdl does the downloading (SpotifyDownloader
runs it); this decides what it is asked for and what became of it. One link's
steps, in the order they have to happen:

  spotdl lists the songs, and waits for our answer (_prepare):
    1. _open_record      the folder, the record and the files brought into line
    2. _copy_duplicates  songs another playlist already has
    3. set_aside_stale   old copies of songs being re-downloaded, out of spotdl's way
    4. the answer        which songs to skip, and the folder if it isn't the usual one
    If one of these fails, spotdl is stopped before it downloads anything.
  spotdl downloads the rest and ends:
    5. _recover          songs it gave up on, searched for on YouTube
  then _settle:
    6. reconcile         the record against what is on disk now
    7. restore_stale     set-aside copies whose replacement never came
    8. _tidy             final names
    9. the done index, the health count, tags and volume, the cover, the page

spotdl that never got as far as listing the songs (not installed, broken by an
update) is done without: _without_spotdl reads Spotify's own page and searches
YouTube for every song still to do, with 1-3 before it and 6-9 after it (#48).

YouTube refusing spotdl's songs one after the other ends spotdl (#369): it doesn't
pace itself, and would ask for every other song too. It starts again with the linked
account when there is one. Otherwise the songs stay to do, and the next playlist
waits in step 3 until YouTube's pause is over.

Whatever happens on the way, the page is told how the link ended.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from src import health, liked, to_check
from src.chosen import ChosenLinks
from src.covers import save_cover
from src.dedupe import DoneIndex, copy_duplicate
from src.downloaders import spotify_page
from src.downloaders.base import GONE, REFUSED, SIGN_IN
from src.downloaders.spotdl_output import read_errors
from src.downloaders.spotify import DiskFullError, SearchError, SpotifyDownloader, link_kind, spotdl_folder_name
from src.downloaders.ytdlp_engine import classify
from src.finisher import Finisher
from src.folders import claim_folder, foreign_files
from src.lanes import Planned, known_playlist, log_end, log_start, show_gone, ui_tracks, with_known
from src.link_kinds import cant_read
from src.links import once_each
from src.match import Scored
from src.models import (
    CODE_CANCELLED,
    CODE_FAILED,
    CODE_GONE,
    CODE_OK,
    CODE_PARTIAL,
    NO_REASON,
    PROVIDER_LABELS,
    LinkResult,
)
from src.playlist_file import write_playlist
from src.reach import AWAY, BACK, Internet, disk_time, looks_offline
from src.settings import Lane
from src.state import DONE, FAILED, SETTLED, PlaylistState, StateStore
from src.tidy import TidyReport, tidy_playlist
from src.tools import spotdl_command
from src.tui import DownloadProgress

PROVIDER = "spotify"
LABEL = PROVIDER_LABELS[PROVIDER]
# Searches in a row YouTube may leave unanswered before a link's retries end. A
# playlist with 60 failures used to send 60 more to a YouTube already refusing.
SEARCH_FAILURES = 3
# spotdl's second try: this long after the first, and not when that one took longer
# than a dropped connection does (it hangs for 15 minutes before it is stopped).
AGAIN_AFTER = 3.0
AGAIN_WITHIN = 180.0


@dataclass
class _Link:
    """One link's way through the lane, and what each step found out."""
    url: str
    kind: str                       # playlist, album, artist or track
    name: str                       # the link's id until spotdl says what it's called
    started: float = field(default_factory=time.time)
    # Set by _prepare. No record: spotdl never got as far as listing the songs.
    st: PlaylistState | None = None
    folder: str = ""
    own_folder: str = ""            # the one its name asks for; another playlist can have that
    tracks: list[dict[str, Any]] = field(default_factory=list)
    cover_url: str | None = None
    todo: list[str] = field(default_factory=list)
    chosen: list[str] = field(default_factory=list)     # to fetch from the link a person gave (src/chosen.py)
    stuck: set[str] = field(default_factory=set)    # their old file can't be moved: left alone
    refused: bool = False           # _prepare failed, so spotdl was stopped
    before: dict[str, tuple[int, int]] | None = None    # the folder just before spotdl
    offline: bool = False           # no internet: what isn't here is still to do
    turned_away: bool = False       # YouTube refuses: the same
    # Set by spotdl
    exit_code: int = 1
    ended: float = 0
    errors_file: Path | None = None
    matches: dict[str, dict[str, Any]] = field(default_factory=dict)    # by track: what our own search found
    listed: list[dict[str, Any]] = field(default_factory=list)          # Liked Songs: from the person's file
    # Set by _without_spotdl
    searched: bool = False                          # spotdl had no part in this
    reasons: dict[str, str] = field(default_factory=dict)               # by track: why there is no file


class SpotifyLane:
    def __init__(self, downloader: SpotifyDownloader, cfg: Lane, output_dir: Path, logger: logging.Logger,
                 store: StateStore, progress: DownloadProgress, cancel: threading.Event,
                 done_index: DoneIndex, finisher: Finisher, chosen: ChosenLinks | None = None,
                 internet: Internet | None = None,
                 ended: Callable[[str, str], None] | None = None) -> None:
        self.downloader = downloader
        self.ended = ended              # told of each playlist that is over (src/in_line.py)
        self.chosen = chosen
        self.cfg = cfg
        self.output_dir = output_dir
        self.logger = logger
        self.internet = internet or Internet(logger)
        self.store = store
        self.progress = progress
        self.cancel = cancel
        self.done_index = done_index
        self.finisher = finisher
        self.look_again = False         # ask for playlists that were gone, too
        self._lock = threading.Lock()
        self._downloaded = 0
        self._failures: list[str] = []
        self._searched = 0              # links done without spotdl
        self.advice: list[str] = []     # for the end of the run

    def run(self, links: list[str]) -> list[LinkResult]:
        links = once_each(PROVIDER, links, self.logger)
        total = len(links)
        task_name = f"{PROVIDER} ({total} links)"
        self.progress.add_task(task_name, total=total)
        self.logger.info(f"🎯 {PROVIDER}: {total} playlist(s) · {self.cfg.workers} at a time · "
                         f"{self.cfg.threads} spotdl threads")
        results: list[LinkResult] = []
        with ThreadPoolExecutor(max_workers=max(1, min(self.cfg.workers, total)),
                                thread_name_prefix=PROVIDER) as executor:
            futures = [executor.submit(self.run_link, link, i, total) for i, link in enumerate(links, 1)]
            for future in as_completed(futures):
                results.append(future.result())
                self.progress.advance(task_name)
        health.record(self.output_dir, PROVIDER, self._downloaded, self._failures)
        if self._searched:
            self.advice.append(f"spotdl isn't working: {self._searched} Spotify playlist(s) had their songs searched "
                               f"for on YouTube instead. Set spotdl up again: docs/troubleshooting.md, "
                               f"“spotdl isn't working”")
            self.logger.warning(f"🩺 {self.advice[-1]}")
        return results

    def run_link(self, url: str, index: int, total: int) -> LinkResult:
        """One link, start to end. Never raises."""
        ln = _Link(url, link_kind(url), url.split("?")[0].rstrip("/").split("/")[-1] or url)
        code = CODE_FAILED
        try:
            if self.cancel.is_set():
                code = CODE_CANCELLED
            elif self.internet.is_away():
                code = CODE_PARTIAL             # said already, and it is still to do
            else:
                ln.started = disk_time(self.output_dir)
                self.logger.info(f"\n{'=' * 60}")
                self.logger.info(f"[SPOTIFY {index}/{total}] {url.split('?')[0]}")
                known = known_playlist(self.store, PROVIDER, url)
                if known is not None and known.gone_at and not self.look_again:
                    ln.name = show_gone(self.logger, self.progress, LABEL, url, known)
                    code = CODE_GONE
                elif why := self._cant_read(ln):
                    self.logger.error(f"❌ {LABEL}: {url}: {why}")
                    self.progress.track_progress(PROVIDER, url, "log", {"line": f"❌ {why}"})
                else:
                    self.progress.link_started(PROVIDER, url, ln.name, 0)
                    self._download(ln)
                    if ln.exit_code != GONE:
                        code = self._settle(ln)
                    elif known is not None:
                        ln.name = show_gone(self.logger, self.progress, LABEL, url, known)
                        code = CODE_GONE
                    else:
                        # Never seen before: a wrong link as likely as a playlist that is gone.
                        self.logger.error(f"❌ {LABEL}: no playlist at {url}. "
                                          f"It was deleted, is private, or the link is wrong")
        except Exception as e:
            self.logger.error(f"💥 {PROVIDER} crashed on {url}: {e}")
        finally:
            self._put_back(ln)
            self.progress.link_complete(PROVIDER, url, ln.name, code)
            if self.ended is not None:
                self.ended(PROVIDER, url)
        return LinkResult(PROVIDER, url, ln.name, code, index, total)

    def _cant_read(self, ln: _Link) -> str:
        if liked.is_liked(ln.url):
            ln.listed = liked.listing(self.output_dir)
        return "" if ln.listed else cant_read(ln.url)

    def _put_back(self, ln: _Link) -> None:
        """Whatever went wrong: no song stays out of its folder until this
        playlist runs again, which may be never. Does nothing after _settle."""
        if ln.st is None:
            return
        try:
            self.downloader.restore_stale(ln.st, ln.folder, ln.tracks)
        except Exception as e:
            self.logger.warning(f"⚠️ {ln.name}: couldn't put its old files back yet ({e}). The next run does")

    def _emit(self, ln: _Link) -> Callable[[str, dict[str, Any]], None]:
        return lambda event, data: self.progress.track_progress(PROVIDER, ln.url, event, data)

    # ── A dry run ────────────────────────────────────────────────────

    def plan(self, links: list[str], tell: Callable[[Planned], None]) -> None:
        """Each playlist as run() starts on it, and nothing downloaded. It does
        change records and names, so only ever in a copy (src/preview.py)."""
        links = once_each(PROVIDER, links, self.logger)
        with ThreadPoolExecutor(max_workers=max(1, min(self.cfg.workers, len(links))),
                                thread_name_prefix=PROVIDER) as executor:
            for future in as_completed([executor.submit(self._plan, link) for link in links]):
                planned = future.result()
                if not self.cancel.is_set():
                    tell(planned)

    def _plan(self, url: str) -> Planned:
        ln = _Link(url, link_kind(url), url.split("?")[0].rstrip("/").split("/")[-1] or url)
        found = Planned(PROVIDER, url, ln.name)

        def answer(songs: list[dict[str, Any]]) -> dict[str, Any]:
            found.tidied = self._read(ln, songs)
            return {"abort": True}          # that was all: spotdl ends before its first download

        try:
            if why := self._cant_read(ln):
                raise RuntimeError(why)
            known = known_playlist(self.store, PROVIDER, url)
            found.gone = known is not None and bool(known.gone_at) and not self.look_again
            if not found.gone and not self.cancel.is_set():
                if not self.downloader.keeps_a_record():
                    # It never asks which songs to skip: starting it is downloading
                    raise RuntimeError("spotdl has no Python environment of its own here, so it can't be asked")
                self._ask_spotdl(ln, answer)
                if ln.exit_code == GONE and ln.st is None:
                    found.gone = known is not None
                    found.error = "" if known else "There is no such playlist: deleted, private, or a wrong link"
                elif self._never_listed(ln):
                    ln.searched = True
                    found.tidied = self._read(ln, ln.listed or spotify_page.read_songs(url))
                elif ln.st is None:
                    found.error = "spotdl didn't list its songs"
            if known is not None:
                ln.name = known.summary()["name"] or ln.name
        except Exception as e:
            found.error = str(e) or type(e).__name__
        found.name = ln.name
        if ln.st is not None and not found.error:
            found.st, found.folder = ln.st, ln.folder
            found.todo = [t for t in ln.st.ordered() if t.get("status") not in SETTLED]
        return found

    # ── spotdl's run ─────────────────────────────────────────────────

    def _ask_spotdl(self, ln: _Link, answer: Callable[[list[dict[str, Any]]], dict[str, Any]]) -> None:
        began = time.monotonic()
        self._spotdl(ln, answer)
        if self._never_listed(ln):
            how = self.internet.outage(self.cancel)
            if how == AWAY:
                ln.offline = True
                return
            if how == BACK:
                self._spotdl(ln, answer)
                return
        # In the first real run one request to Spotify timed out, and all 67 songs were
        # searched for instead, one by one. An hour later spotdl listed them in 10 s (#285).
        if self._never_listed(ln) and spotdl_command() and not self._searched \
                and time.monotonic() - began < AGAIN_WITHIN and not self.cancel.wait(AGAIN_AFTER):
            self.logger.warning("🔁 spotdl stopped before it had listed the songs. Trying it once more")
            self._spotdl(ln, answer)

    def _download(self, ln: _Link) -> None:
        """spotdl, then the songs it gave up on. A crash in here still leaves
        songs on disk, so it's logged and the link is settled all the same."""
        try:
            self._ask_spotdl(ln, lambda songs: self._answer(ln, songs))
            if ln.exit_code == SIGN_IN and not self.cancel.is_set():
                self.logger.info(f"🔑 {ln.name}: YouTube refuses a guest. spotdl starts again with the linked account")
                if ln.st is not None:
                    self._reconcile(ln, killed=True)        # what it did fetch isn't asked for again
                self._spotdl(ln, lambda songs: self._answer(ln, songs))
            ln.turned_away = ln.turned_away or ln.exit_code in (REFUSED, SIGN_IN)
            if self.cancel.is_set() or ln.refused or ln.offline or ln.turned_away:
                return
            if ln.st is not None:
                self._recover(ln)
            elif self._never_listed(ln):
                self._without_spotdl(ln)
            self._from_links(ln)
        except Exception as e:
            self.logger.error(f"💥 {PROVIDER} error on {ln.url}: {e}")
            ln.exit_code = 1

    def _from_links(self, ln: _Link) -> None:
        """The songs a person gave a link for (#41). spotdl was told to leave them out."""
        if self.chosen is None or ln.st is None or ln.refused or ln.offline:
            return
        emit = self._emit(ln)
        for t in filter(None, map(ln.st.track, ln.chosen)):
            if self.cancel.is_set():
                break
            about = {"track_id": t.get("id") or "", "title": t.get("title") or ""}
            emit("log", {"line": f"🔗 {about['title']}: from the link chosen for it ({t['chosen']})"})
            try:
                self.chosen.put(self.store, ln.st, t["key"], str(t["chosen"]))
            except Exception as e:
                f = classify(e)
                if f.kind == "cancelled":
                    break
                ln.reasons[t["key"]] = f"The link chosen for it didn't work: {f.message}"
                emit("track_failed", {**about, "error": ln.reasons[t["key"]][:200]})
                continue
            emit("track_complete", {**about, "recovered": True, "match": (ln.st.track(t["key"]) or {}).get("match")})

    def _spotdl(self, ln: _Link, answer: Callable[[list[dict[str, Any]]], dict[str, Any]]) -> None:
        def ours(songs: list[dict[str, Any]]) -> dict[str, Any]:
            # spotdl read them from our file, and knows no artist or length before it downloads
            if len(songs) != len(ln.listed):
                raise RuntimeError(f"spotdl listed {len(songs)} of the {len(ln.listed)} songs")
            return answer([{**s, "folder": theirs.get("folder")} for s, theirs in zip(ln.listed, songs)])

        if ln.listed:
            ln.exit_code, ln.errors_file = self.downloader.download(
                ln.url, on_progress=self._emit(ln), on_songs=ours, query=liked.query_file(self.output_dir, ln.listed))
        else:
            ln.exit_code, ln.errors_file = self.downloader.download(
                ln.url, on_progress=self._emit(ln), on_songs=answer)
        ln.ended = disk_time(self.output_dir)
        if ln.exit_code not in (0, 130, GONE, REFUSED, SIGN_IN) and not ln.turned_away:
            self.logger.warning(f"spotdl exited with code {ln.exit_code}")

    def _never_listed(self, ln: _Link) -> bool:
        """It broke before handing over the songs, so nothing was downloaded either."""
        return (ln.st is None and not ln.refused and not self.cancel.is_set()
                and ln.exit_code not in (0, 130, GONE, REFUSED, SIGN_IN) and self.downloader.keeps_a_record())

    def _answer(self, ln: _Link, songs: list[dict[str, Any]]) -> dict[str, Any]:
        try:
            return self._prepare(ln, songs)
        except Exception:
            ln.refused = True
            raise                   # the caller tells spotdl to stop, and says why

    def _without_spotdl(self, ln: _Link) -> None:
        """spotdl never listed the songs. Spotify's own page does, and YouTube has them."""
        self.logger.warning(f"⚠️ spotdl couldn't read {ln.url.split('?')[0]}. "
                            + ("Searching" if ln.listed else "Reading Spotify's page and searching")
                            + " YouTube for its songs instead")
        try:
            songs = ln.listed or spotify_page.read_songs(ln.url)
        except (spotify_page.PageError, OSError) as e:
            self.logger.error(f"❌ {LABEL}: that didn't work either: {e}")
            return
        ln.searched = True
        with self._lock:
            self._searched += 1
        try:
            if self._prepare(ln, songs).get("abort"):
                return
        except Exception:
            ln.refused = True
            raise
        if len(songs) >= spotify_page.SHOWN and not ln.listed:
            self.logger.warning(f"⚠️ {ln.name}: Spotify's page shows only the first {len(songs)} songs. "
                                f"New ones further down wait until spotdl works again")
        ln.exit_code = 0            # from here on it is about the songs, not about spotdl
        by_key = {t["key"]: t for t in ln.tracks}
        self._search(ln, [(t.get("id") or "", t) for t in map(by_key.get, ln.todo) if t is not None])
        ln.ended = disk_time(self.output_dir)

    def _read(self, ln: _Link, songs: list[dict[str, Any]]) -> TidyReport:
        """The playlist's songs are known: bring its folder, record and files in line."""
        own_folder = self.downloader.folder_for(songs, ln.kind)
        ln.name = self.downloader.list_name(songs, ln.kind, ln.name)
        ln.tracks = self.downloader.tracks_from_songs(songs, ln.kind)
        if ln.searched and ln.kind not in ("album", "track"):
            for t in ln.tracks:         # the page has only the playlist's own picture, no song's
                t["cover_url"] = None
        before = self.store.open(PROVIDER, ln.url)
        if ln.searched and not before.is_new and not ln.listed:
            # The page is only good for what it adds. Its name for the playlist could
            # differ from spotdl's in a space, which is another folder.
            own_folder = before.folder or own_folder
            ln.tracks = with_known(ln.tracks, before.ordered(), numbered=ln.kind == "playlist")
        ln.st, tidied = self._open_record(ln, own_folder)       # from here on _settle has something to put right
        ln.own_folder = own_folder
        return tidied

    def _prepare(self, ln: _Link, songs: list[dict[str, Any]]) -> dict[str, Any]:
        """spotdl has read the playlist and handed over its songs (see
        spotdl_runner.py). Get everything ready, and say which it can skip."""
        known = not self.store.open(PROVIDER, ln.url).is_new
        tidied = self._read(ln, songs)
        st = ln.st
        assert st is not None
        copied = self._copy_duplicates(st, ln.folder)
        if self.cancel.is_set():
            return {"abort": True}          # nothing will be downloaded, so nothing has to make room
        self.progress.link_started(PROVIDER, ln.url, ln.name, len(ln.tracks))
        self.progress.link_metadata(PROVIDER, ln.url, ui_tracks(st, failed="failed"))
        if not ln.searched and st.summary()["left"] and not self._youtube_answers(ln):
            ln.turned_away = not self.cancel.is_set()
            return {"abort": True}
        moved, ln.stuck = self.downloader.set_aside_stale(st, ln.folder, ln.tracks)
        todo = [t for t in st.ordered() if t.get("status") not in SETTLED and t["key"] not in ln.stuck]
        ln.chosen = [t["key"] for t in todo if t.get("chosen") and self.chosen is not None]
        ln.todo = [t["key"] for t in todo if t["key"] not in ln.chosen]
        ln.before = self.downloader.listing(ln.folder)
        # The first song's artwork stands for the playlist. Fetched at the end:
        # spotdl is waiting for this answer, and a slow picture took 15 s of it (#112).
        ln.cover_url = songs[0].get("cover_url") if songs and not (ln.searched and known) else None

        note = f" ({copied} copied from other playlists)" if copied else ""
        if tidied.note():
            note += f" ({tidied.note()})"
        log_start(self.logger, LABEL, ln.name, st, st.summary()["left"], note)
        if moved:
            self.logger.info(f"📦 Set aside {moved} old cop{'y' if moved == 1 else 'ies'} "
                             f"until their re-downloads finish")
        # Where spotdl would write by itself, unless told otherwise. That isn't
        # always own_folder, which can be an older run's spelling of the name, or
        # another name where spotdl's can't be a folder ("..", "???", "Mix…" with dots).
        spotdls = self.downloader.spotdls_folder(songs) or spotdl_folder_name(ln.name)
        return {"skip": self.downloader.to_skip(st, ln.tracks, ln.stuck.union(ln.chosen)),
                **({"folder": ln.folder} if ln.folder != spotdls else {})}

    def _youtube_answers(self, ln: _Link) -> bool:
        """Before spotdl's first download, and before any file moves: is YouTube's pause over?"""
        matcher = self.downloader.matcher
        if wait := matcher.paused_for():
            msg = f"⏳ {ln.name}: YouTube refuses for now, so its songs wait {wait:.0f}s"
            self.logger.info(msg)
            self._emit(ln)("log", {"line": msg})
        return matcher.ready()

    def _open_record(self, ln: _Link, own_folder: str) -> tuple[PlaylistState, TidyReport]:
        with self.store.folder_lock:
            claim = claim_folder(self.store, self.store.open(PROVIDER, ln.url), own_folder,
                                 [t["key"] for t in ln.tracks],
                                 lambda f: len(self.downloader.match_files(f, ln.tracks)))
            ln.folder = claim.folder
            if ln.folder != own_folder:
                self.logger.info(f"📁 Another playlist is already called {own_folder}: "
                                 f"this one's folder is {ln.folder}")
            st = self.downloader.prepare_state(self.store, ln.url, ln.name, ln.folder, ln.tracks)
            tidied = self._tidy(ln, st, claim.foreign, claim.came_from)
            st.save()
        return st, tidied

    def _tidy(self, ln: _Link, st: PlaylistState, foreign: set[Path], came_from: str = "") -> TidyReport:
        return tidy_playlist(st, since=ln.started, shared_folder=self.store.shares_folder(st),
                             on_move=self.done_index.moved, logger=self.logger,
                             foreign=foreign, came_from=came_from)

    def _copy_duplicates(self, st: PlaylistState, folder: str) -> int:
        copied = 0
        for t in st.ordered():
            if self.cancel.is_set():
                break
            if t.get("status") not in SETTLED and copy_duplicate(
                    self.done_index, st, t, folder, self.logger, save=False):
                copied += 1
        if copied:
            st.save()
        return copied

    def _recover(self, ln: _Link) -> None:
        """Re-attempt tracks spotdl couldn't fetch, via a direct YouTube search.

        spotdl resolves each track to a single YouTube URL and reports failure
        if that one is unavailable (age-gated, region-locked, taken down). A
        plain search usually turns up a working upload of the same song.
        """
        if ln.errors_file is None:
            return
        by_id: dict[str, list[dict[str, Any]]] = {}
        for t in ln.tracks:
            if t.get("id"):
                by_id.setdefault(t["id"], []).append(t)
        targets = []
        for tid in read_errors(ln.errors_file):
            places = by_id.get(tid, [])
            if len(places) > 1:         # in the playlist twice, and spotdl doesn't say which one failed
                there = self.downloader.match_files(ln.folder, ln.tracks)
                places = [t for t in places if t["key"] in ln.todo and t["key"] not in there]
            targets += [(tid, t) for t in places]
        if targets:
            self._search(ln, targets)

    @staticmethod
    def _keep_close(ln: _Link, key: str, closest: Scored | None) -> None:
        if ln.st is not None:
            ln.st.note(key, close=to_check.worth_asking(closest))

    def _search(self, ln: _Link, targets: list[tuple[str, dict[str, Any]]]) -> None:
        """Search YouTube for these songs, one after the other: (Spotify's id, track)."""
        if not targets:
            return
        if self.internet.outage(self.cancel) == AWAY:
            ln.offline = True
            return
        # Same numbering as spotdl's {list-position} / {track-number}.
        padding = len(str(max((t["index"] for t in ln.tracks), default=0))) if ln.kind == "playlist" else 2
        emit = self._emit(ln)

        # Into the owning playlist's log pane rather than the global one,
        # matching how subprocess output is handled.
        def say(msg: str) -> None:
            emit("log", {"line": msg})

        say(f"🔁 {len(targets)} track(s) to search for on YouTube" if ln.searched else
            f"🔁 {len(targets)} track(s) failed — retrying via YouTube search...")
        on_record = {t["key"]: t for t in ln.st.ordered()} if ln.st is not None else {}
        recovered = unanswered = 0
        for i, (tid, t) in enumerate(targets, start=1):
            if self.cancel.is_set():
                break
            title = t.get("title") or ""
            if not title:
                continue
            emit("track_retry", {"track_id": tid, "title": title})
            ms = t.get("duration_ms")
            try:
                found, why = self.downloader.search_and_download(
                    title=title, artists=t.get("artists") or [], playlist_dir=ln.folder,
                    position=t.get("file_index"), padding=padding,
                    duration=ms / 1000 if ms else None, explicit=bool(t.get("explicit")), on_log=say,
                    exclude=to_check.refused(on_record.get(t["key"], {})),
                    on_close=partial(self._keep_close, ln, t["key"]),
                )
                unanswered = 0
            except SearchError as e:
                found, why = None, str(e)
                unanswered += 1
                if looks_offline(why) and self.internet.outage(self.cancel) == AWAY:
                    ln.offline = True
                    break
            except DiskFullError as e:
                msg = (f"🛑 {ln.name}: the disk with your songs on it is full ({e}). Make some room and run again: "
                       f"the other {len(targets) - i + 1} track(s) wait for that")
                say(msg)
                self.logger.error(msg)
                if ln.searched:
                    ln.reasons |= {t["key"]: "The disk was full" for _, t in targets[i - 1:]}
                break
            except Exception as e:
                say(f"Retry crashed for {title}: {e}")
                found, why = None, f"the retry crashed ({e})"
            if found is not None:
                recovered += 1
                ln.matches[t["key"]] = found.record()
                emit("track_complete", {"title": title, "recovered": True, "match": found.record()})
            elif not self.cancel.is_set():
                reason = (f"spotdl isn't working, and a search found {why}" if ln.searched and why.startswith("no")
                          else f"spotdl isn't working, and {why}" if ln.searched
                          else f"spotdl's YouTube video wouldn't download, and {why}")
                if ln.searched:
                    ln.reasons[t["key"]] = reason
                emit("track_failed", {"track_id": tid, "title": title, "error": reason})
            if unanswered >= SEARCH_FAILURES and i < len(targets):
                msg = (f"⚠️ YouTube isn't answering searches ({why}) — leaving the other "
                       f"{len(targets) - i} {'' if ln.searched else 'failed '}track(s) for the next run")
                say(msg)
                self.logger.warning(msg)
                if ln.searched:
                    ln.reasons |= {t["key"]: "Not searched for: YouTube stopped answering" for _, t in targets[i:]}
                break
        # One line in the global log so the run summary still reflects it
        if ln.searched:
            self.logger.info(f"🔁 {ln.name}: found {recovered}/{len(targets)} song(s) on YouTube")
        else:
            say(f"🔁 Recovered {recovered}/{len(targets)} previously failed track(s)")
            self.logger.info(f"🔁 recovered {recovered}/{len(targets)} failed track(s)")

    # ── Afterwards ───────────────────────────────────────────────────

    def _reconcile(self, ln: _Link, killed: bool) -> None:
        """The record against the files. `killed`: spotdl was stopped while it was writing."""
        assert ln.st is not None
        there = killed or ln.offline or ln.turned_away      # what isn't on disk is still to do
        self.downloader.reconcile(ln.st, ln.folder, ln.tracks, ln.started,
                                  None if ln.offline or ln.turned_away else ln.errors_file,
                                  completed=not there and ln.exit_code != 130, before=ln.before,
                                  check_truncation=killed or ln.exit_code != 0, stuck=ln.stuck,
                                  written_since=ln.ended - 30 if killed else 0, matches=ln.matches, reasons=ln.reasons)

    def _settle(self, ln: _Link) -> int:
        """Make the record say what is really on disk. Returns the link's code."""
        stopped = self.cancel.is_set()
        st = ln.st
        if st is None:
            # No songs were listed (or spotdl ran without the handshake): no
            # record to settle, only its exit code to go on.
            return (CODE_CANCELLED if stopped else CODE_PARTIAL if ln.offline or ln.turned_away
                    else CODE_OK if ln.exit_code == 0 else CODE_FAILED)
        if ln.refused:
            # spotdl fetched nothing, so the record stands as it is; only what
            # was already moved out of its way has to go back.
            self.downloader.restore_stale(st, ln.folder, ln.tracks)
            return CODE_FAILED

        self._reconcile(ln, killed=stopped or ln.turned_away)
        if ln.turned_away and not stopped and (left := st.summary()["left"]):
            msg = f"🛑 {ln.name}: YouTube refuses for now, so {left} song(s) stay to do. The next run goes on from here"
            self.logger.warning(msg)
            self._emit(ln)("log", {"line": msg})
        restored = self.downloader.restore_stale(st, ln.folder, ln.tracks)
        if restored:
            self.logger.info(f"📦 Put back {restored} old cop{'y' if restored == 1 else 'ies'} "
                             f"whose re-download didn't finish")
        # spotdl's fresh "005 Title - Artist.mp3" files get their final names.
        with self.store.folder_lock:
            self._tidy(ln, st, foreign_files(self.store, st))
        self.done_index.add_all(st)
        if not ln.searched:         # says nothing about spotdl's yt-dlp
            self._count_health(st, ln.todo)
        self.finisher.submit_playlist(st)
        write_playlist(st, self.logger)
        save_cover(st, ln.cover_url, self.logger, self.cancel)
        code = log_end(self.logger, LABEL, ln.name, st, self.cancel.is_set())
        # The record is exact now; let the track list show exactly that.
        self.progress.link_metadata(PROVIDER, ln.url, ui_tracks(st, failed="failed"))
        return code

    def _count_health(self, st: PlaylistState, todo: list[str]) -> None:
        """This link's tracks that spotdl was asked for: fetched, or failed."""
        asked = [t for t in map(st.track, todo) if t is not None]
        with self._lock:
            self._downloaded += sum(t.get("status") == DONE for t in asked)
            self._failures += [str(t.get("error") or NO_REASON)
                               for t in asked if t.get("status") == FAILED]
