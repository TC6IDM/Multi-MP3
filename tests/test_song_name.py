"""A title or artist somebody typed for one song (#295) — offline."""

import logging
import os
import shutil
import threading

import pytest

import src.finisher
import web_app
from src.coordinator import Coordinator
from src.dedupe import DoneIndex, copy_duplicate
from src.downloaders.spotify import SpotifyDownloader
from src.naming import plan_for
from src.songfile import read_tag
from src.state import DONE, StateStore
from src.tidy import tidy_playlist
from src.tui import DownloadProgress
from tests.test_playlist_page import SET, library, shown
from tests.test_web import client  # noqa: F401

LOG = logging.getLogger("test-name")
TAGS = ("TIT2", "TPE1", "TSOT")


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name in ("LEVEL_VOLUME", "LYRICS"):
        monkeypatch.setenv(name, "0")


def song(root, title="Mara Ellis - Glass Hour (Free DL)"):
    st = library(root, (title, "(0001) Glass Hour.mp3", DONE), ("Other", "(0002) Other.mp3", DONE))
    return st


def rename(root, title="", artist="", key="1"):
    run = Coordinator(root, LOG, progress=DownloadProgress(enabled=False))
    st = run.store.open("soundcloud", SET)
    return run.rename_song([st], key, title, artist), StateStore(root).open("soundcloud", SET)


def there(root):
    return sorted(p.name for p in (root / "Mix").iterdir())


def test_the_file_its_tags_and_its_sort_title_at_once(tmp_path):
    song(tmp_path)
    ok, st = rename(tmp_path, "Glass Hours", "Mara & Co")
    path = st.file_path(st.track("1"))
    assert ok and there(tmp_path) == ["(0001) Glass Hours.mp3", "(0002) Other.mp3"] and path.is_file()
    assert [read_tag(path, tag) for tag in TAGS] == ["Glass Hours", "Mara & Co", "(0001) Glass Hours"]
    row = shown(tmp_path)[0]
    assert (row.title, row.artist, row.source) == ("Glass Hours", "Mara & Co", ("Glass Hour", "Mara Ellis"))


def test_emptied_it_is_the_sources_again(tmp_path):
    song(tmp_path)
    rename(tmp_path, "Something else", "Somebody else")
    ok, st = rename(tmp_path)
    path = st.file_path(st.track("1"))
    assert ok and path.name == "(0001) Glass Hour.mp3"
    assert [read_tag(path, tag) for tag in TAGS] == ["Glass Hour", "Mara Ellis", "(0001) Glass Hour"]
    # A Spotify song's artist is in spotdl's tags and not in our plan: taken back, it has to be
    sp = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/x")
    track = {"key": "a", "file_index": 1, "title": "One", "artists": ["A", "B"]}
    assert "TPE1" not in plan_for(sp, track).tags
    assert plan_for(sp, {**track, "my_artist": ""}).tags["TPE1"] == "A, B"
    assert plan_for(sp, {**track, "my_artist": "C", "match": {"url": "x"}}).tags["TPE1"] == "C"


def test_a_run_and_a_reset_keep_it(tmp_path):
    song(tmp_path)
    _, st = rename(tmp_path, "Nothing like it")
    path = st.file_path(st.track("1"))
    os.utime(path, (1, 1))
    st.sync_tracks([{"key": "2", "id": "2", "index": 1, "title": "Other"},
                    {"key": "1", "id": "1", "index": 2, "title": "Mara Ellis - Glass Hour (Free DL)"}])
    tidy_playlist(st, since=10.0)
    assert there(tmp_path) == ["(0001) Other.mp3", "(0002) Nothing like it.mp3"]
    st.reset()
    assert plan_for(st, st.track("1")).tags["TIT2"] == "Nothing like it"
    st.mark("1", DONE, file="", save=False)             # and a file the record lost is found by it
    st.note("1", file="")
    assert st.file_path(st.track("1")) is None
    tidy_playlist(st, since=10.0)
    assert st.file_path(st.track("1")).name == "(0002) Nothing like it.mp3"


