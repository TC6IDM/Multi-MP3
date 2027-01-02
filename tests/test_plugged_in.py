"""An iPhone that is updated by itself when it is plugged in (#390), against tests/fake_phone.py."""

import json
import plistlib
import socket
import struct
import threading
import time

import pytest
from test_iphone import client, has, phone, save, send, sound, titles, wait  # noqa: F401

import web_app
from src import iphone, on_phone, plugged_in
from src.iphone import IPhone, NotReadyError, PhoneError
from src.plugged_in import PluggedIn
from src.songfile import write_tags

pytestmark = pytest.mark.ffmpeg


@pytest.fixture
def cable(monkeypatch):
    """What is plugged in. Empty it to pull the cable out."""
    there = {"UDID1"}
    monkeypatch.setattr(plugged_in, "connected", lambda: set(there))
    return there


@pytest.fixture
def auto(tmp_path, sound, phone, cable):  # noqa: F811
    """A phone with Music (One, Two) on it, and its switch on."""
    app = PluggedIn(IPhone())
    send(app.phone, tmp_path, save(tmp_path, sound, ["One", "Two"]))
    app.switch(tmp_path / "songs", *on_phone.phones(tmp_path / "songs"), True)
    return app


def tick(app, root, busy=False):
    app.look(root / "songs", lambda: busy)
    return app.about(root / "songs")["phones"][0]


def pushes(phone):  # noqa: F811
    return [a[0] for a in has(phone)["asked"]].count("push")


def test_new_songs_go_over_when_it_is_plugged_in(tmp_path, sound, phone, auto, cable):  # noqa: F811
    assert not tick(auto, tmp_path)["said"] and pushes(phone) == 1       # nothing was new
    save(tmp_path, sound, ["New", "One", "Two"])
    save(tmp_path, sound, ["Other"], "b", "Never sent")
    asked = len(has(phone)["asked"])
    tick(auto, tmp_path)
    assert len(has(phone)["asked"]) == asked                # still the same time it is plugged in
    cable.clear()
    tick(auto, tmp_path)
    cable.add("UDID1")
    now = tick(auto, tmp_path)
    assert titles(phone) == ["New", "One", "Two"] and now["said"] == "1 song went over."
    assert now["name"] == "Test iPhone" and [p["name"] for p in has(phone)["lists"].values()] == ["Music"]
    assert auto.phone.about() == {"state": "idle"}


def test_it_is_off_until_somebody_switches_it_on(tmp_path, sound, phone, cable):  # noqa: F811
    app, songs = PluggedIn(IPhone()), tmp_path / "songs"
    with pytest.raises(PhoneError, match="first"):
        app.switch(songs, "iphone-0", True)
    send(app.phone, tmp_path, save(tmp_path, sound, ["One"]))
    save(tmp_path, sound, ["One", "Two"])
    assert not tick(app, tmp_path)["on"] and titles(phone) == ["One"]
    which, = on_phone.phones(songs)
    app.switch(songs, which, True)
    assert tick(app, tmp_path)["on"] and titles(phone) == ["One", "Two"]
    app.switch(songs, which, False)
    save(tmp_path, sound, ["One", "Two", "Three"])
    assert not tick(app, tmp_path)["on"] and titles(phone) == ["One", "Two"]


def test_a_song_that_left_is_only_deleted_after_a_yes(tmp_path, sound, phone, auto):  # noqa: F811
    save(tmp_path, sound, ["One"])
    now = tick(auto, tmp_path)
    assert titles(phone) == ["One"] and now["left"] == ["Two"]
    assert len(has(phone)["songs"]) == 2 and "delete" not in [a[0] for a in has(phone)["asked"]]
    auto.phone.answer(tmp_path / "songs", now["id"], True)
    while auto.phone.busy:
        time.sleep(0.02)
    assert auto.phone.about() == {"state": "deleted", "deleted": ["Two"]}
    assert len(has(phone)["songs"]) == 1 and not tick(auto, tmp_path)["left"]


