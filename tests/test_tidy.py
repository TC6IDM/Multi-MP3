"""Names, tags and folder tidying for Apple Music — offline."""

import logging
import os
import random
import threading
import time
import unicodedata
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

from src import finisher, loudness, naming, songfile, tidy
from src.finisher import Finisher, finish_file
from src.naming import clean_title, file_name, plan_for, safe_filename
from src.songfile import temp_path, write_tags
from src.state import DONE, PENDING, StateStore
from src.tidy import _parked_stem, match_files, name_matches, tidy_playlist

LINK = "https://soundcloud.com/someone/sets/test-set"


@pytest.mark.parametrize("raw, uploader, title, artist", [
    ("Song Name", "Artist", "Song Name", None),
    ("Artist - Song Name", "Some Label", "Song Name", "Artist"),
    ("Kanye West - Stronger (Official Music Video)", "KanyeWestVEVO", "Stronger", "Kanye West"),
    ("Song [FREE DL]", "x", "Song", None),
    ("Song (Free Download)", "x", "Song", None),
    ("Song | Free Download", "x", "Song", None),
    ("PREMIERE: Artist - Song", "Label", "Song", "Artist"),
    ("Artist - Song (Extended Mix)", "Label", "Song (Extended Mix)", "Artist"),
    ("A x B - Song (VIP)", "Label", "Song (VIP)", "A x B"),
    ("Song - Radio Edit", "Artist", "Song - Radio Edit", None),
    ("Bangarang - Ekali Remix", "Skrillex", "Bangarang - Ekali Remix", None),
    ("NOTION LIVE AT LOLLAPALOOZA CHICAGO - 2026", "NOTION", "NOTION LIVE AT LOLLAPALOOZA CHICAGO - 2026", None),
    ("NOTION - BE YOUR GIRL DUB.wav", "jsong", "BE YOUR GIRL DUB", "NOTION"),
    ("jigitz - car crash (ROBY flip)", "ROBY", "car crash (ROBY flip)", "jigitz"),
    ("Get Out Now", "x", "Get Out Now", None),
    ("Song (feat. Someone) [Official Audio]", "x", "Song (feat. Someone)", None),
    ("[Official Video]", "x", "[Official Video]", None),          # nothing left: keep it as it was
    ("*NSYNC - Bye Bye Bye", "x", "Bye Bye Bye", "*NSYNC"),
    ("*Song*", "x", "Song", None), ("* Song *FREE DL*", "x", "Song", None),
    ("Song (Official Music Video) | Artist", "x", "Song", None),
    ("Artist - Song [Official Audio] | Label | Channel", "x", "Song", "Artist"),
    ("Song (Official Audio) | Extended Mix", "x", "Song | Extended Mix", None),
    ("Song | Other Half", "x", "Song | Other Half", None),
    ("Song ft. B - Artist", "Artist", "Song ft. B", "Artist"),
    ("A ft. B - Song", "Label", "Song", "A ft. B"),
    ("Artist - Artist", "Artist", "Artist", "Artist"),
    ("'Til I Die'", "x", "'Til I Die'", None), ("'Til I Die", "x", "'Til I Die", None),
    ("'Song'", "x", "Song", None), ('Artist - "Song"', "x", "Song", "Artist"),
    ("Song - Free Download (feat. X)", "x", "Song (feat. X)", None),
    ("Song | FREE DL (link in bio) [B Remix]", "x", "Song [B Remix]", None),
    ("Song - Free Download on my page", "x", "Song", None),
])
def test_clean_title(raw, uploader, title, artist):
    assert clean_title(raw, uploader) == (title, artist)


def test_file_names_are_numbered_and_windows_safe():
    assert file_name(7, "Song") == "(0007) Song.mp3"
    assert file_name(12345, "Song") == "(12345) Song.mp3"
    assert safe_filename('AC/DC: "Back" <In> Black?. ') == "AC-DC- 'Back' In Black"
    assert file_name(1, "???") == "(0001) Track.mp3"


def _record(tmp_path, provider="soundcloud", link=LINK, n=3, folder="Set"):
    st = StateStore(tmp_path).open(provider, link)
    st.update_meta(name="My Set", folder=folder, album_artist="me")
    st.sync_tracks([{"key": str(i), "index": i, "id": str(i), "title": f"Artist - Song {i}",
                     "artists": ["Label"], "file_index": i} for i in range(1, n + 1)])
    return st


def _mp3(path, data=b"audio", age=3600):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    t = time.time() - age
    os.utime(path, (t, t))
    return path


def test_plan_puts_the_position_in_the_sort_title_not_the_title(tmp_path):
    st = _record(tmp_path)
    plan = plan_for(st, st.track("2") or {})
    assert plan.name == "(0002) Song 2.mp3"
    assert plan.tags == {"TIT2": "Song 2", "TPE1": "Artist", "TALB": "My Set", "TPE2": "me",
                         "TRCK": "2", "TSOT": "(0002) Song 2"}


def test_plan_leaves_spotify_album_tags_alone(tmp_path):
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/x")
    st.update_meta(name="PL", folder="PL")
    st.sync_tracks([{"key": "a", "index": 4, "file_index": 4, "title": "Krazy (Save Me)", "artists": ["Vivace"]}])
    plan = plan_for(st, st.track("a") or {})
    assert plan.tags == {"TIT2": "Krazy (Save Me)", "TSOT": "(0004) Krazy (Save Me)"}
    assert plan.name == "(0004) Krazy (Save Me).mp3"


