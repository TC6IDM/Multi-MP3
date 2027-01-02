"""The playlist page's "Send to iPhone" (#384), against tests/fake_phone.py. No phone and no rustunes needed."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import web_app
from src import iphone, on_phone, tools
from src.iphone import IPhone, PhoneError
from src.layout import icon_for
from src.songfile import read_tag, seconds, write_tags
from src.state import DONE, StateStore

pytestmark = pytest.mark.ffmpeg
FAKE = [sys.executable, "-X", "utf8", str(Path(__file__).with_name("fake_phone.py"))]
YT = "https://www.youtube.com/playlist?list="


def tone(path, what="sine=duration=1"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", what, "-c:a", "aac", str(path)], check=True)
    return path


@pytest.fixture(scope="module")
def sound(tmp_path_factory):
    """One second of a tone, as .m4a: made once."""
    return tone(tmp_path_factory.mktemp("sound") / "a.m4a")


@pytest.fixture
def phone(tmp_path, monkeypatch):
    at = tmp_path / "phone.json"
    at.write_text(json.dumps({"songs": {}, "lists": {}}), encoding="utf-8")
    monkeypatch.setenv("FAKE_PHONE", str(at))
    monkeypatch.setenv("RUSTUNES_BIN", FAKE[-1])
    monkeypatch.setattr(iphone, "rustunes_command", lambda: FAKE)
    monkeypatch.setattr(iphone, "other_program", lambda: None)
    monkeypatch.setattr(iphone, "_service_is_there", lambda: True)
    monkeypatch.setattr(tools, "_PHONE_HOME", tmp_path / "iphone")
    return at


def has(phone, **what):
    """What is on the phone, after changing it."""
    now = json.loads(phone.read_text(encoding="utf-8"))
    if what:
        now.update(what)
        phone.write_text(json.dumps(now), encoding="utf-8")
    return now


def titles(phone, name="Music"):
    now = has(phone)
    return [now["songs"][i]["title"] for p in now["lists"].values() if p["name"] == name for i in p["songs"]]


def save(root, sound, songs, link="a", name="Music"):
    st = StateStore(root / "songs").open("youtube", YT + link)
    st.update_meta(name=name, folder=name)
    st.sync_tracks([{"key": t, "id": t, "index": i, "title": t, "artists": ["Abba"]} for i, t in enumerate(songs, 1)])
    for i, t in enumerate(songs, 1):
        path = root / "songs" / name / f"({i:04d}) {t}.m4a"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            shutil.copyfile(sound, path)
            write_tags(path, {"TIT2": t, "TPE1": "Abba", "TSOT": f"({i:04d}) {t}"})
        st.mark(t, DONE, file=path, save=False)
    st.save()
    return st


def wait(app):
    for _ in range(600):
        if app.about()["state"] not in ("looking", "sending"):
            return app.about()
        time.sleep(0.05)
    raise AssertionError(app.about())


def look(app, root, st):
    app.look(root / "songs", st.folder, st)
    return wait(app)


def send(app, root, st, **how):
    said = look(app, root, st)
    assert said["state"] == "ready", said
    app.send(said["look"], **how)
    return wait(app)


def test_a_playlist_is_sent_and_then_only_what_changed(tmp_path, sound, phone):
    st, app = save(tmp_path, sound, ["One", "Two"]), IPhone()
    assert on_phone.since_last_time(st.root, st) == ""
    said = look(app, tmp_path, st)
    assert (said["change"], said["add"], said["phone"], said["fits"]) == ("new", ["One", "Two"], "Test iPhone", True)
    assert said["beside"] == iphone.APPLES_OWN                  # before the first send (#389)
    assert not has(phone)["songs"]                              # looking writes nothing
    done = send(app, tmp_path, st)
    assert (done["state"], done["sent"], done["refused"], done["stopped"]) == ("done", 2, [], False)
    assert titles(phone) == ["One", "Two"] and on_phone.since_last_time(st.root, st) == "same"
    assert {s["sort_title"] for s in has(phone)["songs"].values()} == {"One", "Two"}
    assert read_tag(st.file_path(st.track("One")), "TSOT") == "(0001) One"      # ours keeps its number
    said = look(app, tmp_path, st)
    assert (said["change"], said["beside"]) == ("same", "")

    st = save(tmp_path, sound, ["New", "One"])
    assert on_phone.since_last_time(st.root, st) == "changed"
    said = look(app, tmp_path, st)
    assert (said["add"], said["out"], said["leaving"]) == (["New"], ["Two"], ["Two"])
    send(app, tmp_path, st)
    assert titles(phone) == ["New", "One"] and len(has(phone)["songs"]) == 3    # "Two" is still on it


def test_a_song_is_deleted_only_when_that_was_ticked(tmp_path, sound, phone):
    app = IPhone()
    send(app, tmp_path, save(tmp_path, sound, ["One", "Two", "Three"]))
    send(app, tmp_path, save(tmp_path, sound, ["Three"], "b", "Other"))
    st = save(tmp_path, sound, ["One"])
    said = look(app, tmp_path, st)
    assert said["out"] == ["Two", "Three"] and said["leaving"] == ["Two"]       # the other playlist has "Three"
    done = send(app, tmp_path, st, delete=True)
    assert done["deleted"] == 1
    assert sorted(s["title"] for s in has(phone)["songs"].values()) == ["One", "Three"]
    assert titles(phone, "Other") == ["Three"]


def test_a_better_file_takes_the_old_ones_place_everywhere(tmp_path, sound, phone):
    app, st = IPhone(), save(tmp_path, sound, ["One", "Two"])
    send(app, tmp_path, st)
    send(app, tmp_path, save(tmp_path, sound, ["Three", "One", "Four"], "b", "Other"))
    path = tone(st.file_path(st.track("One")), "sine=440:duration=2")
    write_tags(path, {"TIT2": "One", "TPE1": "Abba"})
    assert look(app, tmp_path, st)["replace"] == ["One"]
    done = send(app, tmp_path, st)
    assert (done["sent"], done["deleted"]) == (1, 0)
    now = has(phone)
    assert titles(phone) == ["One", "Two"] and titles(phone, "Other") == ["Three", "One", "Four"]
    assert len(now["songs"]) == 4 and [s["duration_ms"] > 1500 for s in now["songs"].values()].count(True) == 1
    steps = [" ".join(a) for a in now["asked"]]
    assert steps.index("push " + next(a[1] for a in now["asked"][::-1] if a[0] == "push")) < \
        max(i for i, s in enumerate(steps) if s.startswith("delete"))          # the old one goes last


def test_another_title_is_told_without_sending_the_song(tmp_path, sound, phone):
    app, st = IPhone(), save(tmp_path, sound, ["One"])
    send(app, tmp_path, st)
    write_tags(st.file_path(st.track("One")), {"TIT2": "One (Live)"})
    st.note("One", tagged="again")
    assert look(app, tmp_path, st)["retag"] == ["One"]
    send(app, tmp_path, st)
    assert titles(phone) == ["One (Live)"] and len(has(phone)["songs"]) == 1
    assert look(app, tmp_path, st)["change"] == "same"


def test_an_artist_the_phone_shares_stays_and_the_rest_goes_on(tmp_path, sound, phone):
    """Seen on a real iPhone, 2027-01-02: it held up the playlist's name and order as well."""
    st, app = save(tmp_path, sound, ["One", "Two"]), IPhone()
    send(app, tmp_path, st)
    has(phone, shared_artist=True)
    t = st.track("One")
    write_tags(st.file_path(t), {"TIT2": "Uno", "TPE1": "Somebody else"})
    st.note("One", my_title="Uno", my_artist="Somebody else", tagged="new")
    st.update_meta(name="Renamed", folder="Music")
    done = send(app, tmp_path, st)
    assert (done["state"], done["same_artist"]) == ("done", ["Uno"])
    assert titles(phone, "Renamed") == ["Uno", "Two"]
    assert {s["artist"] for s in has(phone)["songs"].values()} == {"Abba"}
    assert look(app, tmp_path, st)["change"] == "same"          # said once, not at every look