def test_what_was_kept_or_came_back_is_not_asked_about_or_deleted(tmp_path, sound, phone, auto):  # noqa: F811
    songs = tmp_path / "songs"
    save(tmp_path, sound, [])
    save(tmp_path, sound, ["One"])
    now = tick(auto, tmp_path)
    auto.phone.answer(songs, now["id"], False)
    assert not auto.about(songs)["phones"][0]["left"] and len(has(phone)["songs"]) == 2
    save(tmp_path, sound, ["Three"])
    auto._again()
    assert tick(auto, tmp_path)["left"] == ["One"]
    there = has(phone)                          # meanwhile somebody put it into a playlist of their own there
    one = next(i for i, s in there["songs"].items() if s["title"] == "One")
    has(phone, lists={**there["lists"], "mine": {"name": "Mine", "songs": [one]}})
    auto.phone.answer(songs, now["id"], True)
    while auto.phone.busy:
        time.sleep(0.02)
    assert auto.phone.about()["deleted"] == [] and one in has(phone)["songs"]


def test_a_better_file_waits_for_a_person(tmp_path, sound, phone, auto):  # noqa: F811
    """Its old copy would be deleted, with its play count."""
    from test_iphone import look, tone

    st = save(tmp_path, sound, ["One", "Two", "Three"])
    write_tags(tone(st.file_path(st.track("One")), "sine=440:duration=2"), {"TIT2": "One", "TPE1": "Abba"})
    before = set(has(phone)["songs"])
    tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two", "Three"] and before < set(has(phone)["songs"])
    assert look(auto.phone, tmp_path, st)["replace"] == ["One"]


def test_missing_files_here_are_no_songs_that_left(tmp_path, sound, phone, auto):  # noqa: F811
    st = save(tmp_path, sound, ["One", "Two", "Three"])
    st.file_path(st.track("Two")).unlink()
    assert "missing on this computer" in tick(auto, tmp_path)["said"]
    assert titles(phone) == ["One", "Two"] and not tick(auto, tmp_path)["left"]


def test_a_playlist_somebody_deleted_there_stays_away(tmp_path, sound, phone, auto):  # noqa: F811
    has(phone, lists={})
    save(tmp_path, sound, ["One", "Two", "Three"])
    tick(auto, tmp_path)
    assert has(phone)["lists"] == {} and pushes(phone) == 1


def test_it_waits_for_a_download_and_looks_again_after_it(tmp_path, sound, phone, auto):  # noqa: F811
    tick(auto, tmp_path)
    save(tmp_path, sound, ["One", "Two", "Three"])
    tick(auto, tmp_path, busy=True)
    assert "download" in auto.waiting and titles(phone) == ["One", "Two"]
    tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two", "Three"] and not auto.waiting


def test_a_download_that_starts_goes_first(tmp_path, sound, phone, auto):  # noqa: F811
    save(tmp_path, sound, ["One", "Two", "Three"])
    answers = iter([False, True, True])
    auto.look(tmp_path / "songs", lambda: next(answers))
    assert titles(phone) == ["One", "Two"]
    tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two", "Three"]


def test_it_waits_for_copytrans_and_for_a_locked_phone(tmp_path, sound, phone, auto, monkeypatch):  # noqa: F811
    save(tmp_path, sound, ["One", "Two", "Three"])
    with monkeypatch.context() as m:
        m.setattr(iphone, "other_program", lambda: "CopyTrans is open.")
        tick(auto, tmp_path)
        assert auto.waiting == "CopyTrans is open."
    has(phone, fails={"device list": "the device is locked"})
    for _ in range(plugged_in._PATIENCE + 3):
        tick(auto, tmp_path)
    assert "Unlock" in auto.waiting and auto._tries == plugged_in._PATIENCE     # from here on once a minute
    has(phone, fails={})
    auto._next = 0
    tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two", "Three"] and not auto.waiting