def test_spotifys_files_are_found_by_either_name(tmp_path):
    sp, folder = SpotifyDownloader(tmp_path, LOG), tmp_path / "Mix"
    folder.mkdir()
    numbered = [{"key": "a", "file_index": 1, "title": "One", "artists": ["A"], "my_title": "Uno mas"}]
    for name in ("001 One - A.m4a", "(0001) Uno mas.m4a"):
        (folder / name).write_bytes(b"x")
        assert sp.match_files("Mix", numbered)["a"].name == name
        (folder / name).unlink()
    (folder / "Uno mas.m4a").write_bytes(b"x")
    assert sp.match_files("Mix", [{**numbered[0], "file_index": None}])["a"].name == "Uno mas.m4a"


def test_a_copy_in_another_playlist_has_it(tmp_path):
    song(tmp_path)
    rename(tmp_path, "Glass Hours", "Mara & Co")
    store = StateStore(tmp_path)
    other = store.open("soundcloud", SET + "2")
    other.update_meta(name="Two", folder="Two", url=SET + "2")
    other.sync_tracks([{"key": "1", "id": "1", "index": 7, "title": "Mara Ellis - Glass Hour (Free DL)"}])
    _, copy = copy_duplicate(DoneIndex(store), other, other.track("1"), "Two", LOG)
    assert copy.name == "(0007) Glass Hours.mp3" and read_tag(copy, "TPE1") == "Mara & Co"
    assert other.track("1")["my_title"] == "Glass Hours"


def test_a_file_that_cant_be_written_stays_as_it_was(tmp_path, monkeypatch):
    song(tmp_path)
    path = tmp_path / "Mix" / "(0001) Glass Hour.mp3"
    before = path.read_bytes()

    def fails(*_, **__):
        raise PermissionError(13, "in use")

    with monkeypatch.context() as m:
        m.setattr(src.finisher, "finish_file", fails)
        ok, st = rename(tmp_path, "Glass Hours")
    assert not ok and path.read_bytes() == before and there(tmp_path)[0] == path.name
    assert st.track("1")["my_title"] == "Glass Hours" and st.track("1")["status"] == DONE      # the next run's to do
    with monkeypatch.context() as m:
        m.setattr(os, "rename", fails)
        ok, st = rename(tmp_path, "Glass Hours")
    assert not ok and st.file_path(st.track("1")) == path and path.is_file()


def test_a_run_renames_what_was_in_use(tmp_path, monkeypatch):
    """Its file has a name nobody wants any more, neither the source's nor the new one."""
    song(tmp_path)
    rename(tmp_path, "Nothing like it")
    with monkeypatch.context() as m:
        m.setattr(os, "rename", lambda *_: (_ for _ in ()).throw(PermissionError(13, "in use")))
        ok, st = rename(tmp_path)
    assert not ok and there(tmp_path)[0] == "(0001) Nothing like it.mp3"
    tidy_playlist(st, since=0.0)
    assert there(tmp_path) == ["(0001) Glass Hour.mp3", "(0002) Other.mp3"]


def test_never_over_another_file(tmp_path):
    song(tmp_path)
    shutil.copy(tmp_path / "Mix" / "(0002) Other.mp3", tmp_path / "Mix" / "(0001) Taken.mp3")
    ok, st = rename(tmp_path, "Taken")
    assert ok and there(tmp_path) == ["(0001) Taken (2).mp3", "(0001) Taken.mp3", "(0002) Other.mp3"]
    ok, st = rename(tmp_path, "TAKEN")
    assert ok and st.file_path(st.track("1")).is_file() and len(there(tmp_path)) == 3


def test_the_page(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(web_app, "_closing", threading.Event())     # set for good once another test closed the app
    song(web_app.DEFAULT_OUTPUT)

    def put(**body):
        return client.post("/api/state/song/name", json={"folder": "Mix", "provider": "soundcloud", "key": "1", **body})

    assert put(title="  Glass\n Hours\x00 ", artist="").json() == {"ok": True}
    page = client.get("/playlist/Mix").text
    assert 'data-title="Glass Hours"' in page and 'data-source-title="Glass Hour"' in page
    assert put(key="9").status_code == 404 and put(title="x" * 201).status_code == 422
