"""A network drive that drops out, no internet, a clock set back, and a run after Stop (#307)."""

import logging
import os
import shutil
import socket
import threading
import time

import pytest
from yt_dlp.utils import DownloadError

from src import desktop, in_use, reach
from src.downloaders import spotify_lane
from src.job_manager import JobManager
from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL
from src.reach import AWAY, BACK, ONLINE, Internet
from src.state import DONE, PENDING, StateStore, UnreachableError
from tests.test_engine import LINK, FakeYdl, make_engine
from tests.test_spotify_state import LINK as SPOTIFY
from tests.test_spotify_state import FakeSpotdl, make_coord, run_spotify, songs

NO_NAME = "ERROR: [soundcloud] 3: Unable to download JSON metadata: [Errno 11001] getaddrinfo failed"


class Drive:
    """A folder that can go away: its parent becomes a file, so nothing can be made in it either."""

    def __init__(self, tmp_path):
        self.at, self.off = tmp_path / "drive", tmp_path / "off"
        self.songs = self.at / "downloads"
        self.songs.mkdir(parents=True)

    def drop(self):
        for _ in range(50):                 # Windows waits for whoever has a file open on it
            try:
                self.at.rename(self.off)
                break
            except PermissionError:
                time.sleep(0.1)
        while not self.at.is_file():
            try:
                self.at.write_text("")
            except OSError:                 # another worker made the folder again, in between the two
                shutil.rmtree(self.at, ignore_errors=True)

    def back(self):
        self.at.unlink()
        self.off.rename(self.at)


def _connection(monkeypatch, *answers):
    """What each look at the connection finds; the last one from then on."""
    left = list(answers)
    monkeypatch.setattr(reach, "is_online", lambda: left.pop(0) if len(left) > 1 else left[0])
    monkeypatch.setattr(reach, "_LOOK_EVERY", 0.01)


# ── A network drive ───────────────────────────────────────────────────

def test_a_drive_that_is_away_is_not_a_folder_of_deleted_songs(tmp_path):
    drive = Drive(tmp_path)
    engine, store = make_engine(drive.songs, FakeYdl(tmp_path, {}), n=3)
    engine.run([LINK])
    st = StateStore(drive.songs).open("soundcloud", LINK)
    before = st.ordered()
    drive.drop()
    with pytest.raises(UnreachableError):
        st.heal()
    with pytest.raises(UnreachableError):
        st.save()
    drive.back()
    assert st.heal() == 0 and st.ordered() == before
    st.file_path(before[0]).unlink()                    # one that really was deleted
    assert st.heal() == 1


def test_an_empty_folder_in_the_drives_place_is_no_full_disk(tmp_path, monkeypatch):
    drive = Drive(tmp_path)
    engine, _ = make_engine(drive.songs, FakeYdl(tmp_path, {}), n=3)
    engine.run([LINK])
    st = StateStore(drive.songs).open("soundcloud", LINK)

    def write(path, data):
        shutil.rmtree(drive.songs)
        path.parent.mkdir(parents=True)             # another worker's
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr("src.state.write_safely", write)
    with pytest.raises(UnreachableError):
        st.save()


@pytest.mark.parametrize("workers", [1, 3])
def test_a_drive_that_drops_out_half_way(tmp_path, caplog, workers):
    drive = Drive(tmp_path)
    fake = FakeYdl(tmp_path, {})
    engine, _ = make_engine(drive.songs, fake, n=8, workers=workers)
    engine.logger = logging.getLogger("test-away")
    real, gone = fake.process_ie_result, threading.Event()

    def download(entry, **kwargs):
        if entry["id"] == "4":
            drive.drop()
            gone.set()
        if gone.is_set():
            raise DownloadError("ERROR: unable to open for writing: [WinError 53] The network path was not found")
        return real(entry, **kwargs)

    fake.process_ie_result = download
    engine.run([LINK])
    assert caplog.text.count("can't be reached") == 1 and "still to do" in caplog.text
    drive.back()
    first = StateStore(drive.songs).open("soundcloud", LINK).ordered()
    assert {t["status"] for t in first} == {DONE, PENDING}          # none of them failed
    again = FakeYdl(tmp_path, {})
    engine, store = make_engine(drive.songs, again, n=8)
    [result] = engine.run([LINK])
    assert result.code == CODE_OK and store.open("soundcloud", LINK).summary()["done"] == 8
    assert sorted(again.calls) == [t["key"] for t in first if t["status"] == PENDING]


