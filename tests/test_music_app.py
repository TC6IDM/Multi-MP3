"""New songs go into Apple's Music app (#338), with a made-up Music. mac/try.sh asks the real one."""

import logging
import shutil
import subprocess

import pytest
from starlette.testclient import TestClient

import web_app
from src import combining, music_app
from src.music_app import MusicApp
from src.state import DONE, StateStore
from tests.test_folders import YT, record


class Music:
    """What the script does, in memory: playlists by id, each a list of [id, name, artist, sort name]."""

    def __init__(self) -> None:
        self.playlists: dict[str, tuple[str, list[list[str]]]] = {}
        self.asked: list[str] = []
        self.refuses: set[str] = set()

    def make(self, name: str, *songs: tuple[str, str]) -> str:
        key = f"P{len(self.playlists)}"
        self.playlists[key] = (name, [[f"{key}-{i}", n, a, ""] for i, (n, a) in enumerate(songs)])
        return key

    def tell(self, what: str, *args: str) -> str:
        self.asked.append(what)
        if what == "open":
            known, name = args
            if known:
                return known if known in self.playlists else "gone"
            return next((k for k, (n, _) in self.playlists.items() if n == name), None) or self.make(name)
        songs = self.playlists[args[0]][1]
        if what == "list":
            return "\f".join("\n".join(column) for column in zip(*songs, strict=True)) if songs else ""
        if what == "add":
            done = []
            for path in args[1:]:
                name = path.replace("\\", "/").rsplit("/", 1)[1].removesuffix(".mp3")
                done.append("0" if name in self.refuses else "1")
                if name not in self.refuses:
                    songs.append([f"{args[0]}-{len(songs)}", name.split(") ")[1], "", name])
            return "\n".join(done)
        for id_, sort in zip(args[1::2], args[2::2], strict=True):
            next(s for s in songs if s[0] == id_)[3] = sort
        return ""

    def names(self, key: str = "P0") -> list[str]:
        return [s[1] for s in self.playlists[key][1]]


@pytest.fixture
def music(monkeypatch):
    it = Music()
    monkeypatch.setattr(music_app, "_tell", it.tell)
    monkeypatch.setattr(music_app, "can", lambda: True)
    return it


def app_on(root) -> MusicApp:
    app = MusicApp()
    app.switch(root, True)
    return app


def test_each_song_goes_in_once_and_in_order(tmp_path, music):
    record(tmp_path, YT + "A", ["Zebra", "Apple", "Mango"])
    app = app_on(tmp_path)
    app.sync(tmp_path)
    assert music.playlists["P0"][0] == "Music" and music.names() == ["Zebra", "Apple", "Mango"]
    assert app.about(tmp_path)["said"] == "3 new songs went into 1 playlist."
    # Nothing new: Music isn't even asked
    music.asked.clear()
    app.sync(tmp_path)
    assert not music.asked and app.about(tmp_path)["said"] == "Music has every song."


def test_combined_playlists_are_one_there_too(tmp_path, music):
    """And under another name they go on with the playlist they have (#387)."""
    its = [("youtube", record(tmp_path, YT + x, songs, folder=x, prefix=x).key)
           for x, songs in (("A", ["Zebra"]), ("B", ["Apple", "Mango"]))]
    store, log = StateStore(tmp_path), logging.getLogger("test")
    combining.save(store, "Night Mix", None, its)
    combining.settle(store, log)
    app = app_on(tmp_path)
    app.sync(tmp_path)
    assert [name for name, _ in music.playlists.values()] == ["Night Mix"]
    assert music.names() == ["Zebra", "Apple", "Mango"]
    combining.save(store, "Late Mix", "Night Mix", its)
    combining.settle(store, log)
    app.sync(tmp_path)
    assert len(music.playlists) == 1 and music.names() == ["Zebra", "Apple", "Mango"]


def test_what_somebody_deletes_in_music_stays_away(tmp_path, music):
    st = record(tmp_path, YT + "A", ["One", "Two"])
    app = app_on(tmp_path)
    app.sync(tmp_path)
    del music.playlists["P0"][1][0]
    (tmp_path / "Music" / "(0003) Three.mp3").write_bytes(b"x")
    st.sync_tracks([{"key": f"t{i}", "id": f"t{i}", "index": i, "title": t}
                    for i, t in enumerate(["One", "Two", "Three"], 1)])
    st.mark("t3", DONE, file=tmp_path / "Music" / "(0003) Three.mp3")
    app.sync(tmp_path)
    assert music.names() == ["Two", "Three"]
    # And a whole playlist, until it is switched on again
    del music.playlists["P0"]
    st.reset()
    st.mark("t1", DONE, file=tmp_path / "Music" / "(0001) One.mp3")
    st.sync_tracks([{"key": "t1", "id": "t1", "index": 1, "title": "One, again"}])
    app.sync(tmp_path)
    assert not music.playlists
    app.switch(tmp_path, True)
    app.sync(tmp_path)
    assert list(music.playlists)


