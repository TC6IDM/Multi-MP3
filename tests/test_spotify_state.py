"""Spotify through spotdl: the track-list handshake, records, set-aside — offline."""

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from yt_dlp.utils import DownloadCancelled, DownloadError

from src import youtube_account
from src.coordinator import Coordinator
from src.downloaders import base, spotify, spotify_lane, youtube
from src.downloaders.spotdl_output import SONGS_MARKER, SpotdlOutput, read_errors
from src.downloaders.spotify import SpotifyDownloader, link_kind, spotdl_folder_name
from src.finisher import Finisher
from src.lanes import ui_tracks
from src.match import Candidate, Scored
from src.models import CODE_FAILED, CODE_OK, CODE_PARTIAL, LinkResult
from src.preview import _exact
from src.songfile import read_cover
from src.state import DONE, FAILED, IGNORED, PENDING, StateStore
from src.tidy import tidy_playlist
from src.tui import DownloadProgress

LINK = "https://open.spotify.com/playlist/0SeWUhJeF037ZDWZeBxEZl?si=x"
LOG = logging.getLogger("test-spotify")


def songs(n=3, list_name="PL"):
    """What spotdl_runner.py prints for a playlist."""
    return [{"url": f"https://open.spotify.com/track/id{i}", "song_id": f"id{i}", "name": f"Song {i}",
             "artists": ["A"], "duration": 180, "list_name": list_name, "list_position": i,
             "list_length": n, "track_number": 1, "cover_url": None} for i in range(1, n + 1)]


def old_file(folder, name, age=3600, data=b"old"):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_bytes(data)
    t = time.time() - age
    os.utime(p, (t, t))
    return p


def test_link_kind_and_folder_name():
    assert link_kind("https://open.spotify.com/album/x?si=1") == "album"
    assert link_kind("https://open.spotify.com/intl-de/track/x") == "track"
    assert spotdl_folder_name('AC/DC: "Best" <Of>?') == "ACDC- 'Best' Of"


def _mkdir_raw(path):
    """A folder whose name ends in a space or a dot: Windows trims those from a
    normal path, so make it through the \\\\?\\ prefix, which keeps the name
    (os.path.abspath would trim it too: join the parent's absolute path instead)."""
    os.mkdir(_exact(Path(os.path.join(os.path.abspath(path.parent), path.name))))


def test_find_folder_finds_a_name_ending_in_a_space_or_dot(tmp_path):
    _mkdir_raw(tmp_path / "Summer better sound like this ")
    _mkdir_raw(tmp_path / "Vol. 2.")
    (tmp_path / "Other").mkdir()
    d = SpotifyDownloader(tmp_path, LOG)
    assert d.find_folder("Summer better sound like this ") == "Summer better sound like this "
    assert d.find_folder("summer better sound like this") == "Summer better sound like this "
    assert d.find_folder("Vol. 2") == "Vol. 2."
    assert d.find_folder("other") == "Other"
    assert d.find_folder("New one") == "New one"


def test_a_removed_character_leaves_no_double_space(tmp_path):
    assert spotdl_folder_name("Summer | 2024") == "Summer 2024"
    d = SpotifyDownloader(tmp_path, LOG)
    assert d.find_folder("Gym / Hype") == "Gym Hype"
    (tmp_path / "Gym  Hype").mkdir()                    # an older spotdl's folder is still found
    assert d.find_folder("Gym / Hype") == "Gym  Hype"
    assert d.find_folder("Gym / Hype", "Gym Hype") == "Gym  Hype"
    assert d.find_folder("Whatever", "As spotdl says") == "As spotdl says"


@pytest.mark.parametrize("on_disk, told", [("Summer 2024", None), ("Summer  2024", "Summer  2024")])
def test_spotdl_writes_where_the_record_looks(tmp_path, on_disk, told):
    (tmp_path / on_disk).mkdir()
    listing = songs(2, list_name="Summer | 2024")
    listing[0]["folder"] = "Summer 2024"
    fake = FakeSpotdl(tmp_path / "Summer 2024", listing)
    result, coord = run_spotify(tmp_path, fake)
    assert result.code == CODE_OK and fake.folder.name == (told or "Summer 2024")
    assert coord.store.open("spotify", LINK).folder == on_disk


def test_runner_is_launched_isolated(tmp_path, monkeypatch):
    # Without -I the runner's own folder shadows spotdl's `soundcloud` library
    # with our soundcloud.py, and spotdl dies on import.
    from src.downloaders import spotify as spotify_mod

    monkeypatch.setattr(spotify_mod, "spotdl_command", lambda: "spotdl")
    monkeypatch.setattr(spotify_mod, "spotdl_python", lambda: "py")
    d = SpotifyDownloader(tmp_path, LOG)
    captured = {}
    d._download = lambda name, link, cmd, **kw: captured.setdefault("cmd", cmd) and (0, None)  # type: ignore[method-assign]
    d.download(LINK, on_songs=lambda s: {"skip": []})
    assert captured["cmd"][:5] == ["py", "-I", "-X", "utf8", str(spotify_mod.SPOTDL_RUNNER)]
    assert "--overwrite" in captured["cmd"] and "force" in captured["cmd"]


def test_tracks_from_songs_numbers_by_position_or_album_track():
    s = songs(2)
    s[1]["track_number"] = 7
    playlist = SpotifyDownloader.tracks_from_songs(s, "playlist")
    album = SpotifyDownloader.tracks_from_songs(s, "album")
    artist = SpotifyDownloader.tracks_from_songs(s, "artist")
    assert [t["file_index"] for t in playlist] == [1, 2]
    assert [t["file_index"] for t in album] == [1, 7]
    assert [t["file_index"] for t in artist] == [None, None]
    assert playlist[0]["duration_ms"] == 180_000 and playlist[0]["url"].endswith("id1")


def test_first_sight_counts_existing_files(tmp_path):
    d = SpotifyDownloader(tmp_path, LOG)
    old_file(tmp_path / "PL", "1 Song 1 - A.mp3")
    tracks = d.tracks_from_songs(songs(), "playlist")
    st = d.prepare_state(StateStore(tmp_path), LINK, "PL", "PL", tracks)
    assert {t["key"]: t["status"] for t in st.ordered()} == {"id1": DONE, "id2": PENDING, "id3": PENDING}
    assert d.to_skip(st, tracks) == [0]


