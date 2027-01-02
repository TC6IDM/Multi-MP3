import logging
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
from pathlib import Path
from typing import Any

from src import aac, acoustid, health, lyrics, pins, removed, run_report
from src.chosen import ChosenLinks
from src.combined import folders as combined_folders
from src.combining import settle_safely
from src.covers import song_cover
from src.dedupe import DoneIndex
from src.downloaders.applemusic import AppleMusicDownloader
from src.downloaders.soundcloud import SoundCloudDownloader
from src.downloaders.spotify import SpotifyDownloader
from src.downloaders.spotify_lane import SpotifyLane
from src.downloaders.youtube import YouTubeDownloader, YouTubeMatcher
from src.downloaders.ytdlp_engine import EngineProfile, YtDlpEngine
from src.finisher import Finisher
from src.in_line import InLine, Pick
from src.in_use import in_use
from src.lanes import Planned
from src.layout import cache_file, staging
from src.links import read_links
from src.models import CODE_FAILED, CODE_GONE, CODE_OK, ENGINE_PROVIDERS, PROVIDER_LABELS, PROVIDERS, LinkResult
from src.naming import plan_for_file, source_song
from src.playlist_file import write_playlist
from src.ratelimit import AdaptiveRateLimiter
from src.reach import Internet
from src.settings import DEFAULT_SPEED, Lane, audio, effective, env_rate_override, lane, problems
from src.state import DONE, FAILED, IGNORED, PlaylistState, StateStore, playlist_key
from src.tidy import to_its_name
from src.try_again import asked, look_around, look_for, note_failure
from src.tui import DownloadProgress
from src.utils import provider_for
from src.youtube_account import Account, youtube_cookies

ENGINE_DOWNLOADERS: dict[str, type[AppleMusicDownloader | SoundCloudDownloader | YouTubeDownloader]] = {
    "youtube": YouTubeDownloader, "soundcloud": SoundCloudDownloader, "applemusic": AppleMusicDownloader,
}

# Failed songs named in the log at the end of a run.
FAILED_LISTED = 20