@pytest.mark.parametrize("kind, more", [("playlist", {}), ("album", {"TALB": "PL", "TRCK": "4"})])
def test_a_spotify_song_from_our_own_search_gets_the_songs_artist(tmp_path, kind, more):
    # It had the uploader's name: spotdl, which tags the others, never saw it (#48)
    st = StateStore(tmp_path).open("spotify", f"https://open.spotify.com/{kind}/x")
    st.update_meta(name="PL", folder="PL", url=f"https://open.spotify.com/{kind}/x")
    st.sync_tracks([{"key": "a", "index": 4, "file_index": 4, "title": "Krazy", "artists": ["Vivace", "B"]}])
    st.note("a", match={"url": "https://youtu.be/x"})
    assert plan_for(st, st.track("a") or {}).tags == {
        "TIT2": "Krazy", "TPE1": "Vivace, B", "TSOT": "(0004) Krazy", **more}


def test_plan_names_spotify_songs_without_a_position_after_the_song(tmp_path):
    # Artist pages and single tracks: no position, so no number and no sort
    # title, but "Song.mp3" rather than spotdl's "Song - Artist.mp3".
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/artist/x")
    st.update_meta(name="Someone", folder="Someone")
    st.sync_tracks([{"key": "a", "index": 1, "file_index": None, "title": "Lights", "artists": ["Someone"]},
                    {"key": "b", "index": 2, "file_index": None, "title": "Intro", "artists": ["Someone"]},
                    {"key": "c", "index": 3, "file_index": None, "title": "Intro", "artists": ["Someone", "B"]}])
    plan = plan_for(st, st.track("a") or {})
    assert plan.name == "Lights.mp3" and plan.tags == {"TIT2": "Lights"}
    assert plan_for(st, st.track("b") or {}).name == "Intro - Someone.mp3"
    assert plan_for(st, st.track("c") or {}).name == "Intro - Someone, B.mp3"


def test_spotify_artist_page_files_are_found_again_after_tidying(tmp_path):
    from src.downloaders.spotify import SpotifyDownloader
    d = SpotifyDownloader(tmp_path, logging.getLogger("t"))
    _mp3(tmp_path / "Someone" / "Lights.mp3")
    _mp3(tmp_path / "Someone" / "Dark - Someone.mp3")
    tracks = [{"key": "a", "title": "Lights", "artists": ["Someone"], "file_index": None},
              {"key": "b", "title": "Dark", "artists": ["Someone"], "file_index": None}]
    found = d.match_files("Someone", tracks)
    assert found["a"].name == "Lights.mp3" and found["b"].name == "Dark - Someone.mp3"


def test_name_matching_covers_every_naming_scheme():
    from pathlib import Path
    assert name_matches(Path("0005 Some Label - Artist - Song [FREE DL].mp3"), "Artist - Song [FREE DL]")
    assert name_matches(Path("(0005) Song.mp3"), "Artist - Song [FREE DL]")
    assert name_matches(Path("005 Song - Artist.mp3"), "Song")
    assert not name_matches(Path("0005 Label - Other Tune.mp3"), "Artist - Song")
    assert name_matches(Path("0005 anything.mp3"), "")         # unknown title can't rule it out


def test_match_files_by_number_then_title(tmp_path):
    folder = tmp_path / "Set"
    _mp3(folder / "0001 L - Artist - Song 1.mp3")
    _mp3(folder / "0002 L - Artist - Song 3.mp3")               # song 3 used to be #2
    tracks = [{"key": str(i), "index": i, "title": f"Artist - Song {i}"} for i in (1, 2, 3)]
    found = match_files(folder, tracks)
    assert found["1"].name.startswith("0001")
    assert "2" not in found                                     # #2's file is another song
    assert found["3"].name == "0002 L - Artist - Song 3.mp3"    # found by title


def test_each_name_is_worked_out_once(tmp_path, monkeypatch):
    # Per pair it was 40 x 40 times: seconds for a big playlist in a new order.
    for i in range(1, 41):
        _mp3(tmp_path / "S" / f"({i % 40 + 1:04d}) Song number {i:02d}.mp3")
    tracks = [{"key": str(i), "index": i, "title": f"Song number {i:02d}"} for i in range(1, 41)]
    counted = []
    stem_key = tidy._stem_key
    monkeypatch.setattr(tidy, "_stem_key", lambda p: counted.append(p) or stem_key(p))
    found = match_files(tmp_path / "S", tracks)
    assert {k: p.stem[-2:] for k, p in found.items()} == {str(i): f"{i:02d}" for i in range(1, 41)}
    assert len(counted) == 40


def test_tidy_renames_done_files_and_swaps_safely(tmp_path):
    st = _record(tmp_path)
    folder = tmp_path / "Set"
    a = _mp3(folder / "(0001) Song 2.mp3", b"two")              # tracks 1 and 2 swapped places
    b = _mp3(folder / "(0002) Song 1.mp3", b"one")
    c = _mp3(folder / "0003 Label - Artist - Song 3.mp3", b"three")
    st.mark("1", DONE, file=b, save=False)
    st.mark("2", DONE, file=a, save=False)
    st.mark("3", DONE, file=c, save=False)
    st.save()

    report = tidy_playlist(st, since=time.time())
    assert report.renamed == 3
    assert (folder / "(0001) Song 1.mp3").read_bytes() == b"one"
    assert (folder / "(0002) Song 2.mp3").read_bytes() == b"two"
    assert (folder / "(0003) Song 3.mp3").read_bytes() == b"three"
    assert sorted(p.name for p in folder.iterdir()) == ["(0001) Song 1.mp3", "(0002) Song 2.mp3",
                                                       "(0003) Song 3.mp3"]
    assert st.track("1")["file"] == "Set/(0001) Song 1.mp3"


def _swapped(tmp_path):
    """Two songs of one name that changed places: each has the name the other needs."""
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.update_meta(name="Set", folder="Set")
    st.sync_tracks([{"key": k, "id": k, "index": int(k), "title": "Intro"} for k in ("1", "2")])
    st.mark("1", DONE, file=_mp3(tmp_path / "Set" / "(0002) Intro.mp3", b"one"), save=False)
    st.mark("2", DONE, file=_mp3(tmp_path / "Set" / "(0001) Intro.mp3", b"two"))
    return st


