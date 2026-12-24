"""Two playlists with one name: separate folders, and no file lost getting there."""

import logging
import time

import pytest

from src.dedupe import DoneIndex
from src.downloaders import spotdl_runner
from src.folders import claim_folder
from src.state import DONE, PENDING, StateStore
from src.tidy import match_files, tidy_playlist
from tests.test_spotify_state import FakeSpotdl, run_spotify, songs

YT = "https://www.youtube.com/playlist?list="
LOG = logging.getLogger("test-folders")


def record(root, link, titles, folder="Music", provider="youtube", created=1.0, write=True, prefix="t"):
    """A saved record of an earlier run, with its files."""
    st = StateStore(root).open(provider, link)
    st.data["created_at"] = created
    st.update_meta(name=folder, folder=folder)
    st.sync_tracks([{"key": f"{prefix}{i}", "id": f"{prefix}{i}", "index": i, "title": t}
                    for i, t in enumerate(titles, 1)])
    for i, t in enumerate(titles, 1):
        path = root / folder / f"({i:04d}) {t}.mp3"
        if write:
            path.parent.mkdir(exist_ok=True)
            if not path.exists():
                path.write_bytes(f"{link}:{t}".encode())
        st.mark(f"{prefix}{i}", DONE, file=path, save=False)
    st.save()
    return st


def run(root, link, wanted="Music", provider="youtube", store=None, entries=None):
    """What a run does with one playlist, up to the downloads."""
    store = store or StateStore(root)
    st = store.open(provider, link)
    entries = entries if entries is not None else [
        {"key": t["key"], "id": t.get("id"), "index": t["index"], "title": t["title"]} for t in st.ordered()]
    claim = claim_folder(store, st, wanted, [e["key"] for e in entries],
                         lambda f: len(match_files(root / f, entries)))
    st.update_meta(name=wanted, folder=claim.folder)
    st.sync_tracks(entries)
    tidy_playlist(st, since=time.time() + 5, shared_folder=store.shares_folder(st),
                  foreign=claim.foreign, came_from=claim.came_from)
    st.heal()
    st.save()
    return st


def names(folder):
    return sorted(p.name for p in folder.glob("*.mp3")) if folder.is_dir() else []


def test_a_playlist_on_its_own_keeps_exactly_its_name(tmp_path):
    record(tmp_path, YT + "A", ["One"])
    assert run(tmp_path, YT + "A").folder == "Music"
    assert names(tmp_path / "Music") == ["(0001) One.mp3"]
    # A folder from before records existed is taken over, not avoided.
    (tmp_path / "Old").mkdir()
    (tmp_path / "Old" / "0001 Someone - Song.mp3").write_bytes(b"x")
    entries = [{"key": "s", "id": "s", "index": 1, "title": "Song"}]
    assert run(tmp_path, YT + "B", wanted="Old", entries=entries).folder == "Old"


def test_the_second_playlist_gets_a_suffix_and_keeps_it(tmp_path):
    record(tmp_path, YT + "A", ["One"])
    entries = [{"key": "b1", "id": "b1", "index": 1, "title": "Other"}]
    assert run(tmp_path, YT + "B", entries=entries).folder == "Music (2)"
    record(tmp_path, YT + "B", ["Other"], folder="Music (2)", created=2.0, prefix="b")
    third = [{"key": "c1", "id": "c1", "index": 1, "title": "Third"}]
    assert run(tmp_path, YT + "C", entries=third).folder == "Music (3)"
    assert run(tmp_path, YT + "B").folder == "Music (2)"
    # Even once the plain name is free: moving back would gain nothing.
    (tmp_path / "Music" / "(0001) One.mp3").unlink()
    assert run(tmp_path, YT + "B").folder == "Music (2)"


def test_two_new_playlists_in_one_run_never_share(tmp_path):
    store = StateStore(tmp_path)
    a = run(tmp_path, YT + "A", store=store, entries=[{"key": "a", "index": 1, "title": "A"}])
    b = run(tmp_path, "https://soundcloud.com/x/sets/music", provider="soundcloud", store=store,
            entries=[{"key": "b", "index": 1, "title": "B"}])
    assert (a.folder, b.folder) == ("Music", "Music (2)")


def test_a_name_whose_files_are_all_gone_is_free(tmp_path):
    record(tmp_path, YT + "A", ["One"], write=False)
    assert run(tmp_path, YT + "B", entries=[{"key": "b", "index": 1, "title": "B"}]).folder == "Music"


