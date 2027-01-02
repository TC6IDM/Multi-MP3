"""The yt-dlp engine's queue, record-keeping and failure handling, offline.

yt-dlp itself is replaced by a fake that writes files, so these tests cover
what the engine decides — what to skip, what to retry, what to record — not
whether SoundCloud is up.
"""

import io
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from yt_dlp.networking.common import Response
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadCancelled, DownloadError, ExtractorError

from src import state
from src.downloaders import ytdlp_engine
from src.downloaders.ytdlp_engine import EngineProfile, YtDlpEngine, classify
from src.models import CODE_CANCELLED, CODE_FAILED, CODE_GONE, CODE_OK, CODE_PARTIAL
from src.ratelimit import AdaptiveRateLimiter
from src.state import DONE, FAILED, IGNORED, PENDING, UNAVAILABLE, StateStore, playlist_key
from src.tui import DownloadProgress

LINK = "https://soundcloud.com/someone/sets/test-set"


# ── classify() ────────────────────────────────────────────────────────

def http_error(status: int, url: str = "https://api-v2.soundcloud.com/tracks/1",
               headers: dict | None = None) -> DownloadError:
    """Shaped like the real thing: DownloadError → ExtractorError → HTTPError."""
    resp = Response(io.BytesIO(b""), url, headers or {}, status=status)
    cause = HTTPError(resp)
    ee = ExtractorError(f"Unable to download JSON metadata: HTTP Error {status}", cause=cause)
    return DownloadError(f"ERROR: [soundcloud] 1: {ee}", exc_info=(type(ee), ee, None))


@pytest.mark.parametrize("exc, kind", [
    (http_error(429), "rate_limited"),
    (http_error(403), "forbidden"),
    (http_error(401), "forbidden"),
    (http_error(404), "unavailable"),
    (DownloadError("ERROR: [youtube] x: Sign in to confirm you’re not a bot"), "rate_limited"),
    (DownloadError("ERROR: [youtube] x: Video unavailable. This video is private"), "unavailable"),
    (DownloadError("ERROR: [youtube] x: Requested format is not available"), "error"),
    (DownloadError("ERROR: [youtube] x: This video is not available yet. Release date: tomorrow"), "later"),
    (DownloadError("ERROR: [youtube] x: Premieres in 3 days"), "later"),
    (DownloadError("ERROR: [youtube] x: This live event will begin in 2 hours"), "later"),
    (DownloadError("ERROR: [youtube] x: This video is not available"), "unavailable"),
    (DownloadError("ERROR: [youtube] x: This live stream recording is not available"), "error"),
    (DownloadError("ERROR: Postprocessing: ffmpeg exited with code 1"), "error"),
    (DownloadCancelled("Cancelled"), "cancelled"),
])
def test_classify(exc, kind):
    assert classify(exc).kind == kind


def test_a_reason_is_for_people():
    # As a terminal's yt-dlp says it, colours and advice included (#366)
    said = classify(DownloadError("\x1b[0;31mERROR:\x1b[0m [youtube] x: Sign in to confirm you’re not a bot. "
                                  "Use --cookies-from-browser or --cookies for the authentication.")).message
    assert said == "YouTube refuses this connection for now: it asks to confirm that you’re not a bot"
    assert classify(DownloadError("\x1b[0;31mERROR:\x1b[0m \x1b[1mboom\x1b[0m")).message == "boom"


def test_classify_reads_retry_after():
    f = classify(http_error(429, headers={"Retry-After": "42"}))
    assert f.kind == "rate_limited" and f.retry_after == 42


# ── Engine flow with a fake yt-dlp ────────────────────────────────────

class FakeYdl:
    """Stands in for a worker's YoutubeDL: 'downloads' by writing a file."""

    def __init__(self, root: Path, behaviour: dict[str, list[Any]]) -> None:
        self.root = root
        self.behaviour = behaviour      # track id → queue of exceptions to raise first
        self.calls: list[str] = []
        self.lock = threading.Lock()

    def process_ie_result(self, entry, download=True, extra_info=None):
        tid = entry["id"]
        with self.lock:
            self.calls.append(tid)
            pending = self.behaviour.get(tid) or []
            exc = pending.pop(0) if pending else None
        if exc is not None:
            raise exc
        folder = self.root / extra_info["playlist"]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{extra_info['playlist_index']:04d} U - {entry['title']}.mp3"
        path.write_bytes(b"mp3")
        return {"title": entry["title"], "requested_downloads": [{"filepath": str(path)}]}


def playlist_info(n: int) -> dict:
    return {
        "_type": "playlist", "id": "p1", "title": "Test Set", "uploader": "someone",
        "webpage_url": LINK, "extractor": "soundcloud:set", "extractor_key": "SoundcloudSet",
        "entries": [{"_type": "url", "url": f"https://api-v2.soundcloud.com/tracks/{i}",
                     "id": str(i), "title": f"T{i}"} for i in range(1, n + 1)],
    }


def make_engine(tmp_path, fake, n=5, cancel=None, workers=2):
    limiter = AdaptiveRateLimiter("soundcloud", rate=6000, min_rate=1, max_rate=6000,
                                  burst=100, cooldowns=(0.05,))
    profile = EngineProfile(provider="soundcloud", ydl_args=[],
                            outtmpl="%(playlist)s/%(playlist_index)04d %(title)s.%(ext)s",
                            workers=workers, limiter=limiter, max_attempts=2, retry_waits=(),
                            forbidden_is_rate_limit=True, legacy_archive=True)
    store = StateStore(tmp_path)
    engine = YtDlpEngine(profile, tmp_path, _quiet_logger(), store, DownloadProgress(enabled=False),
                         cancel or threading.Event())
    engine._resolve = lambda pl: (playlist_info(n), "Test Set")  # type: ignore[method-assign]
    engine._ydl = lambda cookies="": fake                                    # type: ignore[method-assign]
    fake.root = engine.staging     # like the real one: workers download into staging
    return engine, store


