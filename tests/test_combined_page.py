"""Combined playlists on the pages (#387): one in Links, in the Library, to listen to and by itself. Offline."""

import threading
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import web_app
from src.combining import settle
from src.in_use import in_use
from src.state import PENDING, StateStore
from tests.test_folders import YT, record

SP = "https://open.spotify.com/playlist/"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    monkeypatch.setattr(web_app, "DEFAULT_LINKS", tmp_path / "links.txt")
    monkeypatch.setenv("LYRICS", "0")
    monkeypatch.setenv("LEVEL_VOLUME", "0")
    yield TestClient(web_app.app, base_url="http://localhost")
    web_app._in_order.stop(30)


def one(root: Path, url: str, songs: list[str], name: str) -> dict[str, str]:
    st = record(root, url, songs, folder=name, prefix=name)
    return {"provider": st.provider, "key": st.key}


@pytest.fixture
def two(tmp_path):
    return [one(tmp_path, YT + "A", ["Zebra", "Apple"], "First"), one(tmp_path, YT + "B", ["Mango"], "Second")]


def combine(client, playlists, name="Night Mix", was=None):
    r = client.put("/api/combined", json={"name": name, "was": was, "playlists": playlists})
    web_app._in_order.stop(30)
    return r


def test_two_playlists_become_one_everywhere(tmp_path, client, two):
    assert client.post("/api/combined/look", json={"playlists": two}).json() == {"songs": 3, "twice": 0}
    assert client.get("/api/combined").json() == {"combined": []}
    [c] = combine(client, two).json()["combined"]
    assert (c["name"], c["total"], c["done"], c["left"]) == ("Night Mix", 3, 3, 0)
    assert [(p["name"], p["total"]) for p in c["parts"]] == [("First", 2), ("Second", 1)]
    assert sorted(p.name for p in (tmp_path / "Night Mix").iterdir()) == [
        "(0001) Zebra.mp3", "(0002) Apple.mp3", "(0003) Mango.mp3"]

    [item] = client.get("/api/library").json()["items"]
    assert (item["name"], item["folder"], item["files"], item["has_folder"]) == ("Night Mix", "Night Mix", 3, True)
    assert item["url"].split("\n") == [YT + "A", YT + "B"] and item["providers"] == ["youtube"]
    [heard] = client.get("/api/listen").json()["playlists"]
    assert heard["name"] == "Night Mix" and [s["title"] for s in heard["songs"]] == ["Zebra", "Apple", "Mango"]


