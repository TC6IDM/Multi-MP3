from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TRCK

from src.dedupe import DoneIndex, copy_track
from src.state import DONE, StateStore


def test_copy_retags_album_and_track_for_the_new_playlist(tmp_path):
    src = tmp_path / "A" / "0012 U - Song.mp3"
    src.parent.mkdir()
    src.write_bytes(b"")
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Song"))
    tags.add(TALB(encoding=3, text="First Playlist"))
    tags.add(TRCK(encoding=3, text="12"))
    tags.save(src)

    dst = copy_track(src, tmp_path / "B" / "(0003) Song.mp3",
                     {"TALB": "Second Playlist", "TRCK": "3", "TSOT": "(0003) Song"})
    copied, original = ID3(dst), ID3(src)
    assert str(copied["TALB"]) == "Second Playlist" and str(copied["TRCK"]) == "3"
    assert str(copied["TIT2"]) == "Song" and str(copied["TSOT"]) == "(0003) Song"
    assert str(original["TALB"]) == "First Playlist"            # untouched
    assert not list((tmp_path / "B").glob(".*copying"))


def test_a_copy_waits_for_a_player_to_let_go_of_the_old_file(tmp_path, monkeypatch):
    from src import songfile

    src, dst = tmp_path / "a.mp3", tmp_path / "b.mp3"
    src.write_bytes(b"new")
    dst.write_bytes(b"old")
    real, tries = songfile.os.replace, []

    def locked_once(a, b):
        tries.append(b)
        if len(tries) == 1:
            raise PermissionError("in use")
        real(a, b)

    monkeypatch.setattr(songfile.os, "replace", locked_once)
    monkeypatch.setattr(songfile.time, "sleep", lambda s: None)
    copy_track(src, dst)
    assert len(tries) == 2 and dst.read_bytes() == b"new"


def test_done_index_finds_tracks_from_other_playlists_only(tmp_path):
    store = StateStore(tmp_path)
    st = store.open("soundcloud", "https://soundcloud.com/a/sets/one")
    st.update_meta(folder="One")
    st.sync_tracks([{"key": "111", "index": 1, "id": "111"}])
    f = tmp_path / "One" / "0001 x.mp3"
    f.parent.mkdir()
    f.write_bytes(b"x")
    st.mark("111", DONE, file=f)

    idx = DoneIndex(StateStore(tmp_path))
    assert idx.find("soundcloud", "111") == f
    assert idx.find("soundcloud", "111", not_in=tmp_path / "One") is None
    assert idx.find("youtube", "111") is None
    f.unlink()
    assert idx.find("soundcloud", "111") is None                # deleted since


def test_done_index_follows_moved_files(tmp_path):
    store = StateStore(tmp_path)
    st = store.open("soundcloud", "https://soundcloud.com/a/sets/one")
    st.update_meta(folder="One")
    st.sync_tracks([{"key": "111", "index": 1, "id": "111"}])
    old = tmp_path / "One" / "0001 U - x.mp3"
    old.parent.mkdir()
    old.write_bytes(b"x")
    st.mark("111", DONE, file=old)
    idx = DoneIndex(StateStore(tmp_path))

    new = old.with_name("(0001) x.mp3")
    old.rename(new)
    idx.moved(old, new)
    assert idx.find("soundcloud", "111") == new


def test_copy_track_cleans_up_the_partial_copy_when_copying_fails(tmp_path, monkeypatch):
    import src.dedupe as dedupe

    src_file = tmp_path / "A" / "0001 U - Song.mp3"
    src_file.parent.mkdir()
    src_file.write_bytes(b"source")
    dst = tmp_path / "B" / "(0001) Song.mp3"

    def fail_after_partial(source, target):
        Path(target).write_bytes(b"part")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(dedupe.shutil, "copy2", fail_after_partial)
    with pytest.raises(OSError):
        copy_track(src_file, dst, {"TALB": "Second Playlist"})
    assert not dst.exists()
    assert not list(dst.parent.glob(".*copying"))          # no partial temp file lingers


def test_done_index_drop_stops_trusting_a_source(tmp_path):
    store = StateStore(tmp_path)
    st = store.open("soundcloud", "https://soundcloud.com/a/sets/one")
    st.update_meta(folder="One")
    st.sync_tracks([{"key": "111", "index": 1, "id": "111"}])
    f = tmp_path / "One" / "0001 x.mp3"
    f.parent.mkdir()
    f.write_bytes(b"x")
    st.mark("111", DONE, file=f)
    idx = DoneIndex(StateStore(tmp_path))
    assert idx.find("soundcloud", "111") == f

    idx.drop("soundcloud", "111", f)
    assert idx.find("soundcloud", "111") is None
    idx.drop("soundcloud", "111", f)                       # dropping twice is a no-op


def test_a_source_renamed_during_the_copy_is_still_trusted(tmp_path):
    # Another playlist's tidying can rename the file between find() and the copy.
    old, new = tmp_path / "One" / "0001 x.mp3", tmp_path / "One" / "(0001) x.mp3"
    new.parent.mkdir()
    new.write_bytes(b"x")
    idx = DoneIndex(StateStore(tmp_path))
    idx.add("soundcloud", "111", old)
    idx.moved(old, new)
    idx.drop("soundcloud", "111", old)                     # the copy of the old name failed
    assert idx.find("soundcloud", "111") == new


def test_the_index_follows_a_file_through_its_renames(tmp_path):
    a, b, c = (tmp_path / f"{n}.mp3" for n in "abc")
    c.write_bytes(b"x")
    idx = DoneIndex(StateStore(tmp_path))
    idx.add("youtube", "1", a)
    idx.add("youtube", "2", a)
    idx.add("youtube", "1", tmp_path / "later.mp3")         # the first copy stays
    idx.moved(a, b)
    idx.moved(tmp_path / "unknown.mp3", a)
    idx.moved(b, c)
    assert idx.find("youtube", "1") == idx.find("youtube", "2") == c
    idx.drop("youtube", "1", c)
    idx.moved(c, a)
    assert idx.find("youtube", "1") is None and len(idx) == 1