def test_a_playlist_that_was_imported_before_is_gone_on_with(tmp_path, music):
    record(tmp_path, YT + "A", ["One", "Two", "Two"])
    music.make("Music", ("one", ""), ("Two", ""), ("My own", "Me"))
    app_on(tmp_path).sync(tmp_path)
    assert music.names() == ["one", "Two", "My own", "Two"]


def test_a_song_music_refuses_is_offered_again(tmp_path, music):
    record(tmp_path, YT + "A", ["One", "Two"])
    music.refuses.add("(0002) Two")
    app = app_on(tmp_path)
    app.sync(tmp_path)
    assert music.names() == ["One"]
    music.refuses.clear()
    app.sync(tmp_path)
    assert music.names() == ["One", "Two"]


def test_a_song_an_older_version_took_for_given_goes_in_after_all(tmp_path, music):
    # Music had left it out without a word (#353), and "given" had it
    record(tmp_path, YT + "A", ["One", "Two", "Three"])
    app = app_on(tmp_path)
    app.sync(tmp_path)
    kept = app._read(tmp_path)
    [known] = kept["playlists"].values()
    assert known.pop("sure")
    app._write(tmp_path, kept)
    del music.playlists["P0"][1][1]
    app.sync(tmp_path)
    assert music.names() == ["One", "Three", "Two"]
    # Once: from then on it is somebody's own choice again
    del music.playlists["P0"][1][0]
    app.sync(tmp_path)
    assert music.names() == ["Three", "Two"]


def test_no_answer_isnt_taken_for_an_empty_playlist(tmp_path, music, monkeypatch):
    record(tmp_path, YT + "A", ["One", "Two"])
    app = app_on(tmp_path)
    app.sync(tmp_path)
    kept = app._read(tmp_path)
    [known] = kept["playlists"].values()
    del known["sure"]
    app._write(tmp_path, kept)
    monkeypatch.setattr(music_app, "_listed", lambda playlist: [])
    app.sync(tmp_path)
    assert music.names() == ["One", "Two"]


def test_a_new_song_at_the_top_moves_the_others_down(tmp_path, music):
    st = record(tmp_path, YT + "A", ["One", "Two"])
    app = app_on(tmp_path)
    app.sync(tmp_path)
    folder = tmp_path / "Music"
    (folder / "(0001) New.mp3").write_bytes(b"x")
    st.sync_tracks([{"key": k, "id": k, "index": i, "title": t}
                    for i, (k, t) in enumerate([("n", "New"), ("t1", "One"), ("t2", "Two")], 1)])
    st.mark("n", DONE, file=folder / "(0001) New.mp3")
    app.sync(tmp_path)
    assert {s[1]: s[3] for s in music.playlists["P0"][1]} == {
        "New": "(0001) New", "One": "(0002) One", "Two": "(0003) Two"}


def test_macos_says_no(tmp_path, monkeypatch):
    record(tmp_path, YT + "A", ["One"])
    monkeypatch.setattr(music_app, "can", lambda: True)
    monkeypatch.setattr(music_app.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        a, 1, "", "execution error: Not authorized to send Apple events to Music. (-1743)"))
    app = app_on(tmp_path)
    app.sync(tmp_path)
    told = app.about(tmp_path)
    assert "Privacy & Security, Automation" in told["error"] and not told["running"] and told["on"]


def test_the_page_switches_it(tmp_path, music, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    monkeypatch.setattr(web_app, "music", MusicApp())
    started = []
    monkeypatch.setattr(web_app.music, "sync", lambda root: started.append(root))
    client = TestClient(web_app.app, base_url="http://localhost")
    assert client.get("/api/system/music-app").json()["on"] is False
    assert client.post("/api/system/music-app", json={"on": True}).json()["on"] is True and started == [tmp_path]
    assert client.post("/api/system/music-app", json={"on": False}).json()["on"] is False and len(started) == 1
    monkeypatch.setattr(music_app, "can", lambda: False)
    assert client.post("/api/system/music-app", json={"on": True}).status_code == 409


@pytest.mark.skipif(not shutil.which("osacompile"), reason="only a Mac can read it")
def test_a_mac_understands_the_script(tmp_path):
    done = subprocess.run(["osacompile", "-o", str(tmp_path / "it.scpt"), "-"], input=music_app.SCRIPT,
                          capture_output=True, text=True, timeout=120)
    assert not done.returncode, done.stderr


def test_switching_off_isnt_undone_by_the_one_that_is_going_on(tmp_path, music):
    record(tmp_path, YT + "A", ["One", "Two"])
    app = app_on(tmp_path)
    kept = app._read(tmp_path)
    app.switch(tmp_path, False)
    app._write(tmp_path, kept)
    assert app.about(tmp_path)["on"] is False and StateStore(tmp_path).all()