def _quiet_logger():
    import logging
    log = logging.getLogger("test-engine")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def test_downloads_everything_and_records_it(tmp_path):
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake)
    [result] = engine.run([LINK])
    assert result.code == CODE_OK
    s = store.open("soundcloud", LINK).summary()
    assert (s["done"], s["total"]) == (5, 5)
    assert len(store.open("soundcloud", LINK).new_songs()) == 5
    assert (tmp_path / "Test Set" / "(0003) T3.mp3").is_file()


@pytest.mark.parametrize("fails, done", [([], 3), ([RuntimeError("broken")] * 2, 2)])
def test_a_playlist_that_comes_back_empty_changes_nothing_and_says_so(tmp_path, caplog, fails, done):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"2": fails}), n=3)
    engine.run([LINK])
    before = store.open("soundcloud", LINK).ordered()

    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake, n=0)
    engine.logger = logging.getLogger("test-engine-empty")
    [result] = engine.run([LINK])
    assert result.code == CODE_FAILED and fake.calls == []
    assert "sent an empty playlist" in caplog.text and "couldn't prepare" not in caplog.text
    assert store.open("soundcloud", LINK).ordered() == before
    assert len(list((tmp_path / "Test Set").glob("*.mp3"))) == done


# ── Reading a playlist: the real _resolve, on what yt-dlp would answer ──

def real_resolve(monkeypatch, engine, answers):
    """yt-dlp's own class reads the link, and names the folder; only the network is made up."""
    del engine._resolve                         # make_engine's stand-in
    waits, asked = [], []

    def extract(self, link, download=True):
        asked.append((link, download))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(ytdlp_engine.yt_dlp.YoutubeDL, "extract_info", extract)
    real_wait = engine._stop.wait
    monkeypatch.setattr(engine._stop, "wait",
                        lambda seconds: waits.append(seconds) if seconds >= 5 else real_wait(seconds), raising=False)
    return waits, asked


@pytest.mark.parametrize("name, folder", [
    ("Test Set", "Test Set"),
    ("AC/DC: live?", "AC⧸DC： live？"),             # yt-dlp's own spelling: any other one starts a new folder
    ("Phonk 🔥", "Phonk 🔥"),
])
def test_the_folder_is_the_one_yt_dlp_names(tmp_path, monkeypatch, name, folder):
    class Ydl(FakeYdl):
        def process_ie_result(self, entry, download=True, extra_info=None):
            assert extra_info["playlist"] == name
            return super().process_ie_result(entry, download, {**extra_info, "playlist": "any"})

    engine, store = make_engine(tmp_path, Ydl(tmp_path, {}), n=0)
    _, asked = real_resolve(monkeypatch, engine, [{**playlist_info(2), "title": name}])
    [result] = engine.run([LINK])
    assert result.code == CODE_OK and asked == [(LINK, False)]
    assert store.open("soundcloud", LINK).folder == folder
    assert sorted(p.name for p in (tmp_path / folder).iterdir()) == ["(0001) T1.mp3", "(0002) T2.mp3"]


def test_a_link_to_one_song_is_a_playlist_of_one(tmp_path, monkeypatch):
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake, n=0)
    link = "https://soundcloud.com/someone/one-song"
    real_resolve(monkeypatch, engine, [{"id": "77", "title": "One Song", "uploader": "someone",
                                        "webpage_url": link, "extractor": "soundcloud", "extractor_key": "Soundcloud"}])
    [result] = engine.run([link])
    assert result.code == CODE_OK and fake.calls == ["77"]
    assert store.open("soundcloud", link).summary()["total"] == 1
    assert [p.name for p in tmp_path.rglob("*.mp3")] == ["(0001) One Song.mp3"]


def test_a_playlist_is_asked_for_again_after_a_hiccup_or_a_rate_limit(tmp_path, monkeypatch):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=0)
    waits, asked = real_resolve(monkeypatch, engine, [http_error(429), RuntimeError("cut off"), playlist_info(1)])
    [result] = engine.run([LINK])
    assert result.code == CODE_OK and len(asked) == 3
    assert waits == [5]                         # after the hiccup; the rate limit is the limiter's to wait out


@pytest.mark.parametrize("answers, tries, code", [
    ([http_error(404)], 1, CODE_GONE),          # or private: asking again changes nothing (tests/test_gone.py)
    ([RuntimeError("cut off")] * 2, 2, CODE_FAILED),
    ([None, None], 2, CODE_FAILED),
])
def test_a_playlist_that_cant_be_read_fails_and_touches_nothing(tmp_path, monkeypatch, answers, tries, code):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=2)
    engine.run([LINK])
    before = store.open("soundcloud", LINK).ordered()
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=0)
    _, asked = real_resolve(monkeypatch, engine, list(answers))
    [result] = engine.run([LINK])
    assert result.code == code and len(asked) == tries
    assert store.open("soundcloud", LINK).ordered() == before
    assert len(list((tmp_path / "Test Set").glob("*.mp3"))) == 2


