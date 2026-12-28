import json
import os
import threading
import time
from pathlib import Path

import pytest

from src import state
from src.state import (
    DONE,
    FAILED,
    PENDING,
    UNAVAILABLE,
    PlaylistState,
    RecordError,
    StateStore,
    playlist_key,
    read_legacy_archive,
)

SC_LINK = ("https://soundcloud.com/tc6idm/sets/gym-bangers?si=694aee8a63c74c298eebbf0085c0ee31"
           "&utm_source=clipboard&utm_medium=text&utm_campaign=social_sharing")


def _tracks(n):
    return [{"key": str(i), "index": i, "id": str(i), "title": f"Song {i}", "artists": ["A"]}
            for i in range(1, n + 1)]


# ── Keys ──────────────────────────────────────────────────────────────

def test_soundcloud_key_matches_the_legacy_archive_filename():
    # The real archive file this project already has on disk for that link.
    assert playlist_key("soundcloud", SC_LINK) == "tc6idm-sets-gym-bangers-75ea4659"


def test_key_ignores_share_link_noise():
    a = playlist_key("spotify", "https://open.spotify.com/playlist/0SeWUhJeF037ZDWZeBxEZl?si=aaa")
    b = playlist_key("spotify", "https://open.spotify.com/playlist/0SeWUhJeF037ZDWZeBxEZl?si=bbb")
    assert a == b


def test_spotify_key_is_case_sensitive():
    a = playlist_key("spotify", "https://open.spotify.com/playlist/AbCdEf")
    b = playlist_key("spotify", "https://open.spotify.com/playlist/abcdef")
    assert a != b


def test_youtube_key_uses_the_list_id_not_the_watch_path():
    a = playlist_key("youtube", "https://www.youtube.com/watch?v=one&list=PLabc")
    b = playlist_key("youtube", "https://www.youtube.com/watch?v=two&list=PLabc")
    c = playlist_key("youtube", "https://www.youtube.com/watch?v=one&list=PLxyz")
    assert a == b
    assert a != c


# ── Record lifecycle ──────────────────────────────────────────────────

def test_record_round_trips_through_disk(tmp_path):
    store = StateStore(tmp_path)
    st = store.open("soundcloud", SC_LINK)
    st.update_meta(name="GYM BANGERS", folder="GYM BANGERS")
    st.sync_tracks(_tracks(3))
    (tmp_path / "GYM BANGERS").mkdir()
    song = tmp_path / "GYM BANGERS" / "0001 A - Song 1.mp3"
    song.write_bytes(b"x")
    st.mark("1", DONE, file=song)
    st.mark("2", FAILED, error="boom")

    reloaded = StateStore(tmp_path).load("soundcloud", st.key)
    assert reloaded is not None and not reloaded.is_new
    tracks = {t["key"]: t for t in reloaded.ordered()}
    assert tracks["1"]["status"] == DONE
    assert tracks["1"]["file"] == "GYM BANGERS/0001 A - Song 1.mp3"   # relative, portable
    assert tracks["2"]["status"] == FAILED and tracks["2"]["error"] == "boom"
    assert tracks["3"]["status"] == PENDING
    s = reloaded.summary()
    assert (s["done"], s["failed"], s["pending"], s["left"], s["total"]) == (1, 1, 1, 2, 3)


def test_save_leaves_no_temp_file_behind(tmp_path):
    st = StateStore(tmp_path).open("youtube", "https://youtube.com/playlist?list=PL1")
    st.sync_tracks(_tracks(2))
    st.save()
    st.save()
    files = sorted((tmp_path / ".state" / "youtube").iterdir())
    assert [f.suffix for f in files] == [".json", ".bak"]
    for f in files:
        json.loads(f.read_text(encoding="utf-8"))   # complete, valid JSON


def test_sync_keeps_status_and_learned_titles(tmp_path):
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(2))
    st.mark("1", DONE)
    # A later resolve: track 1 arrives as a title-less stub, track 2 has left
    # the playlist and a new track 3 joined.
    st.sync_tracks([{"key": "1", "index": 1, "id": "1", "title": ""},
                    {"key": "3", "index": 2, "id": "3", "title": "New"}])
    tracks = {t["key"]: t for t in st.ordered()}
    assert set(tracks) == {"1", "3"}
    assert tracks["1"]["status"] == DONE and tracks["1"]["title"] == "Song 1"
    assert tracks["3"]["status"] == PENDING


