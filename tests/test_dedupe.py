import logging
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPOS, TRCK

from src.dedupe import DoneIndex, copy_duplicate, copy_track
from src.naming import plan_for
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


# ── The same song from another provider (#50) ───────────────────────────

SONG = {"title": "Paper Hearts", "artists": ["Mara Ellis", "Juno"], "duration_ms": 201_000}


def _done(root, provider, link, folder, song, name):
    store = StateStore(root)
    st = store.open(provider, link)
    st.update_meta(name=folder, folder=folder)
    st.sync_tracks([{"key": "s1", "id": "s1", "index": 7, **song}])
    path = root / folder / name
    path.parent.mkdir()
    tags = ID3()
    for frame in (TIT2(encoding=3, text=song["title"]), TALB(encoding=3, text="The Real Album"),
                  TPE1(encoding=3, text="Mara Ellis"), TPOS(encoding=3, text="2/2"), TRCK(encoding=3, text="9")):
        tags.add(frame)
    tags.save(path, v2_version=3)
    st.mark("s1", DONE, file=path)
    return path


def _upload(root, provider="soundcloud", **song):
    st = StateStore(root).open(provider, "https://soundcloud.com/a/sets/gym")
    st.update_meta(name="Gym", folder="Gym", album_artist="Me")
    st.sync_tracks([{"key": "u1", "id": "u1", "index": 3, **song}])
    return st


def _copy(root, st):
    return copy_duplicate(DoneIndex(StateStore(root)), st, st.track("u1"), "Gym", logging.getLogger("t"))


@pytest.mark.parametrize("provider", ["soundcloud", "youtube"])
def test_a_song_spotify_has_is_copied_into_the_other_playlist(tmp_path, provider):
    src = _done(tmp_path, "spotify", "https://open.spotify.com/playlist/x", "Mix", SONG, "(0007) Paper Hearts.mp3")
    before = src.read_bytes()
    st = _upload(tmp_path, provider, title="Mara Ellis - Paper Hearts (Official Audio)", artists=["Some Label"],
                 duration_ms=202_400)
    found, copy = _copy(tmp_path, st)
    assert found == src and src.read_bytes() == before
    tags = ID3(copy)
    # This playlist's place in it, and no "disc 2" that would split it up
    assert copy == tmp_path / "Gym" / "(0003) Paper Hearts.mp3"
    assert [str(tags[f]) for f in ("TALB", "TPE2", "TRCK")] == ["Gym", "Me", "3"] and "TPOS" not in tags
    t = st.track("u1")
    assert t["status"] == DONE and t["spotify_id"] == "s1"


@pytest.mark.parametrize("upload", [
    {"title": "Paper Hearts", "artists": ["Mara Ellis"], "duration_ms": 215_000},           # another edit
    {"title": "Paper Hearts", "artists": ["Mara Ellis"], "duration_ms": 0},                 # nobody knows
    {"title": "Paper Hearts", "artists": ["Somebody Else"], "duration_ms": 201_000},
    {"title": "Other Guy - Paper Hearts", "artists": ["Some Label"], "duration_ms": 201_000},
    {"title": "Paper Hearts (Remix)", "artists": ["Mara Ellis"], "duration_ms": 201_000},
    {"title": "Paper Hearts [slowed + reverb]", "artists": ["Mara Ellis"], "duration_ms": 201_000},
    {"title": "Paper Hearts Pt. 2", "artists": ["Mara Ellis"], "duration_ms": 201_000},
    {"title": "Paper Planes", "artists": ["Mara Ellis"], "duration_ms": 201_000},
    {"title": "", "artists": [], "duration_ms": 201_000},
])
def test_any_doubt_means_downloading_it(tmp_path, upload):
    _done(tmp_path, "spotify", "https://open.spotify.com/playlist/x", "Mix", SONG, "(0007) Paper Hearts.mp3")
    assert _copy(tmp_path, _upload(tmp_path, **upload)) is None


def test_a_live_song_isnt_the_studio_one(tmp_path):
    live = {**SONG, "title": "Paper Hearts - Live at Wembley"}
    _done(tmp_path, "spotify", "https://open.spotify.com/playlist/x", "Mix", live, "(0007) Paper Hearts.mp3")
    assert _copy(tmp_path, _upload(tmp_path, title="Paper Hearts", artists=["Mara Ellis"], duration_ms=201_000)) is None


def test_an_upload_never_goes_into_a_spotify_playlist(tmp_path):
    _done(tmp_path, "soundcloud", "https://soundcloud.com/a/sets/b", "Mix", SONG, "(0007) Paper Hearts.mp3")
    assert _copy(tmp_path, _upload(tmp_path, "spotify", **SONG)) is None


def test_a_reset_playlist_gets_the_upload_itself(tmp_path):
    _done(tmp_path, "spotify", "https://open.spotify.com/playlist/x", "Mix", SONG, "(0007) Paper Hearts.mp3")
    st = _upload(tmp_path, **SONG)
    assert _copy(tmp_path, st)
    st.reset()
    assert _copy(tmp_path, st) is None


def test_a_deleted_spotify_file_isnt_copied(tmp_path):
    src = _done(tmp_path, "spotify", "https://open.spotify.com/playlist/x", "Mix", SONG, "(0007) Paper Hearts.mp3")
    index = DoneIndex(StateStore(tmp_path))
    src.unlink()
    st = _upload(tmp_path, **SONG)
    assert copy_duplicate(index, st, st.track("u1"), "Gym", logging.getLogger("t")) is None


def test_a_copy_of_a_song_from_the_youtube_search_says_so_too(tmp_path):
    match = {"url": "https://www.youtube.com/watch?v=abc", "title": "Paper Hearts", "channel": "Up", "score": 0.9}
    _done(tmp_path, "spotify", "https://open.spotify.com/playlist/x", "Mix", SONG, "(0007) Paper Hearts.mp3")
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/x")
    st.note("s1", match=match)
    st.save()
    other = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/y")
    other.update_meta(name="Gym", folder="Gym")
    other.sync_tracks([{"key": "u1", "id": "s1", "index": 3, **SONG}])
    _, copy = _copy(tmp_path, other)
    t = other.track("u1")
    # And tagged like one, or the next run would write its tags again
    assert t["match"] == match and str(ID3(copy)["TPE1"]) == "Mara Ellis, Juno"
    assert t["tagged"] == plan_for(other, t).sig
