import json
import logging
import os
import re
import time
import urllib.request
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yt_dlp

from src.downloaders.ytdlp_engine import EngineProfile, YtDlpEngine, to_look_up
from src.layout import cache_file
from src.ratelimit import AdaptiveRateLimiter
from src.settings import Audio, Lane, read_env
from src.utils import BROWSER_UA


def _own_cover(track: dict[str, Any]) -> str:
    """Where the song's cover is, in a size worth having: SoundCloud gives the address of a 100 px one. "" when
    it has none. SoundCloud then shows the uploader's portrait, which isn't the song's."""
    return str(track.get("artwork_url") or "").replace("-large.", "-t500x500.")


class SoundCloudDownloader:
    """SoundCloud through the in-process yt-dlp engine.

    This used to shell out to scdl once per playlist. scdl is itself a yt-dlp
    wrapper, so the engine reproduces its options exactly (format choice, album
    tags from the playlist, the `%(playlist)s/NNNN uploader - title` layout)
    while adding what scdl couldn't: one request budget shared across every
    playlist in the run, and an exact per-track record.
    """

    # Where SoundCloud's web player hides the anonymous API key: the homepage
    # links a handful of JS bundles, one of which declares client_id:"...".
    # Same two patterns the `soundcloud` library uses.
    _ASSET_SCRIPT_RE = re.compile(r'src="(https://a-v2\.sndcdn\.com/assets/[^"]+\.js)"')
    _CLIENT_ID_RE = re.compile(r'client_id:"([^"]+)"')
    # A generated id keeps working for days, but re-deriving one is cheap next
    # to a dead run, so the cache is refreshed daily rather than held forever.
    CLIENT_ID_TTL = 24 * 3600
    # After a lookup that found nothing. Every playlist used to try again, each
    # up to 90 s per file, before a run could start (#107).
    CLIENT_ID_RETRY = 5 * 60

    OUTTMPL = "%(playlist)s/%(playlist_index)04d %(uploader)s - %(title)s.%(ext)s"

    def __init__(self, output_dir: Path, logger: logging.Logger, audio: Audio | None = None) -> None:
        self.output_dir = output_dir
        self.logger = logger
        self.audio = audio or Audio()
        self._no_client_id = False      # looked for one in this run, and there wasn't any

    def profile(self, lane: Lane, limiter: AdaptiveRateLimiter) -> EngineProfile:
        args = [
            # SoundCloud has been retiring its mp3 transcodings. scdl's
            # --onlymp3 failed outright on tracks without one; prefer mp3 (no
            # re-encode) and fall back to the AAC stream, converted below. For
            # m4a, Audio asks for the AAC stream itself.
            *(["-f", "ba[format_id*=mp3]/ba"] if self.audio.format == "mp3" else []),
            "--extractor-args", "soundcloud:formats=*_aac,*_mp3",
            *self.audio.ytdlp_args,
            "--embed-metadata", "--embed-thumbnail",
            "--parse-metadata", "%(playlist)s:%(meta_album)s",
            "--parse-metadata", "%(playlist_uploader)s:%(meta_album_artist)s",
            "--parse-metadata", "%(playlist_index)s:%(meta_track)s",
            "--trim-filenames", "240",
            # One request in flight per track; the limiter spaces the tracks.
            "--concurrent-fragments", "1",
            "--retries", "5",
            # yt-dlp's own 429 retries would keep knocking on a closed door;
            # the shared limiter handles rate limits for every worker at once.
            "--extractor-retries", "0",
        ]
        # An authenticated session gets far higher rate limits. Optional.
        auth_token = os.getenv("SOUNDCLOUD_AUTH_TOKEN", "").strip()
        if auth_token:
            args += ["--username", "oauth", "--password", auth_token]
            self.logger.info("🔑 Using SoundCloud auth token")

        return EngineProfile(
            provider="soundcloud", ydl_args=args, outtmpl=self.OUTTMPL,
            workers=lane.workers, limiter=limiter,
            max_attempts=read_env("SOUNDCLOUD_MAX_ATTEMPTS"), own_opts=read_env("SOUNDCLOUD_YTDLP_OPTS"),
            forbidden_is_rate_limit=True, legacy_archive=True,
            before_run=self._seed_client_id, refresh_auth=self._refresh_client_id,
            backfill=self._backfill_titles,
        )

    # ── Engine hooks ─────────────────────────────────────────────────

    def _store_client_id(self, engine: YtDlpEngine, client_id: str) -> None:
        """Hand yt-dlp our client id through its own cache, which is where its
        SoundCloud extractor looks before scraping soundcloud.com itself."""
        with yt_dlp.YoutubeDL({"cachedir": str(engine.cachedir), "quiet": True}) as ydl:
            ydl.cache.store("soundcloud", "client_id", client_id)

    def _seed_client_id(self, engine: YtDlpEngine) -> None:
        client_id = self._client_id()
        if client_id:
            self._store_client_id(engine, client_id)

    def _refresh_client_id(self, engine: YtDlpEngine) -> bool:
        client_id = self._client_id(refresh=True)
        if client_id:
            self._store_client_id(engine, client_id)
        return bool(client_id)

    def _backfill_titles(self, engine: YtDlpEngine, tracks: list[dict[str, Any]]) -> None:
        """Fill in titles and lengths the playlist call didn't return.

        SoundCloud only sends full data for the first few tracks of a set; the
        rest arrive as bare ids, which would leave the track list reading
        "Track 6, Track 7, …" until each one downloads. A batched /tracks?ids=
        lookup fixes that for ~1 request per 50 tracks, and only on a
        playlist's first run — titles are kept in its record after that.

        The same lookup records each track's length: it's what tells the right
        YouTube upload from a same-named song when SoundCloud won't serve one
        (DRM — see YtDlpEngine._from_youtube). Records from before that get it
        once, on their next run. And where its cover is, for a file that comes from
        YouTube (#396): of older records only the songs that did are asked about.
        """
        missing = [t for t in tracks if to_look_up(t) and str(t.get("id") or "").isdigit()]
        if not missing:
            return
        client_id = self._client_id()
        if not client_id:
            return
        refreshed = False
        start = 0
        while start < len(missing):
            if engine.cancel.is_set():
                return
            chunk = missing[start:start + 50]
            url = ("https://api-v2.soundcloud.com/tracks?ids="
                   + ",".join(str(t["id"]) for t in chunk) + f"&client_id={client_id}")
            try:
                data = json.loads(self._http_get(url, 30))
            except Exception as e:
                if not refreshed and re.search(r"\b40[13]\b", str(e)) and self._refresh_client_id(engine):
                    # The id from yesterday's run has expired. The rest of the playlist went
                    # without titles, and without the lengths the YouTube search needs (#108).
                    refreshed, old = True, client_id
                    client_id = self._client_id()
                    if client_id != old:
                        continue
                # Best effort: titles also arrive as each track downloads. A
                # 429 here is still news the limiter needs, though.
                if "429" in str(e):
                    engine.p.limiter.on_rate_limited(reason=str(e))
                self._no_titles(len(missing) - start, str(e))
                return
            if not isinstance(data, list):
                # An error object, not an answer about these tracks. Taken as
                # one, it marked all 50 "no length" for good.
                self._no_titles(len(missing) - start, f"it answered {str(data)[:200]}")
                return
            by_id = {str(d.get("id")): d for d in data if isinstance(d, dict)}
            for t in chunk:
                d = by_id.get(str(t["id"]))
                # 0: asked, and SoundCloud didn't say (deleted, private) — don't ask every run.
                t["duration_ms"] = int((d or {}).get("full_duration") or (d or {}).get("duration")
                                       or t.get("duration_ms") or 0)
                t["cover_url"] = _own_cover(d or {}) or t.get("cover_url") or ""
                if not d or t.get("title"):
                    continue
                t["title"] = d.get("title") or ""
                user = (d.get("user") or {}).get("username")
                if user:
                    t["artists"] = [user]
            start += 50
            time.sleep(1)   # a short burst at most — this isn't on the limiter's clock

    def _no_titles(self, count: int, why: str) -> None:
        self.logger.warning(f"⚠️ SoundCloud: couldn't look up the titles and lengths of {count} song(s) "
                            f"({why.rstrip(' .:')}). The next run asks again")

    # ── client_id ────────────────────────────────────────────────────

    def _client_id(self, refresh: bool = False) -> str:
        """A SoundCloud API client_id, or "" to let yt-dlp find its own.

        The id is scraped from soundcloud.com plus its JS bundles. That homepage
        is heavy, and under scdl's fixed 30s curl timeout a slow response died
        mid-body ("curl: (28) Operation timed out ... with 557020 bytes
        received"), taking the whole playlist with it before a single track.

        Doing the lookup here fixes both halves of that: our own timeout is
        generous and configurable, and the answer is cached on disk, so the
        usual run never touches soundcloud.com at startup at all.
        """
        env_id = os.getenv("SOUNDCLOUD_CLIENT_ID", "").strip()
        if env_id:
            return env_id

        cache = cache_file(self.output_dir, "soundcloud-client-id.txt")
        if refresh:
            # The cached id is the prime suspect after a 403.
            cache.unlink(missing_ok=True)
        else:
            try:
                age = time.time() - cache.stat().st_mtime
                cached = cache.read_text(encoding="utf-8").strip()
                if cached and age < self.CLIENT_ID_TTL:
                    return cached
            except OSError:
                pass

        failed = cache_file(self.output_dir, "soundcloud-client-id.failed")
        if self._no_client_id or self._is_recent(failed, self.CLIENT_ID_RETRY):
            return ""
        client_id = self._generate_client_id()
        if not client_id:
            self._no_client_id = True
            with suppress(OSError):
                failed.parent.mkdir(parents=True, exist_ok=True)
                failed.write_text("", encoding="utf-8")
            self.logger.warning("⚠️ Could not pre-fetch a SoundCloud client id; letting yt-dlp "
                                "try its own lookup.")
            return ""

        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(client_id, encoding="utf-8")
        except OSError as e:
            self.logger.debug(f"Could not cache SoundCloud client id: {e}")
        self.logger.info("🔑 Resolved SoundCloud client id")
        return client_id

    @staticmethod
    def _is_recent(path: Path, seconds: float) -> bool:
        try:
            return time.time() - path.stat().st_mtime < seconds
        except OSError:
            return False

    def _generate_client_id(self) -> str:
        """Scrape a client_id out of the web player's JS bundles.

        The timeout is for all of it together. It was per file, and with ten of
        those a slow SoundCloud could hold a run up for a quarter of an hour.
        """
        deadline = time.monotonic() + read_env("SOUNDCLOUD_CLIENT_ID_TIMEOUT")
        try:
            home = self._http_get("https://soundcloud.com", deadline - time.monotonic())
        except Exception as e:
            self.logger.warning(f"SoundCloud client id lookup failed: {e}")
            return ""

        # Newest bundles come last and are the ones that carry the key, so the
        # list is walked backwards — usually a single request instead of ten.
        refused: set[str] = set()
        for url in reversed(self._ASSET_SCRIPT_RE.findall(home)):
            left = deadline - time.monotonic()
            if left < 1:
                self.logger.warning("SoundCloud client id lookup took too long")
                return ""
            try:
                script = self._http_get(url, left)
            except Exception:
                continue
            for client_id in dict.fromkeys(self._CLIENT_ID_RE.findall(script)):
                if client_id in refused:
                    continue
                if self._works(client_id):
                    return str(client_id)
                refused.add(client_id)
        return ""

    def _works(self, client_id: str) -> bool:
        """Try an id before a day's runs depend on it: a bundle can hold one that
        is for something else. No tracks have this id, so the answer is "[]"."""
        try:
            self._http_get(f"https://api-v2.soundcloud.com/tracks?ids=1&client_id={quote(client_id)}", 15)
        except Exception as e:
            # Only "who are you?" is about the id. A timeout or a rate limit isn't.
            return "401" not in str(e)
        return True

    def _http_get(self, url: str, timeout: float) -> str:
        """Fetch a page as a browser would, with our own timeout.

        Prefers curl_cffi because SoundCloud serves a different, TLS-
        fingerprinted response to plain Python clients; falls back to urllib
        where it isn't installed.
        """
        curl_requests: Any
        try:
            from curl_cffi import requests as curl_requests
        except ImportError:
            curl_requests = None

        if curl_requests is not None:
            r = curl_requests.get(url, timeout=timeout, impersonate="chrome")
            r.raise_for_status()
            return str(r.text)

        req = urllib.request.Request(url, headers={
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return str(resp.read().decode("utf-8", "replace"))