def test_the_app_opens_without_its_drive(tmp_path):
    (tmp_path / "drive").write_text("")
    before = list(logging.getLogger().handlers)
    desktop.log_to(tmp_path / "drive" / "downloads" / ".web" / "page.log")
    assert logging.getLogger().handlers == before


# ── No internet ───────────────────────────────────────────────────────

def test_what_an_outage_looks_like(monkeypatch):
    for why in (NO_NAME, "Failed to resolve 'soundcloud.com'", "curl: (6) Could not resolve host: x",
                "[WinError 10051] A socket operation was attempted to an unreachable network",
                "<urlopen error [Errno -3] Temporary failure in name resolution>"):
        assert reach.looks_offline(why), why
    for why in ("HTTP Error 503", "Read timed out", "Video unavailable", "[WinError 10054] closed by the remote host"):
        assert not reach.looks_offline(why), why


def test_one_service_that_answers_is_a_connection(monkeypatch):
    monkeypatch.undo()
    asked = []

    def connect(address, timeout):
        asked.append(address[0])
        if address[0] != "soundcloud.com":
            raise socket.gaierror(11001, "getaddrinfo failed")
        return socket.socket()

    monkeypatch.setattr(reach, "getproxies", dict)
    monkeypatch.setattr(reach.socket, "create_connection", connect)
    assert reach.is_online() and asked == ["www.youtube.com", "soundcloud.com"]


def test_an_outage_is_said_once_for_all_lanes(monkeypatch, caplog):
    internet, stop = Internet(logging.getLogger("net"), patience=0.05), threading.Event()
    _connection(monkeypatch, False)
    said = []
    lanes = [threading.Thread(target=lambda: said.append(internet.outage(stop))) for _ in range(4)]
    for t in lanes:
        t.start()
    for t in lanes:
        t.join()
    assert said == [AWAY] * 4 and internet.is_away()
    assert caplog.text.count("Waiting up to") == caplog.text.count("this run stops here") == 1
    _connection(monkeypatch, True)
    assert not internet.is_away() and internet.outage(stop) == ONLINE
    _connection(monkeypatch, False, False, True)
    internet.patience = 60          # a slow Mac needed longer than 0.05 s to look twice
    assert internet.outage(stop) == BACK and "is back" in caplog.text
    _connection(monkeypatch, False)
    threading.Timer(0.1, stop.set).start()
    began = time.monotonic()
    assert internet.outage(stop) == AWAY and time.monotonic() - began < 5       # Stop doesn't wait for it


def test_a_run_waits_for_the_router(tmp_path, monkeypatch):
    fake = FakeYdl(tmp_path, {"3": [DownloadError(NO_NAME)] * 3})          # more than a song's two tries
    engine, store = make_engine(tmp_path, fake, workers=1)
    _connection(monkeypatch, False, True, False, True, False, True)
    [result] = engine.run([LINK])
    assert result.code == CODE_OK and store.open("soundcloud", LINK).summary()["done"] == 5