def _songs_by_track(st):
    return {k: st.file_path(st.track(k)).read_bytes() for k in ("1", "2")}


def _is_put_right(tmp_path, st):
    assert _names(tmp_path / "Set") == ["(0001) Intro.mp3", "(0002) Intro.mp3"]
    return _songs_by_track(st) == {"1": b"one", "2": b"two"} and st.summary()["done"] == 2


def _names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_a_swap_that_cant_land_never_leaves_a_hidden_file(tmp_path, monkeypatch):
    st = _swapped(tmp_path)
    rename = os.rename

    def held(src, dst):
        if Path(src).name.startswith(".tidy-") and Path(dst).name == "(0001) Intro.mp3":
            raise PermissionError("open in a player")
        rename(src, dst)

    monkeypatch.setattr("src.tidy.os.rename", held)
    tidy_playlist(st, since=time.time())
    again = StateStore(tmp_path).open("soundcloud", LINK)
    assert _songs_by_track(again) == {"1": b"one", "2": b"two"}
    assert not list((tmp_path / "Set").glob(".tidy-*"))
    monkeypatch.setattr("src.tidy.os.rename", rename)
    tidy_playlist(again, since=time.time())
    assert _is_put_right(tmp_path, again)


@pytest.mark.parametrize("when", ["before the save", "before the save, then healed", "after the save"])
def test_a_run_that_died_mid_swap_is_put_right_by_the_next(tmp_path, monkeypatch, when):
    st = _swapped(tmp_path)

    def dies(*args):
        raise KeyboardInterrupt

    if when == "after the save":
        rename = os.rename
        monkeypatch.setattr("src.tidy.os.rename",
                            lambda s, d: dies() if Path(s).name.startswith(".tidy-") else rename(s, d))
    else:
        monkeypatch.setattr(st, "save", dies)
    with pytest.raises(KeyboardInterrupt):
        tidy_playlist(st, since=time.time())
    monkeypatch.undo()
    assert len(list((tmp_path / "Set").glob(".tidy-*"))) == 1

    again = StateStore(tmp_path).open("soundcloud", LINK)
    if "healed" in when:                # by a version that didn't look for them
        assert again.heal() == 1
    tidy_playlist(again, since=time.time())
    assert _is_put_right(tmp_path, again)


def test_a_song_left_mid_swap_that_has_since_left_the_playlist(tmp_path):
    st = _swapped(tmp_path)
    parked = tmp_path / "Set" / f"{_parked_stem('1')}.mp3"
    os.rename(tmp_path / "Set" / "(0002) Intro.mp3", parked)
    st.sync_tracks([{"key": "2", "id": "2", "index": 1, "title": "Intro"}])
    tidy_playlist(st, since=time.time())
    assert _names(tmp_path / "Set") == ["(0001) Intro.mp3"]
    assert _names(tmp_path / "_removed" / "Set") == ["(0001) Intro.mp3"]


def test_tidy_leaves_new_and_shared_folders_alone(tmp_path):
    st = _record(tmp_path)
    folder = tmp_path / "Set"
    stray = _mp3(folder / "0009 Someone - Unrelated.mp3")
    fresh = _mp3(folder / "0008 Someone - Just Downloaded.mp3", age=0)
    st.save()
    tidy_playlist(st, since=time.time() - 60, shared_folder=True)
    assert stray.exists()
    tidy_playlist(st, since=time.time() - 60)
    assert not stray.exists() and (tmp_path / "_removed" / "Set" / stray.name).exists()
    assert fresh.exists()                                       # written during this run


def test_in_a_shared_folder_a_file_in_the_way_stays(tmp_path):
    st = _record(tmp_path, n=1)
    folder = tmp_path / "Set"
    theirs = _mp3(folder / "(0001) Song 1.mp3", b"the other playlist's")
    st.mark("1", DONE, file=_mp3(folder / "0001 Someone - Song 1.mp3", b"ours"))
    for _ in range(3):                                          # and its name settles
        tidy_playlist(st, since=time.time(), shared_folder=True)
        assert theirs.read_bytes() == b"the other playlist's"
        assert st.track("1")["file"] == "Set/(0001) Song 1 (2).mp3"
        assert len(list(folder.iterdir())) == 2 and not (tmp_path / "_removed").exists()
    theirs.unlink()                                             # the name is free again
    tidy_playlist(st, since=time.time(), shared_folder=True)
    assert [p.name for p in folder.iterdir()] == ["(0001) Song 1.mp3"]


def test_tidy_never_sweeps_a_file_that_looks_like_a_current_track(tmp_path):
    st = _record(tmp_path)
    keep = _mp3(tmp_path / "Set" / "0002 Label - Artist - Song 2.mp3")   # pending track's old copy
    st.save()
    tidy_playlist(st, since=time.time())
    assert keep.exists()


def test_reset_keeps_the_old_file_on_record(tmp_path):
    st = _record(tmp_path)
    f = _mp3(tmp_path / "Set" / "(0001) Song 1.mp3")
    st.mark("1", DONE, file=f)
    StateStore(tmp_path).reset()
    t = StateStore(tmp_path).open("soundcloud", LINK).track("1")
    assert t["status"] == PENDING and t["file"] == "Set/(0001) Song 1.mp3"


def test_write_tags_keeps_the_sort_title_in_id3v23(tmp_path):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"audio")
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Old"))
    tags.add(TPE1(encoding=3, text="Someone"))
    tags.save(f, v2_version=3)

    write_tags(f, {"TIT2": "New", "TSOT": "(0001) New"})
    after = ID3(f, translate=False)
    assert after.version == (2, 3, 0)
    assert str(after["TIT2"]) == "New" and str(after["TSOT"]) == "(0001) New"
    assert str(after["TPE1"]) == "Someone"                      # untouched
    assert f.read_bytes().endswith(b"audio")