def test_reset_makes_everything_pending_and_survives_reload(tmp_path):
    store = StateStore(tmp_path)
    st = store.open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(3))
    for k in ("1", "2"):
        st.mark(k, DONE)
    st.mark("3", UNAVAILABLE, error="404")

    assert store.reset([("soundcloud", st.key)]) == 1

    reloaded = StateStore(tmp_path).load("soundcloud", st.key)
    assert reloaded is not None
    # Still a known record, so the next run won't re-seed it from the MP3s on
    # disk — that would quietly undo the reset.
    assert reloaded.is_new is False
    assert reloaded.data["reset_at"]
    assert {t["status"] for t in reloaded.ordered()} == {PENDING}


def test_reset_all_resets_every_record(tmp_path):
    store = StateStore(tmp_path)
    for link in (SC_LINK, "https://soundcloud.com/x/sets/other"):
        st = store.open("soundcloud", link)
        st.sync_tracks(_tracks(1))
        st.mark("1", DONE)
    assert StateStore(tmp_path).reset() == 2
    assert all(s.summary()["done"] == 0 for s in StateStore(tmp_path).all())


def test_heal_sends_deleted_files_back_to_pending(tmp_path):
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(2))
    kept, deleted = tmp_path / "a.mp3", tmp_path / "b.mp3"
    kept.write_bytes(b"x")
    deleted.write_bytes(b"x")
    st.mark("1", DONE, file=kept)
    st.mark("2", DONE, file=deleted)
    deleted.unlink()

    assert st.heal() == 1
    assert [st.track(k)["status"] for k in "12"] == [DONE, PENDING]


def test_new_songs_are_the_ones_a_run_added(tmp_path):
    st = StateStore(tmp_path).open("youtube", "https://www.youtube.com/playlist?list=PL1")
    st.sync_tracks(_tracks(4))
    keys = [t["key"] for t in st.ordered()]
    st.mark(keys[0], DONE)                  # on disk already, found on first sight
    assert st.new_songs() == []             # nobody has looked at the files yet
    st.heal()
    st.mark(keys[1], DONE)
    st.mark(keys[2], FAILED)
    st.heal()                               # the same playlist under a second link
    st.mark(keys[3], DONE)
    assert [t["key"] for t in st.new_songs()] == [keys[1], keys[3]]


def test_concurrent_marks_all_land(tmp_path):
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(40))

    def worker(keys):
        for k in keys:
            st.mark(k, DONE)

    threads = [threading.Thread(target=worker, args=([str(i) for i in range(n, 41, 4)],))
               for n in range(1, 5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    reloaded = PlaylistState(st.path, tmp_path, "soundcloud", st.key)
    assert reloaded.summary()["done"] == 40


def test_load_rejects_path_tricks(tmp_path):
    store = StateStore(tmp_path)
    assert store.load("soundcloud", "../../etc") is None
    assert store.load("../x", "abc") is None


def test_corrupt_record_is_treated_as_new(tmp_path):
    store = StateStore(tmp_path)
    key = playlist_key("soundcloud", SC_LINK)
    path = store.path_for("soundcloud", key)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert store.open("soundcloud", SC_LINK).is_new
    [kept] = path.parent.iterdir()
    assert ".json.corrupt-" in kept.name and kept.read_text(encoding="utf-8") == "{not json"


@pytest.mark.parametrize("damage", ["", "{not json", '{"tracks": 3}', "[]"])
@pytest.mark.parametrize("links", [True, False])
def test_a_damaged_record_falls_back_to_the_one_before(tmp_path, monkeypatch, caplog, damage, links):
    if not links:       # an exFAT disk
        def refuses(*args):
            raise OSError("not supported")
        monkeypatch.setattr(os, "link", refuses)
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(3))
    st.mark("1", UNAVAILABLE, error="gone")
    st.mark("2", DONE)
    st.path.write_text(damage, encoding="utf-8")            # a power cut in the middle of the last save

    assert [s.summary()["unavailable"] for s in StateStore(tmp_path).all()] == [1]      # the Library
    assert "was damaged" in caplog.text
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    assert not st.is_new and st.track("1")["status"] == UNAVAILABLE and st.track("2")["status"] == PENDING
    assert len(list(st.path.parent.glob("*.corrupt-*"))) == 1


def test_only_a_few_damaged_records_are_kept(tmp_path, monkeypatch):
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    for i in range(6):
        monkeypatch.setattr("src.state.time.strftime", lambda fmt, i=i: f"2026-{i}")
        st.path.parent.mkdir(parents=True, exist_ok=True)
        st.path.write_text(f"bad {i}", encoding="utf-8")
        StateStore(tmp_path).open("soundcloud", SC_LINK)
    assert [p.read_text() for p in sorted(st.path.parent.iterdir())] == ["bad 3", "bad 4", "bad 5"]


@pytest.mark.parametrize("why", ["locked", "newer"])
def test_a_good_record_that_cant_be_used_is_never_written_over(tmp_path, monkeypatch, caplog, why):
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(2))
    if why == "newer":
        st.data["version"] = 99
    st.save()
    before = st.path.read_bytes()
    if why == "locked":
        def locked(self, **kwargs):
            raise PermissionError("in use")
        monkeypatch.setattr(Path, "read_text", locked)
    store = StateStore(tmp_path)
    with pytest.raises(RecordError, match=why if why == "newer" else "in use"):
        store.open("soundcloud", SC_LINK)
    assert store.all() == [] and "Left out of the library" in caplog.text
    assert st.path.read_bytes() == before