def test_artist_pages_match_files_by_name(tmp_path):
    d = SpotifyDownloader(tmp_path, LOG)
    old_file(tmp_path / "Artist", "Song 2 - A.mp3")
    tracks = d.tracks_from_songs(songs(3, "Artist"), "artist")
    assert list(d.match_files("Artist", tracks)) == ["id2"]


def test_songs_in_another_alphabet_dont_all_get_one_file(tmp_path):
    # Only a to z used to count, so all of these had the same, empty, name
    d = SpotifyDownloader(tmp_path, LOG)
    names = ["봄날", "Бумер", "東京", "!!!"]
    listed = [{**s, "name": name, "artists": ["방탄소년단"] if name != "!!!" else ["!!!"]}
              for s, name in zip(songs(4, "Artist"), names, strict=True)]
    tracks = d.tracks_from_songs(listed, "artist")
    file = old_file(tmp_path / "Artist", "봄날 - 방탄소년단.mp3")
    old_file(tmp_path / "Artist", "….mp3")
    assert d.match_files("Artist", tracks) == {"id1": file}


def test_reconcile_marks_fresh_files_done_and_errors_failed(tmp_path):
    d = SpotifyDownloader(tmp_path, LOG)
    tracks = d.tracks_from_songs(songs(), "playlist")
    st = d.prepare_state(StateStore(tmp_path), LINK, "PL", "PL", tracks)
    started = time.time()
    (tmp_path / "PL").mkdir(exist_ok=True)
    (tmp_path / "PL" / "2 Song 2 - A.mp3").write_bytes(b"new")
    errors = tmp_path / "errors.txt"
    errors.write_text("https://open.spotify.com/track/id3 - AudioProviderError: YT-DLP download error\n",
                      encoding="utf-8")
    d.reconcile(st, "PL", tracks, started, errors, completed=True)
    statuses = {t["key"]: t["status"] for t in st.ordered()}
    assert statuses == {"id1": FAILED, "id2": DONE, "id3": FAILED}
    assert "YT-DLP" in st.track("id3")["error"]


def test_reset_then_failed_redownload_keeps_the_old_copy(tmp_path):
    d = SpotifyDownloader(tmp_path, LOG)
    folder = tmp_path / "PL"
    for i in (1, 2, 3):
        old_file(folder, f"{i} Song {i} - A.mp3")
    tracks = d.tracks_from_songs(songs(), "playlist")
    store = StateStore(tmp_path)
    d.prepare_state(store, LINK, "PL", "PL", tracks)
    store.reset()
    st = d.prepare_state(StateStore(tmp_path), LINK, "PL", "PL", tracks)

    assert d.set_aside_stale(st, "PL", tracks) == (3, set())
    assert not list(folder.glob("*.mp3"))                      # out of spotdl's way
    started = time.time()
    (folder / "1 Song 1 - A.mp3").write_bytes(b"fresh")        # only track 1 succeeds
    d.reconcile(st, "PL", tracks, started, None, completed=False)
    assert d.restore_stale(st, "PL", tracks) == 2
    assert (folder / "1 Song 1 - A.mp3").read_bytes() == b"fresh"
    assert (folder / "2 Song 2 - A.mp3").read_bytes() == b"old"
    statuses = {t["key"]: t["status"] for t in st.ordered()}
    assert statuses["id1"] == DONE and statuses["id2"] == PENDING


def test_truncated_file_from_a_killed_run_is_not_done(tmp_path):
    d = SpotifyDownloader(tmp_path, LOG)
    tracks = d.tracks_from_songs(songs(), "playlist")
    st = d.prepare_state(StateStore(tmp_path), LINK, "PL", "PL", tracks)
    started = time.time()
    (tmp_path / "PL").mkdir(exist_ok=True)
    (tmp_path / "PL" / "1 Song 1 - A.mp3").write_bytes(b"\xff\xfb" + b"\x00" * 100)
    d.reconcile(st, "PL", tracks, started, None, completed=False, check_truncation=True)
    assert st.track("id1")["status"] == PENDING
    assert not (tmp_path / "PL" / "1 Song 1 - A.mp3").exists()


# ── The whole flow, with spotdl replaced by a fake ────────────────────

class FakeSpotdl:
    """Plays spotdl_runner.py's part: list the songs, then 'download' the rest."""

    def __init__(self, folder, listing, fail=(), suffix=".mp3"):
        self.folder, self.listing, self.fail, self.suffix = folder, listing, set(fail), suffix
        self.downloaded = []

    def __call__(self, link, on_progress=None, on_songs=None):
        reply = on_songs(self.listing) if on_songs else {}
        skip = set(reply.get("skip") or [])
        if reply.get("folder"):                    # as spotdl_runner.py does
            self.folder = self.folder.parent / reply["folder"]
        for i, s in enumerate(self.listing):
            if i in skip or s["song_id"] in self.fail or s["list_position"] in self.fail:
                continue
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / f"{s['list_position']} {s['name']} - A{self.suffix}").write_bytes(b"spotdl")
            self.downloaded.append(s["song_id"])
        return 0, self.folder.parent / ".errors" / "none.txt"


def make_coord(tmp_path):
    coord = Coordinator(tmp_path, LOG, progress=DownloadProgress(enabled=False))
    # Tags only (no ffmpeg on fake MP3s); tests wait for it with close().
    coord.finisher = Finisher(LOG, coord.cancel, level=False, workers=1)
    return coord


def run_spotify(tmp_path, fake, link=LINK):
    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()
    lane.downloader.download = fake            # type: ignore[method-assign]
    lane.downloader.search_and_download = lambda **kw: (None, "not in tests")   # type: ignore[method-assign]
    result = lane.run_link(link, 1, 1)
    coord.finisher.close()
    return result, coord