@pytest.mark.parametrize("what", ["library", "playlist"])
def test_a_reading_that_fails_is_tried_once_more(tmp_path, sound, phone, monkeypatch, what):
    monkeypatch.setattr(iphone, "_AGAIN", 0)
    st, app = save(tmp_path, sound, ["One"]), IPhone()
    has(phone, busy_once=what)
    assert look(app, tmp_path, st)["state"] == "ready"


def test_stop_ends_after_the_songs_in_hand_and_the_next_press_goes_on(tmp_path, sound, phone, monkeypatch):
    monkeypatch.setattr(iphone, "_AT_ONCE", 2)
    has(phone, slow=0.2)
    app, st = IPhone(), save(tmp_path, sound, ["1st", "2nd", "3rd", "4th", "5th"])
    said = look(app, tmp_path, st)
    app.send(said["look"])
    while not app.about().get("title"):
        time.sleep(0.01)
    with pytest.raises(iphone.BusyError):
        app.look(tmp_path / "songs", "Music", st)
    app.stop()
    assert app.about()["stopping"]
    done = wait(app)
    assert done["stopped"] and done["sent"] == 2 and titles(phone) == ["1st", "2nd"]
    assert on_phone.since_last_time(st.root, st) == "changed"
    assert send(app, tmp_path, st)["sent"] == 3
    assert titles(phone) == ["1st", "2nd", "3rd", "4th", "5th"]