def test_finish_file_is_a_no_op_when_nothing_changed(tmp_path):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"audio")
    assert finish_file(f, {"TIT2": "A"}, level=False).changed
    mtime = f.stat().st_mtime_ns
    assert not finish_file(f, {"TIT2": "A"}, level=False).changed
    assert f.stat().st_mtime_ns == mtime


def test_a_missing_ffmpeg_is_said_once_and_only_when_levelling_is_wanted(monkeypatch, caplog):
    monkeypatch.setattr("src.finisher.shutil.which", lambda name: None)
    log = logging.getLogger("test-ffmpeg")
    assert Finisher(log, level=False).level is False and not caplog.records
    assert Finisher(log, level=True).level is False
    assert len(caplog.records) == 1 and "ffmpeg" in caplog.text


def test_finisher_records_what_it_applied(tmp_path):
    import logging
    st = _record(tmp_path)
    f = _mp3(tmp_path / "Set" / "(0001) Song 1.mp3")
    st.mark("1", DONE, file=f)
    fin = Finisher(logging.getLogger("t"), level=False, workers=1)
    assert fin.submit_playlist(st) == 1
    fin.close()
    t = st.track("1")
    assert t["tagged"] == plan_for(st, t).sig
    assert not fin.needs(st, t)
    assert str(ID3(f)["TSOT"]) == "(0001) Song 1"


def test_a_song_that_leaves_and_comes_back(tmp_path):
    st = _record(tmp_path, n=2)
    for k in ("1", "2"):
        st.mark(k, DONE, file=_mp3(tmp_path / "Set" / f"(000{k}) Song {k}.mp3", f"song {k}".encode()))
    everything = [dict(t) for t in st.ordered()]
    # One of that name left before: neither may take the other's place.
    earlier = _mp3(tmp_path / "_removed" / "Set" / "(0002) Song 2.mp3", b"an earlier one")

    st.sync_tracks(everything[:1])
    assert tidy_playlist(st, since=time.time()).removed == 1
    assert _names(tmp_path / "Set") == ["(0001) Song 1.mp3"]
    assert _names(tmp_path / "_removed" / "Set") == ["(0002) Song 2 (2).mp3", "(0002) Song 2.mp3"]

    st.sync_tracks([{**t, "index": i, "file_index": i}          # back, and first in the list now
                    for i, t in enumerate(reversed(everything), 1)])
    report = tidy_playlist(st, since=time.time())
    assert report.restored == 1 and st.track("2")["status"] == DONE
    assert (tmp_path / "Set" / "(0001) Song 2.mp3").read_bytes() == b"song 2"
    assert (tmp_path / "Set" / "(0002) Song 1.mp3").read_bytes() == b"song 1"
    assert earlier.read_bytes() == b"an earlier one" and _names(earlier.parent) == [earlier.name]


# ── Windows' limit on a path (#74) ───────────────────────────────────

def _width(path):
    return len(str(path).encode("utf-16-le")) // 2


@pytest.mark.parametrize("title", ["Long " * 40, "Fire " + "🔥" * 100, "A. b " * 40])
def test_a_long_song_in_a_long_playlist_still_fits(tmp_path, monkeypatch, title):
    monkeypatch.setattr(songfile, "PATH_LIMIT", 259)
    folder = "P" * (190 - _width(tmp_path))
    st = _record(tmp_path, n=2, folder=folder)
    for i, t in enumerate((title + "one", title + "two"), 1):
        st.note(str(i), title=t)
        st.mark(str(i), DONE, file=_mp3(tmp_path / folder / f"000{i} x.mp3"))
        st.note(str(i), file=_mp3(tmp_path / folder / f"000{i} {t[:20]}.mp3"))
    tidy_playlist(st, since=time.time() + 60)
    files = [st.file_path(t) for t in st.ordered()]
    assert [f.name[:7] for f in files] == ["(0001) ", "(0002) "] and all(f.is_file() for f in files)
    for f in files:
        assert _width(temp_path(f, ".recovering.f140.m4a.part")) <= 259
        assert _width(tmp_path / "_removed" / folder / f"{f.stem} (2).mp3") <= 259
    # The next run knows them, by their number and by what is left of their name
    assert match_files(tmp_path / folder, st.ordered()) == {"1": files[0], "2": files[1]}
    assert tidy_playlist(st, since=time.time()).renamed == 0


def test_a_name_that_fits_is_left_as_it_was(tmp_path, monkeypatch, caplog):
    title = "T" * 119 + "é"
    names = []
    for limit in (None, 259):           # Linux, Windows
        monkeypatch.setattr(songfile, "PATH_LIMIT", limit)
        st = _record(Path("C:/Users/Someone/Music/downloads"), n=1)
        st.note("1", title=title)
        names.append(plan_for(st, st.track("1")).name)
    assert names == [f"(0001) {title}.mp3"] * 2

    st = _record(tmp_path, n=1, folder="P" * 230)
    tidy_playlist(st, since=time.time(), logger=logging.getLogger("t"))
    assert "so long that Windows may refuse" in caplog.text
    st.note("1", title="T" * 100)
    assert len(plan_for(st, st.track("1")).name) == 28       # still enough to know the song by


# ── The Finisher ─────────────────────────────────────────────────────

def _to_finish(tmp_path, n=3):
    st = _record(tmp_path, n=n)
    for i in range(1, n + 1):
        st.mark(str(i), DONE, file=_mp3(tmp_path / "Set" / f"(000{i}) Song {i}.mp3"))
    return st


