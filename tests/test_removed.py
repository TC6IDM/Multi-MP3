"""What is in _removed/, since when, and emptying it (#141)."""

import json
import logging
import os
import time
from typing import get_args

import pytest
from fastapi.testclient import TestClient

import web_app
from src import removed
from src.in_use import in_use
from src.job_manager import JobManager
from src.state import DONE, StateStore
from src.tidy import tidy_playlist
from src.web_input import EmptyRemoved

LINK = "https://soundcloud.com/a/sets/b"
LOG = logging.getLogger("t")
DAY = 86400


def _file(path, data=b"x" * 10, age=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    when = time.time() - age * DAY
    os.utime(path, (when, when))
    return path


def _playlist(root, *left_days_ago):
    """Songs 1 and 2 are in the playlist; each number given is one that left it so long ago."""
    store = StateStore(root)
    st = store.open("soundcloud", LINK)
    st.update_meta(name="Set", folder="Set")
    entries = [{"key": str(i), "id": str(i), "index": i, "title": f"Song {i}"}
               for i in range(1, 3 + len(left_days_ago))]
    st.sync_tracks(entries)
    for e in entries:
        st.mark(e["key"], DONE, file=_file(root / "Set" / f"(000{e['index']}) Song {e['index']}.m4a"))
    st.sync_tracks(entries[:2])
    tidy_playlist(st, since=0.0, logger=LOG)
    for i, days in enumerate(left_days_ago, 3):
        st.note_removed(str(i), removed_at=time.time() - days * DAY)
    st.save()
    return store


def _names(root):
    return sorted(p.name for p in (root / "_removed").rglob("*") if p.is_file())


def test_only_what_left_long_enough_ago_is_deleted(tmp_path):
    store = _playlist(tmp_path, 100, 10)
    assert removed.summary(store) == {
        "songs": 2, "bytes": 20, "folders": [{"name": "Set", "songs": 2, "bytes": 20}],
        "older": {"30": {"songs": 1, "bytes": 10}, "90": {"songs": 1, "bytes": 10}, "365": {"songs": 0, "bytes": 0}}}
    assert removed.empty(StateStore(tmp_path), 90, LOG) == {"removed": 1, "freed_bytes": 10, "failed": 0}
    assert _names(tmp_path) == ["(0004) Song 4.m4a"]
    assert len(list((tmp_path / "Set").iterdir())) == 2
    # The record forgets it too: added again, it is downloaded again
    [st] = StateStore(tmp_path).all()
    assert list(st.removed()) == ["4"]
    # and the folder goes with its last song
    st.note_removed("4", removed_at=1.0)
    st.save()
    removed.empty(StateStore(tmp_path), 90, LOG)
    assert not (tmp_path / "_removed" / "Set").exists()


def test_a_song_without_a_record_counts_from_the_day_it_was_first_seen(tmp_path, monkeypatch):
    # Its own date is the download's: moved here yesterday, it looked years old.
    song = _file(tmp_path / "_removed" / "Old" / "(0001) Stray.mp3", age=900)
    store = StateStore(tmp_path)
    assert removed.empty(store, 30, LOG)["removed"] == 0 and song.exists()
    now = time.time()
    monkeypatch.setattr(removed.time, "time", lambda: now + 31 * DAY)
    assert removed.summary(store)["older"]["30"]["songs"] == 1
    # Another song under the name of one that is gone starts over
    _file(song, age=500)
    assert removed.summary(store)["older"]["30"]["songs"] == 0


@pytest.mark.parametrize("junk", ["{", "[]", '{"a": 1}', '{"a": [null, 2]}'])
def test_damaged_notes_make_songs_newer_never_older(tmp_path, junk):
    song = _file(tmp_path / "_removed" / "Old" / "(0001) Stray.mp3", age=900)
    _file(tmp_path / ".cache" / "removed-seen.json", junk.encode())
    assert removed.empty(StateStore(tmp_path), 30, LOG)["removed"] == 0 and song.exists()
    noted = json.loads((tmp_path / ".cache" / "removed-seen.json").read_text())
    assert list(noted) == ["_removed/Old/(0001) Stray.mp3"]


def test_a_song_its_playlist_has_again_stays(tmp_path):
    # The run that was to fetch it back was cut off.
    store = _playlist(tmp_path, 100)
    [st] = store.all()
    left = st.file_path(st.removed()["3"])
    st.note("1", file=left)
    st.save()
    assert removed.summary(StateStore(tmp_path))["older"]["90"]["songs"] == 0
    assert removed.empty(StateStore(tmp_path), 90, LOG)["removed"] == 0 and left.exists()


def test_other_files_there_are_left_alone(tmp_path):
    store = _playlist(tmp_path, 100)
    mine = _file(tmp_path / "_removed" / "Set" / "notes.txt", age=900)
    assert removed.empty(store, 30, LOG)["removed"] == 1
    assert mine.exists()


def test_a_song_that_is_open_elsewhere_stays_on_record(tmp_path, monkeypatch):
    store = _playlist(tmp_path, 100)

    def refuse(self, missing_ok=False):
        if self.suffix == ".m4a":
            raise PermissionError(self)
    monkeypatch.setattr(type(tmp_path), "unlink", refuse)
    assert removed.empty(store, 30, LOG) == {"removed": 0, "freed_bytes": 0, "failed": 1}
    assert list(store.all()[0].removed()) == ["3"]


def test_the_page_offers_the_ages_the_server_takes():
    assert get_args(EmptyRemoved.model_fields["days"].annotation) == removed.AGES
    page = (web_app.templates_dir / "index.html").read_text(encoding="utf-8")
    assert [f'name="removed-age" value="{d}"' in page for d in removed.AGES] == [True] * 3


def test_over_the_web(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    _playlist(tmp_path, 100)
    client = TestClient(web_app.app, base_url="http://localhost")
    assert client.get("/api/system/removed").json()["songs"] == 1
    page = client.get("/playlist/_removed%2FSet")
    assert page.status_code == 200 and "Set: removed songs" in page.text and "Song 3" in page.text
    assert client.get("/playlist/_removed").status_code == 404
    assert client.get("/api/files/_removed%2FSet%2F(0003)%20Song%203.m4a/download").status_code == 200

    def empty(days=30):
        return client.post("/api/system/empty-removed", json={"days": days})
    assert [empty(d).status_code for d in (0, 1, -5, "all", None)] == [422] * 5
    monkeypatch.setattr(JobManager, "is_running", lambda self: True)
    assert empty().status_code == 409
    monkeypatch.setattr(JobManager, "is_running", lambda self: False)
    with in_use(tmp_path):
        assert empty().status_code == 409
    assert _names(tmp_path) and empty().json()["removed"] == 1 and not _names(tmp_path)
