"""Choosing on System where the songs and the links file are (#348)."""

import logging
import os
import re
import subprocess

import dotenv
import pytest
from fastapi.testclient import TestClient

import web_app
from src import places
from src.dedupe import DONE
from src.job_manager import JobManager
from src.state import StateStore


@pytest.fixture
def here(tmp_path, monkeypatch):
    """The app with a library of one playlist, and its own .env."""
    old = tmp_path / "old"
    old.mkdir()
    st = StateStore(old).open("soundcloud", "https://soundcloud.com/a/sets/b")
    st.update_meta(name="Mix", folder="Mix")
    st.sync_tracks([{"key": "1", "index": 1, "title": "x"}])
    st.mark("1", DONE)
    (tmp_path / "links.txt").write_text("https://soundcloud.com/a/sets/b\n", encoding="utf-8")
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", old.resolve())
    monkeypatch.setattr(web_app, "DEFAULT_LINKS", tmp_path / "links.txt")
    monkeypatch.setattr(web_app, "_told", set())
    monkeypatch.setattr(places, "ENV", tmp_path / ".env")
    monkeypatch.setattr(places, "in_docker", lambda: False)
    return tmp_path


@pytest.fixture
def client(here):
    return TestClient(web_app.app, base_url="http://localhost", client=("127.0.0.1", 5000))


def move(client, library=None, links=None, **more):
    now = client.get("/api/system/places").json()
    return client.post("/api/system/places", json={"library": str(library or now["library"]),
                                                   "links": str(links or now["links"]), **more})


def test_another_library_is_used_at_once_and_after_a_restart(client, here, monkeypatch):
    (here / ".env").write_text("# mine\nLYRICS=0\nOUTPUT_DIR='old'\n", encoding="utf-8")
    went = []
    monkeypatch.setattr(web_app, "on_move", lambda: went.append(web_app.DEFAULT_OUTPUT))
    new = here / "Zoë's music"
    other = StateStore(new).open("youtube", "https://www.youtube.com/playlist?list=PL1")
    other.update_meta(name="Other", folder="Other")
    other.sync_tracks([{"key": "1", "index": 1, "title": "x"}])
    other.mark("1", DONE)
    before = JobManager()
    done = move(client, new).json()
    assert (done["library"], done["changed"], done["copied"], done["playlists"]) == (str(new.resolve()), True, False, 1)
    assert [s["name"] for s in client.get("/api/state").json()] == ["Other"]
    assert went == [new.resolve()] and JobManager() is not before        # its own history, and the log goes along
    kept = dotenv.dotenv_values(here / ".env")
    assert (kept["OUTPUT_DIR"], kept["LYRICS"]) == (new.as_posix(), "0")
    assert (here / ".env").read_text(encoding="utf-8").startswith("# mine\n")
    assert (here / "old" / ".state").is_dir()


def test_an_empty_folder_is_asked_about_first(client, here):
    new = here / "deep" / "new"
    assert move(client, new).json()["ask"] == 1
    assert not new.exists() and not (here / ".env").exists() and web_app.DEFAULT_OUTPUT == (here / "old").resolve()
    assert move(client, new, sure=True).json()["playlists"] == 0
    assert new.is_dir() and web_app.DEFAULT_OUTPUT == new.resolve()


def test_a_new_links_file_gets_the_list_and_one_that_is_there_is_used(client, here):
    before = (here / "links.txt").read_bytes()
    assert move(client, links=here / "Dropbox" / "links.txt").json()["copied"]
    assert (here / "Dropbox" / "links.txt").read_bytes() == before == (here / "links.txt").read_bytes()
    theirs = here / "theirs.txt"
    theirs.write_text("https://soundcloud.com/c/sets/d\n", encoding="utf-8")
    assert not move(client, links=f'"{theirs}"').json()["copied"]       # as Windows' "Copy as path" gives it
    assert "c/sets/d" in client.get("/api/links").json()["text"]
    assert dotenv.dotenv_values(here / ".env") == {"LINKS_FILE": theirs.as_posix()}
    assert move(client).json()["changed"] is False


def test_a_folder_for_the_links_file_means_links_txt_in_it(client, here):
    (here / "lists").mkdir()
    assert move(client, links=here / "lists").json()["links"] == str((here / "lists" / "links.txt").resolve())


@pytest.mark.parametrize("name, value, said", [
    ("library", "music", "only a part of a path"), ("library", "", "whole path"),
    ("library", "a\nWEB_PASSWORD=x", "whole path"), ("library", "FILE", "need a folder"),
    ("library", "APP", "app's own folder"), ("library", "APP/src", "app's own folder"),
    ("links", "ENV", ".txt file"), ("links", "BINARY", "UTF-8")])