def test_spotify_run_records_every_track_through_the_handshake(tmp_path):
    fake = FakeSpotdl(tmp_path / "PL", songs())
    result, coord = run_spotify(tmp_path, fake)
    assert result.code == CODE_OK and result.playlist_name == "PL"
    assert fake.downloaded == ["id1", "id2", "id3"]
    s = coord.store.open("spotify", LINK).summary()
    assert (s["done"], s["total"]) == (3, 3)
    names = sorted(p.name for p in (tmp_path / "PL").glob("*.mp3"))
    assert names == ["(0001) Song 1.mp3", "(0002) Song 2.mp3", "(0003) Song 3.mp3"]


def test_a_crash_after_spotdl_still_tells_the_page_the_link_ended(tmp_path, monkeypatch):
    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()
    lane.downloader.download = FakeSpotdl(tmp_path / "PL", songs())            # type: ignore[method-assign]
    ended = []
    monkeypatch.setattr(coord.progress, "link_complete", lambda *args: ended.append(args))

    def locked(*args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(lane.downloader, "reconcile", locked)
    result = lane.run_link(LINK, 1, 1)
    coord.finisher.close()
    assert result.code == CODE_FAILED and ended == [("spotify", LINK, "PL", CODE_FAILED)]


def test_spotify_files_get_a_sort_title_in_playlist_order(tmp_path):
    from mutagen.id3 import ID3

    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    tags = ID3(tmp_path / "PL" / "(0002) Song 2.mp3")
    assert str(tags["TIT2"]) == "Song 2"                     # what Apple Music shows
    assert str(tags["TSOT"]) == "(0002) Song 2"              # what it sorts by
    assert tags.version == (2, 3, 0)


def test_reset_spotify_redownload_lands_under_the_same_name(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    StateStore(tmp_path).reset()
    again = FakeSpotdl(tmp_path / "PL", songs())
    run_spotify(tmp_path, again)
    assert again.downloaded == ["id1", "id2", "id3"]
    names = sorted(p.name for p in (tmp_path / "PL").glob("*.mp3"))
    assert names == ["(0001) Song 1.mp3", "(0002) Song 2.mp3", "(0003) Song 3.mp3"]


def test_a_reset_in_m4a_replaces_each_mp3_only_once_its_m4a_is_there(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    # Changing the format alone fetches nothing.
    idle = FakeSpotdl(tmp_path / "PL", songs(), suffix=".m4a")
    run_spotify(tmp_path, idle)
    assert idle.downloaded == []
    StateStore(tmp_path).reset()
    result, coord = run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(), fail={"id2"}, suffix=".m4a"))
    assert result.code == CODE_PARTIAL
    names = sorted(p.name for p in (tmp_path / "PL").iterdir())
    assert names == ["(0001) Song 1.m4a", "(0002) Song 2.mp3", "(0003) Song 3.m4a"]      # 2 failed: still there
    st = coord.store.open("spotify", LINK)
    assert st.file_path(st.track("id3")).name == "(0003) Song 3.m4a"


def test_spotify_copy_failure_falls_back_to_spotdl(tmp_path, monkeypatch):
    from mutagen import MutagenError

    from src import dedupe

    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    other = "https://open.spotify.com/playlist/OTHER"
    listing = songs(2, "Second")
    listing[0].update(url="https://open.spotify.com/track/id3", song_id="id3", name="Song 3")
    listing[1].update(url="https://open.spotify.com/track/id9", song_id="id9", name="Song 9")

    def damaged_copy(src, dst, tags=None):
        raise MutagenError("can't sync to MPEG frame")

    monkeypatch.setattr(dedupe, "copy_track", damaged_copy)
    fake = FakeSpotdl(tmp_path / "Second", listing)
    result, coord = run_spotify(tmp_path, fake, other)

    assert result.code == CODE_OK
    assert sorted(fake.downloaded) == ["id3", "id9"]          # the bad copy fell back to spotdl
    assert coord.store.open("spotify", other).track("id3")["status"] == DONE
    downloaded = tmp_path / "Second" / "(0001) Song 3.mp3"
    assert downloaded.is_file()
    assert coord.done_index.find("spotify", "id3") == downloaded   # the damaged source is not trusted again


def test_spotdl_never_waits_for_the_cover(tmp_path, monkeypatch):
    # It was fetched while spotdl waited to hear which songs to skip.
    fake = FakeSpotdl(tmp_path / "PL", songs())
    fetched = []
    monkeypatch.setattr(spotify_lane, "save_cover",
                        lambda st, url, logger, cancel: fetched.append((st.folder, url, list(fake.downloaded))))
    fake.listing[0]["cover_url"] = "https://i.scdn.co/image/1"
    run_spotify(tmp_path, fake)
    assert fetched == [("PL", "https://i.scdn.co/image/1", ["id1", "id2", "id3"])]


def test_second_spotify_run_skips_everything_it_has(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(), fail={"id2"}))
    again = FakeSpotdl(tmp_path / "PL", songs())
    result, _ = run_spotify(tmp_path, again)
    assert again.downloaded == ["id2"]
    assert result.code == CODE_OK


def test_one_playlist_under_two_links_runs_spotdl_once(tmp_path, monkeypatch):
    lane = make_coord(tmp_path)._spotify_lane()
    ran = []
    monkeypatch.setattr(lane, "run_link", lambda url, i, total: ran.append((url, total)) or LinkResult(
        "spotify", url, url, CODE_OK))
    lane.run([LINK, LINK.split("?")[0]])
    assert ran == [(LINK, 1)]


def test_spotify_failure_is_partial_and_recorded(tmp_path):
    result, coord = run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(), fail={"id3"}))
    assert result.code == CODE_PARTIAL
    assert coord.store.open("spotify", LINK).track("id3")["status"] == FAILED