def test_without_internet_nothing_is_marked_as_failed(tmp_path, monkeypatch):
    fake = FakeYdl(tmp_path, {str(i): [DownloadError(NO_NAME)] * 9 for i in range(3, 6)})
    engine, store = make_engine(tmp_path, fake, workers=1)
    engine.internet.patience = 0.05
    _connection(monkeypatch, False)
    [result] = engine.run([LINK])
    assert result.code == CODE_PARTIAL and not engine._failures             # nor held against yt-dlp
    assert [t["status"] for t in store.open("soundcloud", LINK).ordered()] == [DONE] * 2 + [PENDING] * 3
    _connection(monkeypatch, True)      # a connection there is: then it is the song's own trouble
    engine, store = make_engine(tmp_path, fake)
    assert engine.run([LINK])[0].code == CODE_PARTIAL
    assert store.open("soundcloud", LINK).summary()["failed"] == 3


def test_playlists_that_cant_be_read_without_internet(tmp_path, monkeypatch, caplog):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    engine.run([LINK])
    before = store.open("soundcloud", LINK).ordered()
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    del engine._resolve
    engine.logger = engine.internet.logger = logging.getLogger("test-offline")
    engine.internet.patience = 0
    asked = []

    def extract(ydl, link):
        asked.append(link)
        raise DownloadError(NO_NAME)

    monkeypatch.setattr(engine, "_extract", extract)
    _connection(monkeypatch, False)
    results = engine.run([LINK, LINK + "-two", LINK + "-three"])
    assert [r.code for r in results] == [CODE_PARTIAL] * 3 and len(asked) == 1
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) == 1
    st = StateStore(tmp_path).open("soundcloud", LINK)
    assert st.ordered() == before and st.gone_at is None


def test_the_youtube_search_without_internet(tmp_path, monkeypatch):
    """Apple Music's songs, and SoundCloud's encrypted ones, all come from there."""
    gone = DownloadError("ERROR: [soundcloud] 1: This video is DRM protected")
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {str(i): [gone] * 9 for i in range(1, 6)}), workers=1)

    class Matcher:
        def find(self, want, exclude=None):
            raise DownloadError(NO_NAME)

    engine.matcher = Matcher()
    engine.internet.patience = 0
    _connection(monkeypatch, False)
    [result] = engine.run([LINK])
    assert result.code == CODE_PARTIAL
    assert {t["status"] for t in store.open("soundcloud", LINK).ordered()} == {PENDING}


@pytest.mark.parametrize("answers, tries", [((False,), 1), ((False, True), 2)])
def test_spotdl_without_internet(tmp_path, monkeypatch, caplog, answers, tries):
    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()
    asked = []
    working = FakeSpotdl(tmp_path / "PL", songs())

    def download(link, on_progress=None, on_songs=None):
        asked.append(link)
        return working(link, on_progress, on_songs) if len(asked) == 2 else (1, None)

    lane.downloader.download = download
    lane.downloader.keeps_a_record = lambda: True
    monkeypatch.setattr(spotify_lane.spotify_page, "read_songs", lambda url: pytest.fail("searched for instead"))
    lane.internet.patience = 0 if tries == 1 else 1
    _connection(monkeypatch, *answers)
    # Two playlists without internet. The second one isn't even tried
    links = [SPOTIFY, SPOTIFY.replace("0SeW", "1SeW")][:3 - tries]
    codes = [lane.run_link(link, 1, 2).code for link in links]
    coord.finisher.close()
    if tries == 1:
        assert codes == [CODE_PARTIAL] * 2 and len(asked) == 1
        assert caplog.text.count("No internet connection") == 1
    else:
        assert codes == [CODE_OK] and working.downloaded == ["id1", "id2", "id3"]


def test_songs_spotdl_couldnt_fetch_without_internet_stay_to_do(tmp_path, monkeypatch):
    fake = FakeSpotdl(tmp_path / "PL", songs(), fail={"id2", "id3"})
    _connection(monkeypatch, False)
    monkeypatch.setattr(spotify_lane, "read_errors", lambda path: {"id2": "no results"})
    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()
    lane.internet.patience = 0
    lane.downloader.download = lambda *a, **kw: (1, fake(*a, **kw)[1])
    lane.downloader._looks_truncated = lambda path, ms: False       # these aren't real songs
    result = lane.run_link(SPOTIFY, 1, 1)
    coord.finisher.close()
    assert result.code == CODE_PARTIAL and not lane._failures
    assert [t["status"] for t in coord.store.open("spotify", SPOTIFY).ordered()] == [DONE, PENDING, PENDING]


