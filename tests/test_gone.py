"""A playlist that was deleted or made private: said once, skipped after that, files kept."""

import os
import subprocess
import sys

import pytest
from yt_dlp.utils import DownloadError

from src.coordinator import Coordinator
from src.downloaders import base, spotdl_output, ytdlp_engine
from src.downloaders.spotify import SpotifyDownloader
from src.models import CODE_FAILED, CODE_GONE, CODE_OK, LinkResult
from src.state import StateStore
from src.tui import DownloadProgress
from tests.test_engine import LINK, FakeYdl, make_engine
from tests.test_spotify_state import LINK as SPOTIFY
from tests.test_spotify_state import LOG, FakeSpotdl, make_coord, run_spotify, songs

# As they really come (asked 2026-12-24)
YOUTUBE = "ERROR: [youtube:tab] PLAAA: YouTube said: The playlist does not exist."
SOUNDCLOUD = ("ERROR: [soundcloud:set] a/sets/b: Unable to download JSON metadata: "
              "HTTP Error 404: Not Found (caused by <HTTPError 404: Not Found>)")


def failing(tmp_path, monkeypatch, message):
    """An engine whose playlist was downloaded before, and can't be read now."""
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=2)
    engine.run([LINK])
    asked = []

    class Ydl(ytdlp_engine.yt_dlp.YoutubeDL):
        def extract_info(self, link, download):
            asked.append(link)
            raise DownloadError(message)

    def again():
        engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=2)
        del engine._resolve                     # the real one, on a yt-dlp that fails
        engine.p.max_attempts = 1
        return engine, store

    monkeypatch.setattr(ytdlp_engine.yt_dlp, "YoutubeDL", Ydl)
    return again, asked


def saved(tmp_path):
    return StateStore(tmp_path).all()[0]


@pytest.mark.parametrize("message", [YOUTUBE, SOUNDCLOUD, "ERROR: YouTube said: This playlist is private"])
def test_a_playlist_that_is_gone_is_skipped_until_asked_for(tmp_path, monkeypatch, message):
    again, asked = failing(tmp_path, monkeypatch, message)
    files = sorted((tmp_path / "Test Set").iterdir())
    engine, store = again()
    [first] = engine.run([LINK])
    assert (first.code, first.playlist_name) == (CODE_GONE, "Test Set")
    assert saved(tmp_path).gone_at and saved(tmp_path).summary()["done"] == 2
    assert store.opened() == []                 # not in the run's totals

    [second] = again()[0].run([LINK])
    assert second.code == CODE_GONE and len(asked) == 1
    engine, _ = again()
    engine.look_again = True
    engine.run([LINK])
    assert len(asked) == 2
    assert sorted((tmp_path / "Test Set").iterdir()) == files

    # And it's back
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=3)
    engine.look_again = True
    assert engine.run([LINK])[0].code == CODE_OK
    assert saved(tmp_path).gone_at is None and saved(tmp_path).summary()["done"] == 3


@pytest.mark.parametrize("message", [
    "ERROR: Unable to download API page: HTTP Error 400: Bad Request",
    "ERROR: Unable to download JSON metadata: HTTP Error 503: Service Unavailable",
    "ERROR: Unable to connect: getaddrinfo failed"])
def test_other_trouble_is_a_failure_and_tried_again_next_time(tmp_path, monkeypatch, message):
    again, asked = failing(tmp_path, monkeypatch, message)
    for _ in range(2):
        assert again()[0].run([LINK])[0].code == CODE_FAILED
    assert saved(tmp_path).gone_at is None and len(asked) == 2


def test_a_link_never_seen_before_stays_a_failure(tmp_path, monkeypatch):
    again, asked = failing(tmp_path, monkeypatch, SOUNDCLOUD)
    other = "https://soundcloud.com/someone/sets/typo"
    for _ in range(2):
        assert again()[0].run([other])[0].code == CODE_FAILED
    assert len(asked) == 2 and len(StateStore(tmp_path).all()) == 1