def test_a_song_thats_in_a_playlist_twice_gets_both_places(tmp_path):
    listing = songs(3)
    listing[2] |= {"url": listing[0]["url"], "song_id": "id1", "name": "Song 1"}
    result, coord = run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", listing, fail=[3]))
    assert result.code == CODE_PARTIAL
    first = tmp_path / "PL" / "(0001) Song 1.mp3"
    first.write_bytes(b"kept")

    fake = FakeSpotdl(tmp_path / "PL", listing)         # it used to be skipped for good
    result, coord = run_spotify(tmp_path, fake)
    third = tmp_path / "PL" / "(0003) Song 1.mp3"
    assert result.code == CODE_OK and fake.downloaded == []         # the first one is copied
    assert first.read_bytes().endswith(b"kept") and third.read_bytes().endswith(b"kept")

    # A reset is there to download again, both of them
    StateStore(tmp_path).reset()
    fake = FakeSpotdl(tmp_path / "PL", listing)
    run_spotify(tmp_path, fake)
    assert fake.downloaded == ["id1", "id2", "id1"]


def test_recovery_goes_for_the_place_that_is_empty(tmp_path):
    listing = songs(3)
    listing[2] |= {"url": listing[0]["url"], "song_id": "id1", "name": "Song 1"}
    coord = make_coord(tmp_path)
    lane, asked = coord._spotify_lane(), []
    fake = FakeSpotdl(tmp_path / "PL", listing, fail=[1])

    def download(link, on_progress=None, on_songs=None):
        fake(link, on_progress, on_songs)
        errors = tmp_path / "errors.txt"
        errors.write_text("https://open.spotify.com/track/id1 - AudioProviderError: x", encoding="utf-8")
        return 0, errors

    lane.downloader.download = download             # type: ignore[method-assign]
    lane.downloader.search_and_download = lambda **kw: asked.append(kw["position"]) or (None, "no")  # type: ignore
    lane.run_link(LINK, 1, 1)
    coord.finisher.close()
    assert asked == [1]


def test_song_in_two_playlists_is_downloaded_once(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    other = "https://open.spotify.com/playlist/OTHER"
    listing = songs(2, "Second")
    listing[0].update(url="https://open.spotify.com/track/id3", song_id="id3", name="Song 3")
    listing[1].update(url="https://open.spotify.com/track/id9", song_id="id9", name="Song 9")
    fake = FakeSpotdl(tmp_path / "Second", listing)
    run_spotify(tmp_path, fake, other)
    assert fake.downloaded == ["id9"]                          # id3 was copied, not fetched
    copied = tmp_path / "Second" / "(0001) Song 3.mp3"
    assert copied.read_bytes().endswith(b"spotdl")

    # Reset Second: spotdl fetches Song 3 anew rather than it being copied in.
    StateStore(tmp_path).open("spotify", other).reset()
    again = FakeSpotdl(tmp_path / "Second", listing)
    run_spotify(tmp_path, again, other)
    assert sorted(again.downloaded) == ["id3", "id9"]
    assert "refresh" not in StateStore(tmp_path).open("spotify", other).track("id3")


def test_the_page_is_told_which_titles_are_made_up(tmp_path):
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/x")
    st.sync_tracks([{"key": "a", "index": 1, "title": "Track 1"}, {"key": "b", "index": 2, "title": ""}])
    sent = [(t["title"], t["placeholder"]) for t in ui_tracks(st)]
    assert sent == [("Track 1", False), ("Track 2", True)]


def test_spotdls_error_lines_name_the_song(tmp_path):
    errors = tmp_path / "errors.txt"
    errors.write_text("2026-12-24\n"
                      "https://open.spotify.com/track/abc123?si=x - AudioProviderError: YT-DLP download error - y\n"
                      "https://open.spotify.com/track/other\n", encoding="utf-8")
    assert read_errors(errors) == {"abc123": "AudioProviderError: YT-DLP download error - y"}


def test_an_error_while_spotdl_runs_doesnt_leave_it_running(tmp_path, monkeypatch):
    started = []

    class Popen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)

    def no_thread(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(base.subprocess, "Popen", Popen)
    monkeypatch.setattr(base.threading, "Thread", no_thread)
    code, _ = SpotifyDownloader(tmp_path, LOG)._download(
        "spotdl", "https://x", [sys.executable, "-c", "import time; time.sleep(60)"])
    assert code == 1 and started[0].wait(timeout=5) is not None


def _child(marker_line):
    """A stand-in for the runner: list songs, wait for the answer, say what it was."""
    return [sys.executable, "-c", f"import sys; print({marker_line!r}, flush=True); "
                                  "print('ANSWER', sys.stdin.readline(), flush=True)"]


def test_a_failed_track_list_stops_spotdl_instead_of_downloading_everything(tmp_path):
    said = []

    def broken(listing):
        raise PermissionError("in use")

    code, _ = SpotifyDownloader(tmp_path, LOG)._download(
        "spotdl", LINK, _child(f'{SONGS_MARKER} [{{"url": "u"}}]'),
        on_progress=lambda event, data: said.append(data.get("line") or data.get("message")), on_songs=broken)
    assert code == 1
    assert 'ANSWER {"abort": true}' in said
    assert "Couldn't prepare the track list (in use). Nothing was downloaded" in said


def test_an_unreadable_song_list_stops_spotdl(tmp_path):
    asked = []
    code, _ = SpotifyDownloader(tmp_path, LOG)._download(
        "spotdl", LINK, _child(f'{SONGS_MARKER} [{{"url": '), on_songs=asked.append)
    assert code == 1 and asked == []


@pytest.mark.parametrize("step", ["claim", "copy", "set_aside"])
def test_a_link_whose_preparation_fails_keeps_its_files_and_record(tmp_path, monkeypatch, step):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    StateStore(tmp_path).reset()
    before = {p.name: p.read_bytes() for p in (tmp_path / "PL").iterdir()}

    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()

    def answering(link, on_progress=None, on_songs=None):
        with pytest.raises(OSError, match="disk full"):      # which base.py answers with "abort"
            on_songs(songs())
        return 1, tmp_path / ".errors" / "none.txt"

    lane.downloader.download = answering            # type: ignore[method-assign]
    real = lane.downloader.set_aside_stale

    def broken(*args, **kwargs):
        if step == "set_aside":
            assert real(*args, **kwargs) == 3       # moved away, and then it fails
            assert not list((tmp_path / "PL").glob("*.mp3"))
        raise OSError("disk full")

    if step == "claim":
        monkeypatch.setattr(spotify_lane, "claim_folder", broken)
    elif step == "copy":
        monkeypatch.setattr(lane, "_copy_duplicates", broken)
    else:
        monkeypatch.setattr(lane.downloader, "set_aside_stale", broken)
    result = lane.run_link(LINK, 1, 1)
    coord.finisher.close()
    assert result.code == CODE_FAILED
    assert {p.name: p.read_bytes() for p in (tmp_path / "PL").iterdir()} == before
    assert [t["status"] for t in coord.store.open("spotify", LINK).ordered()] == [PENDING] * 3


@pytest.mark.parametrize("tidied", [False, True])
def test_a_crash_mid_download_never_costs_the_old_copy(tmp_path, monkeypatch, tidied):
    # The app died while spotdl was converting: the old copies are set aside,
    # song 1 has a stump of a new file, song 2 a whole one, song 3 none.
    monkeypatch.setattr(SpotifyDownloader, "_looks_truncated",
                        staticmethod(lambda path, ms: path.stat().st_size < 10))
    d = SpotifyDownloader(tmp_path, LOG)
    tracks = d.tracks_from_songs(songs(), "playlist")
    folder = tmp_path / "PL"
    for i in (1, 2, 3):
        old_file(folder, f"({i:04d}) Song {i}.mp3", data=b"the old, whole song")
    d.prepare_state(StateStore(tmp_path), LINK, "PL", "PL", tracks)
    StateStore(tmp_path).reset()
    st = StateStore(tmp_path).open("spotify", LINK)
    assert d.set_aside_stale(st, "PL", tracks) == (3, set())
    name = "({0:04d}) Song {0}.mp3" if tidied else "{0} Song {0} - A.mp3"
    (folder / name.format(1)).write_bytes(b"new")
    (folder / name.format(2)).write_bytes(b"the new, whole song")

    # The next run, on which spotdl gets nowhere
    run_spotify(tmp_path, FakeSpotdl(folder, songs(), fail={"id1", "id2", "id3"}))
    have = {key: p.read_bytes() for key, p in d.match_files("PL", tracks).items()}
    assert have == {"id1": b"the old, whole song", "id2": b"the new, whole song", "id3": b"the old, whole song"}
    assert len(list(folder.iterdir())) == 3


def test_a_file_open_in_another_program_is_left_alone_until_the_next_run(tmp_path, monkeypatch, caplog):
    folder = tmp_path / "PL"
    run_spotify(tmp_path, FakeSpotdl(folder, songs()))
    StateStore(tmp_path).reset()
    [held] = folder.glob("*Song 2*")
    before = held.read_bytes()
    move = Path.replace

    def locked(self, target):       # what Windows says while CopyTrans has it open
        if self == held:
            raise PermissionError("the file is being used by another process")
        return move(self, target)

    with monkeypatch.context() as m:
        m.setattr(Path, "replace", locked)
        fake = FakeSpotdl(folder, songs())
        result, _ = run_spotify(tmp_path, fake)
    assert result.code == CODE_PARTIAL and fake.downloaded == ["id1", "id3"]
    assert held.read_bytes() == before and "can't be moved" in caplog.text
    t = StateStore(tmp_path).open("spotify", LINK).track("id2")
    assert t["status"] == "failed" and "another program" in t["error"]

    fake = FakeSpotdl(folder, songs())
    result, _ = run_spotify(tmp_path, fake)
    assert result.code == 0 and fake.downloaded == ["id2"]


class FakeYoutubeDL:
    """yt-dlp's part of a recovery: one search result, then a download."""

    add_post_processor = staticmethod(lambda *a, **kw: None)
    outcome: Exception | None = None

    def __init__(self, params):
        self.params = params

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, url, download):
        if not download:
            return {"entries": [{"id": "v", "url": "https://youtu.be/v", "title": "Artist - 100% Real",
                                 "channel": "Artist", "duration": 200}]}
        name = self.params["outtmpl"]["default"] % {"ext": "m4a"}
        path = Path(self.params["paths"]["home"]) / name
        path.with_name(path.name + ".part").write_bytes(b"half")
        if self.outcome is not None:
            raise self.outcome
        path.with_name(path.name + ".part").replace(path)
        return {"requested_downloads": [{"filepath": str(path)}]}