def test_a_playlist_that_crashes_at_the_end_is_still_reported(tmp_path, monkeypatch):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    ended = []
    monkeypatch.setattr(engine.progress, "link_complete", lambda *args: ended.append(args))

    def broken(pl):
        raise OSError("disk full")

    monkeypatch.setattr(engine, "_write_metadata", broken)
    [result] = engine.run([LINK])
    assert result.code == CODE_FAILED and ended == [("soundcloud", LINK, "Test Set", CODE_FAILED)]


@pytest.mark.parametrize("when", ["at the start", "after two songs"])
def test_a_full_disk_stops_the_lane_and_says_why(tmp_path, monkeypatch, caplog, when):
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake, n=6, workers=2)
    engine.logger = logging.getLogger("test-engine-full")
    full = threading.Event()
    write = state.write_safely

    def write_safely(path, data):
        if full.is_set() or when == "at the start":
            raise OSError(28, "No space left on device")
        write(path, data)
        if b'"done"' in data and data.count(b'"done"') >= 2:
            full.set()

    monkeypatch.setattr(state, "write_safely", write_safely)
    [result] = engine.run([LINK])
    assert result.code == CODE_FAILED               # its end couldn't be saved either
    assert caplog.text.count("SoundCloud stops here") == 1 and "No space left" in caplog.text
    assert len(fake.calls) == len(set(fake.calls)) < 6      # and no song twice
    if when == "after two songs":
        monkeypatch.setattr(state, "write_safely", write)
        again = FakeYdl(tmp_path, {})
        engine, store = make_engine(tmp_path, again, n=6)
        [result] = engine.run([LINK])
        assert result.code == CODE_OK and store.open("soundcloud", LINK).summary()["done"] == 6


def test_songs_after_an_unreadable_entry_keep_their_numbers(tmp_path):
    # yt-dlp leaves None for an entry it couldn't read, and names the numbers
    # itself only when they aren't simply 1, 2, 3…
    for i, given in enumerate((None, [1, 2, 3, 7])):
        engine, store = make_engine(tmp_path / str(i), FakeYdl(tmp_path, {}))
        info = playlist_info(4)
        info["entries"][1] = None
        if given:
            info["requested_entries"] = given
        engine._resolve = lambda pl, info=info: (info, "Test Set")  # type: ignore[method-assign]
        engine.run([LINK])
        assert [(t["index"], t["title"]) for t in store.open("soundcloud", LINK).ordered()] == [
            (1, "T1"), (3, "T3"), (7 if given else 4, "T4")]


def test_one_playlist_under_two_links_is_downloaded_once(tmp_path):
    fake = FakeYdl(tmp_path, {})
    engine, _ = make_engine(tmp_path, fake, n=4, workers=1)
    results = engine.run([LINK, LINK + "?si=abc", LINK])
    assert [r.link for r in results] == [LINK]
    assert sorted(fake.calls) == ["1", "2", "3", "4"]


def _seen(name, width):
    return {"url": f"https://i.ytimg.com/{name}", "width": width}


def test_the_record_keeps_where_youtube_has_a_videos_picture(tmp_path):
    st = StateStore(tmp_path).open("youtube", "https://www.youtube.com/playlist?list=PL1")

    def read(*thumbnails, **more):
        video = {"id": "v1", "title": "T", "thumbnails": thumbnails, **more}
        st.sync_tracks(YtDlpEngine._read_tracks({"entries": [video]}, st))
        return st.track("v1").get("cover_url")
    assert read(_seen("img/no_thumbnail.jpg", 120)) is None
    biggest = _seen("vi/v1/hq720.jpg?sqp=a", 720)
    assert read(_seen("vi/v1/hqdefault.jpg", 336), biggest, _seen("vi_webp/v1/max.webp", 1920),
                {"url": "https://i.ytimg.com/vi/v1/a-guess.jpg"}) == biggest["url"]
    # Gone since: what it had still counts
    assert read(_seen("img/no_thumbnail.jpg", 120), title="[Deleted video]") == biggest["url"]


def test_soundclouds_covers_come_with_its_titles_only(tmp_path):
    st = StateStore(tmp_path).open("soundcloud", LINK)
    [t] = YtDlpEngine._read_tracks({"entries": [{"id": "1", "title": "T", "thumbnails": [
        {"url": "https://i1.sndcdn.com/avatars-x-t500x500.jpg", "width": 500}]}]}, st)
    assert t["cover_url"] is None


def test_a_slow_cover_doesnt_hold_up_the_songs(tmp_path, monkeypatch):
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake)
    engine._resolve = lambda pl: ({**playlist_info(5), "thumbnails": [  # type: ignore[method-assign]
        {"url": "https://x/small.jpg"}, {"url": "https://x/big.jpg"}]}, "Test Set")
    done_meanwhile = []

    def slow_cover(st, url, logger, cancel):
        deadline = time.monotonic() + 5
        while store.open("soundcloud", LINK).summary()["done"] < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        done_meanwhile.append((st.folder, url, store.open("soundcloud", LINK).summary()["done"]))

    monkeypatch.setattr(ytdlp_engine, "save_cover", slow_cover)
    engine.run([LINK])
    assert done_meanwhile == [("Test Set", "https://x/big.jpg", 5)]


def test_rate_limited_track_is_retried_not_failed(tmp_path):
    fake = FakeYdl(tmp_path, {"3": [http_error(429)]})
    engine, store = make_engine(tmp_path, fake)
    [result] = engine.run([LINK])
    assert result.code == CODE_OK
    assert fake.calls.count("3") == 2
    assert engine.p.limiter.consecutive_hits == 1