def test_stop_leaves_the_rest_for_the_next_run(tmp_path, monkeypatch, caplog):
    st, stop, real = _to_finish(tmp_path), threading.Event(), finisher.finish_file
    queued = threading.Event()

    def stopped_during_the_first(*args, **kwargs):
        assert queued.wait(20)      # on a fast machine Stop came before the others were in the queue
        stop.set()
        return real(*args, **kwargs)

    monkeypatch.setattr(finisher, "finish_file", stopped_during_the_first)
    caplog.set_level(logging.INFO)
    fin = Finisher(logging.getLogger("t"), stop, level=False, workers=1)
    fin.submit_playlist(st)
    queued.set()
    fin.close()
    assert fin.done == 1 and "2 left for next run" in caplog.text
    fin.submit(st, "2")                                         # too late: nothing is queued any more
    assert len([t for t in st.ordered() if t.get("tagged")]) == 1

    monkeypatch.setattr(finisher, "finish_file", real)
    fin = Finisher(logging.getLogger("t"), level=False, workers=1)
    assert fin.submit_playlist(st) == 2
    fin.close()
    assert all(t["tagged"] for t in st.ordered())


def test_one_song_that_cant_be_finished_doesnt_stop_the_others(tmp_path, monkeypatch, caplog):
    st, real = _to_finish(tmp_path), finisher.finish_file

    def locked(path, *args, **kwargs):
        if "Song 2" in path.name:
            raise PermissionError("open in a player")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(finisher, "finish_file", locked)
    caplog.set_level(logging.INFO)
    fin = Finisher(logging.getLogger("t"), level=False, workers=2)
    fin.submit_playlist(st)
    fin.submit(st, "1")                                         # queued already
    fin.close()
    assert (fin.done, fin.failed) == (2, 1) and "1 couldn't be finished" in caplog.text
    assert fin.needs(st, st.track("2")) and not fin.needs(st, st.track("1"))


def test_a_file_that_changes_meanwhile_is_left_alone(tmp_path, monkeypatch):
    f, real = _mp3(tmp_path / "x.mp3", b"old"), finisher.write_tags

    def replaced_by_a_download(tmp, tags):
        real(tmp, tags)
        f.write_bytes(b"a new copy")

    monkeypatch.setattr(finisher, "write_tags", replaced_by_a_download)
    with pytest.raises(OSError, match="changed while"):
        finish_file(f, {"TIT2": "A"}, level=False)
    assert f.read_bytes() == b"a new copy" and _names(tmp_path) == ["x.mp3"]


def test_a_song_that_doesnt_come_out_as_loud_as_meant_keeps_its_volume(tmp_path, monkeypatch):
    f = _mp3(tmp_path / "x.mp3", b"the audio")
    measured = iter([loudness.Loudness(-5.0, -1.0), loudness.Loudness(-5.0, -1.0)])     # as if nothing had happened

    def shift(buf, steps):
        buf[:] = b"shifted!!"
        return steps

    monkeypatch.setattr(loudness, "measure", lambda path, **kwargs: next(measured))
    monkeypatch.setattr(loudness, "shift_gain", shift)
    result = finish_file(f, {"TIT2": "A"}, level=True)
    assert result.changed and result.gain == 0 and f.read_bytes().endswith(b"the audio")
    assert loudness.read_gain(f) == 0                           # and it isn't tried on every run
    assert not finish_file(f, {"TIT2": "A"}, level=True).changed


@pytest.mark.parametrize("version", [None, 2, 4])
def test_tags_of_any_version_keep_what_they_had(tmp_path, version):
    f = _mp3(tmp_path / "x.mp3", b"audio")
    if version == 2:            # ID3v2.2, as old iTunes wrote it: three-letter names
        def frame(name, text):
            return name + (len(text) + 1).to_bytes(3, "big") + b"\0" + text
        frames = frame(b"TT2", b"Old") + frame(b"TP1", b"Someone")
        f.write_bytes(b"ID3\2\0\0" + bytes([0, 0, 0, len(frames)]) + frames + b"audio")
    elif version:
        tags = ID3()
        tags.add(TIT2(encoding=3, text="Old"))
        tags.add(TPE1(encoding=3, text="Someone"))
        tags.save(f, v2_version=version)
    write_tags(f, {"TIT2": "New", "TSOT": "(0001) New"})
    after = ID3(f)
    assert (str(after["TIT2"]), str(after["TSOT"])) == ("New", "(0001) New")
    assert version is None or str(after["TPE1"]) == "Someone"
    assert f.read_bytes().endswith(b"audio")


def test_a_mangled_title_is_never_written_into_the_file(tmp_path):
    # Before the runner ran with -X utf8, "Inéz" reached the record as "In\ufffdz".
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/x")
    st.update_meta(name="PL", folder="PL")
    st.sync_tracks([{"key": "a", "index": 92, "file_index": 92,
                     "title": "light years (feat. In\ufffdz)", "artists": ["John Summit"]}])
    plan = plan_for(st, st.track("a") or {})
    assert plan.name is None and "TIT2" not in plan.tags
    fixed = plan_for(st, st.track("a") or {}, fallback_title="light years (feat. Inéz)")
    assert fixed.tags["TIT2"] == "light years (feat. Inéz)"


def _mangled(tmp_path, own_title):
    """A done Spotify track whose record lost its "é", and its tagged file."""
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/x")
    st.update_meta(name="PL", folder="PL")
    st.sync_tracks([{"key": "a", "index": 92, "file_index": 92,
                     "title": "light years (feat. In\ufffdz)", "artists": ["John Summit"]}])
    path = _mp3(tmp_path / "PL" / f"092 {own_title} - John Summit.mp3")
    write_tags(path, {"TIT2": own_title})
    st.mark("a", DONE, file=path)
    return st, path