def test_a_phone_rustunes_has_no_record_of_is_read_once(tmp_path, sound, phone):
    """The owner's phone had 325 songs from CopyTrans: rustunes sends nothing to it before it has read them."""
    st = save(tmp_path, sound, ["Waterloo"])
    has(phone, unread="mp3_journal_required")
    said = send(iphone.IPhone(), tmp_path, st)
    assert said["state"] == "done" and titles(phone) == ["Waterloo"] and "reading" not in said
    assert [a[0] for a in has(phone)["asked"] if a[0] in ("push", "pull")] == ["push", "pull", "push"]


def test_a_first_look_may_take_long_but_not_be_silent(tmp_path, sound, phone, monkeypatch):
    """The owner's phone had 3.7 GB of music to read first. At five minutes it was given up on, in the middle."""
    st, app = save(tmp_path, sound, ["Waterloo"]), IPhone()
    has(phone, first_look=1)
    monkeypatch.setattr(iphone, "_LOOK_LIMIT", 2.5)             # four seconds in all
    app.look(tmp_path / "songs", "Music", st)
    read = set()
    while app.about()["state"] == "looking":
        read.add(app.about().get("reading"))
        time.sleep(0.05)
    assert app.about()["state"] == "ready" and read >= {25, 50, 75}
    has(phone, first_look=30)
    assert "didn’t answer" in look(app, tmp_path, st)["error"]


@pytest.mark.parametrize("code, reads", [("another_reason", 0), ("mp3_journal_required", 1)])
def test_reading_is_no_way_around_another_refusal(tmp_path, sound, phone, code, reads):
    st = save(tmp_path, sound, ["Waterloo"])
    has(phone, unread=code, unread_after=code)
    said = send(iphone.IPhone(), tmp_path, st)
    assert said["state"] == "failed" and "isn’t ready" in said["error"]
    assert [a[0] for a in has(phone)["asked"]].count("pull") == reads


def test_what_the_phone_needs_is_filled_in(tmp_path, sound, phone):
    """An upload without an album was left out. The file here stays as it is."""
    st = save(tmp_path, sound, ["Waterloo"])
    before = st.file_path(st.ordered()[0]).read_bytes()
    assert send(iphone.IPhone(), tmp_path, st)["sent"] == 1
    song, = has(phone)["songs"].values()
    assert (song["title"], song["artist"], song["album"]) == ("Waterloo", "Abba", "Music")
    assert st.file_path(st.ordered()[0]).read_bytes() == before


def test_a_song_that_does_not_arrive_is_named(tmp_path, sound, phone):
    has(phone, refuses=["Two"])
    app, st = IPhone(), save(tmp_path, sound, ["One", "Two", "Three"])
    done = send(app, tmp_path, st)
    assert done["refused"] == ["Two"] and titles(phone) == ["One", "Three"]
    assert look(app, tmp_path, st)["add"] == ["Two"]