class Coordinator:
    """Orchestrates downloading across Spotify, Apple Music, YouTube, and SoundCloud.

    Every provider runs in its own lane, all at the same time. They hit
    different services, so there's no reason for one to wait on another — the
    old single "parallel" switch made SoundCloud's rate limit everyone's
    problem. Each lane sets its own pace: SoundCloud and YouTube through a
    shared adaptive rate limiter, Spotify through spotdl's thread count.
    """

    def __init__(self, output_dir: Path, logger: logging.Logger,
                 spotify_client_id: str = "", spotify_client_secret: str = "",
                 speed: str = DEFAULT_SPEED, max_workers: int | None = None,
                 quality: str | None = None, format: str | None = None,
                 use_tui: bool = False,
                 progress: DownloadProgress | None = None,
                 cancel_event: threading.Event | None = None):
        self.output_dir = output_dir.resolve()
        self.logger = logger
        self.spotify_client_id = spotify_client_id
        self.spotify_client_secret = spotify_client_secret
        self.speed = speed
        self.max_workers = max_workers
        self.audio = audio(quality, format)
        self.progress = progress or DownloadProgress(enabled=use_tui)
        self.cancel = cancel_event or threading.Event()
        self.store = StateStore(self.output_dir, logger)
        # Every track already downloaded anywhere, so a song that's in several
        # playlists is fetched once and copied into the rest.
        self.done_index = DoneIndex(self.store)
        # Tags and volume, in the background while the lanes download.
        self.finisher = Finisher(logger, self.cancel,
                                 lyrics=lyrics.LyricsFinder(logger).for_track if lyrics.enabled() else None,
                                 listen=acoustid.Recogniser(logger).for_track if acoustid.enabled() else None,
                                 covers=partial(song_cover, logger=logger))
        # One per provider, made when first needed: a song SoundCloud or Spotify
        # can't deliver is fetched from YouTube, on top of YouTube's own lane.
        self._limiters: dict[str, AdaptiveRateLimiter] = {}
        self._limiters_lock = threading.Lock()
        self._active: set[str] = set()          # providers with a lane in this run
        self._look_again = False                # at a playlist that was gone
        self.account = Account(self.output_dir, self._youtube_refuses)
        self.chosen = ChosenLinks(self._link_engine, logger)
        self.internet = Internet(logger)
        self.in_line = InLine(self._fetch_pick, self.progress, logger, self.cancel)
        # Suggestions for after the run (e.g. "update yt-dlp"), for the UI.
        self.advice: list[str] = []

    # ── One lane per provider ────────────────────────────────────────

    def _spotify_lane(self) -> SpotifyLane:
        cfg = lane("spotify", self.speed, self.max_workers)
        downloader = SpotifyDownloader(
            self.output_dir, self.logger, self.spotify_client_id, self.spotify_client_secret,
            threads=cfg.threads, cancel=self.cancel, audio=self.audio, matcher=self._matcher())
        return SpotifyLane(downloader, cfg, self.output_dir, self.logger, self.store, self.progress, self.cancel,
                           done_index=self.done_index, finisher=self.finisher, chosen=self.chosen,
                           internet=self.internet, ended=self.in_line.ended)

    def _link_engine(self, provider: str) -> YtDlpEngine:
        """For the songs a person gave a link for, whichever lane they are in (src/chosen.py)."""
        cfg = lane(provider, self.speed, self.max_workers)
        profile = ENGINE_DOWNLOADERS[provider](self.output_dir, self.logger, self.audio).profile(
            cfg, self._limiter(provider))
        self._sign_in(profile)
        return YtDlpEngine(profile, self.output_dir, self.logger, self.store, self.progress, self.cancel)

    def use_link(self, records: list[PlaylistState], key: str, url: str) -> None:
        """Download one song from this link now, outside a run: the page's "Use another
        source" (#41). `records` are the playlist's, from this coordinator's store."""
        self._settle(records, key, self.chosen.put(self.store, records[0], key, url))
        self._into_the_combination(records[0])

    def try_again(self, records: list[PlaylistState], key: str) -> None:
        """Look for one missing song now, outside a run (src/try_again.py). Raises why it still isn't there."""
        first = records[0]
        link = str((first.track(key) or {}).get("chosen") or "")
        try:
            if link:
                service = provider_for(link) or "youtube"
                path = asked(service, self._limiter(service), lambda: self.chosen.put(self.store, first, key, link))
            else:
                path = self.chosen.place(self.store, first, key,
                                         *look_for(first, key, self._link_engine, self._matcher()))
        except Exception as e:
            note_failure(records, key, e)
            raise
        self._settle(records, key, path)
        self._into_the_combination(records[0])

    def records_of(self, provider: str, link: str) -> list[PlaylistState]:
        """The records of a playlist on the Live tab: this run's own copy of it first, and then the
        other one, when it is saved under two links. None: there is no record (any more)."""
        own = {(st.provider, st.key): st for st in self.store.opened()}
        key = playlist_key(provider, link)
        first = own.get((provider, key)) or self.store.load(provider, key)
        if first is None:
            return []
        same = [s["key"] for s in self.store.summaries() if first.folder and s["provider"] == provider
                and s["key"] != key and s["folder"].casefold() == first.folder.casefold()]
        return [first, *filter(None, (own.get((provider, k)) or self.store.load(provider, k) for k in same))]

    @staticmethod
    def is_missing(st: PlaylistState, key: str) -> bool:
        t = st.track(key)
        if t is None or t.get("status") == IGNORED:
            return False
        path = st.file_path(t) if t.get("status") == DONE else None
        return path is None or not path.is_file()

    def look_around(self, st: PlaylistState, key: str) -> list[dict[str, Any]]:
        """The videos closest to one missing song, for the Live tab (#356)."""
        return look_around(st, key, self._matcher())

    def pick(self, pick: Pick) -> bool:
        """Download this video for a missing song, once its playlist's own songs are done (#356).
        False when the run is over."""
        pick.records = [st for st in pick.records if st.track(pick.key) is not None]
        return bool(pick.records) and self.in_line.add(pick)

    def _fetch_pick(self, pick: Pick) -> None:
        first, *others = pick.records
        path = self.chosen.put(self.store, first, pick.key, pick.url)
        self._in_the_others(first, others, pick.key, path)
        self.finisher.submit(first, pick.key)       # its lyrics
        write_playlist(first, self.logger)

    def rename_song(self, records: list[PlaylistState], key: str, title: str, artist: str) -> bool:
        """Call one song what somebody typed on its row (#295), its file's name and tags at once.
        An empty one goes back to the source's. False when that is on record and the file wouldn't
        change: it is as it was, and the next run tries again."""
        for st in records:
            t = st.track(key) or {}
            its_title, its_artist = source_song(st.provider, t)
            its_artist = its_artist or ", ".join(str(a) for a in t.get("artists") or [] if a)
            # "" and not None for an artist that is taken back: the file has the old one (plan_for)
            taken_back = None if t.get("my_artist") is None else ""
            st.note(key, my_title=title if title != its_title else "",
                    my_artist=artist if artist and artist != its_artist else taken_back,
                    # What the file is still called, for tidy, when it can't be renamed below
                    my_title_was=t.get("my_title_was") or t.get("my_title") or None)
            st.save()
        first = records[0]
        t = first.track(key) or {}
        path = first.file_path(t) if t.get("status") == DONE else None
        if path is None or not path.is_file():
            return True
        self._settle(records, key, path)
        t = first.track(key) or {}
        plan = plan_for_file(first, t)
        if t.get("tagged") != plan.sig:
            return False
        try:
            now = to_its_name(path, plan.name or path.name)
        except OSError as e:
            self.logger.warning(f"⚠️ Couldn't rename {path.name}: {e}")
            return False
        for st in records:
            if st.file_path(st.track(key) or {}) == path:
                st.note(key, file=now, my_title_was=None)
                st.save()
        write_playlist(first, self.logger)
        self._into_the_combination(first)
        return True

    def _into_the_combination(self, st: PlaylistState) -> None:
        """One song that came by itself lands in its playlist's own folder, like in a run."""
        if st.combined:
            settle_safely(self.store, self.logger, self.done_index.moved)

    def _any_combined(self) -> bool:
        return bool(combined_folders(self.output_dir)) or any(st.combined for st in self.store.everyone())

    def _combine(self) -> list[PlaylistState]:
        """Every song of the combinations to its place, and their new numbers on their way into
        the tags (src/combining.py). The caller saves the records once the Finisher is done."""
        records = settle_safely(self.store, self.logger, self.done_index.moved)
        for st in records:
            self.finisher.submit_playlist(st)
        return records

    def combine(self, moved: Callable[[], None] = lambda: None) -> None:
        """What a run does for the combinations, by itself: after playlists were combined or taken
        apart on the page. Not beside a run. Tells when the files have moved and only tags are left."""
        with in_use(self.output_dir):
            records = self._combine()
            moved()
            self.finisher.close()
            aac.close_helpers()
            for st in records:
                st.save()

    def _settle(self, records: list[PlaylistState], key: str, path: Path) -> None:
        """After one song was downloaded by itself: what a run does at its end."""
        first, *others = records
        self.finisher.submit(first, key)
        self.finisher.close()       # its lyrics
        aac.close_helpers()
        self._in_the_others(first, others, key, path)
        write_playlist(first, self.logger)      # its file can have another name now

    @staticmethod
    def _in_the_others(first: PlaylistState, others: list[PlaylistState], key: str, path: Path) -> None:
        """One playlist saved under two links: what the first record says of the song, in each."""
        t = first.track(key) or {}
        same = {k: t[k] for k in ("match", "chosen", "drm", "title", "track_title", "track_artist",
                                "tagged", "gain", "target", "lyrics", "cover") if k in t}
        for st in others:
            st.mark(key, DONE, file=path, **same)
        for st in [first, *others]:
            st.save()

    def _limiter(self, provider: str) -> AdaptiveRateLimiter:
        """The provider's one limiter, shared by everything that asks it for songs."""
        with self._limiters_lock:
            if provider not in self._limiters:
                self._limiters[provider] = self._new_limiter(provider, lane(provider, self.speed, self.max_workers))
            return self._limiters[provider]

    def _matcher(self) -> YouTubeMatcher:
        return YouTubeMatcher(self.output_dir, self.cancel, self.audio, self._limiter("youtube"), self.account)

    def _sign_in(self, profile: EngineProfile) -> None:
        if profile.account is not None:     # YouTube's: one for the whole run
            profile.account = self.account

    def _youtube_refuses(self, linked: bool) -> None:
        """Said once in a run (src/youtube_account.py)."""
        self.logger.warning(
            "⚠️ YouTube no longer accepts the linked account. Link it again on the page's System tab." if linked else
            "⚠️ YouTube refuses this connection for now. A linked YouTube account often helps: the page's System "
            "tab has it, and YOUTUBE_COOKIES does the same.")
        self.progress.youtube_refused(linked)

    def _limiter_news(self, provider: str, kind: str, data: dict[str, Any]) -> None:
        if provider in self._active:
            self.progress.provider_status(provider, kind, data)
        elif kind == "cooldown":
            # Only the YouTube searches use it: the page has no YouTube part to show this in
            self.logger.warning(f"⏳ {PROVIDER_LABELS[provider]} is rate-limiting — "
                                f"searches and Spotify's songs wait {data['seconds']}s")

    def _new_limiter(self, provider: str, cfg: Lane) -> AdaptiveRateLimiter:
        # Careful remembers its own rate. It never goes near the real limit, so
        # what it saves (9 a minute, say) says nothing about it, and the next
        # balanced run would start there instead of at its usual 20.
        learned = f"ratelimit-{provider}{'-careful' if self.speed == 'careful' else ''}.json"
        return AdaptiveRateLimiter(
            provider, rate=cfg.rate, min_rate=cfg.min_rate, max_rate=cfg.max_rate,
            state_file=cache_file(self.output_dir, learned),
            # An explicitly configured rate beats the one learned last run.
            use_learned=env_rate_override(provider) is None,
            on_event=lambda kind, data: self._limiter_news(provider, kind, data),
        )

    def _engine_lane(self, provider: str, links: int) -> YtDlpEngine:
        cfg = lane(provider, self.speed, self.max_workers)
        # Apple Music's songs come from YouTube, so it waits when YouTube does
        limiter = self._limiter(provider if cfg.rate else "youtube")
        downloader = ENGINE_DOWNLOADERS[provider](self.output_dir, self.logger, self.audio)
        profile = downloader.profile(cfg, limiter)
        self._sign_in(profile)
        pace = (f"starting at {limiter.rate:.0f} tracks/min (max {cfg.max_rate:.0f})" if cfg.rate
                else "at YouTube's pace")
        self.logger.info(f"🎯 {provider}: {links} playlist(s) · {cfg.workers} workers · {pace}")
        self.progress.provider_status(provider, "rate", {"rate": round(limiter.rate, 1),
                                                    "workers": cfg.workers})
        return YtDlpEngine(profile, self.output_dir, self.logger, self.store, self.progress, self.cancel,
                           done_index=self.done_index, finisher=self.finisher,
                           matcher=self._matcher(), chosen=self.chosen.download, internet=self.internet,
                           ended=self.in_line.ended)

    # ── Cross-provider orchestration ─────────────────────────────────

    def plan(self, links: dict[str, list[str]], tell: Callable[[Planned], None]) -> None:
        """A dry run: what process_all would do, told playlist by playlist, from the
        lanes' own threads. In a copy of the downloads folder only (src/preview.py)."""
        active = [(p, urls) for p, urls in links.items() if urls]
        self.internet.patience = 0          # somebody is looking at the page for the answer
        self._look_again = sum(len(urls) for _, urls in active) == 1

        def one(provider: str, urls: list[str]) -> None:
            its_lane = (self._engine_lane(provider, len(urls)) if provider in ENGINE_PROVIDERS
                        else self._spotify_lane())
            its_lane.look_again = self._look_again
            its_lane.plan(urls, tell)

        with ThreadPoolExecutor(max_workers=max(1, len(active)), thread_name_prefix="plan") as executor:
            futures = [executor.submit(one, p, urls) for p, urls in active]
            try:
                while not all(f.done() for f in futures):
                    self.cancel.wait(0.2)       # in slices: see process_all
                    if self.cancel.is_set():
                        break
            except KeyboardInterrupt:
                self.cancel.set()
                raise
        for f in futures:
            f.result()

    def _run_lane(self, provider: str, links: list[str]) -> list[LinkResult]:
        self.logger.info(f"🎯 Starting {len(links)} {provider} link(s)...")
        try:
            provider_lane = (self._engine_lane(provider, len(links)) if provider in ENGINE_PROVIDERS
                             else self._spotify_lane())
        except Exception as e:
            self.logger.error(f"💥 {provider} couldn't start: {e}")
            for link in links:
                self.progress.link_complete(provider, link, "", CODE_FAILED)     # the page keeps its own name for it
            return [LinkResult(provider, link, link, CODE_FAILED) for link in links]
        provider_lane.look_again = self._look_again
        # Once it runs, a lane tells the page itself how each of its links ended,
        # also when something in it breaks.
        results = provider_lane.run(links)
        if isinstance(provider_lane, SpotifyLane):
            self.advice += provider_lane.advice
        worst = max((r.code for r in results if r.code != CODE_GONE), default=CODE_OK)
        self.logger.info(f"🏁 {provider} lane done (worst code: {worst})")
        return results

    def process_all(self, input_file: Path, providers: list[str] | None = None) -> int:
        """Run every provider lane concurrently. Returns the worst playlist code."""
        if providers is None:
            providers = list(PROVIDERS)

        links_by_provider = read_links(input_file, self.logger)
        active = [(p, pins.first(self.output_dir, p, links_by_provider[p]))
                  for p in providers if links_by_provider.get(p)]
        if not active:
            self.logger.info("ℹ️ No links found for any provider")
            return 0

        self._active = {p for p, _ in active}
        # A run of one playlist is somebody asking for that one, in the Library
        # or on the command line: then it's looked for even if it was gone.
        self._look_again = sum(len(links) for _, links in active) == 1
        youtube_cookies(self.output_dir, self.logger)       # says so, once, if the file is no use
        for problem in filter(None, [*problems(), acoustid.trouble()]):
            self.logger.warning(f"⚠️ {problem}")
        self.logger.info(f"⚙️ Speed: {self.speed} · Quality: {self.audio.quality} · "
                         f"{len(self.done_index)} tracks already on disk")
        volume = f"levelled to {self.finisher.target:g} LUFS" if self.finisher.level else "left as it is"
        lanes = " · ".join(f"{name}: {text}" for name, text in effective(self.speed, self.max_workers).items())
        self.logger.info(f"⚙️ {lanes} · New songs: .{self.audio.format}, volume {volume}")
        exit_code = 0
        ended: list[LinkResult] = []
        for provider, links in active:
            self.in_line.expect(provider, links)
        with in_use(self.output_dir), self.progress:
            shutil.rmtree(staging(self.output_dir, "chosen"), ignore_errors=True)       # of a run that was cut off
            # What changed in the combinations since the last run, and what that one left half done
            settle_safely(self.store, self.logger, self.done_index.moved)
            with ThreadPoolExecutor(max_workers=len(active), thread_name_prefix="lane") as executor:
                futures = {executor.submit(self._run_lane, p, links): p for p, links in active}
                pending = set(futures)
                while pending:
                    try:
                        # Waited in 1s slices: a wait with no timeout can't be
                        # interrupted by Ctrl-C on Windows.
                        for future in as_completed(set(pending), timeout=1.0):
                            pending.discard(future)
                            provider = futures[future]
                            try:
                                ended += future.result()
                            except Exception as e:
                                self.logger.error(f"💥 {provider} lane crashed: {e}")
                                exit_code = max(exit_code, 1)
                    except TimeoutError:
                        continue
                    except KeyboardInterrupt:
                        # Ctrl-C in the CLI: stop cleanly, so whatever finished
                        # is recorded and everything else stays "to do".
                        self.logger.warning("⏹️ Stopping — finishing up and saving progress...")
                        self.cancel.set()
                # Songs somebody picked another video for, on the Live tab.
                while True:
                    try:
                        self.in_line.close()
                        break
                    except KeyboardInterrupt:
                        self.cancel.set()
                # New songs to their place in a combination, once nothing writes to them any more.
                combined: list[PlaylistState] = []
                while True:
                    try:
                        if self._any_combined():
                            self.finisher.catch_up()
                            combined = self._combine()
                        break
                    except KeyboardInterrupt:
                        self.cancel.set()
                # Tags and volume still being written for earlier files.
                while True:
                    try:
                        self.finisher.close()
                        break
                    except KeyboardInterrupt:
                        self.cancel.set()
                for st in combined:         # also the ones no lane opened
                    st.save()
        # A pick can have been all that was missing
        filled = self.in_line.completed
        exit_code = max([exit_code, *(r.code for r in ended if r.code != CODE_GONE
                                      and (r.provider, playlist_key(r.provider, r.link)) not in filled)])
        shutil.rmtree(staging(self.output_dir, "chosen"), ignore_errors=True)
        aac.close_helpers()
        for st in self.store.opened():
            st.save()
        removed.look(self.store)        # writes down when a swept-up song came to _removed/

        self._log_summary()
        self._check_health([p for p, _ in active])
        self.logger.info(f"🏁 All providers complete (exit: {exit_code})")
        return exit_code

    def _check_health(self, providers: list[str]) -> None:
        """Suggest a yt-dlp update when tracks failed far more than usual."""
        try:
            from src.maintenance import versions
            if not health.assess(self.output_dir, None, None, providers):
                return              # asking for the versions starts two programs (#77)
            v = versions()
            found = health.assess(self.output_dir, v.get("yt_dlp"), v.get("spotdl_yt_dlp"), providers)
        except Exception as e:
            self.logger.warning(f"⚠️ Couldn't check whether yt-dlp needs an update: {e}")
            return
        for item in found:
            self.logger.warning(f"🩺 {item['message']}")
            self.advice.append(item["message"])

    def totals(self) -> dict[str, int]:
        """Track counts across every playlist this run touched."""
        totals = {"done": 0, "failed": 0, "pending": 0, "unavailable": 0, "total": 0, "new": 0}
        for st in self.store.opened():
            s = {**st.summary(), "new": len(st.new_songs())}
            for k in totals:
                totals[k] += int(s.get(k, 0))
        return totals

    def changes(self) -> list[dict[str, Any]]:
        """What this run did in each playlist."""
        return run_report.playlists(self.store)

    def _log_summary(self) -> None:
        t = self.totals()
        if not t["total"]:
            return
        self.logger.info(
            f"📊 {t['done']}/{t['total']} tracks done · {t['failed']} failed · "
            f"{t['pending']} still to do · {t['unavailable']} unavailable")
        # Only the count was here, so which songs those were meant looking through
        # the Live tab or the records (#82). They don't go into the notification:
        # that one never names a song (src/notify.py).
        failed = [(st, track) for st in self.store.opened() for track in st.ordered()
                  if track.get("status") == FAILED]
        if not failed:
            return
        for st, track in failed[:FAILED_LISTED]:
            reason = " ".join(str(track.get("error") or "no reason given").split())[:150]
            self.logger.warning(f"❌ {st.data.get('name') or st.key} #{track.get('index') or '?'} "
                                f"{track.get('title') or 'Untitled'}: {reason}")
        if len(failed) > FAILED_LISTED:
            self.logger.warning(f"❌ and {len(failed) - FAILED_LISTED} more failed songs")
