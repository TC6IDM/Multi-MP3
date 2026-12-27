"""Groups of playlists (#292) — offline."""

import pytest
from fastapi.testclient import TestClient

import web_app
from src import groups

A, B = ("youtube", "a"), ("spotify", "b")


def names(found):
    return [g["name"] for g in found]


def test_made_renamed_refilled_and_deleted(tmp_path):
    assert groups.groups(tmp_path) == []
    groups.save(tmp_path, "  Study   time ", None, [A, B, A])
    assert groups.save(tmp_path, "gym", None, [A]) == [
        {"name": "gym", "playlists": [{"provider": "youtube", "key": "a"}]},
        {"name": "Study time", "playlists": [{"provider": "youtube", "key": "a"}, {"provider": "spotify", "key": "b"}]}]
    assert names(groups.save(tmp_path, "Gym", "gym", [B])) == ["Gym", "Study time"]
    assert groups.groups(tmp_path)[0]["playlists"] == [{"provider": "spotify", "key": "b"}]
    assert names(groups.delete(tmp_path, "Gym")) == names(groups.delete(tmp_path, "Gym")) == ["Study time"]


@pytest.mark.parametrize(("name", "was", "why"), [
    (" ", None, "name"), ("GYM", None, "already"), ("gym", "Study", "already"), ("x", "gone", "any more")])
def test_what_cant_be_saved_changes_nothing(tmp_path, name, was, why):
    groups.save(tmp_path, "Gym", None, [A])
    before = groups.save(tmp_path, "Study", None, [B])
    with pytest.raises(groups.GroupError, match=why):
        groups.save(tmp_path, name, was, [])
    assert groups.groups(tmp_path) == before


def test_there_is_a_most(tmp_path, monkeypatch):
    monkeypatch.setattr(groups, "LIMIT", 1)
    groups.save(tmp_path, "Gym", None, [])
    groups.save(tmp_path, "Gym 2", "Gym", [A])
    with pytest.raises(groups.GroupError, match="most"):
        groups.save(tmp_path, "Study", None, [])


@pytest.mark.parametrize("text", ["", "{", "null", "[1]", '[{"name": "x"}]', '[{"name": "x", "playlists": [1]}]'])
def test_a_damaged_file_is_no_groups_and_can_be_written_again(tmp_path, text):
    groups.save(tmp_path, "Gym", None, [A])
    groups._file(tmp_path).write_text(text, encoding="utf-8")
    assert groups.groups(tmp_path) == []
    assert names(groups.save(tmp_path, "Gym", None, [A])) == ["Gym"]


def test_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    client = TestClient(web_app.app, base_url="http://localhost")

    def put(**body):
        return client.put("/api/groups", json={"playlists": [], **body})

    assert client.get("/api/groups").json() == {"groups": []}
    made = put(name="R&B / café", playlists=[{"provider": "youtube", "key": "a"}]).json()
    assert made == client.get("/api/groups").json() and names(made["groups"]) == ["R&B / café"]
    taken = put(name="r&b / CAFÉ")
    assert taken.status_code == 409 and "already" in taken.json()["detail"]
    assert put(name="x" * 41).status_code == 422 and put(name="x", playlists=["a"]).status_code == 422
    assert client.delete("/api/groups", params={"name": "R&B / café"}).json() == {"groups": []}