# ── Summaries ──

def test_a_summary_is_read_once_until_its_record_changes(tmp_path, monkeypatch):
    # Each click on a switch in the Links tab used to parse every record in the library.
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(3))
    st.save()
    read = []
    real = state._parse_record
    monkeypatch.setattr(state, "_parse_record", lambda path: read.append(path) or real(path))

    def summary():
        return StateStore(tmp_path).summary("soundcloud", st.key)       # each request makes its own store

    first = summary()
    assert first == st.summary() and first["done"] == 0
    first["cover"] = "x"                    # what a caller adds is its own
    assert "cover" not in summary() and StateStore(tmp_path).summaries() == [st.summary()]
    assert len(read) == 1

    before = st.path.stat()
    st.mark("1", DONE)
    os.utime(st.path, ns=(before.st_atime_ns, before.st_mtime_ns))      # a clock too coarse to tell
    assert summary()["done"] == 1 and len(read) == 2
    st.path.unlink()
    assert summary() is None and StateStore(tmp_path).summaries() == []


# ── Migration helpers ─────────────────────────────────────────────────

def test_read_legacy_archive(tmp_path):
    archive = tmp_path / "a.txt"
    archive.write_text("soundcloud 111\nsoundcloud 222\n\n", encoding="utf-8")
    assert read_legacy_archive(archive) == {"111", "222"}
    assert read_legacy_archive(tmp_path / "missing.txt") == set()


def _twice(*ids):
    seen = set()
    return [{"key": state.key_for(i, seen), "index": n, "id": i} for n, i in enumerate(ids, 1)]


def test_a_song_thats_in_a_playlist_twice_can_be_moved(tmp_path):
    st = StateStore(tmp_path).open("youtube", "https://www.youtube.com/playlist?list=PL1")
    st.sync_tracks(_twice("a", "b", "a", "a"))
    assert [t["key"] for t in st.ordered()] == ["a", "b", "a#2", "a#3"]
    for key in ("a", "a#2", "a#3"):
        st.mark(key, DONE, file=tmp_path / "PL" / f"{key}.mp3")
    assert st.sync_tracks(_twice("a", "a", "c", "b", "a")) == []
    assert {t["key"]: t["status"] for t in st.ordered()} == {
        "a": DONE, "a#2": DONE, "c": PENDING, "b": PENDING, "a#3": DONE}