def test_unavailable_is_recorded_and_not_retried(tmp_path):
    fake = FakeYdl(tmp_path, {"5": [http_error(404)]})
    engine, store = make_engine(tmp_path, fake)
    [result] = engine.run([LINK])
    assert result.code == CODE_OK          # nothing left a re-run could fetch
    assert fake.calls.count("5") == 1
    assert store.open("soundcloud", LINK).track("5")["status"] == UNAVAILABLE


def test_an_ignored_song_is_left_alone_and_ends_the_failing(tmp_path):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"5": [http_error(404)]}))
    engine.run([LINK])
    st = store.open("soundcloud", LINK)
    st.mark("5", IGNORED)
    with st._lock:                          # long enough ago for an unavailable one to be asked for again
        st.data["tracks"]["5"]["updated_at"] = 1
    st.save()
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake)
    [result] = engine.run([LINK])
    s = store.open("soundcloud", LINK).summary()
    assert result.code == CODE_OK and "5" not in fake.calls
    assert s["ignored"] == 1 and s["total"] == s["done"] == 4


def test_persistent_error_is_recorded_failed_after_max_attempts(tmp_path):
    boom = DownloadError("ERROR: ffmpeg exploded")
    fake = FakeYdl(tmp_path, {"2": [boom, boom, boom]})
    engine, store = make_engine(tmp_path, fake)
    [result] = engine.run([LINK])
    assert result.code == CODE_PARTIAL
    assert fake.calls.count("2") == 2       # max_attempts
    t = store.open("soundcloud", LINK).track("2")
    assert t["status"] == "failed" and "ffmpeg" in t["error"]


def test_second_run_only_fetches_what_is_left(tmp_path):
    boom = DownloadError("ERROR: ffmpeg exploded")
    first = FakeYdl(tmp_path, {"2": [boom, boom]})
    engine, _ = make_engine(tmp_path, first)
    engine.run([LINK])

    second = FakeYdl(tmp_path, {})
    engine2, store2 = make_engine(tmp_path, second)
    [result] = engine2.run([LINK])
    assert second.calls == ["2"]            # done tracks cost nothing
    assert result.code == CODE_OK
    assert store2.open("soundcloud", LINK).summary()["done"] == 5
    assert [t["title"] for t in store2.open("soundcloud", LINK).new_songs()] == ["T2"]


def test_a_playlist_with_a_name_already_taken_downloads_into_its_own_folder(tmp_path):
    other = StateStore(tmp_path).open("youtube", "https://www.youtube.com/playlist?list=OTHER")
    taken = tmp_path / "Test Set" / "(0001) Theirs.mp3"
    taken.parent.mkdir()
    taken.write_bytes(b"theirs")
    other.update_meta(name="Test Set", folder="Test Set")
    other.sync_tracks([{"key": "x", "id": "x", "index": 1, "title": "Theirs"}])
    other.mark("x", DONE, file=taken)

    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake, n=3)
    info = playlist_info(3)
    info["entries"][1]["title"] = ""      # no name planned: must not land where yt-dlp would put it
    engine._resolve = lambda pl: (info, "Test Set")  # type: ignore[method-assign]
    [result] = engine.run([LINK])
    assert result.code == CODE_OK
    assert [p.name for p in taken.parent.iterdir()] == [taken.name] and taken.read_bytes() == b"theirs"
    assert len(list((tmp_path / "Test Set (2)").glob("*.mp3"))) == 3
    assert store.open("soundcloud", LINK).folder == "Test Set (2)"


def test_deleted_file_is_fetched_again(tmp_path):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])
    (tmp_path / "Test Set" / "(0004) T4.mp3").unlink()

    again = FakeYdl(tmp_path, {})
    engine2, _ = make_engine(tmp_path, again)
    engine2.run([LINK])
    assert again.calls == ["4"]


def test_reset_redownloads_everything(tmp_path):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])
    StateStore(tmp_path).reset()

    again = FakeYdl(tmp_path, {})
    engine2, _ = make_engine(tmp_path, again)
    engine2.run([LINK])
    assert sorted(again.calls) == ["1", "2", "3", "4", "5"]


def test_reset_keeps_old_file_when_redownload_is_cancelled(tmp_path):
    # Regression: yt-dlp told to overwrite deletes the old file before it
    # starts, so a cancelled re-download after a reset used to lose it.
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])
    old = tmp_path / "Test Set" / "(0002) T2.mp3"
    old.write_bytes(b"the original")
    StateStore(tmp_path).reset()

    cancel = threading.Event()

    class CancelOnTwo(FakeYdl):
        def process_ie_result(self, entry, download=True, extra_info=None):
            if entry["id"] == "2":
                # Partway through: a partial file exists in staging, then Cancel.
                (self.root / "Test Set").mkdir(parents=True, exist_ok=True)
                (self.root / "Test Set" / "0002 U - T2.mp3.part").write_bytes(b"par")
                cancel.set()
                raise DownloadCancelled("Cancelled")
            return super().process_ie_result(entry, download, extra_info)

    engine2, store2 = make_engine(tmp_path, CancelOnTwo(tmp_path, {}), cancel=cancel, workers=1)
    engine2.run([LINK])
    assert old.read_bytes() == b"the original"
    assert store2.open("soundcloud", LINK).track("2")["status"] == PENDING
    assert not engine2.staging.exists()                    # debris cleaned up
    assert not list((tmp_path / "Test Set").glob("*.part"))


def test_successful_redownload_replaces_old_file(tmp_path):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])
    old = tmp_path / "Test Set" / "(0001) T1.mp3"
    old.write_bytes(b"stale")
    StateStore(tmp_path).reset()

    engine2, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine2.run([LINK])
    assert old.read_bytes().endswith(b"mp3")             # tagged, so ID3 comes first