def test_one_that_arrived_is_always_recognised(tmp_path, sound):
    """Or it goes over again at the next press."""
    song = on_phone.Song("k", "One", "Abba", sound, 1, [])

    def number(songs, told=None, before=(), others=()):
        there = {i: on_phone.PhoneSong(i, title, artist, length) for i, (title, artist, length) in songs.items()}
        return IPhone._its_number(on_phone.Library(there, {}), song, told, set(before), set(others))

    assert number({"a": ("Changed", "", 9), "b": ("One", "Abba", 1)}, told="a") == "a"
    assert number({"a": ("One", "Abba", 1), "b": ("One", "Abba", 1)}, told="gone", before="a") == "b"
    assert number({"a": ("one", "Somebody", 99)}) == "a"
    assert number({"a": ("One", "Somebody", 99), "b": ("One", "Else", 99)}) is None      # no telling
    assert number({"a": ("One", "Abba", 1)}, before="a") == "a"     # it has that sound already
    assert number({"a": ("One", "Abba", 1)}, others="a") is None


def test_what_does_not_fit_is_said_before_anything_is_sent(tmp_path, sound, phone, monkeypatch):
    has(phone, free=1000)
    app, st = IPhone(), save(tmp_path, sound, ["One"])
    said = look(app, tmp_path, st)
    assert not said["fits"]
    with pytest.raises(PhoneError, match="room"):
        app.send(said["look"])
    has(phone, free=10**10)
    monkeypatch.setattr(iphone, "MAX_SIZE", 10)
    said = look(app, tmp_path, st)
    assert (said["too_big"], said["add"], said["size"]) == (["One"], [], 0)


@pytest.mark.parametrize("step, says, why", [
    ("device list", "no iPhone connected over USB", "No iPhone found"),
    ("playlist list", "the phone refused this computer's pairing record", "tap Trust"),
    ("playlist list", "the device is passcode protected", "is locked"),
    ("playlist list", "iTunes_Control/iTunes/iTunesPrefs is not on the iPhone", "No computer has put music on"),
    ("push", "connection reset by peer", "goes on where it was"),
    ("push", "the moon is in the way", "the moon is in the way"),
])
def test_why_it_did_not_work(tmp_path, sound, phone, step, says, why):
    has(phone, fails={step: says})
    app, st = IPhone(), save(tmp_path, sound, ["One"])
    said = look(app, tmp_path, st) if step != "push" else send(app, tmp_path, st)
    assert said["state"] == "failed" and why in said["error"] and said["folder"] == "Music"
    has(phone, fails={})
    assert send(app, tmp_path, st)["sent"] == 1


def test_no_phone_two_phones_and_another_program(tmp_path, sound, phone, monkeypatch):
    app, st = IPhone(), save(tmp_path, sound, ["One"])
    has(phone, devices=[])
    assert "Plug it" in look(app, tmp_path, st)["error"]
    has(phone, devices=[{"udid": "a"}, {"udid": "b"}])
    assert "More than one" in look(app, tmp_path, st)["error"]
    monkeypatch.setattr(iphone, "other_program", lambda: "CopyTrans is open.")
    with pytest.raises(PhoneError, match="CopyTrans"):
        app.look(tmp_path / "songs", "Music", st)


def test_copytrans_is_seen(monkeypatch):
    class Process:
        info = {"name": "CopyTransManagerv2.exe"}

    monkeypatch.setattr(iphone.psutil, "process_iter", lambda _: [Process()])
    assert "CopyTrans" in (iphone.other_program() or "")
    monkeypatch.setattr(iphone.psutil, "process_iter", lambda _: [])
    assert iphone.other_program() is None


def test_an_old_look_cannot_be_sent(tmp_path, sound, phone):
    app, st = IPhone(), save(tmp_path, sound, ["One"])
    first = look(app, tmp_path, st)["look"]
    second = look(app, tmp_path, st)["look"]
    with pytest.raises(PhoneError, match="looked at again"):
        app.send(first)
    app.send(second)
    wait(app)
    with pytest.raises(PhoneError):
        app.send(second)                # pressed twice
    app.forget()
    assert app.about() == {"state": "idle"}


