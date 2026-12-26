"""The .m3u8 beside each playlist's folder — offline."""

import logging

import pytest

from src import playlist_file
from src.playlist_file import MARK, write_playlist
from src.state import DONE, StateStore
from tests.test_engine import LINK, FakeYdl, make_engine
from tests.test_folders import YT, record
from tests.test_spotify_state import FakeSpotdl, run_spotify, songs

LOG = logging.getLogger("test-playlist-file")


def listed(path):
    """The songs an .m3u8 names, each of which has to be there."""
    found = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("#")]
    assert all((path.parent / line).is_file() for line in found)
    return found


def test_the_songs_are_listed_in_playlist_order_with_paths_that_can_move(tmp_path):
    st = record(tmp_path, YT + "A", ["Zebra", "Inéz", "Apple"])
    st.mark("t2", DONE, duration_ms=61_400, artists=["Ann"], save=False)
    write_playlist(st, LOG)
    lines = (tmp_path / "Music.m3u8").read_text(encoding="utf-8").splitlines()
    assert lines[:3] == ["#EXTM3U", MARK, "#PLAYLIST:Music"]
    assert listed(tmp_path / "Music.m3u8") == [
        "Music/(0001) Zebra.mp3", "Music/(0002) Inéz.mp3", "Music/(0003) Apple.mp3"]
    assert "#EXTINF:61,Ann - Inéz" in lines and "#EXTINF:-1,Zebra" in lines


def test_only_songs_that_are_there_and_a_reset_changes_nothing(tmp_path):
    st = record(tmp_path, YT + "A", ["One", "Two"])
    (tmp_path / "Music" / "(0001) One.mp3").unlink()
    write_playlist(st, LOG)
    assert listed(tmp_path / "Music.m3u8") == ["Music/(0002) Two.mp3"]
    # Until its replacement is here, the old file is the song.
    st.reset()
    write_playlist(st, LOG)
    assert listed(tmp_path / "Music.m3u8") == ["Music/(0002) Two.mp3"]


def test_a_name_that_starts_with_a_hash_is_not_a_comment(tmp_path):
    write_playlist(record(tmp_path, YT + "A", ["One"], folder="#1 Hits"), LOG)
    assert listed(tmp_path / "#1 Hits.m3u8") == ["./#1 Hits/(0001) One.mp3"]


def test_a_playlist_file_that_is_not_ours_is_left_alone(tmp_path):
    st = record(tmp_path, YT + "A", ["One"])
    mine = tmp_path / "Music.m3u8"
    mine.write_text("#EXTM3U\nMusic/(0001) One.mp3\n", encoding="utf-8")
    before = mine.read_bytes()
    write_playlist(st, LOG)
    assert mine.read_bytes() == before


def test_nothing_is_written_when_nothing_changed(tmp_path, monkeypatch):
    st = record(tmp_path, YT + "A", ["One"])
    write_playlist(st, LOG)
    monkeypatch.setattr(playlist_file, "write_safely", lambda *a: pytest.fail("written again"))
    write_playlist(st, LOG)


def test_a_playlist_with_no_songs_yet_gets_no_file(tmp_path):
    write_playlist(record(tmp_path, YT + "A", ["One"], write=False), LOG)
    assert not list(tmp_path.glob("*.m3u8"))


@pytest.mark.parametrize("taken", [False, True])
def test_a_renamed_playlist_takes_its_file_along(tmp_path, taken):
    st = record(tmp_path, YT + "A", ["One"])
    write_playlist(st, LOG)
    if taken:       # another playlist has the old name by now, and the file with it
        old = record(tmp_path, YT + "B", ["Other"], prefix="u")
    (tmp_path / "New").mkdir()
    (tmp_path / "Music" / "(0001) One.mp3").rename(tmp_path / "New" / "(0001) One.mp3")
    st.update_meta(name="New", folder="New")
    st.mark("t1", DONE, file=tmp_path / "New" / "(0001) One.mp3", save=False)
    if taken:
        write_playlist(old, LOG)
    write_playlist(st, LOG)
    assert listed(tmp_path / "New.m3u8") == ["New/(0001) One.mp3"]
    assert (tmp_path / "Music.m3u8").exists() is taken


def test_a_disk_that_refuses_is_a_warning_and_the_run_goes_on(tmp_path, monkeypatch, caplog):
    def refuse(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(playlist_file, "write_safely", refuse)
    write_playlist(record(tmp_path, YT + "A", ["One"]), LOG)
    assert "disk full" in caplog.text


def test_a_run_writes_it_for_the_engines_playlists(tmp_path):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=2)
    engine.run([LINK])
    assert len(listed(tmp_path / "Test Set.m3u8")) == 2


def test_a_run_writes_it_for_spotify(tmp_path):
    _, coord = run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(2)))
    assert listed(tmp_path / "PL.m3u8") == ["PL/(0001) Song 1.mp3", "PL/(0002) Song 2.mp3"]
    # And a new process reads which file it was from the record
    st = StateStore(tmp_path).all()[0]
    assert st.data["playlist_file"] == "PL.m3u8"
    assert "#EXTINF:180,A - Song 1" in (tmp_path / "PL.m3u8").read_text(encoding="utf-8")