def test_redownload_under_a_new_name_replaces_the_old_copy(tmp_path):
    # Files from before "(0001) Title" naming: after a reset, the fresh copy
    # takes the old one's place rather than sitting next to it.
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])
    st = StateStore(tmp_path).open("soundcloud", LINK)
    new = tmp_path / "Test Set" / "(0001) T1.mp3"
    old = new.with_name("0001 U - T1.mp3")
    new.rename(old)
    st.note("1", file=old)
    st.save()
    StateStore(tmp_path).reset()

    engine2, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine2.run([LINK])
    assert new.is_file() and not old.exists()


@pytest.mark.parametrize("via_youtube", [False, True])
@pytest.mark.parametrize("closed_after", [1, 99])
def test_a_song_whose_old_file_is_open_is_downloaded_once(tmp_path, monkeypatch, via_youtube, closed_after):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])
    old = tmp_path / "Test Set" / "(0002) T2.mp3"
    old.write_bytes(b"the old copy")
    store.reset()

    fake = FakeYdl(tmp_path, {"2": [http_error(404)] * 9 if via_youtube else []})
    engine, store = make_engine(tmp_path, fake, workers=1)
    engine.matcher = matcher = FakeMatcher()
    tries, swap = [], ytdlp_engine.replace_file

    def replace_file(src, dst, *args):
        if dst == old:
            tries.append(dst)
            if len(tries) <= closed_after:
                raise PermissionError("in use by another process")      # open in a player
        swap(src, dst, *args)

    monkeypatch.setattr(ytdlp_engine, "replace_file", replace_file)
    told = []
    monkeypatch.setattr(engine.progress, "track_progress", lambda p, link, event, data: told.append((event, data)))
    [result] = engine.run([LINK])
    assert fake.calls.count("2") == 1 and len(matcher.searched) == via_youtube
    t = store.open("soundcloud", LINK).track("2")
    if closed_after == 1:
        assert result.code == CODE_OK and t["status"] == DONE and t["tagged"]
        assert old.read_bytes() != b"the old copy"
        [done] = [d for e, d in told if e == "track_complete" and d["index"] == 2]
        assert ("match" in done) is via_youtube is ("match" in t)
    else:
        assert t["status"] == "failed" and "Close it in your player" in t["error"]
        assert len(tries) == engine.p.max_attempts and old.read_bytes() == b"the old copy"
        assert engine._failures == []           # no reason to update yt-dlp


def test_track_in_two_playlists_is_downloaded_once_and_retagged(tmp_path):
    from mutagen.id3 import ID3

    from src.dedupe import DoneIndex

    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])

    other = "https://soundcloud.com/someone/sets/second-set"
    second = playlist_info(3)
    second["title"] = "Second Set"
    second["entries"][0].update(id="5", title="T5")     # already have it as #5 of Test Set
    second["entries"][1].update(id="21", title="T21")   # new
    second["entries"][2].update(id="22", title="T22")   # new
    fake = FakeYdl(tmp_path, {})
    engine2, store2 = make_engine(tmp_path, fake)
    engine2.done_index = DoneIndex(StateStore(tmp_path))
    engine2._resolve = lambda pl: (second, "Second Set")      # type: ignore[method-assign]
    [result] = engine2.run([other])
    assert result.code == CODE_OK
    assert sorted(fake.calls) == ["21", "22"]                 # "5" was copied, not fetched
    copied = tmp_path / "Second Set" / "(0001) T5.mp3"
    assert copied.is_file()
    tags = ID3(copied)
    assert str(tags["TRCK"]) == "1" and str(tags["TALB"]) == "Second Set"
    assert str(tags["TSOT"]) == "(0001) T5" and str(tags["TIT2"]) == "T5"
    assert store2.open("soundcloud", other).track("5")["status"] == DONE

    # A reset of the second playlist downloads "5" again instead of copying it
    # back in from Test Set, and the old copy stays until the new one is in.
    StateStore(tmp_path).open("soundcloud", other).reset()
    fake3 = FakeYdl(tmp_path, {})
    engine3, store3 = make_engine(tmp_path, fake3)
    engine3.done_index = DoneIndex(StateStore(tmp_path))
    engine3._resolve = lambda pl: (second, "Second Set")      # type: ignore[method-assign]
    [result] = engine3.run([other])
    assert result.code == CODE_OK
    assert sorted(fake3.calls) == ["21", "22", "5"]
    t5 = store3.open("soundcloud", other).track("5")
    assert t5["status"] == DONE and "refresh" not in t5
    assert copied.is_file()


def test_copy_failure_from_a_damaged_source_downloads_the_track_instead(tmp_path, monkeypatch):
    from mutagen import MutagenError

    from src import dedupe
    from src.dedupe import DoneIndex

    engine, _store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])

    other = "https://soundcloud.com/someone/sets/second-set"
    second = playlist_info(3)
    second["title"] = "Second Set"
    second["entries"][0].update(id="5", title="T5")     # already have it as #5 of Test Set
    second["entries"][1].update(id="21", title="T21")   # new
    second["entries"][2].update(id="22", title="T22")   # new

    def damaged_copy(src, dst, tags=None):
        raise MutagenError("can't sync to MPEG frame")

    monkeypatch.setattr(dedupe, "copy_track", damaged_copy)
    fake = FakeYdl(tmp_path, {})
    engine2, store2 = make_engine(tmp_path, fake)
    index = DoneIndex(StateStore(tmp_path))
    old_source = index.find("soundcloud", "5")
    assert old_source is not None and old_source.parent.name == "Test Set"
    engine2.done_index = index
    engine2._resolve = lambda pl: (second, "Second Set")      # type: ignore[method-assign]
    [result] = engine2.run([other])

    assert result.code == CODE_OK
    assert sorted(fake.calls) == ["21", "22", "5"]            # the bad copy fell back to a download
    assert store2.open("soundcloud", other).track("5")["status"] == DONE
    downloaded = tmp_path / "Second Set" / "(0001) T5.mp3"
    assert downloaded.is_file()
    assert index.find("soundcloud", "5") == downloaded        # the damaged source is no longer trusted