def test_a_track_with_a_mangled_title_is_finished_once_and_gets_its_name(tmp_path):
    # The Finisher took the title from the file, needs() and tidy didn't: the
    # track was "not up to date" on every run and never renamed.
    st, _ = _mangled(tmp_path, "light years (feat. Inéz)")
    finisher = Finisher(logging.getLogger("t"), level=False, workers=1)
    assert finisher.submit_playlist(st) == 1
    finisher.close()
    assert finisher.done == 1
    assert not finisher.needs(st, st.track("a") or {})

    assert tidy_playlist(st, since=time.time()).renamed == 1
    named = tmp_path / "PL" / "(0092) light years (feat. Inéz).mp3"
    assert named.exists() and ID3(named)["TIT2"].text == ["light years (feat. Inéz)"]
    assert not finisher.needs(st, st.track("a") or {})          # nor after the rename
    assert tidy_playlist(st, since=time.time()).renamed == 0


def test_a_mangled_title_never_takes_another_songs_name(tmp_path):
    st, path = _mangled(tmp_path, "Something Else")
    assert tidy_playlist(st, since=time.time()).renamed == 0
    assert path.exists()
    finisher = Finisher(logging.getLogger("t"), level=False, workers=1)
    finisher.submit_playlist(st)
    finisher.close()
    assert not finisher.needs(st, st.track("a") or {})
    assert ID3(path)["TIT2"].text == ["Something Else"]


def test_accents_match_however_they_are_encoded():
    import unicodedata
    from pathlib import Path
    decomposed = unicodedata.normalize("NFD", "092 light years (feat. Inéz) - John Summit.mp3")
    assert name_matches(Path(decomposed), "light years (feat. Inéz)")


@pytest.mark.parametrize("file, title, fits", [
    ("(0005) Go.mp3", "Go", True), ("005 Go - Some Artist.mp3", "Go", True), ("0005 Uploader - Go.mp3", "Go", True),
    ("(0005) Go (feat. X).mp3", "Go", True), ("(0005) X.mp3", "Artist - X", True), ("(0005) Wht.mp3", "Wh*t", True),
    ("(0005) 7-11.mp3", "7/11", True), ("(0005) 恋.mp3", "恋", True),
    ("(0005) Gold Digger.mp3", "Go", False), ("(0005) Another One.mp3", "Her", False),
    ("(0005) Running.mp3", "Artist - Run", False), ("(0005) Song 12.mp3", "1", False),
    ("(0005) Gold.mp3", "Golden Hour", False), ("(0005) Golden.mp3", "Golden Hour", True),
])
def test_a_short_title_fits_only_as_a_word_of_its_own(file, title, fits):
    assert name_matches(Path(file), title) is fits


def test_a_short_title_doesnt_keep_songs_that_left(tmp_path):
    st = _record(tmp_path, n=1)
    st.note("1", title="Go")
    st.mark("1", DONE, file=_mp3(tmp_path / "Set" / "(0001) Go.mp3"))
    st.save()
    gone = _mp3(tmp_path / "Set" / "(0002) Gold Digger.mp3")
    st = StateStore(tmp_path).open("soundcloud", LINK)
    assert tidy_playlist(st, since=time.time() - 60).swept == 1
    assert not gone.exists() and (tmp_path / "_removed" / "Set" / "(0002) Gold Digger.mp3").exists()
    assert (tmp_path / "Set" / "(0001) Go.mp3").exists()


def test_a_song_gets_its_new_capitals(tmp_path):
    st = _record(tmp_path, n=2)
    st.note("1", title="HUMBLE.")
    st.note("2", title="DNA.")
    st.mark("1", DONE, file=_mp3(tmp_path / "Set" / "(0001) Humble.mp3", b"humble"))
    st.mark("2", DONE, file=_mp3(tmp_path / "Set" / "(0002) DNA.mp3", b"dna"))
    moves = []
    report = tidy_playlist(st, since=time.time(), on_move=lambda old, new: moves.append(new.name))
    assert (report.renamed, report.swept, report.removed) == (1, 0, 0) and moves == ["(0001) HUMBLE.mp3"]
    assert sorted(os.listdir(tmp_path / "Set")) == ["(0001) HUMBLE.mp3", "(0002) DNA.mp3"]
    assert st.file_path(st.track("1")).read_bytes() == b"humble"
    assert st.file_path(st.track("1")).name == "(0001) HUMBLE.mp3"
    assert tidy_playlist(st, since=time.time()).renamed == 0        # and only once


def test_new_capitals_that_cant_be_had_leave_the_song_where_it_was(tmp_path, monkeypatch):
    st = _record(tmp_path, n=1)
    st.note("1", title="HUMBLE.")
    song = _mp3(tmp_path / "Set" / "(0001) Humble.mp3", b"humble")
    st.mark("1", DONE, file=song)
    rename = os.rename

    def refuse(src, dst):
        if Path(dst).name == "(0001) HUMBLE.mp3":
            raise PermissionError("open in a player")
        rename(src, dst)

    monkeypatch.setattr(tidy.os, "rename", refuse)
    tidy_playlist(st, since=time.time())
    assert os.listdir(tmp_path / "Set") == ["(0001) Humble.mp3"] and song.read_bytes() == b"humble"
    assert st.file_path(st.track("1")).name == "(0001) Humble.mp3"


def test_a_folder_that_ignores_capitals_behind_linux(tmp_path, monkeypatch):
    # Docker on Windows: "exists" says yes to either spelling, resolve() keeps the two apart.
    # The song was then taken for a stray copy in its own way, and sent to _removed/.
    song = _mp3(tmp_path / "(0001) Humble.mp3")
    other = tmp_path / "(0001) HUMBLE.mp3"
    monkeypatch.setattr(Path, "exists", lambda self, **kw: self.name.casefold() == song.name.casefold())
    assert tidy._respelled(song, other) and not tidy._respelled(song, tmp_path / "(0001) Humbled.mp3")
    monkeypatch.setattr(tidy.os, "listdir", lambda folder: [song.name, other.name])
    assert not tidy._respelled(song, other)         # Linux's own disk: really two files