def test_spotify(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(2)))
    asked = []

    def nothing_there(link, on_progress=None, on_songs=None):
        asked.append(link)
        return base.GONE, tmp_path / "none.txt"

    for _ in range(2):
        result, _ = run_spotify(tmp_path, nothing_there)
        assert (result.code, result.playlist_name) == (CODE_GONE, "PL")
    assert asked == [SPOTIFY]
    assert saved(tmp_path).summary()["done"] == 2 and len(list((tmp_path / "PL").glob("*.mp3"))) == 2
    result, _ = run_spotify(tmp_path, nothing_there, link="https://open.spotify.com/playlist/typo")
    assert result.code == CODE_FAILED

    # Asked for on its own, and it's back
    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()
    lane.look_again = True
    lane.downloader.download = FakeSpotdl(tmp_path / "PL", songs(2))         # type: ignore[method-assign]
    assert lane.run_link(SPOTIFY, 1, 1).code == CODE_OK
    coord.finisher.close()
    assert saved(tmp_path).gone_at is None


@pytest.mark.parametrize("answer, gone", [("NotFound", True), ("GenericError", False)])
def test_the_runner_says_so_only_when_spotify_does(tmp_path, answer, gone):
    package = tmp_path / "SpotipyFree"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "Formatter.py").write_text(
        "class SpotifyFormatter:\n"
        "    @staticmethod\n"
        "    def formatPlaylist(playlist): raise RuntimeError('not accessible')\n")
    console = tmp_path / "spotdl" / "console"
    console.mkdir(parents=True)
    (tmp_path / "spotdl" / "__init__.py").write_text("")
    (console / "__init__.py").write_text("")
    (console / "download.py").write_text(
        "class Downloader: download_multiple_songs = None\nget_simple_songs = None\n")
    (console / "entry_point.py").write_text(
        "from SpotipyFree.Formatter import SpotifyFormatter\n"
        f"def console_entry_point(): SpotifyFormatter.formatPlaylist({{'__typename': '{answer}'}})\n")
    runner = os.path.join(os.path.dirname(base.__file__), "spotdl_runner.py")
    r = subprocess.run([sys.executable, runner], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONPATH": str(tmp_path)})
    assert r.returncode == 1 and "not accessible" in r.stderr
    assert r.stdout.splitlines() == ([spotdl_output.GONE_MARKER] if gone else [])


def test_the_marker_ends_a_spotdl_run_as_gone(tmp_path):
    said = []
    code, _ = SpotifyDownloader(tmp_path, LOG)._download(
        "SpotDL", SPOTIFY, [sys.executable, "-c", f"print('{spotdl_output.GONE_MARKER}'); raise SystemExit(1)"],
        _errors_file=tmp_path / "e.txt", on_progress=lambda event, data: said.append(data))
    assert code == base.GONE and spotdl_output.GONE_MARKER not in str(said)


@pytest.mark.parametrize("links, alone", [([SPOTIFY], True), ([SPOTIFY, LINK], False)])
def test_a_gone_playlist_does_not_fail_the_run_and_one_alone_is_looked_for(tmp_path, monkeypatch, links, alone):
    lanes = []

    class Lane:
        look_again = False

        def run(self, links):
            lanes.append(self)
            return [LinkResult("x", link, "PL", CODE_GONE) for link in links]

    monkeypatch.setattr(Coordinator, "_spotify_lane", lambda self: Lane())
    monkeypatch.setattr(Coordinator, "_engine_lane", lambda self, provider, links: Lane())
    (tmp_path / "in.txt").write_text("\n".join(links), encoding="utf-8")
    coord = Coordinator(tmp_path, LOG, progress=DownloadProgress(enabled=False))
    assert coord.process_all(tmp_path / "in.txt") == CODE_OK
    assert [lane.look_again for lane in lanes] == [alone] * len(links)


def test_reset_all_leaves_a_gone_playlist_as_it_is(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(1)))
    st = saved(tmp_path)
    st.update_meta(gone_at=1.0)
    st.save()
    store = StateStore(tmp_path)
    assert store.reset() == 0 and saved(tmp_path).summary()["done"] == 1
    assert store.reset([(st.provider, st.key)]) == 1 and saved(tmp_path).gone_at is None