def test_the_cable_comes_out_half_way(tmp_path, sound, phone, auto, monkeypatch):  # noqa: F811
    monkeypatch.setattr(iphone, "_AT_ONCE", 1)
    save(tmp_path, sound, ["One", "Two", "Three", "Four"])
    real, calls = iphone._run, []

    def run(*args, **how):
        calls.append(args[0])
        if calls.count("push") == 2:
            raise PhoneError("The connection to the iPhone was lost.")
        return real(*args, **how)
    monkeypatch.setattr(iphone, "_run", run)
    now = tick(auto, tmp_path)
    assert now["failed"] and "lost" in now["said"] and len(has(phone)["songs"]) == 3
    calls.clear()
    monkeypatch.setattr(iphone, "_run", real)
    now = tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two", "Three", "Four"] and len(has(phone)["songs"]) == 4      # none of them twice
    assert not now["failed"]


def test_it_gives_up_until_it_is_plugged_in_again(tmp_path, sound, phone, auto, cable):  # noqa: F811
    save(tmp_path, sound, ["One", "Two", "Three"])
    has(phone, fails={"playlist list": "something odd"})
    for _ in range(plugged_in._TRIES + 2):
        now = tick(auto, tmp_path)
    assert now["failed"] and [a[:2] for a in has(phone)["asked"]].count(["device", "list"]) == 1 + plugged_in._TRIES
    has(phone, fails={})
    tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two"]
    cable.clear()
    tick(auto, tmp_path)
    cable.add("UDID1")
    tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two", "Three"]


def test_no_room_is_said_and_nothing_is_sent(tmp_path, sound, phone, auto):  # noqa: F811
    save(tmp_path, sound, ["One", "Two", "Three"])
    has(phone, free=1000)
    assert "enough room" in tick(auto, tmp_path)["said"] and titles(phone) == ["One", "Two"]


def test_stop_means_until_the_next_time(tmp_path, sound, phone, auto, monkeypatch):  # noqa: F811
    monkeypatch.setattr(iphone, "_AT_ONCE", 1)
    has(phone, slow=0.3)
    save(tmp_path, sound, ["One", "Two", "Three", "Four"])
    going = threading.Thread(target=tick, args=(auto, tmp_path))
    going.start()
    while not auto.phone.about().get("title"):
        time.sleep(0.01)
    assert auto.phone.about()["by_itself"]
    auto.phone.close(20)
    going.join()
    there = len(has(phone)["songs"])
    tick(auto, tmp_path)
    assert there == len(has(phone)["songs"]) == 3


def test_somebody_who_is_looking_goes_first(tmp_path, sound, phone, auto):  # noqa: F811
    from test_iphone import look

    st = save(tmp_path, sound, ["One", "Two", "Three"])
    said = look(auto.phone, tmp_path, st)
    tick(auto, tmp_path)
    assert titles(phone) == ["One", "Two"]
    auto.phone.send(said["look"])
    assert wait(auto.phone)["sent"] == 1


def test_apples_service_is_asked_which_phones_are_on_a_cable(monkeypatch):
    def answer(what):
        ours, theirs = socket.socketpair()

        def go():
            size = struct.unpack("<IIII", theirs.recv(16))[0]
            assert plistlib.loads(theirs.recv(size - 16))["MessageType"] == "ListDevices"
            theirs.sendall(struct.pack("<IIII", 16 + len(what), 1, 8, 1) + what)
            theirs.close()
        threading.Thread(target=go).start()
        monkeypatch.setattr(plugged_in, "_service", lambda: ours)
        return plugged_in.connected()

    phones = [{"Properties": {"SerialNumber": "A", "ConnectionType": "USB"}},
              {"Properties": {"SerialNumber": "B", "ConnectionType": "Network"}}]
    assert answer(plistlib.dumps({"DeviceList": phones})) == {"A"}
    assert answer(plistlib.dumps({"DeviceList": []})) == set()
    assert answer(b"not a list at all") is None

    def nobody():
        raise ConnectionRefusedError
    monkeypatch.setattr(plugged_in, "_service", nobody)
    assert plugged_in.connected() is None