def test_keys_with_a_place_in_them_become_keys_with_a_count(tmp_path):
    st = StateStore(tmp_path).open("youtube", "https://www.youtube.com/playlist?list=PL1")
    st.sync_tracks([{"key": k, "index": i, "id": k.split("#")[0]} for i, k in (
        (1, "a"), (5, "b"), (9, "a#9"), (12, "a#12"), (20, "b#20"))])
    for t in st.ordered():
        st.mark(t["key"], DONE, file=tmp_path / "PL" / f"{t['key']}.mp3")
    assert st.sync_tracks(_twice("a", "b", "a", "a")) == ["b#20"]        # that one did leave
    assert {t["key"]: t["file"] for t in st.ordered()} == {
        "a": "PL/a.mp3", "b": "PL/b.mp3", "a#2": "PL/a#9.mp3", "a#3": "PL/a#12.mp3"}


def test_songs_that_come_quickly_share_a_save(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "SAVE_EVERY", 0.4)
    writes, write = [], state.write_safely
    monkeypatch.setattr(state, "write_safely", lambda path, data: (writes.append(path), write(path, data)))
    store = StateStore(tmp_path)
    st = store.open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(30))

    def saved():
        return StateStore(tmp_path).open("soundcloud", SC_LINK).summary()["done"]

    for i in range(1, 21):
        st.mark(str(i), DONE)
    assert saved() == 1 and len(writes) == 1                # the first at once
    deadline = time.monotonic() + 10
    while saved() < 20 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert saved() == 20 and len(writes) == 2               # the others together, by themselves

    st.mark("21", DONE)
    st.save()                                               # the end of a playlist waits for nothing
    assert saved() == 21 and st._later is None
    time.sleep(0.6)
    assert len(writes) == 3


def test_a_later_save_that_fails_is_reported_by_the_next_song(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "SAVE_EVERY", 0.1)
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(5))
    st.mark("1", DONE)

    def full(path, data):
        raise OSError("No space left on device")

    monkeypatch.setattr(state, "write_safely", full)
    st.mark("2", DONE)
    time.sleep(0.4)
    with pytest.raises(state.RecordSaveError, match="No space left"):
        st.mark("3", DONE)


def test_songs_can_be_marked_while_the_record_is_written(tmp_path, monkeypatch):
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(3))
    writing, go_on, write = threading.Event(), threading.Event(), state.write_safely

    def slow(path, data):
        writing.set()
        assert go_on.wait(10)
        write(path, data)

    monkeypatch.setattr(state, "write_safely", slow)
    saver = threading.Thread(target=st.save)
    saver.start()
    assert writing.wait(10)
    st.mark("1", DONE, save=False)                          # it used to wait for the disk
    assert st.track("1")["status"] == DONE and saver.is_alive()
    go_on.set()
    saver.join()


def test_the_other_records_are_read_once_until_they_change(tmp_path, monkeypatch):
    links = [f"https://soundcloud.com/a/sets/{i}" for i in range(4)]
    writer = StateStore(tmp_path)
    for i, link in enumerate(links):
        st = writer.open("soundcloud", link)
        st.update_meta(folder=f"F{i}")
        st.sync_tracks(_tracks(2))
        st.save()
    reads, read = [], state._read_record
    monkeypatch.setattr(state, "_read_record", lambda path, log: (reads.append(path.stem), read(path, log))[1])
    store = StateStore(tmp_path)
    mine = store.open("soundcloud", links[0])
    assert not store.shares_folder(mine) and not store.shares_folder(mine)
    assert len(reads) == 4 and len(store.everyone()) == 4 and store.everyone()[0] is mine

    other = writer.open("soundcloud", links[2])             # another program's run, say
    other.update_meta(folder="F0")
    other.save()
    assert store.shares_folder(mine) and len(reads) == 5
    other.path.unlink()
    assert not store.shares_folder(mine) and len(store.everyone()) == 3


def test_a_playlist_changed_when_its_newest_song_came_in(tmp_path, monkeypatch):
    # The Library sorts by it (#290): a run that finds nothing, or fails again, is no change.
    st = StateStore(tmp_path).open("soundcloud", SC_LINK)
    st.sync_tracks(_tracks(3))
    assert st.summary()["changed_at"] == 0
    now = [1000.0]
    monkeypatch.setattr(state.time, "time", lambda: now[0])
    st.mark("1", DONE)
    now[0] = 2000.0
    st.mark("2", FAILED, error="no")
    st.sync_tracks(_tracks(3))
    s = st.summary()
    assert s["changed_at"] == 1000.0 < s["updated_at"] == 2000.0