def test_its_page_has_a_heading_for_each_playlist(client, two):
    combine(client, two)
    page = client.get("/playlist/Night%20Mix").text
    at = [page.index(x) for x in ("<h2>First", "2 songs", ">Zebra<", ">Apple<", "<h2>Second", "1 song<", ">Mango<")]
    assert at == sorted(at) and "Combined from 2" in page and "/?combined=Night%20Mix#links" in page
    # What is done with a song goes to the record of its own playlist
    assert 'data-folder="Second"' in page
    # The address of one of them leads there as well
    r = client.get("/playlist/Second", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/playlist/Night%20Mix"


def test_a_song_of_both_is_listed_once_and_a_missing_one_in_its_place(tmp_path, client, two):
    store = StateStore(tmp_path)
    first = store.load("youtube", two[0]["key"])
    twin = one(tmp_path, YT + "C", ["Apple", "Kiwi"], "Third")
    third = store.load("youtube", twin["key"])
    key = next(t["key"] for t in first.ordered() if t["title"] == "Apple")
    its = next(t["key"] for t in third.ordered() if t["title"] == "Apple")
    first.note(key, id="same-video")
    first.save()
    third.note(its, id="same-video")
    kiwi = next(t for t in third.ordered() if t["title"] == "Kiwi")
    third.file_path(kiwi).unlink()
    third.mark(kiwi["key"], PENDING, file="")
    third.save()
    assert client.post("/api/combined/look", json={"playlists": [two[0], twin]}).json() == {"songs": 3, "twice": 1}
    [c] = combine(client, [two[0], twin]).json()["combined"]
    assert (c["total"], c["done"], c["pending"]) == (3, 2, 1)
    page = client.get("/playlist/Night%20Mix").text
    assert page.count(">Apple<") == 1 and "1 song, 1 more is under another playlist" in page
    at = page.index(">Kiwi<")
    assert '<span class="song-num num">3</span>' in page[at - 200:at]


def test_a_song_is_ignored_in_its_own_playlist(tmp_path, client, two):
    """Two of one service can have the same song: the page says whose it means."""
    st = StateStore(tmp_path).load("youtube", two[1]["key"])
    [mango] = st.ordered()
    st.file_path(mango).unlink()
    st.mark(mango["key"], PENDING, file="")
    combine(client, two)
    body = {"folder": "Second", "provider": "youtube", "key": mango["key"], "do": "ignore"}
    assert client.post("/api/state/song", json=body).status_code == 200
    [c] = client.get("/api/combined").json()["combined"]
    assert (c["total"], c["ignored"], c["left"]) == (2, 1, 0)


def test_taking_it_apart_gives_each_its_folder_back(tmp_path, client, two):
    combine(client, two)
    assert client.delete("/api/combined", params={"name": "Night Mix"}).json() == {"combined": []}
    web_app._in_order.stop(30)
    assert not (tmp_path / "Night Mix").exists()
    assert sorted(p.name for p in (tmp_path / "First").iterdir()) == ["(0001) Zebra.mp3", "(0002) Apple.mp3"]
    assert [i["name"] for i in client.get("/api/library").json()["items"]] == ["First", "Second"]
    assert client.get("/playlist/Second").status_code == 200


def test_what_cant_be_combined_is_said(client, two):
    assert combine(client, two[:1]).json()["detail"] == "Choose at least two playlists."
    assert combine(client, two, name=" ").json()["detail"] == "Give it a name."
    assert combine(client, two, was="Gone").status_code == 409
    assert client.get("/api/combined").json() == {"combined": []}


def test_not_beside_a_run(tmp_path, client, two):
    with in_use(tmp_path):
        r = combine(client, two)
    assert r.status_code == 409 and not (tmp_path / "Night Mix").exists()


def test_a_playlist_that_never_ran_is_in_it_already(tmp_path, client, two):
    new = {"provider": "spotify", "key": "abc"}
    [c] = combine(client, [*two, new]).json()["combined"]
    assert [p["total"] for p in c["parts"]] == [2, 1, 0]
    page = client.get("/playlist/Night%20Mix").text
    assert "Combined from 3" in page


def test_a_damaged_list_shows_the_playlists_by_themselves(tmp_path, client, two):
    combine(client, two)
    (tmp_path / ".web" / "combined.json").write_text("{", encoding="utf-8")
    assert client.get("/api/combined").json() == {"combined": []}
    assert len(client.get("/api/library").json()["items"]) >= 2
    assert "can’t be read" in combine(client, two).json()["detail"]


def test_the_page_gets_its_answer_when_moving_fails(client, two, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("no room")
    monkeypatch.setattr(web_app, "Coordinator", broken)
    assert combine(client, two).status_code == 200


def test_a_run_doesnt_wait_for_the_tags(client, two, monkeypatch):
    """The files move while the page waits. The tags come after, and a run takes those over."""
    at_work, stopped = threading.Event(), threading.Event()

    def combining(self, moved):
        settle(self.store, self.logger)
        moved()
        at_work.set()
        self.cancel.wait(10)
        stopped.set()
    monkeypatch.setattr(web_app.Coordinator, "combine", combining)
    assert client.put("/api/combined", json={"name": "Night Mix", "playlists": two}).status_code == 200
    assert at_work.wait(5) and web_app._in_order.running
    assert "new numbers" in client.post("/api/state/reset", json={}).json()["detail"]
    monkeypatch.setattr(web_app, "_launch", lambda job: None)
    assert client.post("/api/jobs", json={"links": YT + "A"}).status_code == 200
    assert stopped.is_set() and not web_app._in_order.running
