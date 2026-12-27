"""Pinned playlists (#291) — offline."""

import logging

import pytest
from fastapi.testclient import TestClient

import web_app
from src import pins
from src.coordinator import Coordinator
from src.state import StateStore, playlist_key
from src.tui import DownloadProgress

A, B, C = (f"https://www.youtube.com/playlist?list=PL{x}" for x in "abc")
SC = "https://soundcloud.com/a/sets/b"


@pytest.fixture
def store(tmp_path):
    for provider, link in (("youtube", A), ("youtube", B), ("youtube", C), ("soundcloud", SC)):
        st = StateStore(tmp_path).open(provider, link)
        st.update_meta(name=link[-3:], folder=link[-3:], url=link)
        st.sync_tracks([{"key": "1", "index": 1, "title": "One"}])
        st.save()
    return StateStore(tmp_path)


def key(link, provider="youtube"):
    return playlist_key(provider, link)


def test_pinned_ones_go_first_and_the_rest_stay_in_order(store):
    assert pins.first(store.root, "youtube", [A, B, C]) == [A, B, C]
    pins.pin(store, "youtube", key(C), True)
    pins.pin(store, "youtube", key(B), True)
    assert pins.first(store.root, "youtube", [A, B + "&si=x", C]) == [B + "&si=x", C, A]
    assert pins.first(store.root, "soundcloud", [SC]) == [SC]
    pins.pin(store, "youtube", key(B), False)
    assert pins.first(store.root, "youtube", [A, B, C]) == [C, A, B]


def test_a_playlist_that_is_gone_leaves_nothing_behind(store):
    pins.pin(store, "youtube", key(A), True)
    store.path_for("youtube", key(A)).unlink()
    pins.pin(store, "youtube", key(B), True)
    assert pins.pinned(store.root) == {("youtube", key(B))}
    assert not pins.pin(store, "youtube", key(A), True) and not pins.pin(store, "youtube", "../../x", True)


@pytest.mark.parametrize("text", ["", "{", "[1, 2]", '{"a": 1}', "[[1]]", "null"])
def test_a_damaged_file_pins_nothing_and_can_be_written_again(store, text):
    pins.pin(store, "youtube", key(A), True)
    pins._file(store.root).write_text(text, encoding="utf-8")
    assert pins.first(store.root, "youtube", [A, B]) == [A, B]
    assert pins.pin(store, "youtube", key(B), True) and pins.first(store.root, "youtube", [A, B]) == [B, A]


def test_the_lanes_start_with_them(store, tmp_path, monkeypatch):
    ran = {}
    monkeypatch.setattr(Coordinator, "_run_lane", lambda self, provider, links: ran.setdefault(provider, links) and [])
    pins.pin(store, "youtube", key(B), True)
    links = tmp_path / "in.txt"
    links.write_text("\n".join([A, SC, B, C]), encoding="utf-8")
    Coordinator(tmp_path, logging.getLogger("t"), progress=DownloadProgress(enabled=False)).process_all(links)
    assert ran == {"youtube": [B, A, C], "soundcloud": [SC]}


def test_the_page_pins_and_shows_it(store, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", store.root)
    client = TestClient(web_app.app, base_url="http://localhost")

    def pin(name, on):
        return client.put("/api/library/pin", json={"provider": "youtube", "key": name, "pinned": on})

    assert pin(key(B), True).json() == {"pinned": True}
    assert [i["name"] for i in client.get("/api/library").json()["items"] if i["pinned"]] == ["PLb"]
    pin(key(B), False)
    assert not any(i["pinned"] for i in client.get("/api/library").json()["items"])
    assert pin("no-such", True).status_code == 404 and pin(key(B), "maybe").status_code == 422
