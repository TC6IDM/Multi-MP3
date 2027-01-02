import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from yt_dlp.utils import DownloadCancelled

from src import tidy
from src.downloaders.base import REFUSED, SIGN_IN, BaseDownloader
from src.downloaders.spotdl_output import REFUSALS, read_errors
from src.downloaders.youtube import YouTubeMatcher
from src.downloaders.ytdlp_engine import classify
from src.folders import usable_folder
from src.layout import set_aside
from src.match import Scored, Want
from src.naming import plain_name
from src.settings import Audio, lane
from src.songfile import RECOVERING, fit_name, is_song
from src.state import DONE, FAILED, PENDING, SETTLED, PlaylistState, StateStore, key_for
from src.tidy import replace_superseded
from src.tools import spotdl_command, spotdl_python
from src.utils import disk_is_full

SPOTDL_RUNNER = Path(__file__).with_name("spotdl_runner.py")

# spotdl's output template per kind of link. The leading number is what lets a
# file be matched back to its track: list position for playlists, the album's
# own track number for albums. Artist pages and single tracks have no number,
# so those are matched by name. Numbered files are renamed "(0001) Title.mp3"
# once the record has them (src/tidy.py); spotdl only ever writes new ones.
# spotdl pads {list-position} to the digits of the playlist's length and
# {track-number} to two (its utils/formatter.py; checked in 4.6.0): the
# lane's recovery pass (spotify_lane.py) writes its own files with the same padding.
OUTPUT_TEMPLATES = {
    "playlist": "{list-name}/{list-position} {title} - {artists}.{output-ext}",
    "album": "{list-name}/{track-number} {title} - {artists}.{output-ext}",
    "artist": "{list-name}/{title} - {artists}.{output-ext}",
    "track": "{title}/{title} - {artists}.{output-ext}",
}
_KIND_RE = re.compile(r"/(playlist|album|artist|track)/")
_LEADING_NUMBER = re.compile(r"^\s*\(?\d+\)?\s+")


@contextmanager
def _signed_in(cookies: str) -> Iterator[list[str]]:
    """spotdl's arguments for a YouTube sign-in (#365): the name of a copy of its own, gone when
    spotdl has ended. yt-dlp may rewrite the file it is given, and the owner's holds every site's."""
    if not cookies:
        yield []
        return
    handle, name = tempfile.mkstemp(prefix="multi-mp3-", suffix=".txt")      # readable by this user only
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(cookies)
        yield ["--cookie-file", name]
    finally:
        with suppress(OSError):
            os.unlink(name)


def link_kind(link: str) -> str:
    m = _KIND_RE.search(link)
    return m.group(1) if m else "playlist"


def spotdl_folder_name(name: str) -> str:
    """The folder name spotdl derives from {list-name} (its sanitize_string).

    Only for when the runner couldn't ask spotdl itself. It missed that spotdl
    closes the gap a removed character leaves, so "Summer | 2024" was looked for
    in "Summer  2024", found empty, and every song was marked failed (#90).
    """
    return re.sub(r"\s{2,}", " ", _without_forbidden(name)).strip()


def _without_forbidden(name: str) -> str:
    out = "".join(c for c in name if c not in "/?\\*|<>")
    return out.replace('"', "'").replace(":", "-")


class SearchError(Exception):
    """YouTube didn't answer a recovery search. Says nothing about the song."""


class DiskFullError(Exception):
    """There is no room for what a search found, nor for the next one."""


