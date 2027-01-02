"""A few playlists combined into one: one folder, one numbering, one .m3u8 (#386), and no song lost on the way."""

import json
import logging
import os
from pathlib import Path

import pytest

from src import combining
from src.combined import CombinedError, combinations
from src.combining import delete, save, settle
from src.dedupe import same_song
from src.naming import plan_for
from src.preview import copy_of
from src.state import DONE, FAILED, StateStore
from src.tidy import tidy_playlist
from tests.test_chosen import VIDEO, source  # noqa: F401
from tests.test_folders import YT, record, run
from tests.test_playlist_page import SET
from tests.test_playlist_page import library as mix
from tests.test_spotify_state import LINK as SPOTIFY_LIST
from tests.test_spotify_state import FakeSpotdl, make_coord, run_spotify, songs

LOG = logging.getLogger("test-combining")
SPOTIFY = "https://open.spotify.com/playlist/"


def key_of(st):
    return st.provider, st.key


def library(root):
    """Every song, by what is in it: where it is."""
    return {p.read_bytes().decode(): p.relative_to(root).as_posix() for p in root.rglob("*.mp3")}


def listed(path):
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]


def combine(root, name, *playlists, was=None):
    return save(StateStore(root), name, was, [key_of(st) for st in playlists])


def go(root):
    """What a run does before its lanes start, and after them."""
    return settle(StateStore(root), LOG)


def fresh(root, st):
    return StateStore(root).load(*key_of(st))


def lists_of(root, names, titles):
    """Playlists whose songs are all called the same, each with something of its own in its file."""
    lists = [record(root, YT + f"PL{n}", titles, folder=f"List {n}", prefix=f"{n}-") for n in names]
    for st in lists:
        for t in st.ordered():
            st.file_path(t).write_bytes(t["key"].encode())
    return lists


def nothing_is_missing(root, *playlists):
    for st in playlists:
        now = fresh(root, st)
        assert now.heal() == 0, now.data["name"]
        assert {t["status"] for t in now.ordered()} == {DONE}
    assert not (root / ".state" / "combining.json").exists()
    assert not [p for p in root.rglob(".tidy-*")]


@pytest.fixture
def two(tmp_path):
    return (record(tmp_path, YT + "PLgym", ["Alpha", "Bravo"], folder="Gym", prefix="g"),
            record(tmp_path, YT + "PLcar", ["Charlie", "Delta"], folder="Car", prefix="c"))