# ── The clock ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("off", [3600, -3600])
def test_a_clock_that_changes_during_a_run(tmp_path, monkeypatch, off):
    """Set back an hour, every song looked older than the run, and the next one fetched them again."""
    fake = FakeSpotdl(tmp_path / "PL", songs())
    monkeypatch.setattr(spotify_lane, "disk_time", lambda folder: time.time() + off)
    result, coord = run_spotify(tmp_path, fake)
    assert result.code == CODE_OK and coord.store.open("spotify", SPOTIFY).summary()["done"] == 3
    again = FakeSpotdl(tmp_path / "PL", songs())
    run_spotify(tmp_path, again)
    assert again.downloaded == []


def test_files_are_dated_by_the_drives_own_clock(tmp_path, monkeypatch):
    assert abs(reach.disk_time(tmp_path) - time.time()) < 5 and not list(tmp_path.iterdir())
    assert abs(reach.disk_time(tmp_path / "gone") - time.time()) < 5
    # A run on another computer, and a drive a quarter of an hour behind
    note = tmp_path / ".web" / "running-1.lock"
    note.parent.mkdir()
    note.write_text("1 1 another-computer", encoding="utf-8")
    late = time.time() - 900
    os.utime(note, (late, late))
    monkeypatch.setattr(in_use, "disk_time", lambda folder: late + 30)
    assert in_use.is_in_use(tmp_path) and note.exists()
    monkeypatch.setattr(in_use, "disk_time", lambda folder: time.time())
    assert not in_use.is_in_use(tmp_path) and not note.exists()


def test_a_run_never_ends_before_it_began(monkeypatch):
    jobs = JobManager()
    job = jobs.create_job("links.txt", "downloads", "balanced")
    began = job.started_at
    monkeypatch.setattr("src.job_manager.time.time", lambda: began - 3600)
    assert jobs.complete_job(job.job_id, 0).finished_at == began


# ── Stop, and the run after it ────────────────────────────────────────

def test_a_run_after_stop_carries_on_from_there(tmp_path):
    cancel, fake = threading.Event(), FakeYdl(tmp_path, {})
    engine, _ = make_engine(tmp_path, fake, n=9, cancel=cancel, workers=2)
    real = fake.process_ie_result

    def download(entry, **kwargs):
        if len(fake.calls) >= 4:
            cancel.set()
        return real(entry, **kwargs)

    fake.process_ie_result = download
    [result] = engine.run([LINK])
    assert result.code == CODE_CANCELLED and 4 <= len(fake.calls) < 9
    again = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, again, n=9)
    [result] = engine.run([LINK])
    assert result.code == CODE_OK and store.open("soundcloud", LINK).summary()["done"] == 9
    assert sorted(fake.calls + again.calls) == [str(i) for i in range(1, 10)]       # each of them once


def test_spotify_after_stop_carries_on_from_there(tmp_path):
    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()
    fake = FakeSpotdl(tmp_path / "PL", songs(6), fail={"id4", "id5", "id6"})

    def stopped(*args, **kwargs):
        fake(*args, **kwargs)
        coord.cancel.set()
        return 130, None

    lane.downloader.download = stopped
    lane.downloader._looks_truncated = lambda path, ms: False       # these aren't real songs
    assert lane.run_link(SPOTIFY, 1, 1).code == CODE_CANCELLED
    coord.finisher.close()
    again = FakeSpotdl(tmp_path / "PL", songs(6))
    result, _ = run_spotify(tmp_path, again)
    assert result.code == CODE_OK
    assert fake.downloaded + again.downloaded == [f"id{i}" for i in range(1, 7)]