def test_a_programme_that_says_nothing(tmp_path, sound, phone, monkeypatch):
    app, st = IPhone(), save(tmp_path, sound, ["One"])
    monkeypatch.setattr(iphone, "rustunes_command", lambda: [sys.executable, "-c", "pass"])
    assert "didn’t answer" in look(app, tmp_path, st)["error"]
    monkeypatch.setattr(iphone, "rustunes_command", lambda: [str(tmp_path / "nothing here")])
    assert "didn’t start" in look(app, tmp_path, st)["error"]


def test_chapters_are_left_out_and_every_tag_stays(tmp_path, sound):
    from mutagen.mp4 import MP4, MP4Cover

    marks = tmp_path / "marks.txt"
    marks.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=500\ntitle=Intro\n", encoding="utf-8")
    with_marks = tmp_path / "with.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(sound), "-i", str(marks), "-map_metadata", "1", "-c", "copy",
                    str(with_marks)], check=True)
    write_tags(with_marks, {"TIT2": "One", "TPE1": "Abba", "TSOT": "(0001) One", "TXXX:MULTIMP3_GAIN": "+2"})
    file = MP4(with_marks)
    file["covr"] = [MP4Cover(b"\x89PNG\r\n\x1a\n" + b"x" * 50, MP4Cover.FORMAT_PNG)]
    file.save()
    assert iphone._has_chapters(with_marks) and not iphone._has_chapters(sound)
    song = on_phone.Song("k", "One", "Abba", with_marks, 1, [])
    sent = iphone._staged(song, tmp_path / "sent.m4a", "Music")
    assert not iphone._has_chapters(sent) and iphone._has_chapters(with_marks)
    assert [read_tag(sent, f) for f in ("TIT2", "TPE1", "TSOT", "TXXX:MULTIMP3_GAIN")] == ["One", "Abba", "One", "+2"]
    assert bytes(MP4(sent)["covr"][0]).startswith(b"\x89PNG")
    assert abs((seconds(sent) or 0) - (seconds(with_marks) or 0)) < 0.05


# ── The page ────────────────────────────────────────────────────────────


@pytest.fixture
def client(tmp_path, phone, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path / "songs")
    monkeypatch.setattr(web_app, "phone", IPhone())
    return TestClient(web_app.app, base_url="http://localhost")


def test_the_page_sends_a_playlist(tmp_path, sound, phone, client):
    save(tmp_path, sound, ["One"])
    assert "Send to iPhone" in client.get("/playlist/Music").text
    assert client.get("/api/iphone").json() == {"state": "idle"}
    assert client.post("/api/iphone/look", json={"folder": "Music"}).status_code == 202
    said = wait(web_app.phone)
    assert client.post("/api/iphone/send", json={"look": said["look"]}).status_code == 202
    assert wait(web_app.phone)["state"] == "done" and titles(phone) == ["One"]
    assert "On your iPhone" in client.get("/playlist/Music").text
    assert client.request("DELETE", "/api/iphone").json() == {"state": "idle"}
    save(tmp_path, sound, ["One", "Two"])
    assert "Update on iPhone" in client.get("/playlist/Music").text
    assert client.post("/api/iphone/send", json={"look": "old"}).status_code == 409
    assert client.post("/api/iphone/stop").status_code == 200


def test_the_guide_has_this_way_only_where_it_works(client, monkeypatch):
    for computer in ("windows", "mac"):
        assert "Update your iPhone" in client.get(f"/iphone?from={computer}").text
    monkeypatch.setattr(iphone, "available", lambda: False)
    assert "Update your iPhone" not in client.get("/iphone").text


def test_a_playlist_without_a_file_is_not_sent(tmp_path, sound, phone):
    """An empty list would take every song out of the one on the phone."""
    app, st = IPhone(), save(tmp_path, sound, ["One"])
    send(app, tmp_path, st)
    st.file_path(st.track("One")).unlink()
    assert "nothing to send" in look(app, tmp_path, st)["error"] and titles(phone) == ["One"]