def test_what_cant_work_is_refused_and_nothing_changes(client, here, name, value, said):
    (here / "secret.env").write_text("KEY=1", encoding="utf-8")
    (here / "bad.txt").write_bytes(b"\xff\xfe\x00x")
    value = {"FILE": str(here / "bad.txt"), "APP": str(places.ROOT), "APP/src": str(places.ROOT / "src"),
             "ENV": str(here / "secret.env"), "BINARY": str(here / "bad.txt")}.get(value, value)
    now = client.get("/api/system/places").json()
    r = client.post("/api/system/places",
                    json={"library": now["library"], "links": now["links"], "sure": True, name: value})
    assert r.status_code == 400
    assert re.search(said, r.json()["detail"])
    assert client.get("/api/system/places").json() == now and not (here / ".env").exists()


def test_a_settings_file_that_cant_be_written_changes_nothing(client, here, monkeypatch):
    def refuse(*a, **kw):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(places.dotenv, "set_key", refuse)
    r = move(client, here / "new", sure=True)
    assert r.status_code == 400 and "settings file" in r.json()["detail"]
    assert web_app.DEFAULT_OUTPUT == (here / "old").resolve()


def test_only_from_this_computer(here, monkeypatch):
    phone = TestClient(web_app.app, base_url="http://localhost", client=("192.168.1.20", 5000))
    assert "on the computer" in phone.get("/api/system/places").json()["why"]
    asked = []
    monkeypatch.setattr(places, "pick", lambda *a: asked.append(a))
    assert move(phone, here / "new", sure=True).status_code == 403
    assert phone.post("/api/system/places/pick", json={"what": "links"}).status_code == 403
    assert not asked and not (here / "new").exists()


def test_docker_and_settings_from_outside_say_where_to_change_them(client, monkeypatch):
    monkeypatch.setattr(web_app, "_told", {"OUTPUT_DIR"})
    assert "chosen here: OUTPUT_DIR." in client.get("/api/system/places").json()["why"]
    assert move(client).status_code == 403
    monkeypatch.setattr(places, "in_docker", lambda: True)
    assert "docker-compose.yml" in client.get("/api/system/places").json()["why"]


def test_not_while_a_run_goes_or_waits(client, here):
    mgr = JobManager()
    mgr.create_job(["https://soundcloud.com/a/sets/b"], ["soundcloud"])
    mgr.create_job(["https://soundcloud.com/a/sets/c"], ["soundcloud"])
    assert move(client, here / "new", sure=True).status_code == 409
    assert web_app.DEFAULT_OUTPUT == (here / "old").resolve() and JobManager() is mgr


def test_the_dialog_gives_a_path_and_closing_it_gives_none(client, monkeypatch):
    monkeypatch.setattr(places.sys, "platform", "darwin")
    said = subprocess.CompletedProcess([], 0, "/Users/zoe/Music/Mine/\n", "")
    ran = []
    monkeypatch.setattr(places.subprocess, "run", lambda command, **kw: ran.append((command, kw)) or said)
    assert client.post("/api/system/places/pick", json={"what": "library"}).json() == {"path": "/Users/zoe/Music/Mine/"}
    assert ran[0][0][0] == "osascript" and "choose folder" in ran[0][0][2]
    said.stdout = ""
    assert client.post("/api/system/places/pick", json={"what": "links"}).json() == {"path": ""}
    with places._picking:
        r = client.post("/api/system/places/pick", json={"what": "links"})
    assert r.status_code == 409 and "open already" in r.json()["detail"]


@pytest.mark.skipif(os.name != "nt", reason="needs Windows PowerShell")
def test_the_windows_dialog_is_a_script_that_can_be_read():
    check = "$e = $null; $text = [Console]::In.ReadToEnd(); " \
            "[void][Management.Automation.Language.Parser]::ParseInput($text, [ref]$null, [ref]$e); $e.Count"
    said = subprocess.run(["powershell", "-NoProfile", "-Command", check], input=places._WINDOWS,
                          capture_output=True, text=True, timeout=60)
    assert said.stdout.strip() == "0"


def test_the_log_goes_along(tmp_path, monkeypatch):
    from src import desktop
    root = logging.getLogger()
    monkeypatch.setattr(desktop, "_log", None)
    desktop.log_to(tmp_path / "a" / "server.log")
    desktop.log_to(tmp_path / "b" / "server.log")
    try:
        (tmp_path / "a" / "server.log").unlink()            # Windows refuses that for an open file
        assert desktop._log in root.handlers and len([h for h in root.handlers if h is desktop._log]) == 1
    finally:
        root.removeHandler(desktop._log)
        desktop._log.close()