def test_first_sight_imports_legacy_archive_and_existing_files(tmp_path):
    key = playlist_key("soundcloud", LINK)
    (tmp_path / ".archive").mkdir()
    (tmp_path / ".archive" / f"{key}.txt").write_text("soundcloud 1\nsoundcloud 2\n", encoding="utf-8")
    (tmp_path / "Test Set").mkdir()
    (tmp_path / "Test Set" / "0003 old - T3.mp3").write_bytes(b"x")

    fake = FakeYdl(tmp_path, {})
    engine, _ = make_engine(tmp_path, fake)
    engine.run([LINK])
    assert sorted(fake.calls) == ["4", "5"]
    assert (tmp_path / "Test Set" / "(0003) T3.mp3").read_bytes() == b"x"   # renamed, kept


def test_first_sight_ignores_a_numbered_file_named_after_another_song(tmp_path):
    # The playlist changed since the file was downloaded: #3 is a different
    # song now. Number-only matching would have retitled the old file as T3.
    (tmp_path / "Test Set").mkdir()
    stray = tmp_path / "Test Set" / "0003 old - Something Else.mp3"
    stray.write_bytes(b"x")
    import os
    import time as _time
    os.utime(stray, (_time.time() - 3600, _time.time() - 3600))

    fake = FakeYdl(tmp_path, {})
    engine, _ = make_engine(tmp_path, fake)
    engine.run([LINK])
    assert "3" in fake.calls
    assert stray.is_file()                                # first sight: left alone

    engine2, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine2.run([LINK])                                   # next run: it isn't any track's
    assert not stray.exists()
    assert (tmp_path / "_removed" / "Test Set" / stray.name).read_bytes() == b"x"


def test_removed_song_moves_to_removed_folder_and_comes_back(tmp_path):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])

    without_3 = playlist_info(5)
    del without_3["entries"][2]                           # T3 left the playlist
    fake = FakeYdl(tmp_path, {})
    engine2, store2 = make_engine(tmp_path, fake)
    engine2._resolve = lambda pl: (without_3, "Test Set")     # type: ignore[method-assign]
    engine2.run([LINK])
    folder = tmp_path / "Test Set"
    assert fake.calls == []
    assert (tmp_path / "_removed" / "Test Set" / "(0003) T3.mp3").is_file()
    # Everything after it moved up a place, files included.
    assert sorted(p.name for p in folder.glob("*.mp3")) == [
        "(0001) T1.mp3", "(0002) T2.mp3", "(0003) T4.mp3", "(0004) T5.mp3"]
    assert store2.open("soundcloud", LINK).summary()["removed"] == 1

    back = playlist_info(5)
    back["entries"].append(back["entries"].pop(2))          # re-added, at the end
    fake3 = FakeYdl(tmp_path, {})
    engine3, store3 = make_engine(tmp_path, fake3)
    engine3._resolve = lambda pl: (back, "Test Set")         # type: ignore[method-assign]
    engine3.run([LINK])
    assert fake3.calls == []                                 # restored, not fetched
    assert (folder / "(0005) T3.mp3").is_file()
    assert not list((tmp_path / "_removed" / "Test Set").glob("*.mp3"))
    assert store3.open("soundcloud", LINK).summary()["removed"] == 0

def test_cancel_before_start_leaves_everything_pending(tmp_path):
    cancel = threading.Event()
    cancel.set()
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake, cancel=cancel)
    [result] = engine.run([LINK])
    assert result.code == CODE_CANCELLED
    assert fake.calls == []


def test_cancel_mid_track_keeps_it_pending(tmp_path):
    cancel = threading.Event()

    class CancellingYdl(FakeYdl):
        def process_ie_result(self, entry, download=True, extra_info=None):
            if entry["id"] == "2":
                cancel.set()
                raise DownloadCancelled("Cancelled")
            return super().process_ie_result(entry, download, extra_info)

    fake = CancellingYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake, cancel=cancel, workers=1)
    [result] = engine.run([LINK])
    assert result.code == CODE_CANCELLED
    st = store.open("soundcloud", LINK)
    assert st.track("1")["status"] == DONE
    assert st.track("2")["status"] == PENDING


def test_a_failed_track_is_left_alone_for_a_while_before_its_next_try(tmp_path):
    fake = FakeYdl(tmp_path, {"2": [DownloadError("try again later")]})
    engine, store = make_engine(tmp_path, fake, n=2)
    engine.p.retry_waits, tried = (1.0,), []
    download = fake.process_ie_result

    def noted(entry, **kwargs):
        tried.append((entry["id"], time.monotonic()))
        return download(entry, **kwargs)

    fake.process_ie_result = noted
    assert engine.run([LINK])[0].code == CODE_OK
    first, second = [at for tid, at in tried if tid == "2"]
    assert second - first >= 1                              # nothing else to do, and still not at once
    assert [engine._retry_wait(SimpleNamespace(attempts=n)) for n in (1, 2)] == [1.0, 1.0]