RTL, ZERO_WIDTH = chr(0x202E), chr(0x200B)


@pytest.mark.parametrize("title, name", [
    (f"Song {RTL}3pm", "Song 3pm"), (f"So{ZERO_WIDTH}ng", "Song"), ("Song" + chr(0x7F), "Song"),
    ("Two\nLines\tHere", "Two Lines Here"), ("夜に駆ける", "夜に駆ける"), ("Café 🎉", "Café 🎉"),
    ("Con", "Con"),
])
def test_file_names_have_nothing_invisible_in_them(title, name):
    assert safe_filename(title) == name and file_name(1, title) == f"(0001) {name}.mp3"


def test_only_names_that_can_fit_are_compared(monkeypatch):
    """37 s for 5,000 songs in a new order (#306). The short cut finds what every pair would."""
    lots = random.Random(306)
    words = "Go Up Gold Nine Echo Glass Hour Glasshouse Motel Été 夜に Б Neon Neonlights".split()
    names = [" ".join(lots.choices(words, k=lots.randint(1, 4))) for _ in range(400)]
    titles = [lots.choice(["", "A - ", "Artist - "]) + n + lots.choice(["", " (Official Video)", " [FREE DL]"])
              for n in names[:200]] + ["", "?!", "Go", "Été"]
    stems = {Path(f"{i} {n}"): tidy._name(n) for i, n in enumerate([*names, "", "x", "夜"])}
    files, real, asked = tidy._Files(stems), tidy._fits, []
    monkeypatch.setattr(tidy, "_fits", lambda stem, keys: asked.append(1) or real(stem, keys))
    for title in titles:
        keys = tidy._title_keys(title)
        assert set(files.fitting(keys)) == {p for p, stem in stems.items() if real(stem, keys)}, title
    # Names that all differ, as they do in a real playlist: a few pairs each, not 1,000
    stems = {Path(str(i)): tidy._name(f"{lots.choice(words)} Song {i:04d}") for i in range(1000)}
    files = tidy._Files(stems)
    asked.clear()
    for i in range(1000):
        assert len(files.fitting(tidy._title_keys(f"Song {i:04d}"))) == 1
    assert len(asked) < 20_000


def test_a_tidy_folder_costs_nothing(tmp_path, monkeypatch):
    """Windows takes a millisecond to say where a file really is, and each song was asked five times (#306)."""
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.update_meta(name="Mix", folder="Mix", url=LINK)
    st.sync_tracks([{"key": str(i), "id": str(i), "index": i, "title": f"Song {i}"} for i in range(1, 51)])
    (tmp_path / "Mix").mkdir()
    for i in range(1, 51):
        path = tmp_path / "Mix" / f"(00{i:02d}) Song {i}.mp3"
        path.write_bytes(b"x")
        st.mark(str(i), DONE, file=path, save=False)
    real, asked = Path.resolve, []
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: asked.append(self) or real(self, *a, **k))
    tidy_playlist(st, since=time.time() + 60)
    assert len(asked) < 10


@pytest.mark.parametrize("title", ["夜" * 300, "é" * 300, "🎉" * 300, "a" * 300])
def test_a_long_name_fits_on_linux_too(title):
    name = file_name(12345, title, ".m4a")
    assert len(temp_path(Path(name), songfile.RECOVERING + ".webm.part").name.encode()) <= 255
    assert safe_filename(title) == title[:len(safe_filename(title))] and len(safe_filename(title)) >= 50


@pytest.mark.parametrize("title, name", [
    ("Con", "_Con.mp3"), ("AUX.", "_AUX.mp3"), ("nul", "_nul.mp3"), ("Com1", "_Com1.mp3"), ("Con.Air", "_Con.Air.mp3"),
    ("Contact", "Contact.mp3"), ("Con Air", "Con Air.mp3"), ("Com10", "Com10.mp3"),
])
def test_a_song_without_a_number_is_never_named_after_a_windows_device(tmp_path, title, name):
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/artist/x")
    st.sync_tracks([{"key": "a", "index": 1, "id": "a", "title": title, "artists": ["Who"], "file_index": None}])
    plan = plan_for(st, st.track("a"))
    assert plan.name == name and plan.tags["TIT2"] == title
    assert name_matches(Path(name), title)          # and it is still known as this song's


@pytest.mark.parametrize("provider", ["soundcloud", "youtube", "spotify"])
def test_an_accent_is_spelled_one_way(tmp_path, provider):
    # As a Mac or an iPhone sends it: "e" and a combining accent
    apart = lambda s: unicodedata.normalize("NFD", s)    # noqa: E731
    whole = {"title": "Beyoncé - Déjà Vu", "artists": ["Inés"], "name": "Été", "by": "Zoë"}
    plans = []
    for form in (str, apart):
        st = StateStore(tmp_path / form.__name__).open(provider, LINK)
        st.update_meta(name=form(whole["name"]), folder="Set", album_artist=form(whole["by"]))
        st.sync_tracks([{"key": "1", "index": 1, "id": "1", "title": form(whole["title"]),
                         "artists": [form(a) for a in whole["artists"]], "file_index": 1}])
        plans.append(plan_for(st, st.track("1")))
    assert plans[0] == plans[1] and plans[0].sig == plans[1].sig
    assert apart("é") not in str(plans[1])


