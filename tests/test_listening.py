"""Every song that is here, for the page that plays them (#327)."""

import pytest

import web_app
from src import pins
from src.layout import REMOVED_DIR
from src.listening import playlists
from src.state import DONE, StateStore
from tests.test_playlist_page import SET, library
from tests.test_web import client  # noqa: F401


def names(root):
    return [(p["name"], [s["title"] for s in p["songs"]]) for p in playlists(root)]


def test_the_songs_that_are_there_by_the_playlist_pages_names(tmp_path):
    st = library(tmp_path, ("One [FREE DL]", "(0001) One.m4a", DONE), ("Two", "", "failed"), ("Three", "", "ignored"),
                 ("Four", "(0004) Four.m4a", DONE), ("Five", "(0005) Five.m4a", DONE))
    st.note("4", my_title="Quatre", my_artist="Kito")
    st.save()
    (tmp_path / "Mix" / "(0005) Five.m4a").unlink()
    (tmp_path / "Mix" / "cover.jpg").write_bytes(b"x")
    [mix] = playlists(tmp_path)
    assert (mix["name"], mix["folder"], mix["pinned"]) == ("Mix", "Mix", False)
    assert mix["songs"] == [{"file": "(0001) One.m4a", "title": "One", "artist": ""},
                            {"file": "(0004) Four.m4a", "title": "Quatre", "artist": "Kito"}]


def test_folders_without_a_record_too_and_none_of_our_own(tmp_path):
    for folder in ("Old Mixtape", ".partial", REMOVED_DIR, "Empty"):
        (tmp_path / folder).mkdir()
    for folder in ("Old Mixtape", ".partial", REMOVED_DIR):
        (tmp_path / folder / "0001 Up - One.mp3").write_bytes(b"x")
    (tmp_path / "Mix.m3u8").write_text("x")
    assert names(tmp_path) == [("Old Mixtape", ["Up - One"])]


def test_pinned_first_and_then_by_name(tmp_path):
    for i, folder in enumerate(("beta", "Alpha", "Zulu")):
        st = library(tmp_path, ("One", "(0001) One.m4a", DONE), folder=folder, link=f"{SET}-{i}")
    pins.pin(StateStore(tmp_path), st.provider, st.key, True)
    assert [p["name"] for p in playlists(tmp_path)] == ["Zulu", "Alpha", "beta"]


def test_a_song_that_gets_another_name_meanwhile_is_left_out(tmp_path, monkeypatch):
    library(tmp_path, ("One", "(0001) One.m4a", DONE), ("Two", "(0002) Two.m4a", DONE))
    listed = type(tmp_path).iterdir

    def late(folder):
        found = list(listed(folder))
        if folder.name == "Mix":
            (folder / "(0002) Two.m4a").unlink(missing_ok=True)
        return iter(found)

    monkeypatch.setattr(type(tmp_path), "iterdir", late)
    assert names(tmp_path) == [("Mix", ["One"])]


def test_every_song_of_the_answer_can_be_played(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    library(tmp_path, ("What? #1 & 100%", "(0001) What #1 & 100%.m4a", DONE), folder="Café 50% #2")
    [p] = client.get("/api/listen").json()["playlists"]
    assert p["cover"] is None
    path = "/".join(web_app.quote(part, safe="") for part in (p["folder"], p["songs"][0]["file"]))
    assert client.get(f"/api/files/{path}/download").status_code == 200


def test_the_folder_is_away(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path / "network drive")
    r = client.get("/api/listen")
    assert (r.status_code, r.json()["detail"]) == (503, "The folder with your songs can’t be reached.")


def test_no_song_is_opened(tmp_path, monkeypatch):
    """With 5,000 of them the page would stand still for minutes."""
    library(tmp_path, ("One", "(0001) One.m4a", DONE))
    monkeypatch.setattr("src.playlist_page.read_tag", None)
    monkeypatch.setattr("builtins.open", lambda *a, **k: pytest.fail(f"{a[0]} was opened"))
    assert names(tmp_path) == [("Mix", ["One"])]