def test_the_page_switches_it_and_answers(tmp_path, sound, phone, cable, client, monkeypatch):  # noqa: F811
    app = PluggedIn(web_app.phone)
    monkeypatch.setattr(web_app, "by_itself", app)
    assert client.get("/api/iphone/auto").json()["phones"] == []
    assert client.post("/api/iphone/auto", json={"id": "iphone-0", "on": True}).status_code == 409
    send(web_app.phone, tmp_path, save(tmp_path, sound, ["One", "Two"]))
    which = client.get("/api/iphone/auto").json()["phones"][0]["id"]
    assert client.post("/api/iphone/auto", json={"id": which, "on": True}).json()["phones"][0]["on"]
    save(tmp_path, sound, ["One"])
    app.look(tmp_path / "songs", web_app._at_work)
    assert client.get("/api/iphone/auto").json()["phones"][0]["left"] == ["Two"]
    assert client.post("/api/iphone/left", json={"id": which, "delete": False}).status_code == 202
    assert client.get("/api/iphone/auto").json()["phones"][0]["left"] == []
    assert client.post("/api/iphone/left", json={"id": "iphone-0", "delete": True}).status_code == 409


def test_docker_says_why_there_is_no_switch(tmp_path, client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(plugged_in, "in_docker", lambda: True)
    monkeypatch.setattr(iphone, "in_docker", lambda: True)
    monkeypatch.setattr(web_app.maintenance, "in_docker", lambda: True)
    about = client.get("/api/iphone/auto").json()
    assert not about["can"] and "Docker can’t reach" in about["why"]
    answer = client.post("/api/iphone/auto", json={"id": "iphone-0", "on": True})
    assert answer.status_code == 409 and "Docker can’t reach" in answer.json()["detail"]


def test_the_app_is_not_updated_in_the_middle_of_it(monkeypatch):
    monkeypatch.setattr(web_app, "_refuse_while_running", lambda: None)
    monkeypatch.setattr(web_app.phone, "_busy", True)
    for step in (web_app.refuse_while_busy, web_app.hold_for_update):
        with pytest.raises(web_app.HTTPException):
            step()
    assert web_app.updater.state == "idle"


def test_the_phones_number_is_written_nowhere(tmp_path, auto):
    tick(auto, tmp_path)
    for path in (tmp_path / "songs").rglob("*.json"):
        assert "UDID" not in path.read_text(encoding="utf-8")
    kept = json.loads((tmp_path / "songs" / ".web" / "iphone.json").read_text(encoding="utf-8"))
    assert [k.startswith("iphone-") for k in kept] == [True]


def test_it_says_so_by_the_clock(tmp_path, sound, phone, auto, cable):  # noqa: F811
    told = []
    auto.tell = lambda *what: told.append(what)
    tick(auto, tmp_path)
    assert told == []                                       # nothing was new
    save(tmp_path, sound, ["One", "Two", "Three"])
    auto._again()
    tick(auto, tmp_path)
    save(tmp_path, sound, ["One", "Three"])
    auto._again()
    tick(auto, tmp_path)
    assert told.pop(0) == ("Test iPhone is up to date", "1 song went over. You can unplug it.")
    title, text = told.pop(0)
    assert title == "Delete 1 song from Test iPhone?" and "Click to choose" in text
    save(tmp_path, sound, ["One", "Three", "Four"])
    has(phone, fails={"push": "the connection was lost"})
    auto._again()
    tick(auto, tmp_path)
    assert told == []                                       # it tries again first
    cable.clear()
    tick(auto, tmp_path)
    tick(auto, tmp_path)
    (title, text), = told
    assert title == "Test iPhone wasn’t updated" and "connection" in text


def test_a_message_is_one_line_for_whoever_shows_it(capsys):
    from src.desktop import notice

    notice("Zoë’s iPhone is up to date", "“Café” went over.\nDone.")
    line, = capsys.readouterr().out.splitlines()
    assert line.isascii() and json.loads(line)["title"] == "Zoë’s iPhone is up to date"


def test_no_phone_is_something_to_wait_for(phone):  # noqa: F811
    has(phone, devices=[])
    with pytest.raises(NotReadyError):
        iphone.phones_there()