def test_two_playlists_become_one_and_two_again(tmp_path, two):
    before = library(tmp_path)
    combine(tmp_path, "Drive", *two)
    assert library(tmp_path) == before          # until the next run, or the page says so
    go(tmp_path)
    assert sorted(library(tmp_path).values()) == [
        "Drive/(0001) Alpha.mp3", "Drive/(0002) Bravo.mp3", "Drive/(0003) Charlie.mp3", "Drive/(0004) Delta.mp3"]
    assert sorted(p.name for p in tmp_path.iterdir() if not p.name.startswith(".")) == ["Drive", "Drive.m3u8"]
    assert listed(tmp_path / "Drive.m3u8") == sorted(library(tmp_path).values())
    assert "#PLAYLIST:Drive" in (tmp_path / "Drive.m3u8").read_text(encoding="utf-8")
    nothing_is_missing(tmp_path, *two)
    assert fresh(tmp_path, two[1]).folder == "Car"      # a run still asks for that one

    def times():
        return {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*") if p.is_file()}
    was = times()
    go(tmp_path)
    assert times() == was                       # nothing to do costs nothing, no record is written

    delete(StateStore(tmp_path), "Drive")
    go(tmp_path)
    assert library(tmp_path) == before
    assert not (tmp_path / "Drive").exists() and not (tmp_path / "Drive.m3u8").exists()
    assert listed(tmp_path / "Gym.m3u8") == ["Gym/(0001) Alpha.mp3", "Gym/(0002) Bravo.mp3"]
    nothing_is_missing(tmp_path, *two)


def test_the_tags_are_the_combinations(tmp_path, two):
    two[1].update_meta(album_artist="Me")
    two[1].save()
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    st = fresh(tmp_path, two[1])
    tags = plan_for(st, st.track("c1")).tags
    assert (tags["TIT2"], tags["TSOT"], tags["TALB"], tags["TPE2"], tags["TRCK"]) == (
        "Charlie", "(0003) Charlie", "Drive", "Me", "3")
    st = fresh(tmp_path, two[0])
    assert plan_for(st, st.track("g1")).tags["TPE2"] == "Me"        # one album, not one for each uploader


def test_a_song_of_an_artist_page_loses_its_number_again(tmp_path, two):
    page = record(tmp_path, "https://open.spotify.com/artist/x", ["Echo"], folder="Echo", provider="spotify")
    combine(tmp_path, "Drive", two[0], page)
    go(tmp_path)
    st = fresh(tmp_path, page)
    assert plan_for(st, st.track("t1")).tags["TSOT"] == "(0003) Echo"
    delete(StateStore(tmp_path), "Drive")
    go(tmp_path)
    st = fresh(tmp_path, page)
    assert plan_for(st, st.track("t1")).tags["TSOT"] == ""
    assert "Echo/Echo.mp3" in library(tmp_path).values()


def test_a_song_in_two_of_them_is_there_once_and_neither_copy_is_lost(tmp_path):
    gym = record(tmp_path, YT + "PLgym", ["Alpha", "Bravo"], folder="Gym")
    car = record(tmp_path, YT + "PLcar", ["Alpha", "Delta"], folder="Car")      # t1 is in both
    car.data["tracks"]["t3"] = {**car.data["tracks"].pop("t2"), "id": "other"}
    car.save()
    before = library(tmp_path)
    combine(tmp_path, "Drive", gym, car)
    go(tmp_path)
    assert sorted(library(tmp_path).values()) == [
        ".doubles/Car/(0001) Alpha.mp3", "Drive/(0001) Alpha.mp3", "Drive/(0002) Bravo.mp3", "Drive/(0003) Delta.mp3"]
    nothing_is_missing(tmp_path, gym, car)

    # It leaves the first one: the other's takes over, at its own place
    run(tmp_path, YT + "PLgym", "Gym", entries=[{"key": "t2", "id": "t2", "index": 1, "title": "Bravo"}])
    go(tmp_path)
    assert sorted(library(tmp_path).values()) == [
        "Drive/(0001) Bravo.mp3", "Drive/(0002) Alpha.mp3", "Drive/(0003) Delta.mp3", "_removed/Gym/(0001) Alpha.mp3"]
    nothing_is_missing(tmp_path, gym, car)
    delete(StateStore(tmp_path), "Drive")
    go(tmp_path)
    assert {k: v for k, v in library(tmp_path).items() if "PLcar" in k} == {
        k: v for k, v in before.items() if "PLcar" in k}


def test_twice_in_one_playlist_stays_twice(tmp_path, two):
    st = two[0]
    st.sync_tracks([{"key": "g1", "id": "g1", "index": 1, "title": "Alpha"},
                    {"key": "g1#2", "id": "g1", "index": 2, "title": "Alpha"}])
    again = tmp_path / "Gym" / "(0002) Alpha.mp3"
    again.write_bytes(b"again")
    st.mark("g1#2", DONE, file=again, save=False)
    st.save()
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    assert library(tmp_path)["again"] == "Drive/(0002) Alpha.mp3"


@pytest.mark.parametrize("a, b, same", [
    (("spotify", "Just the Way You Are", ["Milky"], 200),
     ("youtube", "Milky - Just The Way You Are", ["Milky"], 201), True),
    (("youtube", "Milky - Just The Way You Are (Official Video)", ["Milky"], 200),
     ("spotify", "Just the Way You Are", ["Milky"], 200), True),
    (("spotify", "Just the Way You Are", ["Milky"], 200),
     ("youtube", "Milky - Just The Way You Are", ["Milky"], 260), False),
    (("spotify", "Just the Way You Are", ["Milky"], 200),
     ("youtube", "Milky - Just The Way You Are (Slowed)", ["Milky"], 200), False),
    (("youtube", "Artist - Song", ["Uploads"], 200), ("soundcloud", "Song", ["Artist"], 200), True),
    (("youtube", "Artist - Song", ["Uploads"], 200), ("soundcloud", "Song", ["Somebody"], 200), False),
    (("youtube", "Artist - Song", ["Uploads"], 200), ("youtube", "Artist - Song", ["Uploads"], 200), False),
    (("youtube", "Song", ["Artist"], 0), ("soundcloud", "Song", ["Artist"], 0), False),
])
def test_when_two_services_have_one_song(a, b, same):
    def track(title, artists, seconds):
        return {"title": title, "artists": artists, "duration_ms": seconds * 1000}
    assert same_song(a[0], track(*a[1:]), b[0], track(*b[1:])) is same


def test_a_song_of_two_services_is_there_once(tmp_path):
    spotify = record(tmp_path, SPOTIFY + "x", ["Just the Way You Are"], folder="Gym", provider="spotify")
    youtube = record(tmp_path, YT + "PLcar", ["Milky - Just The Way You Are", "Delta"], folder="Car", prefix="y")
    for st, key in ((spotify, "t1"), (youtube, "y1")):
        st.note(key, artists=["Milky"], duration_ms=200_000, file_index=1)
        st.save()
    combine(tmp_path, "Drive", youtube, spotify)
    go(tmp_path)
    assert sorted(p.name for p in (tmp_path / "Drive").iterdir()) == [
        "(0001) Just The Way You Are.mp3", "(0002) Delta.mp3"]
    # It has to be downloaded again, and nobody would see it: no copy of an upload for Spotify's
    assert fresh(tmp_path, spotify).track("t1")["double"]["provider"] == "youtube"


def test_one_that_isnt_downloaded_gives_its_place_to_the_one_that_is(tmp_path, two):
    gym, car = two
    car.note("c1", id="g1")
    car.save()
    (tmp_path / "Gym" / "(0001) Alpha.mp3").unlink()
    gym.mark("g1", FAILED, error="no")
    gym.note("g1", file="")
    gym.save()
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    assert sorted(library(tmp_path).values()) == [
        "Drive/(0001) Charlie.mp3", "Drive/(0002) Bravo.mp3", "Drive/(0003) Delta.mp3"]


def test_another_order_with_the_same_names(tmp_path):
    """Every file gets a name that another one has."""
    lists = lists_of(tmp_path, "abc", ["Intro", "Intro"])
    combine(tmp_path, "All", *lists)
    go(tmp_path)
    one = library(tmp_path)
    combine(tmp_path, "All", *reversed(lists), was="All")
    go(tmp_path)
    now = library(tmp_path)
    assert sorted(now.values()) == [f"All/(000{n}) Intro.mp3" for n in range(1, 7)]
    assert set(now) == set(one) and now != one
    nothing_is_missing(tmp_path, *lists)


class CutOff(BaseException):
    """The power went."""


def _cut_off_at(monkeypatch, nth):
    """Stop at the nth thing that changes the disk, counting both the moves and what is written."""
    count = 0

    def counted(real):
        def call(*args, **kwargs):
            nonlocal count
            count += 1
            if count == nth:
                raise CutOff
            return real(*args, **kwargs)
        return call
    monkeypatch.setattr(os, "rename", counted(os.rename))
    monkeypatch.setattr(os, "replace", counted(os.replace))


@pytest.mark.parametrize("what", ["combine", "turn around", "apart"])
def test_cut_off_anywhere_nothing_is_lost(tmp_path, what):
    """At every single step: the next run finds each song, and puts it where it belongs."""
    for nth in range(1, 60):
        root = tmp_path / str(nth)
        root.mkdir()
        lists = lists_of(root, "ab", ["Intro", "Same", "Same"])
        lists[1].note("b-1", id="a-1")
        lists[1].save()
        combine(root, "All", *lists)
        if what != "combine":
            go(root)
            if what == "apart":
                delete(StateStore(root), "All")
            else:
                combine(root, "All", *reversed(lists), was="All")
        songs = set(library(root))
        with pytest.MonkeyPatch.context() as patched:
            _cut_off_at(patched, nth)
            try:
                go(root)
                done = True
            except CutOff:
                done = False
        go(root)
        now = library(root)
        assert set(now) == songs, f"step {nth}"
        nothing_is_missing(root, *lists)
        for st in lists:                        # and every record has its own, not one of the same name
            st = fresh(root, st)
            assert [st.file_path(t).read_bytes().decode() for t in st.ordered()] == [
                t["key"] for t in st.ordered()], f"step {nth}"
        if what == "apart":
            assert not (root / "All").exists() and not (root / ".doubles").exists()
        else:
            assert sorted(v for v in now.values() if v.startswith("All/")) == [
                "All/(0001) Intro.mp3", *(f"All/(000{n}) Same.mp3" for n in range(2, 6))], f"step {nth}"
        if done:
            assert nth > 10
            return
    raise AssertionError("it never got through")


def test_a_song_that_is_open_somewhere_moves_the_next_time(tmp_path, two, monkeypatch, caplog):
    combine(tmp_path, "Drive", *two)
    rename = os.rename

    def refuses(src, dst):
        if Path(src).name == "(0002) Bravo.mp3":
            raise PermissionError(13, "in use")
        rename(src, dst)
    monkeypatch.setattr(os, "rename", refuses)
    go(tmp_path)
    assert "Gym/(0002) Bravo.mp3" in library(tmp_path).values() and "Bravo" in caplog.text
    nothing_is_missing(tmp_path, *two)
    monkeypatch.setattr(os, "rename", rename)
    go(tmp_path)
    assert len(list((tmp_path / "Drive").iterdir())) == 4 and not (tmp_path / "Gym").exists()


def test_a_strange_file_in_the_way_stays(tmp_path, two):
    combine(tmp_path, "Drive", *two)
    (tmp_path / "Drive").mkdir()
    (tmp_path / "Drive" / "(0001) Alpha.mp3").write_bytes(b"somebody's")
    (tmp_path / "Gym" / "notes.txt").write_text("mine")
    go(tmp_path)
    assert library(tmp_path)["somebody's"] == "Drive/(0001) Alpha.mp3"
    assert "Drive/(0001) Alpha (2).mp3" in library(tmp_path).values()
    assert (tmp_path / "Gym" / "notes.txt").is_file()
    was = library(tmp_path)
    go(tmp_path)
    assert library(tmp_path) == was


def test_tidying_one_leaves_the_others_alone(tmp_path, two):
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    was = library(tmp_path)
    for link, name in ((YT + "PLgym", "Gym"), (YT + "PLcar", "Car")):
        st = run(tmp_path, link, name)
        assert st.folder == name and st.summary()["done"] == 2
    assert library(tmp_path) == was


def test_a_playlist_under_two_links_with_one_of_them_combined(tmp_path):
    """Its other record has the same files, and took them out of the combination again."""
    link = "https://open.spotify.com/{}playlist/abc"
    one = record(tmp_path, link.format(""), ["Alpha"], folder="Gym", provider="spotify")
    two = record(tmp_path, link.format("intl-de/"), ["Alpha"], folder="Gym", provider="spotify")
    car = record(tmp_path, YT + "PLcar", ["Charlie"], folder="Car", prefix="c")
    combine(tmp_path, "Drive", one, car)
    go(tmp_path)
    assert fresh(tmp_path, two).track("t1")["file"] == "Drive/(0001) Alpha.mp3"
    run(tmp_path, link.format("intl-de/"), "Gym", provider="spotify")
    assert (tmp_path / "Drive" / "(0001) Alpha.mp3").is_file() and (tmp_path / "Gym").is_dir()
    nothing_is_missing(tmp_path, one, two, car)


def test_a_record_that_cant_be_read_changes_nothing(tmp_path, two, monkeypatch, caplog):
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    was = library(tmp_path)
    real = StateStore.load
    monkeypatch.setattr(StateStore, "load", lambda self, provider, key:
                        None if key == two[0].key else real(self, provider, key))
    go(tmp_path)
    assert library(tmp_path) == was and "can't be read" in caplog.text


def test_a_list_that_cant_be_read_takes_nothing_apart(tmp_path, two):
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    was = library(tmp_path)
    (tmp_path / ".web" / "combined.json").write_text("{", encoding="utf-8")
    assert combining.settle_safely(StateStore(tmp_path), LOG) == []
    assert library(tmp_path) == was


def test_what_can_be_combined(tmp_path, two):
    gym, car = two
    third = record(tmp_path, YT + "PLx", ["X-ray"], folder="Third", prefix="x")
    for name, playlists, why in ((" ", two, "name"), ("A", [gym], "two"), ("A", [gym, gym], "two")):
        with pytest.raises(CombinedError, match=why):
            combine(tmp_path, name, *playlists)
    combine(tmp_path, "Drive", gym, car)
    with pytest.raises(CombinedError, match="Car.*Drive"):
        combine(tmp_path, "Other", car, third)
    with pytest.raises(CombinedError, match="already"):
        combine(tmp_path, "drive", third, record(tmp_path, YT + "PLy", ["Y"], folder="Fourth", prefix="y"))
    with pytest.raises(CombinedError, match="any more"):
        combine(tmp_path, "New", gym, car, was="Old")
    [now] = combine(tmp_path, "Ride", gym, car, third, was="Drive")
    assert (now["name"], now["folder"], len(now["playlists"])) == ("Ride", "Ride", 3)


def test_two_playlists_of_one_name_combined_under_it(tmp_path):
    one = record(tmp_path, SPOTIFY + "x", ["Alpha"], folder="Chill", provider="spotify")
    two = record(tmp_path, YT + "PLc", ["Bravo"], folder="Chill (2)", prefix="c")
    [now] = combine(tmp_path, "Chill", one, two)
    assert now["name"] == "Chill" and now["folder"] == "Chill (combined)"
    go(tmp_path)
    assert "#PLAYLIST:Chill\n" in (tmp_path / "Chill (combined).m3u8").read_text(encoding="utf-8")


def test_a_new_playlist_never_gets_the_folder(tmp_path, two):
    combine(tmp_path, "Drive", *two)
    st = run(tmp_path, YT + "PLnew", "Drive", entries=[{"key": "n", "id": "n", "index": 1, "title": "New"}])
    assert st.folder == "Drive (2)"


def test_a_new_name_moves_the_folder(tmp_path, two):
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    combine(tmp_path, "Ride", *two, was="Drive")
    go(tmp_path)
    assert {v.split("/")[0] for v in library(tmp_path).values()} == {"Ride"}
    assert sorted(p.name for p in tmp_path.iterdir() if not p.name.startswith(".")) == ["Ride", "Ride.m3u8"]


def test_a_song_that_comes_back_goes_back_in(tmp_path, two):
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    both = [{"key": f"g{i}", "id": f"g{i}", "index": i, "title": t} for i, t in ((1, "Alpha"), (2, "Bravo"))]
    run(tmp_path, YT + "PLgym", "Gym", entries=both[1:])
    go(tmp_path)
    assert "_removed/Gym/(0001) Alpha.mp3" in library(tmp_path).values()
    run(tmp_path, YT + "PLgym", "Gym", entries=both)
    go(tmp_path)
    assert sorted(library(tmp_path).values())[:2] == ["Drive/(0001) Alpha.mp3", "Drive/(0002) Bravo.mp3"]


def test_a_preview_sees_them_where_they_are(tmp_path, two):
    two[1].note("c1", id="g1")
    two[1].save()
    combine(tmp_path, "Drive", *two)
    go(tmp_path)
    with copy_of(tmp_path) as copy:
        for st in two:
            there = StateStore(copy).load(*key_of(st))
            assert there.heal() == 0
            assert tidy_playlist(there, since=0).note() == ""
        assert combinations(copy) == combinations(tmp_path)


def test_the_list_is_kept_in_order(tmp_path, two):
    combine(tmp_path, "Drive", two[1], two[0])
    kept = json.loads((tmp_path / ".web" / "combined.json").read_text(encoding="utf-8"))
    assert [p["key"] for p in kept[0]["playlists"]] == [two[1].key, two[0].key]


def test_one_song_by_itself(tmp_path, two, source):  # noqa: F811
    """Another name for it (#295) and another source (#41), without a run."""
    st = mix(tmp_path, ("One", "(0001) One.mp3", DONE), ("Two", "", FAILED))
    combine(tmp_path, "Drive", two[0], st)
    go(tmp_path)
    coord = make_coord(tmp_path)
    coord.use_link([coord.store.open("soundcloud", SET)], "2", VIDEO)
    assert fresh(tmp_path, st).track("2")["file"] == "Drive/(0004) Two.mp3"
    coord = make_coord(tmp_path)
    assert coord.rename_song([coord.store.open("soundcloud", SET)], "1", "Uno", "")
    assert fresh(tmp_path, st).track("1")["file"] == "Drive/(0003) Uno.mp3"
    assert listed(tmp_path / "Drive.m3u8")[2:] == ["Drive/(0003) Uno.mp3", "Drive/(0004) Two.mp3"]
    assert not (tmp_path / "Mix").exists() and not (tmp_path / "Mix.m3u8").exists()


def test_spotifys_songs_downloaded_again_take_the_old_ones_place(tmp_path, two):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    st = StateStore(tmp_path).open("spotify", SPOTIFY_LIST)
    combine(tmp_path, "Drive", two[0], st)
    go(tmp_path)
    for n in (1, 2, 3):
        (tmp_path / "Drive" / f"(000{n + 2}) Song {n}.mp3").write_bytes(b"old")
    StateStore(tmp_path).reset([key_of(st)])
    fake = FakeSpotdl(tmp_path / "PL", songs(), fail=["id2"])
    run_spotify(tmp_path, fake)
    assert fake.downloaded == ["id1", "id3"]
    go(tmp_path)
    drive = {p.name: p.read_bytes() for p in (tmp_path / "Drive").iterdir()}
    assert sorted(drive)[2:] == ["(0003) Song 1.mp3", "(0004) Song 2.mp3", "(0005) Song 3.mp3"]
    assert drive["(0003) Song 1.mp3"] != b"old" and drive["(0004) Song 2.mp3"] == b"old"   # the one that failed


def test_combining_without_a_run(tmp_path, two):
    combine(tmp_path, "Drive", *two)
    make_coord(tmp_path).combine()
    assert len(list((tmp_path / "Drive").iterdir())) == 4
    st = fresh(tmp_path, two[1])
    assert st.track("c1")["tagged"] == plan_for(st, st.track("c1")).sig     # its number is in the tags too
    assert not list((tmp_path / ".web").glob("running-*"))