def test_only_playlists_of_ours_can_be_sent(tmp_path, sound, client):
    save(tmp_path, sound, ["One"])
    (tmp_path / "songs" / "Mine").mkdir()
    assert client.post("/api/iphone/look", json={"folder": "Mine"}).status_code == 404
    assert client.post("/api/iphone/look", json={"folder": "../elsewhere"}).status_code in (400, 403, 404)
    assert "to-iphone" not in client.get("/playlist/Mine").text


def test_without_the_program_there_is_no_button(tmp_path, sound, client, monkeypatch):
    save(tmp_path, sound, ["One"])
    monkeypatch.setattr(iphone, "rustunes_command", lambda: None)
    assert "to-iphone" not in client.get("/playlist/Music").text
    assert client.post("/api/iphone/look", json={"folder": "Music"}).status_code == 409


@pytest.mark.parametrize("system, name", [("win32", "usr/bin/rustunes.exe"), ("darwin", "rustunes")])
def test_the_program_the_set_up_brings_is_found(tmp_path, monkeypatch, system, name):
    monkeypatch.delenv("RUSTUNES_BIN", raising=False)
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(tools.sys, "platform", system)
    assert tools.rustunes_command() is None
    program = tmp_path / ".tools" / "rustunes" / name
    program.parent.mkdir(parents=True)
    program.write_bytes(b"")
    assert tools.rustunes_command() == [str(program)]


def test_windows_folders_are_told_the_way_rustunes_reads_them(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_PHONE_HOME", tmp_path / "iphone")
    monkeypatch.setattr(tools.sys, "platform", "win32")
    assert tools.rustunes_path("C:\\My Songs\\é.m4a") == "/c/My Songs/é.m4a"
    assert tools.rustunes_path("\\\\nas\\songs") == "//nas/songs"
    env = tools.rustunes_env()
    assert env["XDG_STATE_HOME"] == tools.rustunes_path(tmp_path / "iphone" / "state")
    assert (tmp_path / "iphone" / "tmp").is_dir()
    monkeypatch.setattr(tools.sys, "platform", "darwin")
    assert tools.rustunes_path("/Users/me/é.m4a") == "/Users/me/é.m4a"
    assert tools.rustunes_env().get("XDG_STATE_HOME") is None


def picture(st, colour="red"):
    """The playlist's cover in the Library: wide, like YouTube's."""
    at = icon_for(st.root, st.folder)
    at.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={colour}:s=640x360", "-frames:v", "1",
                    str(at)], check=True)
    return at


def cover(phone):
    return next(iter(has(phone)["lists"].values())).get("cover")


def test_a_playlist_gets_its_cover_and_again_when_that_changes(tmp_path, sound, phone):
    st, app = save(tmp_path, sound, ["One"]), IPhone()
    picture(st)
    assert look(app, tmp_path, st)["cover"] is True
    send(app, tmp_path, st)
    first = cover(phone)
    said = look(app, tmp_path, st)
    assert first and (said["change"], said["cover"]) == ("same", False)
    st = save(tmp_path, sound, ["One", "Two"])
    send(app, tmp_path, st)
    assert cover(phone) not in (None, first)        # goes along with another change too
    first = cover(phone)
    picture(st, "blue")
    said = look(app, tmp_path, st)
    assert (said["change"], said["cover"], said["add"]) == ("changed", True, [])
    send(app, tmp_path, st)
    assert cover(phone) != first and look(app, tmp_path, st)["change"] == "same"


def test_a_cover_somebody_put_on_the_phone_stays(tmp_path, sound, phone):
    has(phone, lists={"0a": {"name": "Music", "songs": [], "cover": "7"}})
    st, app = save(tmp_path, sound, ["One"]), IPhone()
    picture(st)
    assert look(app, tmp_path, st)["cover"] is False
    send(app, tmp_path, st)
    assert cover(phone) == "7" and titles(phone) == ["One"]


