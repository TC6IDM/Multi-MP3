"""One missing song, tried again without a run (#293). Nothing here goes on the network."""

import shutil

import pytest

import web_app
from src import try_again
from src.downloaders.youtube import YouTubeMatcher
from src.downloaders.ytdlp_engine import YtDlpEngine
from src.match import Candidate, Scored
from src.songfile import read_tag
from src.state import DONE, FAILED, IGNORED, PENDING, UNAVAILABLE, StateStore
from tests.test_engine import http_error
from tests.test_playlist_page import SET, library
from tests.test_web import client  # noqa: F401

VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.fixture
def world(monkeypatch, tmp_path_factory):
    """What the services would answer. asked: the requests, in order; its_own and search: raise
    this instead; found: the search has it."""
    from mutagen.id3 import ID3, TPE1

    said = {"asked": [], "its_own": None, "search": None, "found": True, "score": 0.9}
    song = tmp_path_factory.mktemp("source") / "x.mp3"
    tags = ID3()
    tags.add(TPE1(encoding=3, text="Whoever uploaded it"))
    tags.save(song)

    def deliver(folder, name):
        folder.mkdir(parents=True, exist_ok=True)
        return shutil.copy(song, folder / f"{name}.mp3") and folder / f"{name}.mp3"

    def fetch_one(self, url, name):
        said["asked"].append(url)
        if said["its_own"]:
            raise said["its_own"]
        return deliver(self.staging / "chosen", name), {"title": "Two", "artist": "Real Artist"}

    def find(self, want, exclude=None):
        said["asked"].append(f"search {want.title}")
        if said["search"]:
            raise said["search"]
        scored = Scored(Candidate(VIDEO, "Two (Official)", "Up", 200, id="dQw4w9WgXcQ"), said["score"], "")
        return (scored if said["found"] else None), scored

    def download(self, url, folder, stem):
        said["asked"].append(url)
        return deliver(folder, stem)

    monkeypatch.setattr(YtDlpEngine, "fetch_one", fetch_one)
    monkeypatch.setattr(YouTubeMatcher, "find", find)
    monkeypatch.setattr(YouTubeMatcher, "download", download)
    monkeypatch.setattr(try_again, "_until", {})
    for name in ("LEVEL_VOLUME", "LYRICS"):
        monkeypatch.setenv(name, "0")
    return said


def again(client, key="2", provider="soundcloud", folder="Mix"):  # noqa: F811
    return client.post("/api/state/song/again", json={"folder": folder, "provider": provider, "key": key})


def track(key="2"):
    return StateStore(web_app.DEFAULT_OUTPUT).all()[0].track(key)


def test_from_its_own_service(client, world):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    library(root, ("One", "(0001) One.m4a", DONE), ("Two", "", FAILED), ("Three", "", FAILED))
    assert again(client).status_code == 200
    assert world["asked"] == ["https://api.soundcloud.com/tracks/2"]        # and nothing for the third
    t = track()
    assert (t["status"], t["file"], t["error"], t.get("match"), t.get("chosen")) == (
        DONE, "Mix/(0002) Two.mp3", "", None, None)
    assert [read_tag(root / t["file"], f) for f in ("TIT2", "TPE1", "TALB", "TRCK")] == [
        "Two", "Real Artist", "Mix", "2"]
    assert "(0002) Two.mp3" in (root / "Mix.m3u8").read_text(encoding="utf-8")
    assert track("3")["status"] == FAILED


@pytest.mark.parametrize("fails, first", [
    (RuntimeError("This video is DRM protected"), "SoundCloud only streams it encrypted"),
    (http_error(404), "It is gone at SoundCloud")])
def test_from_youtube_when_its_own_service_has_none(client, world, fails, first):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", UNAVAILABLE))
    world |= {"its_own": fails, "found": False, "score": 0.6}
    r = again(client)
    assert r.status_code == 502 and r.json()["detail"].startswith(first + ", and there is no sure match on YouTube")
    t = track()
    assert t["status"] == UNAVAILABLE and "no sure match" in t["error"]
    assert [c["url"] for c in t["close"]] == [VIDEO]        # for Check matches
    assert bool(t.get("drm")) == ("DRM" in str(fails))

    world |= {"found": True, "asked": []}
    assert again(client).status_code == 200
    assert len(world["asked"]) == (2 if t.get("drm") else 3)        # never asked for an encrypted one again
    assert track()["status"] == DONE and track()["match"]["url"] == VIDEO


@pytest.mark.parametrize("provider, link", [
    ("spotify", "https://open.spotify.com/playlist/37i9demo"),
    ("applemusic", "https://music.apple.com/us/playlist/x/pl.u-demo"),
    ("youtube", "https://www.youtube.com/playlist?list=PLdemo")])