@pytest.mark.parametrize("outcome, why", [
    (None, ""), (DownloadError("ERROR: HTTP Error 403"), "403"), (DownloadCancelled("Cancelled"), "stopped")])
def test_a_recovered_song_replaces_nothing_until_it_is_complete(tmp_path, monkeypatch, outcome, why):
    d = SpotifyDownloader(tmp_path, LOG)
    monkeypatch.setattr(youtube.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(FakeYoutubeDL, "outcome", outcome)
    old = old_file(tmp_path / "PL", "03 100% Real - Artist.m4a")
    found, said = d.search_and_download("100% Real", ["Artist"], "PL", position=3, duration=200)
    assert (found is not None) is (outcome is None) and why in said
    assert old.read_bytes() == (b"half" if outcome is None else b"old")
    assert list(old.parent.iterdir()) == [old]          # no leftovers


def test_the_search_knows_a_song_is_explicit(tmp_path):
    listing = [{**s, "explicit": i == 1} for i, s in enumerate(songs(2))]
    tracks = SpotifyDownloader.tracks_from_songs(listing, "playlist")
    st = StateStore(tmp_path).open("spotify", LINK)
    st.sync_tracks(tracks)
    assert [t["explicit"] for t in st.ordered()] == [False, True]
    d, asked = SpotifyDownloader(tmp_path, LOG), []
    d.matcher.find = lambda want, exclude: asked.append((want.explicit, exclude)) or (None, None)   # type: ignore
    d.search_and_download("Song", ["A"], "PL", explicit=True, exclude={"x"})
    assert asked == [(True, {"x"})]


def test_a_close_match_is_kept_for_the_owner_to_look_at(tmp_path):
    lane = make_coord(tmp_path)._spotify_lane()
    st = lane.store.open("spotify", LINK)
    tracks = SpotifyDownloader.tracks_from_songs(songs(1), "playlist")
    st.sync_tracks(tracks)
    [t] = st.ordered()
    st.note(t["key"], not_these=["no"])
    close, asked = Scored(Candidate("https://youtu.be/x", "Song 1 (Live)", "A", 180, id="x"), 0.6), []
    lane.downloader.matcher.find = lambda want, exclude: asked.append(exclude) or (None, close)     # type: ignore
    lane._search(spotify_lane._Link(LINK, "playlist", "PL", folder="PL", st=st, tracks=tracks), [("id1", tracks[0])])
    assert asked == [{"no"}] and [c["id"] for c in st.track(t["key"])["close"]] == ["x"]


@pytest.mark.parametrize("answers, tried", [
    ("xxx", ["1", "2", "3"]),                           # YouTube is refusing: stop asking
    ("xx-xx-", ["1", "2", "3", "4", "5", "6"]),         # it answers in between: carry on
])
def test_recovery_stops_when_youtube_stops_answering(tmp_path, caplog, answers, tried):
    lane = make_coord(tmp_path)._spotify_lane()
    asked = []

    def search(title, **kwargs):
        asked.append(title)
        if answers[len(asked) - 1] == "x":
            raise spotify.SearchError("the YouTube search failed (Sign in to confirm you're not a bot)")
        return None, "nothing for it on YouTube"

    lane.downloader.search_and_download = search            # type: ignore[method-assign]
    ln = spotify_lane._Link(LINK, "playlist", "PL", folder="PL", errors_file=tmp_path / "errors.txt",
                            tracks=[{"key": str(i), "id": f"id{i}", "title": str(i), "index": i}
                                    for i in range(1, 7)])
    ln.errors_file.write_text("".join(f"https://open.spotify.com/track/id{i} - AudioProviderError: x\n"
                                      for i in range(1, 7)), encoding="utf-8")
    lane._recover(ln)
    assert asked == tried
    assert ("leaving the other 3 failed track(s)" in caplog.text) is (len(tried) == 3)


def test_a_recovered_song_is_recorded_with_where_it_came_from(tmp_path):
    # Only SoundCloud's were, so nothing could ask later whether it is the right song (#46)
    coord = make_coord(tmp_path)
    lane = coord._spotify_lane()
    listed = [{**s, "cover_url": f"https://i.scdn.co/image/{s['song_id']}"} for s in songs()]
    coord.finisher.covers = lambda url: b"\xff\xd8\xff" + url.encode()
    tracks = SpotifyDownloader.tracks_from_songs(listed, "playlist")
    lane.downloader.prepare_state(lane.store, LINK, "PL", "PL", tracks)
    found = Scored(Candidate("https://youtu.be/x", "A - Song 1", "A"), 0.9)

    def search(title, playlist_dir, **kwargs):
        path = tmp_path / playlist_dir / "1 Song 1 - A.mp3"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
        return found, ""
    lane.downloader.search_and_download = search            # type: ignore[method-assign]
    st = lane.store.open("spotify", LINK)
    ln = spotify_lane._Link(LINK, "playlist", "PL", st=st, folder="PL", errors_file=tmp_path / "errors.txt",
                            tracks=st.ordered(), exit_code=0, ended=time.time())
    ln.errors_file.write_text("https://open.spotify.com/track/id1 - AudioProviderError: x\n", encoding="utf-8")
    lane._recover(ln)
    lane._settle(ln)
    assert st.track("id1")["status"] == DONE and st.track("id1")["match"] == found.record()
    assert not any(t.get("match") for t in st.ordered() if t["key"] != "id1")
    coord.finisher.close()
    # and shows Spotify's cover, not a frame of the video (#396)
    assert read_cover(st.file_path(st.track("id1"))) == b"\xff\xd8\xffhttps://i.scdn.co/image/id1"


def _cut(path, tracks, tmp_path, **kwargs):
    d = SpotifyDownloader(tmp_path, LOG)
    d.prepare_state(StateStore(tmp_path), LINK, "PL", "PL", tracks)
    StateStore(tmp_path).reset()                            # or it counts as done already
    st = StateStore(tmp_path).open("spotify", LINK)
    d.reconcile(st, "PL", tracks, time.time() - 600, None, completed=False, check_truncation=True, **kwargs)
    return st.track("id1")["status"], path.exists()


def test_a_file_in_use_is_not_a_damaged_one(tmp_path, monkeypatch):
    tracks = SpotifyDownloader.tracks_from_songs(songs(), "playlist")
    path, real, tries = tmp_path / "PL" / "1 Song 1 - A.mp3", Path.open, []
    path.parent.mkdir()
    path.write_bytes(b"a song")

    def in_use(self, *args, **kwargs):
        if self == path:
            tries.append(self)
            raise PermissionError("in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", in_use)
    monkeypatch.setattr("src.downloaders.spotify.time.sleep", lambda s: None)
    assert _cut(path, tracks, tmp_path) == (DONE, True) and len(tries) == 2


def test_stop_only_looks_at_what_spotdl_was_writing(tmp_path):
    tracks = SpotifyDownloader.tracks_from_songs(songs(), "playlist")
    path = tmp_path / "PL" / "1 Song 1 - A.mp3"
    path.parent.mkdir()
    path.write_bytes(b"shorter than Spotify's")
    stopped = time.time()
    os.utime(path, (stopped - 120, stopped - 120))          # finished two minutes before Stop
    assert _cut(path, tracks, tmp_path, written_since=stopped - 30) == (DONE, True)
    os.utime(path, (stopped - 1, stopped - 1))
    assert _cut(path, tracks, tmp_path, written_since=stopped - 30) == (PENDING, False)


@pytest.mark.slow
def test_stop_waits_for_the_track_list_that_is_being_prepared(tmp_path):
    # It moves old files out of the way: what puts them back has to come after it.
    d, done = SpotifyDownloader(tmp_path, LOG), []

    def prepare(listing):
        d.cancel.set()
        time.sleep(6)                           # longer than Stop used to wait
        done.append(True)
        return {"skip": []}

    code, _ = d._download("spotdl", "https://x", _child("@@MULTIMP3_SONGS@@ []"), on_songs=prepare)
    assert code == 130 and done


def _names_after_reset(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    StateStore(tmp_path).reset()
    for p in (tmp_path / "PL").iterdir():
        os.utime(p, (1e9, 1e9))
    return sorted(p.name for p in (tmp_path / "PL").iterdir())


def test_after_stop_nothing_is_moved_out_of_the_way(tmp_path, monkeypatch):
    names, coord = _names_after_reset(tmp_path), make_coord(tmp_path)
    lane, moved = coord._spotify_lane(), []
    monkeypatch.setattr(lane.downloader, "set_aside_stale", lambda *args: moved.append(args) or (0, set()))

    def download(link, on_progress=None, on_songs=None):
        coord.cancel.set()
        assert on_songs(songs()) == {"abort": True}
        return 130, None

    lane.downloader.download = download         # type: ignore[method-assign]
    lane.run_link(LINK, 1, 1)
    coord.finisher.close()
    assert not moved and sorted(p.name for p in (tmp_path / "PL").iterdir()) == names


def test_old_files_go_back_even_when_the_lane_crashes(tmp_path, monkeypatch):
    names, coord = _names_after_reset(tmp_path), make_coord(tmp_path)
    lane = coord._spotify_lane()
    lane.downloader.download = FakeSpotdl(tmp_path / "PL", songs(), fail={"id1", "id2", "id3"})  # type: ignore
    seen = []

    def crash(*args, **kwargs):
        seen.append(list((tmp_path / "PL").iterdir()))
        raise RuntimeError("a bug")

    monkeypatch.setattr(lane.downloader, "reconcile", crash)
    assert lane.run_link(LINK, 1, 1).code == CODE_FAILED
    coord.finisher.close()
    assert seen == [[]] and sorted(p.name for p in (tmp_path / "PL").iterdir()) == names


def test_the_second_disc_of_an_album_counts_on(tmp_path):
    album = songs(5, "Album")
    for s, (disc, number, name) in zip(album, [(1, 1, "Intro"), (1, 3, "Home"), (2, 1, "Intro Again"),
                                               (2, 2, "Away"), (3, 1, "Outro")], strict=True):
        s.update(disc_number=disc, track_number=number, name=name, isrc=f"X{number}", year=2024)
    link = "https://open.spotify.com/album/abc"
    d = SpotifyDownloader(tmp_path, LOG)

    # As it was: two songs with number 1, on record as done
    st = StateStore(tmp_path).open("spotify", link)
    st.update_meta(name="Album", folder="Album", url=link)
    st.sync_tracks([{**t, "file_index": s["track_number"]}
                    for t, s in zip(d.tracks_from_songs(album, "album"), album, strict=True)])
    for t in st.ordered():
        name = f"({t['file_index']:04d}) {t['title']}.mp3"
        st.mark(t["key"], DONE, file=old_file(tmp_path / "Album", name))

    tracks = d.tracks_from_songs(album, "album")
    assert [t["file_index"] for t in tracks] == [1, 3, 4, 5, 6]
    assert [t["file_index"] for t in d.tracks_from_songs(album, "playlist")] == [1, 2, 3, 4, 5]
    st = d.prepare_state(StateStore(tmp_path), link, "Album", "Album", tracks)
    assert d.to_skip(st, tracks) == [0, 1, 2, 3, 4]             # nothing is downloaded again
    tidy_playlist(st, since=time.time())
    assert sorted(p.name for p in (tmp_path / "Album").iterdir()) == [
        "(0001) Intro.mp3", "(0003) Home.mp3", "(0004) Intro Again.mp3", "(0005) Away.mp3", "(0006) Outro.mp3"]
    assert {k: st.track("id3")[k] for k in ("disc", "isrc", "year")} == {"disc": 2, "isrc": "X1", "year": 2024}


def test_spotdls_own_file_of_a_second_disc_is_found(tmp_path):
    album = songs(4, "Album")
    for s, (disc, number) in zip(album, [(1, 1), (1, 2), (2, 1), (2, 2)], strict=True):
        s.update(disc_number=disc, track_number=number)
        old_file(tmp_path / "Album", f"{number:02d} {s['name']} - A.m4a")
    d = SpotifyDownloader(tmp_path, LOG)
    found = d.match_files("Album", d.tracks_from_songs(album, "album"))
    assert {k: p.name for k, p in found.items()} == {
        "id1": "01 Song 1 - A.m4a", "id2": "02 Song 2 - A.m4a",
        "id3": "01 Song 3 - A.m4a", "id4": "02 Song 4 - A.m4a"}


def test_spotdl_is_told_to_leave_an_ignored_song(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(), fail={"id2"}))
    st = StateStore(tmp_path).open("spotify", LINK)
    [failed] = [t for t in st.ordered() if t["status"] != DONE]
    st.mark(failed["key"], IGNORED)
    st.save()
    fake = FakeSpotdl(tmp_path / "PL", songs())
    result, coord = run_spotify(tmp_path, fake)
    s = coord.store.open("spotify", LINK).summary()
    assert result.code == CODE_OK and not fake.downloaded
    assert (s["done"], s["total"], s["ignored"]) == (2, 2, 1)


# ── YouTube refuses spotdl's songs (#369) ─────────────────────────────

# As spotdl printed it on 2026-12-29, broken at 80 characters
REFUSED_LINES = ["AudioProviderError: ERROR: ERROR: ERROR: [youtube] zpIpspIEaNc: Sign in to     ",
                 "confirm you’re not a bot. This helps protect our community. Use                ",
                 "--cookies-from-browser or --cookies for the authentication. See                "]


def test_three_refusals_in_a_row_are_noticed_and_a_song_in_between_starts_over():
    out = SpotdlOutput()
    for line in [*REFUSED_LINES * 2, 'Downloaded "A - B": https://youtu.be/x', *REFUSED_LINES * 2]:
        out.watch(line)
    assert not out.turned_away
    for line in ["A - I'm Not a Bot: Searching for song", "A - I'm Not a Bot: Downloading"] * 3:
        out.watch(line)
    assert not out.turned_away
    out.watch(" ".join(REFUSED_LINES))          # on one line, should spotdl stop breaking them
    assert out.turned_away


def test_spotdl_is_stopped_when_youtube_refuses(tmp_path):
    code = (f"import sys, time; print({SONGS_MARKER!r} + ' []', flush=True); sys.stdin.readline(); "
            f"print({chr(10).join(REFUSED_LINES * 3)!a}, flush=True); time.sleep(120)")
    began = time.monotonic()
    done, _ = SpotifyDownloader(tmp_path, LOG)._download(
        "spotdl", LINK, [sys.executable, "-X", "utf8", "-c", code], on_songs=lambda songs: {"skip": []})
    assert done == base.REFUSED and time.monotonic() - began < 60


@pytest.mark.parametrize("linked", [False, True])
def test_the_limiter_or_the_account_hears_of_it(tmp_path, monkeypatch, linked):
    coord = make_coord(tmp_path)
    if linked:
        monkeypatch.setattr(youtube_account, "_usable", lambda: "the sign-in")
    downloader = coord._spotify_lane().downloader
    asked_with = []

    def spotdl(name, link, cmd, **kwargs):
        asked_with.append("--cookie-file" in cmd)
        return base.REFUSED, tmp_path / "none.txt"

    monkeypatch.setattr(downloader, "_download", spotdl)
    monkeypatch.setattr(spotify, "spotdl_command", lambda: "spotdl")
    assert downloader.download(LINK)[0] == (base.SIGN_IN if linked else base.REFUSED)
    assert (coord._limiter("youtube").snapshot()["paused_for"] > 0) is not linked
    # A second time: with the account now, and when that is refused too, everything waits
    assert downloader.download(LINK)[0] == base.REFUSED
    assert asked_with == [False, linked] and coord._limiter("youtube").snapshot()["paused_for"] > 0


class RefusedSpotdl(FakeSpotdl):
    """YouTube gives it one song and refuses the next ones, as often as `codes` says. It is
    stopped while it writes another one."""

    def __init__(self, folder, listing, *codes):
        super().__init__(folder, listing)
        self.codes, self.asked_for, self.aborted = list(codes), [], 0

    def __call__(self, link, on_progress=None, on_songs=None):
        code = self.codes.pop(0) if self.codes else 0
        whole = self.listing

        def answer(listing):
            reply = on_songs(listing)
            if reply.get("abort"):
                self.aborted += 1
                return {"skip": range(len(listing))}
            left = [i for i in range(len(listing)) if i not in reply["skip"]]
            self.asked_for.append([whole[i]["song_id"] for i in left])
            return {**reply, "skip": {*reply["skip"], *(left[1:] if code else [])}}

        _, errors = super().__call__(link, on_progress, answer)
        if code:
            (self.folder / "2 Song 2 - A.mp3").write_bytes(b"half")
        return (3 if self.aborted else code), errors


@pytest.fixture
def half_is_cut_off(monkeypatch):
    monkeypatch.setattr(SpotifyDownloader, "_looks_truncated",
                        staticmethod(lambda path, duration_ms: path.read_bytes() == b"half"))


def _after_a_reset(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    for p in (tmp_path / "PL").glob("*.mp3"):
        os.utime(p, (time.time() - 3600,) * 2)
    StateStore(tmp_path).reset()


def test_what_youtube_refused_stays_to_do_and_no_old_copy_is_lost(tmp_path, caplog, half_is_cut_off):
    _after_a_reset(tmp_path)
    caplog.set_level(logging.INFO)
    result, coord = run_spotify(tmp_path, RefusedSpotdl(tmp_path / "PL", songs(), base.REFUSED))
    assert result.code == CODE_PARTIAL
    assert [t["status"] for t in coord.store.open("spotify", LINK).ordered()] == [DONE, PENDING, PENDING]
    assert sorted(p.name for p in (tmp_path / "PL").glob("*.mp3")) == [
        "(0001) Song 1.mp3", "(0002) Song 2.mp3", "(0003) Song 3.mp3"]
    assert b"half" not in {p.read_bytes() for p in (tmp_path / "PL").glob("*.mp3")}
    assert caplog.text.count("so 2 song(s) stay to do") == 1


def test_with_a_linked_account_spotdl_goes_on_with_the_rest(tmp_path, half_is_cut_off):
    _after_a_reset(tmp_path)
    fake = RefusedSpotdl(tmp_path / "PL", songs(), base.SIGN_IN)
    result, coord = run_spotify(tmp_path, fake)
    assert result.code == CODE_OK and fake.asked_for == [["id1", "id2", "id3"], ["id2", "id3"]]
    assert coord.store.open("spotify", LINK).summary()["done"] == 3
    assert not list((tmp_path / ".partial").rglob("*.mp3"))


@pytest.mark.parametrize("refusals", [1, 3])
def test_the_next_playlist_waits_for_youtubes_pause_before_a_file_moves(tmp_path, refusals):
    _after_a_reset(tmp_path)
    coord, now, there = make_coord(tmp_path), [0.0], []
    limiter = coord._limiter("youtube")
    limiter._clock = lambda: now[0]

    def wait(seconds, cancel):
        there.append(len(list((tmp_path / "PL").glob("*.mp3"))))
        now[0] += seconds
        return False

    limiter._wait = wait
    for _ in range(refusals):
        now[0] += 1000
        limiter.on_rate_limited()
    fake, lane = RefusedSpotdl(tmp_path / "PL", songs()), coord._spotify_lane()
    lane.downloader.download = fake
    result = lane.run_link(LINK, 1, 1)
    coord.finisher.close()
    if refusals == 1:
        assert len(there) == 60 and set(there) == {3} and result.code == CODE_OK
    else:                               # it keeps refusing: the next run, and nothing was touched
        assert not there and fake.aborted == 1 and result.code == CODE_PARTIAL
        assert len(list((tmp_path / "PL").glob("*.mp3"))) == 3


def test_a_playlist_that_has_everything_waits_for_nothing(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    coord = make_coord(tmp_path)
    coord._limiter("youtube").on_rate_limited()
    lane = coord._spotify_lane()
    lane.downloader.download = FakeSpotdl(tmp_path / "PL", songs())
    began = time.monotonic()
    assert lane.run_link(LINK, 1, 1).code == CODE_OK and time.monotonic() - began < 30
    coord.finisher.close()