def test_stop_doesnt_wait_for_a_next_try(tmp_path):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"1": [DownloadError("x")]}), n=1)
    engine.p.retry_waits = (60,)
    threading.Timer(1, engine.cancel.set).start()
    begun = time.monotonic()
    engine.run([LINK])
    assert time.monotonic() - begun < 10 and store.open("soundcloud", LINK).track("1")["status"] == PENDING


@pytest.mark.parametrize("answer, status", [([], DONE), ([http_error(404)], UNAVAILABLE)])
def test_an_unavailable_track_is_asked_for_once_a_week(tmp_path, answer, status):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"5": [http_error(404)]}))
    engine.run([LINK])
    st = store.open("soundcloud", LINK)
    st.note("5", error="Removed by the uploader")
    st.save()

    def run_after(days):
        st = StateStore(tmp_path).open("soundcloud", LINK)
        st.note("5", updated_at=time.time() - days * 86400)
        st.save()
        fake = FakeYdl(tmp_path, {"5": list(answer)})
        engine, store = make_engine(tmp_path, fake)
        engine.run([LINK])
        return fake.calls, store.open("soundcloud", LINK).track("5")

    assert run_after(6)[0] == []
    calls, track = run_after(8)
    assert calls == ["5"] and track["status"] == status
    if status == UNAVAILABLE:
        assert track["error"] == "Removed by the uploader" and time.time() - track["updated_at"] < 60


def test_a_song_that_isnt_out_yet_is_asked_for_once_on_every_run(tmp_path):
    soon = ExtractorError("This video is not available yet. Release date: tomorrow")
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"1": [soon]}))
    engine.run([LINK])
    assert store.open("soundcloud", LINK).track("1")["status"] == FAILED
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake)
    engine.run([LINK])
    assert fake.calls == ["1"] and store.open("soundcloud", LINK).summary()["failed"] == 0


def test_lane_gives_up_after_repeated_cooldowns(tmp_path):
    fake = FakeYdl(tmp_path, {str(i): [http_error(429) for _ in range(20)] for i in range(1, 6)})
    engine, store = make_engine(tmp_path, fake, workers=1)
    [result] = engine.run([LINK])
    assert result.code == CODE_PARTIAL
    st = store.open("soundcloud", LINK)
    assert st.summary()["pending"] == 5       # recorded as still to do, not failed
    assert len(fake.calls) == engine.p.give_up_after + 1


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize("n, workers", [(12, 2), (12, 1), (1, 1)])
def test_one_track_that_is_always_refused_doesnt_stop_the_others(tmp_path, status, n, workers):
    fake = FakeYdl(tmp_path, {"1": [http_error(status) for _ in range(50)]})
    engine, store = make_engine(tmp_path, fake, n=n, workers=workers)
    pauses = []
    engine.p.limiter._on_event = lambda kind, data: pauses.append(kind) if kind == "cooldown" else None
    [result] = engine.run([LINK])
    s = store.open("soundcloud", LINK).summary()
    assert (s["done"], s["failed"], s["pending"]) == (n - 1, 1, 0)
    assert result.code == CODE_PARTIAL
    assert len(pauses) <= 2
    assert fake.calls.count("1") == engine.p.pauses_per_track + engine.p.max_attempts


@pytest.mark.parametrize("works", [True, False])
def test_a_stale_client_id_is_refreshed_once_for_every_worker(tmp_path, works):
    # Every worker is refused in the same moment; the fresh id takes a while.
    fake = FakeYdl(tmp_path, {str(i): [http_error(403)] for i in (1, 2, 3)})
    engine, store = make_engine(tmp_path, fake, n=6, workers=3)
    limiter, refreshes = engine.p.limiter, []
    limiter._state_file = tmp_path / "rate.json"
    limiter._increase_every = 100
    together = threading.Barrier(3)
    download = fake.process_ie_result

    def refused_together(entry, **kwargs):
        if len(fake.calls) < 3 and not refreshes:
            together.wait(5)
        return download(entry, **kwargs)

    def refresh(engine):
        refreshes.append(1)
        time.sleep(0.2)
        return works

    fake.process_ie_result = refused_together
    engine.p.refresh_auth = refresh
    [result] = engine.run([LINK])
    assert result.code == CODE_OK and refreshes == [1]
    assert store.open("soundcloud", LINK).summary()["done"] == 6
    assert (limiter.rate == 6000) is works              # no pause when the id was all it was
    assert not limiter._state_file.exists()             # and never a slower start next time


# ── Songs the source can't deliver: DRM, gone, blocked ────────────────

def drm_error(tid: str = "3") -> DownloadError:
    return DownloadError(f"ERROR: [soundcloud] {tid}: This video is DRM protected")


class FakeMatcher:
    """Stands in for YouTubeMatcher: a search that finds (or doesn't) the song."""

    def __init__(self, found: bool = True) -> None:
        self.found = found
        self.searched: list[str] = []

    def find(self, want, exclude=None):
        from src.match import Candidate, Scored
        self.searched.append(want.title)
        c = Candidate(url="https://www.youtube.com/watch?v=yt1", title=f"Someone - {want.title} (Official Audio)",
                      channel="Someone", duration=120, id="yt1")
        self.excluded = exclude
        s = Scored(c, 0.93 if self.found else 0.61, "test")
        return (s if self.found else None), s

    def download(self, url, folder, stem):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{stem}.mp3"
        path.write_bytes(b"mp3 from youtube")
        return path


def test_classify_drm():
    assert classify(drm_error()).kind == "drm"