@pytest.mark.parametrize("first", ["A", "B"])
def test_mixed_files_are_sorted_out_without_losing_any(tmp_path, first):
    record(tmp_path, YT + "A", ["One", "Shared", "Three"], created=1.0, prefix="a")
    b = record(tmp_path, YT + "B", ["Uno", "Shared"], created=2.0, prefix="b")     # both own "(0002) Shared"
    stray = tmp_path / "Music" / "(0009) Nobody knows.mp3"
    stray.write_bytes(b"stray")
    before = {p.read_bytes() for p in (tmp_path / "Music").iterdir()}

    for link in (first, "B" if first == "A" else "A"):
        run(tmp_path, YT + link)

    assert names(tmp_path / "Music (2)") == ["(0001) Uno.mp3", "(0002) Shared.mp3"]
    assert set(names(tmp_path / "Music")) >= {"(0001) One.mp3", "(0002) Shared.mp3", "(0003) Three.mp3"}
    after = {p.read_bytes() for p in tmp_path.rglob("*.mp3")}
    assert before <= after
    store = StateStore(tmp_path)
    for link, total in (("A", 3), ("B", 2)):
        st = store.open("youtube", YT + link)
        assert st.summary()["done"] == total, "nothing is fetched again"
        assert all(st.file_path(t).is_file() for t in st.ordered())
    assert b.key != store.open("youtube", YT + "A").key


def test_a_failed_copy_leaves_the_other_playlists_file(tmp_path, monkeypatch):
    record(tmp_path, YT + "A", ["Shared"], created=1.0, prefix="a")
    record(tmp_path, YT + "B", ["Shared"], created=2.0, prefix="b")

    def full_disk(src, dst):
        dst.write_bytes(b"half")
        raise OSError("disk full")

    monkeypatch.setattr("src.tidy.shutil.copy2", full_disk)
    st = run(tmp_path, YT + "B")
    assert (tmp_path / "Music" / "(0001) Shared.mp3").is_file()
    assert not list((tmp_path / "Music (2)").iterdir())
    monkeypatch.undo()
    st = run(tmp_path, YT + "B")                      # and the next run finishes the job
    assert st.file_path(st.track("b1")).parent.name == "Music (2)" and st.is_done("b1")


def test_a_reset_track_lets_go_of_the_other_playlists_file(tmp_path):
    # Its re-download deletes "the old copy it replaces": here that is A's.
    record(tmp_path, YT + "A", ["Shared"], created=1.0, prefix="a")
    record(tmp_path, YT + "B", ["Shared"], created=2.0, prefix="b").reset()
    st = run(tmp_path, YT + "B")
    assert (st.track("b1")["status"], st.track("b1")["file"]) == (PENDING, "")
    assert (tmp_path / "Music" / "(0001) Shared.mp3").is_file()


def test_the_older_playlists_sweep_leaves_files_of_the_one_not_moved_yet(tmp_path):
    record(tmp_path, YT + "A", ["One"], created=1.0, prefix="a")
    record(tmp_path, YT + "B", ["Uno"], created=2.0, prefix="b")
    run(tmp_path, YT + "A")
    assert names(tmp_path / "Music") == ["(0001) One.mp3", "(0001) Uno.mp3"]


@pytest.mark.parametrize("provider,one,two", [
    ("spotify", "https://open.spotify.com/playlist/abc", "https://open.spotify.com/intl-de/playlist/abc"),
    ("soundcloud", "https://soundcloud.com/me/sets/mix", "https://soundcloud.com/me/sets/mix/s-SECRET"),
    ("soundcloud", "https://soundcloud.com/me/sets/mix", "https://soundcloud.com/me/sets/renamed"),
])
def test_one_playlist_under_two_links_stays_in_one_folder(tmp_path, provider, one, two):
    st = record(tmp_path, one, ["One", "Two"], provider=provider)
    entries = [{"key": t["key"], "id": t["id"], "index": t["index"], "title": t["title"]} for t in st.ordered()]
    assert run(tmp_path, two, provider=provider, entries=entries).folder == "Music"


def test_the_duplicate_index_still_finds_a_file_that_was_copied_out(tmp_path):
    record(tmp_path, YT + "A", ["Shared"], created=1.0, prefix="s")
    record(tmp_path, YT + "B", ["Shared"], created=2.0, prefix="s")
    index = DoneIndex(StateStore(tmp_path))
    run(tmp_path, YT + "B")
    assert index.find("youtube", "s1") is not None


def test_spotify_downloads_into_the_suffixed_folder(tmp_path):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(1)))
    second = [dict(s, name=f"Other {i}", song_id=f"o{i}", url=f"https://open.spotify.com/track/o{i}")
              for i, s in enumerate(songs(2), 1)]
    fake = FakeSpotdl(tmp_path / "PL", second)
    _, coord = run_spotify(tmp_path, fake, link="https://open.spotify.com/playlist/other")
    assert names(tmp_path / "PL") == ["(0001) Song 1.mp3"]
    assert names(tmp_path / "PL (2)") == ["(0001) Other 1.mp3", "(0002) Other 2.mp3"]
    assert coord.store.open("spotify", "https://open.spotify.com/playlist/other").summary()["done"] == 2


def test_the_runner_only_replaces_the_folder():
    file = "{list-position} {title} - {artists}.{output-ext}"
    assert spotdl_runner.in_folder("{list-name}/" + file, "Music (2)") == "Music (2)/" + file
