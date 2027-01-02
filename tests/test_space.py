"""How much space everything uses (#310) — offline."""

import os
import threading

import pytest
from fastapi.testclient import TestClient

import web_app
from src import space


def put(root, name, size):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


@pytest.fixture
def library(tmp_path):
    for name, size in (("A/(0001) One.m4a", 1000), ("B/x/(0001) Two.mp3", 200), ("A.m3u8", 30),
                       ("_removed/A/Old.mp3", 500),
                       (".partial/youtube/y.part", 70), (".partial/spotify-set-aside/k/z.mp3", 7),
                       (".cache/a.json", 11), (".icons/A.jpg", 22), (".state/youtube/a.json", 33)):
        put(tmp_path, name, size)
    return tmp_path


def test_each_part_has_its_own_size(library):
    assert space.count(library) == {"songs": 1230, "removed": 500, "unfinished": 77, "own": 66}
    assert space.count(library / "nowhere") == dict.fromkeys(space.PARTS, 0)


def test_a_link_to_another_disk_isnt_counted(library, tmp_path_factory):
    away = tmp_path_factory.mktemp("away")
    put(away, "big.mp3", 90_000)
    try:
        os.symlink(away, library / "Link", target_is_directory=True)
    except OSError:
        pytest.skip("Windows makes links only in Developer Mode")
    assert space.count(library)["songs"] < 90_000


def test_the_page_doesnt_wait_for_a_slow_disk(library, monkeypatch):
    go, real = threading.Event(), space.count
    monkeypatch.setattr(space, "QUICK", 0.01)
    monkeypatch.setattr(space, "count", lambda folder: go.wait(10) and real(folder))
    look = space.Space()
    first = look.look(library)
    assert first["sizes"] is None and first["counting"] and first["free"] > 0
    counting = look._counting
    assert look.look(library, again=True)["counting"] and look._counting is counting        # once, not for every look
    go.set()
    counting.join(10)
    after = look.look(library)          # not its free space: on a Mac something else wrote 4 KB between two looks
    assert after["sizes"] == real(library) and after["counting"] is False


def test_it_is_kept_until_something_is_deleted(library):
    look = space.Space()
    look.look(library)
    look._counting and look._counting.join(10)
    put(library, "A/(0002) New.m4a", 9000)
    assert look.look(library)["sizes"]["songs"] == 1230
    look.look(library, again=True)
    look._counting and look._counting.join(10)
    assert look.look(library)["sizes"]["songs"] == 10_230


def test_a_count_that_breaks_can_be_tried_again(library, monkeypatch):
    look = space.Space()
    monkeypatch.setattr(space, "count", lambda folder: 1 / 0)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    assert look.look(library)["sizes"] is None
    monkeypatch.undo()
    look._counting and look._counting.join(10)
    look.look(library)
    look._counting and look._counting.join(10)
    assert look.look(library)["sizes"]["removed"] == 500


def test_the_route(library, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", library)
    client = TestClient(web_app.app, base_url="http://localhost")
    client.get("/api/system/space?again=true")
    web_app._space._counting and web_app._space._counting.join(10)
    assert client.get("/api/system/space").json()["sizes"]["unfinished"] == 77