class SpotifyDownloader(BaseDownloader):
    """Spotify through spotdl, which is also the source of each playlist's track list.

    spotdl reads Spotify without the developer API by default, so no Spotify
    app credentials (and no Premium on the account that owns them) are needed.
    The track list comes from a handshake with spotdl_runner.py in the same
    run: spotdl lists the songs, the app answers with the ones it already has,
    and spotdl downloads only the rest.
    """

    def __init__(self, output_dir: Path, logger: logging.Logger,
                 client_id: str = "", client_secret: str = "", *, threads: int | None = None,
                 cancel: threading.Event | None = None, audio: Audio | None = None,
                 matcher: YouTubeMatcher | None = None):
        super().__init__(output_dir, logger, cancel, audio, matcher)
        self.client_id = client_id
        self.client_secret = client_secret
        self.threads = threads or lane("spotify").threads

    # ── Running spotdl ───────────────────────────────────────────────

    def download(self, link: str,
                 on_progress: Callable[[str, dict[str, Any]], None] | None = None,
                 on_songs: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None,
                 query: Path | None = None) -> tuple[int, Path]:
        """Run spotdl for one link, or for the songs in `query` (src/liked.py).

        With `on_songs`, spotdl runs through spotdl_runner.py: it hands over the
        playlist's songs, and `on_songs` returns which to skip. Those that
        are downloaded overwrite any existing file — old copies have already
        been set aside, so nothing is lost if a download fails.
        """
        errors_file = self.errors_dir / f"errors-spotdl-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.txt"
        spotdl = spotdl_command()
        if not spotdl:
            self.logger.error("❌ spotdl not found. It runs from its own virtualenv: "
                              "`python -m venv .venv-spotdl` then "
                              "`.venv-spotdl\\Scripts\\pip install spotdl`, or set SPOTDL_BIN.")
            if on_progress:
                on_progress("error", {"message": "spotdl not installed"})
            return 1, errors_file

        python = spotdl_python() if on_songs else None
        # -I: run isolated. Otherwise Python puts this folder first on the
        # import path, and spotdl's own `import soundcloud` finds our
        # soundcloud.py instead of its library — it died on startup that way.
        # -X utf8: -I also ignores PYTHONIOENCODING, so on Windows the song
        # list came through in cp1252 and was read as UTF-8 — "Inéz" was
        # recorded as "In�z", which tagging would then have written into the file.
        head = [python, "-I", "-X", "utf8", str(SPOTDL_RUNNER)] if python else [spotdl]
        args = ["--save-errors", str(errors_file)]
        # Not as --client-id and --client-secret: any program on this computer can
        # read another's command line (#111). The runner hands them to spotdl.
        own_app = {"MULTIMP3_CLIENT_ID": self.client_id, "MULTIMP3_CLIENT_SECRET": self.client_secret} \
            if self.client_id and self.client_secret else {}
        args += [
            "--output", OUTPUT_TEMPLATES[link_kind(link)],
            *self.audio.spotdl_args,
            # Rich's TUI wraps long lines inside a bordered box, which split
            # `Downloaded "Some Title"` across two lines and broke progress
            # parsing entirely. --simple-tui emits plain, unwrapped lines.
            "--simple-tui",
            "--lyrics",         # none: its sites are dead and take 5 s a song (src/lyrics.py)
            "--log-level", "INFO",
            "--threads", str(max(1, self.threads)),
            "--overwrite", "force" if python else "skip",
            # spotdl drives its own bundled yt-dlp, which needs a JS runtime for
            # YouTube's challenge — without it every track fails with HTTP 403.
            # (deno's directory is put on PATH by _download.)
            "--yt-dlp-args", "--js-runtimes deno",
            "download", str(query or link),
        ]
        if on_songs and not python:
            self.logger.warning("⚠️ spotdl isn't in a virtualenv of its own, so this run can't keep "
                                "a per-track record (set SPOTDL_PYTHON to its interpreter)."
                                + (" CLIENTID and CLIENTSECRET aren't used either." if own_app else ""))
        # The linked account only once YouTube has refused a guest in this run (#367)
        cookies = self.matcher.account.cookies()
        with _signed_in(cookies) as session:
            code, errors_file = self._download("SpotDL", link, head + session + args, _errors_file=errors_file,
                                               on_progress=on_progress, on_songs=on_songs if python else None,
                                               env=own_app if python else None)
        if code == REFUSED and self.matcher.turned_away("YouTube refuses spotdl's songs: confirm you're not a bot",
                                                        cookies, REFUSALS):
            code = SIGN_IN
        return code, errors_file

    @staticmethod
    def keeps_a_record() -> bool:
        """False when spotdl is there but runs without the handshake. It may then have
        fetched songs that nobody knows of, and searching would fetch them again."""
        return spotdl_python() is not None or not spotdl_command()

    # ── Track list ───────────────────────────────────────────────────

    @staticmethod
    def tracks_from_songs(songs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
        """spotdl's song list → the record's track entries."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        # Every disc of an album starts at 1 again, which gave two songs the same
        # number. The second disc counts on from where the first one ends (#114).
        ends: dict[int, int] = {}
        for s in songs if kind == "album" else ():
            disc = int(s.get("disc_number") or 1)
            ends[disc] = max(ends.get(disc, 0), int(s.get("track_number") or 0))
        for i, s in enumerate(songs, 1):
            pos = int(s.get("list_position") or i)
            key = key_for(str(s.get("song_id") or s.get("url") or f"pos-{pos}"), seen)
            disc = int(s.get("disc_number") or 1)
            before = sum(end for d, end in ends.items() if d < disc)
            file_index = (before + int(s["track_number"]) if kind == "album" and s.get("track_number")
                          else pos if kind == "playlist" else None)
            out.append({
                "key": key, "index": pos, "num": pos, "id": str(s.get("song_id") or ""),
                "url": s.get("url"), "title": s.get("name") or "",
                "artists": [a for a in (s.get("artists") or []) if a],
                "duration_ms": int(float(s.get("duration") or 0) * 1000),
                "file_index": file_index, "explicit": bool(s.get("explicit")),
                "disc": disc, "isrc": s.get("isrc") or None, "year": s.get("year") or None,
                "cover_url": s.get("cover_url") or None,
            })
        return out

    def folder_for(self, songs: list[dict[str, Any]], kind: str) -> str:
        """The folder spotdl writes this link's files into (an existing one if found)."""
        if not songs:
            return ""
        first = songs[0]
        name = (first.get("name") if kind == "track" else first.get("list_name")) or ""
        folder = self.find_folder(name, self.spotdls_folder(songs))
        return usable_folder(folder, self.output_dir) if folder or name else ""

    @staticmethod
    def spotdls_folder(songs: list[dict[str, Any]]) -> str:
        """What spotdl itself calls this link's folder, as the runner reports it."""
        return str(songs[0].get("folder") or "") if songs else ""

    @staticmethod
    def list_name(songs: list[dict[str, Any]], kind: str, fallback: str) -> str:
        if not songs:
            return fallback
        first = songs[0]
        return str((first.get("name") if kind == "track" else first.get("list_name")) or fallback)

    def find_folder(self, name: str, spotdls: str = "") -> str:
        """spotdl's folder for `name`, preferring one that already exists
        (case-insensitively — Windows doesn't care, and older runs used a
        slightly different sanitiser)."""
        candidates = [spotdls.strip() or spotdl_folder_name(name),
                      spotdl_folder_name(name),
                      _without_forbidden(name).strip(),
                      "".join(c for c in name if c not in '<>:"/\\|?*').strip(),
                      name.strip()]
        folders = self._folders()
        for c in candidates:
            if c and c in folders:
                return c
        # Then ignoring case, then also ignoring trailing spaces and dots: an
        # older run left "Summer better sound like this " (trailing space)
        # while every candidate is stripped, so the playlist got a second
        # folder and downloaded again.
        for key in (str.lower, lambda s: s.rstrip(" .").lower()):
            existing = {key(f): f for f in sorted(folders)}
            for c in candidates:
                if c and key(c) in existing:
                    return existing[key(c)]
        return candidates[0]

    def _folders(self) -> set[str]:
        """The folders in output_dir. os.scandir, not Path.is_dir(): on Windows
        is_dir() is False for a name ending in a space or a dot (Windows trims
        them from the path), but the directory entry still says it's a folder."""
        try:
            with os.scandir(self.output_dir) as it:
                return {e.name for e in it if e.is_dir()}
        except OSError:
            return set()

    @staticmethod
    def _name_key(track: dict[str, Any]) -> str:
        return plain_name(f"{track.get('title', '')} - {', '.join(track.get('artists') or [])}")

    def match_files(self, folder: str, tracks: list[dict[str, Any]]) -> dict[str, Path]:
        """Which file on disk belongs to which track: by the number in the
        filename (when the name fits the title) where there is one, by
        "title - artists" where there isn't."""
        if not folder:
            return {}
        directory = self.output_dir / folder
        if any(t.get("file_index") is not None for t in tracks):
            return tidy.match_files(directory, tracks, number_key="file_index")
        by_name: dict[str, Path] = {}
        try:
            for p in directory.iterdir():
                if is_song(p) and p.is_file():
                    by_name.setdefault(plain_name(_LEADING_NUMBER.sub("", p.stem)), p)
        except OSError:
            return {}
        # An empty key is a name with no letter in it. This kept only a to z once, and
        # every Korean or Russian song on an artist's page took the same file (#91).
        # A song somebody renamed (#295) by either of its names
        both = [*tracks, *({**t, "title": t["my_title"]} for t in tracks if t.get("my_title"))]
        found = {t["key"]: by_name[k] for t in both if (k := self._name_key(t)) and k in by_name}
        # Tidied files are named after the song alone ("Song.mp3", plan_for):
        # match those by title, where exactly one track has that title.
        titles: dict[str, list[str]] = {}
        for t in both:
            titles.setdefault(plain_name(str(t.get("title") or "")), []).append(t["key"])
        taken = set(found.values())
        for k, keys in titles.items():
            hit = by_name.get(k)
            if k and len(keys) == 1 and keys[0] not in found and hit is not None and hit not in taken:
                found[keys[0]] = hit
                taken.add(hit)
        return found

    # ── Progress record ──────────────────────────────────────────────

    def prepare_state(self, store: StateStore, link: str, name: str, folder: str,
                      tracks: list[dict[str, Any]]) -> PlaylistState:
        """Sync the playlist's record with spotdl's track list and the disk."""
        st = store.open("spotify", link)
        first_sight = st.is_new
        st.update_meta(name=name, folder=folder, url=link)
        st.sync_tracks(tracks)
        for t in tracks:                    # the file can be called after what somebody typed (#295)
            if mine := (st.track(t["key"]) or {}).get("my_title"):
                t["my_title"] = mine
        if first_sight:
            # Seen for the first time: whatever an earlier version already
            # downloaded counts as done, so nothing gets fetched again.
            for key, path in self.match_files(folder, tracks).items():
                st.mark(key, DONE, file=path, save=False)
        st.heal()
        st.save()
        return st

    @staticmethod
    def to_skip(st: PlaylistState, tracks: list[dict[str, Any]], stuck: Collection[str] = ()) -> list[int]:
        """The songs spotdl shouldn't touch, as places in the list it sent (which
        `tracks` follows one for one): done, gone from YouTube, or with an old copy
        that is `stuck` in its place (set_aside_stale)."""
        return [i for i, t in enumerate(tracks)
                if (st.track(t["key"]) or {}).get("status") in SETTLED or t["key"] in stuck]

    # ── Old copies of tracks being re-downloaded ─────────────────────

    def _set_aside_dir(self, st: PlaylistState) -> Path:
        return set_aside(self.output_dir, st.key)

    def set_aside_stale(self, st: PlaylistState, folder: str,
                        tracks: list[dict[str, Any]]) -> tuple[int, set[str]]:
        """Move old copies of tracks about to be re-downloaded out of the way.

        spotdl's ffmpeg writes straight over an existing file, and deletes the
        output if conversion fails — so a reset playlist whose re-download was
        cancelled or failed could lose the copy it had. Moving the old files
        aside (an instant rename on the same disk) and moving back whatever
        didn't get a complete replacement keeps them safe.

        Returns how many were moved, and the tracks whose old copy wouldn't move:
        Windows holds on to a file that CopyTrans or a player has open. spotdl
        must leave those alone, or it writes over the only copy (#89).
        """
        self.restore_stale(st, folder, tracks)   # anything a crashed run left aside
        aside = self._set_aside_dir(st)
        files = self.match_files(folder, tracks)
        manifest: dict[str, str] = {}
        stuck: set[str] = set()
        for t in st.ordered():
            if t.get("status") in SETTLED:
                continue
            src = files.get(t["key"])
            if src is None:
                continue
            try:
                aside.mkdir(parents=True, exist_ok=True)
                src.replace(aside / src.name)
                manifest[src.name] = t["key"]
            except OSError as e:
                stuck.add(t["key"])
                self.logger.warning(f"⚠️ {src.name} can't be moved, so it isn't downloaded again this time. "
                                    f"Is it open in another program? ({e})")
        if manifest:
            (aside / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return len(manifest), stuck

    def listing(self, folder: str) -> dict[str, tuple[int, int]]:
        """The files in a playlist's folder, each with its time and size, as the folder tells them."""
        found = {}
        with suppress(OSError), os.scandir(self.output_dir / folder) as entries:
            for entry in entries:
                stat = entry.stat()
                found[entry.name] = (stat.st_mtime_ns, stat.st_size)
        return found

    def restore_stale(self, st: PlaylistState, folder: str,
                      tracks: list[dict[str, Any]] | None = None) -> int:
        """Put set-aside copies back wherever no new file took their place."""
        aside = self._set_aside_dir(st)
        if not aside.is_dir():
            return 0
        try:
            manifest = json.loads((aside / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        current = self.match_files(folder, tracks) if tracks else {}
        lengths = {t["key"]: int(t.get("duration_ms") or 0) for t in tracks or []}
        dest = self.output_dir / folder
        restored = 0
        for old in list(aside.iterdir()):
            if old.name == "manifest.json":
                continue
            key = manifest.get(old.name, "")
            new = current.get(key) or dest / old.name
            if new.exists():
                if not self._cut_off(new, old, st.track(key), lengths.get(key, 0)):
                    old.unlink(missing_ok=True)      # a fresh download took its place
                    continue
                self.logger.warning(f"⚠️ {new.name} was cut off mid-write — putting the old copy back")
                new.unlink(missing_ok=True)
            try:
                dest.mkdir(parents=True, exist_ok=True)
                old.replace(dest / old.name)
                restored += 1
            except OSError as e:
                self.logger.warning(f"Couldn't restore {old.name}: {e}")
        (aside / "manifest.json").unlink(missing_ok=True)
        try:
            aside.rmdir()
        except OSError:
            pass
        return restored

    def _cut_off(self, new: Path, old: Path, track: dict[str, Any] | None, duration_ms: int) -> bool:
        """True if `new` is what a crash left of a download, and `old` is better.

        When the app itself dies while spotdl converts, no reconcile ever looks
        at the half-written file. The next run took it for the replacement and
        deleted the only good copy. A song the record has as done was checked.
        """
        if track is not None and track.get("status") == DONE:
            return False
        return self._looks_truncated(new, duration_ms) and not self._looks_truncated(old, duration_ms)

    @staticmethod
    def _looks_truncated(path: Path, duration_ms: int) -> bool:
        """True for a file cut off mid-write (spotdl killed during conversion)."""
        if not duration_ms:
            return False
        from mutagen.mp3 import MP3
        from mutagen.mp4 import MP4
        kind: Any = MP4 if path.suffix.lower() == ".m4a" else MP3
        for last_try in (False, True):
            try:
                with path.open("rb") as f:
                    length = float(kind(f).info.length)
                break
            except OSError:
                # A virus scanner has a brand new file open for a moment. That says
                # nothing about the song, and what is called cut off gets deleted (#104).
                if last_try:
                    return False
                time.sleep(0.5)
            except Exception:
                return True     # unreadable — not something to call done
        # Generous: YouTube uploads often differ from Spotify by seconds.
        return length < 0.85 * duration_ms / 1000 - 3

    def reconcile(self, st: PlaylistState, folder: str, tracks: list[dict[str, Any]],
                  run_started: float, errors_file: Path | None, completed: bool,
                  check_truncation: bool = False, stuck: Collection[str] = (),
                  written_since: float = 0, matches: dict[str, dict[str, Any]] | None = None,
                  reasons: dict[str, str] | None = None,
                  before: dict[str, tuple[int, int]] | None = None) -> None:
        """Record what this run actually produced.

        The files on disk are the truth: a file written during this run means
        done; anything older is a stale copy from before a reset. With
        `check_truncation` (spotdl didn't exit cleanly) a fresh file much
        shorter than the song is one it was killed in the middle of writing,
        so it's removed and the track stays to do. `written_since` leaves out
        the files that were finished before spotdl was killed: a radio edit is
        also shorter than Spotify's song, and Stop deleted those too (#104).
        `matches`: by track, what a YouTube search found where spotdl's own pick failed.
        `reasons`: by track, why there is no file, where spotdl had no part in it.
        `before`: listing() from before the download. What differs from it is new, whatever
        the clock says: set back an hour during a run, or on a network drive that is ten
        minutes behind, every song it fetched counted as an old one and was fetched again (#307).
        """
        files = self.match_files(folder, tracks)
        now = self.listing(folder) if before is not None else {}
        errors = read_errors(errors_file)
        for t in st.ordered():
            if t.get("status") in SETTLED:
                continue
            if t["key"] in stuck:
                st.mark(t["key"], FAILED, save=False, error="The file it has now couldn't be moved out of the "
                        "way (open in another program?), so it was left as it is. The next run tries again.")
                continue
            path = files.get(t["key"])
            written = 0.0
            if path is not None:
                with suppress(OSError):
                    written = path.stat().st_mtime
            fresh = written >= run_started - 5
            if before is not None:
                fresh = path is not None and path.name in now and now[path.name] != before.get(path.name)
            # A song our own search found was moved into place whole, so it can't be cut off
            if fresh and path is not None and check_truncation and written >= written_since \
                    and t["key"] not in (matches or {}) \
                    and self._looks_truncated(path, int(t.get("duration_ms") or 0)):
                self.logger.warning(f"⚠️ {path.name} was cut off mid-write — removing it")
                path.unlink(missing_ok=True)
                fresh = False
            if fresh:
                found: dict[str, Any] = {"match": matches[t["key"]]} if matches and t["key"] in matches else {}
                if path is not None and st.combined:
                    # The old copy is in the combination's folder, where set_aside_stale didn't look
                    replace_superseded(st, t["key"], path)
                st.mark(t["key"], DONE, file=path, save=False, **found)
            elif reasons and t["key"] in reasons:
                st.mark(t["key"], FAILED, error=reasons[t["key"]], save=False)
            elif t.get("id") in errors:
                st.mark(t["key"], FAILED, error=errors[t["id"]] or "spotdl couldn't download this track",
                        save=False)
            elif completed:
                st.mark(t["key"], FAILED, error="Not downloaded", save=False)
            else:
                st.mark(t["key"], PENDING, save=False)   # cancelled before reaching it
        st.save()

    # ── Recovery ─────────────────────────────────────────────────────

    # Characters Windows forbids in filenames; spotdl strips these too, so
    # matching its behaviour keeps recovered files alongside the rest.
    _BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

    def search_and_download(self, title: str, artists: list[str],
                            playlist_dir: str, position: int | None = None,
                            padding: int = 2,
                            duration: float | None = None, explicit: bool = False,
                            on_log: Callable[[str], None] | None = None,
                            exclude: set[str] | None = None,
                            on_close: Callable[[Scored | None], None] | None = None) -> tuple[Scored | None, str]:
        """Last-resort recovery for a single track.

        spotdl picks a YouTube match itself and gives up if that one URL fails,
        so a track can be unavailable purely because of the candidate it chose.
        Searching YouTube directly often finds a working alternative. This used
        to download the first result of `ytsearch1:` on trust; now ten results
        are scored against the song (src/match.py) and only a close one is used.

        Returns (the match that was downloaded, "") or (None, why not). Raises
        SearchError if YouTube couldn't be asked. `exclude`: videos somebody said aren't
        it; `on_close` gets the closest one when none is sure (src/to_check.py).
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
            found, closest = self.matcher.find(want, exclude=exclude)
        except DownloadCancelled:
            return None, "the run was stopped"
        except Exception as e:
            why = classify(e).message[:150]
            say(f"❌ YouTube search failed for {query}: {why}", warn=True)
            raise SearchError(f"the YouTube search failed ({why})") from e
        if found is None:
            if on_close:
                on_close(closest)
            why = (f"no sure match on YouTube (closest: {closest.describe()})" if closest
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
            if disk_is_full(e):
                raise DiskFullError(str(e)[:150]) from e
            why = classify(e).message[:150]
            say(f"❌ The YouTube match for {query} didn't download: {why}", warn=True)
            return None, f"the YouTube match didn't download ({why})"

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