def test_every_service(client, world, provider, link):  # noqa: F811
    st = StateStore(web_app.DEFAULT_OUTPUT).open(provider, link)
    st.update_meta(name="Mix", folder="Mix", url=link)
    st.sync_tracks([{"key": "a", "id": "AAAAAAAAAAA", "index": 1, "title": "Two", "artists": ["Them"],
                     "file_index": 1}])
    st.mark("a", FAILED)
    assert again(client, "a", provider).status_code == 200
    assert world["asked"] == (["https://www.youtube.com/watch?v=AAAAAAAAAAA"] if provider == "youtube"
                              else ["search Two", VIDEO])
    t = track("a")
    assert t["status"] == DONE and (web_app.DEFAULT_OUTPUT / t["file"]).is_file()
    if provider != "youtube":
        assert read_tag(web_app.DEFAULT_OUTPUT / t["file"], "TPE1") == "Them"


def test_a_refusal_does_not_count_and_is_not_asked_again(client, world):  # noqa: F811
    st = library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", FAILED))
    for fails in (http_error(429), http_error(403)):
        try_again._until.clear()
        world |= {"its_own": fails, "asked": []}
        for _ in range(3):
            r = again(client)
            assert r.status_code == 503 and "SoundCloud is refusing downloads for now" in r.json()["detail"]
        assert world["asked"] == ["https://api.soundcloud.com/tracks/2"]        # one request for three presses
        assert track() == st.track("2")
    # When it is over, it is asked again
    try_again._until["soundcloud"] -= 7200
    world["its_own"] = None
    assert again(client).status_code == 200


def test_youtube_refusing_the_search(client, world):  # noqa: F811
    st = library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", FAILED))
    st.note("2", drm=True)
    st.save()
    world["search"] = http_error(429)
    assert "YouTube is refusing downloads" in again(client).json()["detail"]
    assert again(client).status_code == 503 and world["asked"] == ["search Two"]
    assert track()["error"] == st.track("2")["error"]


def test_the_old_file_stays_until_the_new_one_is_there(client, world, monkeypatch):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    library(root, ("Two", "(0001) Two.m4a", DONE)).reset()
    old = root / "Mix" / "(0001) Two.m4a"
    assert track("1")["status"] == PENDING and track("1")["file"]
    world["its_own"] = RuntimeError("the connection broke")
    assert "the connection broke" in again(client, "1").json()["detail"]
    assert old.is_file() and track("1")["status"] == FAILED
    world["its_own"] = None

    def in_a_player(a, b):
        raise PermissionError(13, "in use", str(b))

    with monkeypatch.context() as m:
        m.setattr("src.chosen.replace_file", in_a_player)
        assert "open in a player" in again(client, "1").json()["detail"] and old.is_file()
    assert again(client, "1").status_code == 200
    assert [p.name for p in (root / "Mix").iterdir()] == ["(0001) Two.mp3"]


def test_only_a_missing_song_and_never_beside_a_run(client, world, monkeypatch):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE), ("Two", "", IGNORED), ("Three", "", FAILED))
    assert [again(client, k).status_code for k in "129"] == [404, 404, 404]
    with monkeypatch.context() as m:
        m.setattr(web_app.JobManager, "is_running", lambda self: True)
        r = again(client, "3")
        assert r.status_code == 409 and "current download" in r.json()["detail"]
    assert not world["asked"]


def test_a_song_with_its_own_link_comes_from_there(client, world):  # noqa: F811
    st = library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", FAILED))
    st.note("2", chosen=VIDEO)
    st.save()
    world["its_own"] = http_error(429)
    assert "YouTube is refusing" in again(client).json()["detail"] and track()["chosen"] == VIDEO
    try_again._until.clear()
    world["its_own"] = None
    assert again(client).status_code == 200
    assert world["asked"] == [VIDEO, VIDEO] and track()["match"]["by_hand"]


def test_a_playlist_under_two_links_has_it_in_both(client, world):  # noqa: F811
    for link in (SET, SET + "-2"):
        library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", FAILED), link=link)
    assert again(client).status_code == 200 and len(world["asked"]) == 1
    assert [st.track("2")["file"] for st in StateStore(web_app.DEFAULT_OUTPUT).all()] == ["Mix/(0002) Two.mp3"] * 2


def test_the_failed_list_can_name_the_song(client, world):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", FAILED))
    [group] = client.get("/api/report/failed").json()
    assert (group["folder"], group["tracks"][0]["key"]) == ("Mix", "2")