@pytest.mark.parametrize("theirs", ["7", None])
def test_a_cover_somebody_changed_on_the_phone_stays_changed(tmp_path, sound, phone, theirs):
    st, app = save(tmp_path, sound, ["One"]), IPhone()
    picture(st)
    send(app, tmp_path, st)
    now = has(phone)
    next(iter(now["lists"].values()))["cover"] = theirs
    has(phone, **now)
    assert look(app, tmp_path, st)["change"] == "same"


def test_a_playlist_goes_without_a_cover_that_is_no_picture(tmp_path, sound, phone):
    st, app = save(tmp_path, sound, ["One"]), IPhone()
    picture(st).write_bytes(b"not a picture")
    assert send(app, tmp_path, st)["state"] == "done"
    assert titles(phone) == ["One"] and not cover(phone)


def test_songs_of_one_album_each_keep_their_own_cover(tmp_path, sound, phone):
    """Eight of ten went without on 2027-01-02: a playlist's songs often have its name as their album."""
    app = IPhone()
    send(app, tmp_path, save(tmp_path, sound, ["One"]))
    send(app, tmp_path, save(tmp_path, sound, ["One", "Two", "Three"]))
    songs = has(phone)["songs"].values()
    assert len({s["album"] for s in songs}) == 1 and [s["own_cover"] for s in songs] == [True] * 3


def test_an_older_rustunes_is_not_asked_for_covers(tmp_path, sound, phone):
    has(phone, old_tool=True, lists={"0a": {"name": "Other", "songs": []}})
    st, app = save(tmp_path, sound, ["One"]), IPhone()
    picture(st)
    assert look(app, tmp_path, st)["cover"] is False
    assert send(app, tmp_path, st)["state"] == "done"


def test_windows_without_apples_service_is_told_what_to_get(tmp_path, sound, phone, monkeypatch):
    monkeypatch.setattr(iphone, "_service_is_there", lambda: False)
    assert "Apple Devices" in look(IPhone(), tmp_path, save(tmp_path, sound, ["One"]))["error"]


def test_apples_service_is_looked_for_on_windows_only(monkeypatch):
    def refused(*_, **__):
        raise ConnectionRefusedError
    monkeypatch.setattr(iphone.socket, "create_connection", refused)
    monkeypatch.setattr(iphone.sys, "platform", "win32")
    assert not iphone._service_is_there()
    monkeypatch.setattr(iphone.sys, "platform", "darwin")
    assert iphone._service_is_there()


def test_what_the_set_up_brings_waits_for_the_first_real_send(monkeypatch):
    monkeypatch.setattr(iphone, "rustunes_command", lambda: ["rustunes"])
    monkeypatch.setattr(iphone, "in_docker", lambda: False)
    monkeypatch.delenv("RUSTUNES_BIN", raising=False)
    assert iphone.available() is iphone._IN_THE_APPS
    monkeypatch.setenv("RUSTUNES_BIN", "rustunes")
    assert iphone.available()


def test_a_song_with_damaged_tags_does_not_hold_up_the_others(tmp_path, sound, phone):
    st = save(tmp_path, sound, ["One", "Two"])
    next(t for t in st.data["tracks"].values() if t["title"] == "One")["file"] = "(0001) One.mp3"
    (tmp_path / "songs" / "Music" / "(0001) One.m4a").unlink()
    (tmp_path / "songs" / "Music" / "(0001) One.mp3").write_bytes(b"ID3\x00\x00\x00\x00\x00\x00\x0asomething else")
    st.save()
    assert send(IPhone(), tmp_path, st)["state"] == "done"
    assert "Two" in titles(phone)


def test_docker_says_where_to_go(tmp_path, sound, client, monkeypatch):
    save(tmp_path, sound, ["One"])
    monkeypatch.setattr(iphone, "in_docker", lambda: True)
    monkeypatch.setattr(web_app.maintenance, "in_docker", lambda: True)
    monkeypatch.setattr(iphone, "_IN_THE_APPS", True)
    assert "to-iphone" in client.get("/playlist/Music").text
    assert "Docker can’t reach" in client.post("/api/iphone/look", json={"folder": "Music"}).json()["detail"]