def test_a_file_with_accents_apart_is_renamed_once_and_its_folder_never(tmp_path):
    folder = unicodedata.normalize("NFD", "Été")            # yt-dlp's own name for it: must stay
    st = _record(tmp_path, n=1, folder=folder)
    st.note("1", title="Déjà Vu")
    st.mark("1", DONE, file=_mp3(tmp_path / folder / unicodedata.normalize("NFD", "(0001) Déjà Vu.mp3")))
    assert tidy_playlist(st, since=time.time()).renamed == 1
    assert tidy_playlist(st, since=time.time()).renamed == 0
    assert os.listdir(tmp_path / folder) == ["(0001) Déjà Vu.mp3"] and st.folder == folder
    assert folder in os.listdir(tmp_path)


def test_artist_and_channel_names_are_composed():
    apart = unicodedata.normalize("NFD", "Beyoncé")
    assert clean_title(f"{apart} - Halo") == ("Halo", "Beyoncé")
    assert naming.uploader_name(f"{apart} - Topic") == "Beyoncé"


def test_a_long_artist_page_counts_its_titles_once(tmp_path, monkeypatch):
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/artist/x")
    st.update_meta(name="Who", folder="Who")
    st.sync_tracks([{"key": str(i), "index": i, "id": str(i), "title": "Intro" if i < 3 else f"Song {i}",
                     "artists": ["Who", f"Guest {i}"], "file_index": None} for i in range(1, 61)])
    for i in range(1, 61):
        st.mark(str(i), DONE, file=_mp3(tmp_path / "Who" / f"Song {i} - Who.mp3"))
    looks, ordered = [], st.ordered
    monkeypatch.setattr(st, "ordered", lambda: looks.append(1) or ordered())
    tidy_playlist(st, since=time.time())
    fin = Finisher(logging.getLogger("t"), level=False, workers=2)
    monkeypatch.setattr(finisher, "finish_file", lambda path, tags, **kw: finisher.Finished(None, False))
    assert fin.submit_playlist(st) == 60
    fin.close()
    assert len(looks) < 12                      # it was more than three for every song
    assert naming.title_counts(st)["intro"] == 2
    assert plan_for(st, ordered()[0]).name == "Intro - Who, Guest 1.mp3"       # two of one name keep the artist
    assert plan_for(st, ordered()[5]).name == "Song 6.mp3"
    assert not any(fin.needs(st, t) for t in ordered())     # counted or not: the same plan


def _finish_all(st, **kwargs):
    fin = Finisher(logging.getLogger("t"), workers=1, **kwargs)
    asked = fin.submit_playlist(st)
    fin.close()
    return asked, fin


def test_a_broken_song_is_told_about_and_given_up_after_three_runs(tmp_path, monkeypatch, caplog):
    st, real = _to_finish(tmp_path), finisher.finish_file

    def broken(path, *args, **kwargs):
        if "Song 2" in path.name:
            raise ValueError("can't sync to MPEG frame")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(finisher, "finish_file", broken)
    assert _finish_all(st, level=False)[0] == 3
    assert "Song 2.mp3 up to date: can't sync to MPEG frame. The next run tries again" in caplog.text
    assert _finish_all(st, level=False)[0] == 1
    assert _finish_all(st, level=False)[0] == 1 and "try 3, so it is left as it is until the file" in caplog.text
    assert _finish_all(st, level=False)[0] == 0
    st.note("2", title="Artist - Another Name")                 # it should get other tags now
    assert _finish_all(st, level=False)[0] == 1
    st.note("2", title="Artist - Song 2")
    os.utime(st.file_path(st.track("2")), (1, 1))               # or it is another file
    monkeypatch.setattr(finisher, "finish_file", real)
    asked, fin = _finish_all(st, level=False)
    assert (asked, fin.done, fin.failed) == (1, 1, 0) and not st.track("2")["stuck"]


@pytest.mark.parametrize("why", [PermissionError("open in a player"), OSError(28, "No space left on device"),
                                 RuntimeError(PermissionError("open in a player"))])
def test_a_song_that_is_only_open_somewhere_is_never_given_up(tmp_path, monkeypatch, caplog, why):
    st = _to_finish(tmp_path)

    def locked(path, *args, **kwargs):
        raise why

    monkeypatch.setattr(finisher, "finish_file", locked)
    assert [_finish_all(st, level=False)[0] for _ in range(5)] == [3] * 5
    assert "The next run tries again" in caplog.text and "left as it is" not in caplog.text


def test_a_song_that_cant_be_measured_is_given_up_too(tmp_path, monkeypatch, caplog):
    st = _to_finish(tmp_path)
    monkeypatch.setattr(finisher.shutil, "which", lambda name: "ffmpeg")
    monkeypatch.setattr(finisher, "finish_file",
                        lambda path, tags, **kw: finisher.Finished(None, False, problem="ffmpeg found no sound"))
    assert [_finish_all(st, level=True)[0] for _ in range(4)] == [3, 3, 3, 0]
    assert "volume of (0001) Song 1.mp3: ffmpeg found no sound. The next run" in caplog.text
    assert [t["tagged"] for t in st.ordered()] and not any(t.get("gain") for t in st.ordered())


def test_a_whole_library_of_failures_doesnt_fill_the_log(tmp_path, monkeypatch, caplog):
    st = _record(tmp_path, n=12)
    for i in range(1, 13):
        st.mark(str(i), DONE, file=_mp3(tmp_path / "Set" / f"({i:04d}) Song {i}.mp3"))
    st.file_path(st.track("12")).unlink()                       # gone since: not a failure, and not left over
    monkeypatch.setattr(finisher, "plan_for_file", lambda *a: 1 / 0)
    caplog.set_level(logging.INFO)
    fin = Finisher(logging.getLogger("t"), level=False, workers=2)
    for i in range(1, 13):
        fin.submit(st, str(i))
    fin.close()
    assert fin.failed == 11 and "11 couldn't be finished" in caplog.text and "left for next run" not in caplog.text
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) <= 5