def test_drm_track_is_fetched_from_youtube_without_retrying_soundcloud(tmp_path):
    fake = FakeYdl(tmp_path, {"3": [drm_error(), drm_error(), drm_error()]})
    engine, store = make_engine(tmp_path, fake)
    engine.matcher = FakeMatcher()
    [result] = engine.run([LINK])
    assert result.code == CODE_OK
    assert fake.calls.count("3") == 1          # encrypted is encrypted: no retries
    t = store.open("soundcloud", LINK).track("3")
    assert t["status"] == DONE and t["drm"] is True
    assert t["match"]["url"].endswith("v=yt1") and t["match"]["score"] == 0.93
    assert (tmp_path / "Test Set" / "(0003) T3.mp3").read_bytes().endswith(b"mp3 from youtube")   # tagged


def test_drm_track_without_a_match_fails_and_skips_soundcloud_next_time(tmp_path):
    fake = FakeYdl(tmp_path, {"3": [drm_error()]})
    engine, store = make_engine(tmp_path, fake)
    engine.matcher = FakeMatcher(found=False)
    [result] = engine.run([LINK])
    assert result.code == CODE_PARTIAL
    t = store.open("soundcloud", LINK).track("3")
    assert t["status"] == "failed" and t["drm"] is True
    assert "DRM" in t["error"] and "closest" in t["error"]
    assert engine._failures == []               # not yt-dlp breakage: no "update" advice

    # Next run: straight to YouTube, no SoundCloud request for it.
    again = FakeYdl(tmp_path, {})
    engine2, store2 = make_engine(tmp_path, again)
    engine2.matcher = matcher = FakeMatcher()
    [result2] = engine2.run([LINK])
    assert result2.code == CODE_OK
    assert again.calls == []
    assert matcher.searched == ["T3"]
    assert store2.open("soundcloud", LINK).track("3")["status"] == DONE


def test_unavailable_track_is_looked_for_on_youtube(tmp_path):
    fake = FakeYdl(tmp_path, {"5": [http_error(404)]})
    engine, store = make_engine(tmp_path, fake)
    engine.matcher = FakeMatcher()
    [result] = engine.run([LINK])
    assert result.code == CODE_OK
    t = store.open("soundcloud", LINK).track("5")
    assert t["status"] == DONE and "drm" not in t and t["match"]


def test_unavailable_without_a_match_stays_unavailable_with_the_reason(tmp_path):
    fake = FakeYdl(tmp_path, {"5": [http_error(404)]})
    engine, store = make_engine(tmp_path, fake)
    engine.matcher = FakeMatcher(found=False)
    engine.run([LINK])
    t = store.open("soundcloud", LINK).track("5")
    assert t["status"] == UNAVAILABLE and "no sure match on YouTube" in t["error"]
    # What it saw is kept for a person to look at (#42), and what they said no to isn't offered again
    assert [c["id"] for c in t["close"]] == ["yt1"]
    st = store.open("soundcloud", LINK)
    st.note("5", close=[], not_these=["yt1"])
    st.mark("5", "pending")
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"5": [http_error(404)]}))
    engine.matcher = matcher = FakeMatcher(found=False)
    engine.run([LINK])
    assert matcher.excluded == {"5", "yt1"}


class UnsureMatcher(FakeMatcher):
    """YouTube answers with `errors` first, one per search."""

    def __init__(self, *errors: Exception) -> None:
        super().__init__()
        self.errors = list(errors)

    def find(self, want, exclude=None):
        found = super().find(want, exclude)
        if self.errors:
            raise self.errors.pop(0)
        return found


@pytest.mark.parametrize("source, drm", [(http_error(404), None), (drm_error("2"), True)])
def test_a_youtube_that_refuses_never_hides_a_song_for_good(tmp_path, source, drm):
    fake = FakeYdl(tmp_path, {"2": [source] * 5})
    engine, store = make_engine(tmp_path, fake)
    engine.matcher = UnsureMatcher(*[http_error(429)] * 9)
    engine.run([LINK])
    t = store.open("soundcloud", LINK).track("2")
    assert t["status"] == "failed" and "429" in t["error"] and t.get("drm") == drm
    assert fake.calls.count("2") == 1       # its source has answered already

    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"2": [source] * 5}))
    engine.matcher = UnsureMatcher(http_error(429))     # busy once, then fine
    [result] = engine.run([LINK])
    assert result.code == CODE_OK
    assert store.open("soundcloud", LINK).track("2")["match"]


def test_a_match_that_is_gone_itself_is_an_answer(tmp_path):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"2": [http_error(404)]}))
    engine.matcher = matcher = UnsureMatcher(DownloadError("ERROR: [youtube] yt1: Video unavailable"))
    engine.run([LINK])
    assert store.open("soundcloud", LINK).track("2")["status"] == UNAVAILABLE
    assert matcher.searched == ["T2"]


def test_a_lane_that_gave_up_leaves_songs_to_do(tmp_path):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"1": [http_error(404)]}), workers=1)
    engine.matcher = matcher = FakeMatcher()
    gone = engine._ydl().process_ie_result

    def halted(*args, **kwargs):
        engine._halt.set()
        return gone(*args, **kwargs)

    engine._ydl().process_ie_result = halted
    engine.run([LINK])
    assert store.open("soundcloud", LINK).track("1")["status"] == PENDING and matcher.searched == []


def test_a_normal_redownload_forgets_the_youtube_match(tmp_path):
    fake = FakeYdl(tmp_path, {"5": [http_error(404)]})
    engine, store = make_engine(tmp_path, fake)
    engine.matcher = FakeMatcher()
    engine.run([LINK])
    store.open("soundcloud", LINK).reset()
    engine2, store2 = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine2.run([LINK])
    assert "match" not in store2.open("soundcloud", LINK).track("5")
