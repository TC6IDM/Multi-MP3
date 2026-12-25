"""A song from a link a person gave for it (#41). Nothing here goes on the network."""

import logging
import shutil

import pytest

import web_app
from src.chosen import ChosenLinks, LinkError, song_link, what_went_wrong
from src.coordinator import Coordinator
from src.dedupe import DoneIndex, find_copy
from src.downloaders.ytdlp_engine import YtDlpEngine
from src.songfile import read_tag
from src.state import DONE, FAILED, StateStore
from src.tui import DownloadProgress
from tests.test_engine import LINK, FakeYdl, http_error, make_engine
from tests.test_playlist_page import SET, library
from tests.test_spotify_state import LINK as SPOTIFY
from tests.test_spotify_state import FakeSpotdl, run_spotify, songs
from tests.test_web import client  # noqa: F401

LOG = logging.getLogger("test-chosen")
VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize("given, link", [
    (" https://youtu.be/dQw4w9WgXcQ?si=abc ", VIDEO),
    ("https://music.youtube.com/watch?v=dQw4w9WgXcQ&si=x", VIDEO),
    ("https://m.youtube.com/watch?list=PL123&v=dQw4w9WgXcQ&index=4", VIDEO),
    ("https://www.youtube.com/shorts/dQw4w9WgXcQ", VIDEO),
    ("https://soundcloud.com/some-one/a_song?in=me/sets/mix&utm_source=x", "https://soundcloud.com/some-one/a_song"),
    ("https://m.soundcloud.com/someone/song/s-AbC12", "https://soundcloud.com/someone/song/s-AbC12"),
    ("https://soundcloud.com/someone/song?secret_token=s-AbC12", "https://soundcloud.com/someone/song/s-AbC12"),
    ("https://on.soundcloud.com/AbC12", "https://on.soundcloud.com/AbC12")])
def test_a_link_to_one_song(given, link):
    assert song_link(given) == link


@pytest.mark.parametrize("given, why", [
    ("https://soundcloud.com/a/sets/b", "whole playlist"), ("https://soundcloud.com/a/likes", "whole playlist"),
    ("https://www.youtube.com/playlist?list=PL123", "whole playlist"),
    ("https://open.spotify.com/track/abc", "YouTube or SoundCloud"), ("", "YouTube or SoundCloud"),
    ("https://example.com/?u=https://youtu.be/dQw4w9WgXcQ", "YouTube or SoundCloud"),
    ("https://youtube.com.example.com/watch?v=dQw4w9WgXcQ", "YouTube or SoundCloud"),
    ("http://127.0.0.1/soundcloud.com/a/b", "YouTube or SoundCloud"),
    ("file:///etc/passwd", "YouTube or SoundCloud")])
def test_anything_else_is_refused_in_a_sentence(given, why):
    with pytest.raises(LinkError, match=why):
        song_link(given)


@pytest.fixture
def source(monkeypatch, tmp_path_factory):
    """What yt-dlp would do for a link: a file in staging. `source["fails"]`: raise this instead."""
    from mutagen.id3 import ID3, TPE1

    said = {"asked": [], "fails": None}
    song = tmp_path_factory.mktemp("source") / "x.mp3"
    tags = ID3()
    tags.add(TPE1(encoding=3, text="Whoever uploaded it"))
    tags.save(song)

    def fetch_one(self, url, name):
        said["asked"].append((self.provider, url))
        if said["fails"]:
            raise said["fails"]
        staged = self.staging / "chosen" / f"{name}.mp3"
        staged.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(song, staged)
        return staged, {"webpage_url": url, "title": "The real one", "channel": "Up"}

    monkeypatch.setattr(YtDlpEngine, "fetch_one", fetch_one)
    for name in ("LEVEL_VOLUME", "LYRICS"):
        monkeypatch.setenv(name, "0")
    return said


def _use(client, key, url=VIDEO, folder="Mix"):  # noqa: F811
    return client.post("/api/state/song/link",
                       json={"folder": folder, "provider": "soundcloud", "key": key, "url": url})


def test_another_source_for_a_missing_song(client, source):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    library(root, ("One", "(0001) One.m4a", DONE), ("Two", "", FAILED))
    assert _use(client, "2").status_code == 200
    assert source["asked"] == [("youtube", VIDEO)]
    t = StateStore(root).all()[0].track("2")
    assert (t["status"], t["file"], t["chosen"], t["error"]) == (DONE, "Mix/(0002) Two.mp3", VIDEO, "")
    assert "(0002) Two.mp3" in (root / "Mix.m3u8").read_text(encoding="utf-8")
    # Named and tagged as this playlist's song, whatever the upload was called
    tags = [read_tag(root / t["file"], f) for f in ("TIT2", "TSOT", "TALB", "TRCK")]
    assert tags == ["Two", "(0002) Two", "Mix", "2"]
    page = client.get("/playlist/Mix").text
    assert "The real one</a>, on YouTube · the link you gave" in page
    assert " data-youtube data-provider=" not in page
    assert 'class="song missing' not in page


def test_the_old_file_stays_until_the_new_one_is_there(client, source, monkeypatch):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    st = library(root, ("One", "(0001) One.m4a", DONE))
    old = root / "Mix" / "(0001) One.m4a"
    for fails, why in ((http_error(404), "no song at that link"), (RuntimeError("boom"), "boom"),
                       (RuntimeError("This video is DRM protected"), "YouTube only streams that one encrypted")):
        source["fails"] = fails
        r = _use(client, "1")
        assert r.status_code == 502 and why in r.json()["detail"]
        assert old.is_file() and StateStore(root).all()[0].track("1") == st.track("1")
    source["fails"] = None

    def in_a_player(a, b):
        raise PermissionError(13, "in use", str(b))

    with monkeypatch.context() as m:
        m.setattr("src.chosen.replace_file", in_a_player)
        assert "open in a player" in _use(client, "1").json()["detail"] and old.is_file()
    assert _use(client, "1").status_code == 200
    assert [p.name for p in (root / "Mix").iterdir()] == ["(0001) One.mp3"]         # the old copy made room


def test_only_songs_of_the_playlist_and_only_song_links(client, source):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "", FAILED))
    assert "whole playlist" in _use(client, "1", "https://soundcloud.com/a/sets/b").json()["detail"]
    assert _use(client, "9").status_code == _use(client, "1", folder="Nope").status_code == 404
    web_app._fetching.set()
    try:
        assert _use(client, "1").status_code == 409
        assert client.post("/api/jobs", json={"links": SET}).status_code == 409
    finally:
        web_app._fetching.clear()
    assert not source["asked"]


def test_a_playlist_under_two_links_has_it_in_both(client, source):  # noqa: F811
    for link in (SET, SET + "-2"):
        library(web_app.DEFAULT_OUTPUT, ("One", "", FAILED), link=link)
    assert _use(client, "1").status_code == 200 and len(source["asked"]) == 1
    assert [st.track("1")["chosen"] for st in StateStore(web_app.DEFAULT_OUTPUT).all()] == [VIDEO, VIDEO]


def _with_links(engine, tmp_path):
    engine.chosen = ChosenLinks(lambda provider: Coordinator(tmp_path, LOG)._link_engine(provider), LOG).download
    return engine


@pytest.mark.parametrize("works", [True, False])
def test_after_a_reset_a_run_takes_it_from_the_link_again(tmp_path, source, works):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=2)
    engine.run([LINK])
    st = store.open("soundcloud", LINK)
    st.note("2", chosen=VIDEO)
    st.save()
    st.reset()
    old = (tmp_path / st.track("2")["file"]).read_bytes()
    source["fails"] = None if works else http_error(404)
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake, n=2)
    _with_links(engine, tmp_path).run([LINK])
    t = store.open("soundcloud", LINK).track("2")
    assert fake.calls == ["1"] and source["asked"] == [("youtube", VIDEO)] and t["chosen"] == VIDEO
    if works:
        assert t["status"] == DONE and t["match"]["by_hand"]
    else:       # and not from SoundCloud after all: that was the wrong song
        assert t["status"] == FAILED and "The link you gave" in t["error"]
        assert (tmp_path / t["file"]).read_bytes() == old


@pytest.mark.parametrize("works", [True, False])
def test_spotdl_leaves_it_to_the_link(tmp_path, source, works):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    st = StateStore(tmp_path).open("spotify", SPOTIFY)
    key = st.ordered()[1]["key"]
    st.note(key, chosen=VIDEO)
    st.save()
    st.reset()
    old = (tmp_path / st.track(key)["file"]).read_bytes()
    source["fails"] = None if works else http_error(404)
    fake = FakeSpotdl(tmp_path / "PL", songs())
    _, coord = run_spotify(tmp_path, fake)
    t = coord.store.open("spotify", SPOTIFY).track(key)
    assert fake.downloaded == ["id1", "id3"] and source["asked"] == [("youtube", VIDEO)]
    assert len(list((tmp_path / "PL").glob("*.mp3"))) == 3
    if works:
        assert t["status"] == DONE and t["match"]["by_hand"] and (tmp_path / t["file"]).read_bytes() != old
    else:
        assert t["status"] == FAILED and "The link you gave" in t["error"]
        assert (tmp_path / "PL" / "(0002) Song 2.mp3").read_bytes() == old


def test_a_copy_from_another_playlist_isnt_what_was_chosen(tmp_path):
    library(tmp_path, ("One", "(0001) One.m4a", DONE))
    st = library(tmp_path, ("One", "", "pending"), folder="Other", link=SET + "-2")
    index = DoneIndex(StateStore(tmp_path))
    assert find_copy(index, st, st.track("1"), "Other")
    assert find_copy(index, st, {**st.track("1"), "chosen": VIDEO}, "Other") is None


def test_live_says_where_it_came_from(tmp_path):
    from src.lanes import ui_tracks

    st = library(tmp_path, ("One", "(0001) One.m4a", DONE), ("Two", "(0002) Two.m4a", DONE))
    st.note("1", match={"title": "x", "by_hand": True})
    st.note("2", match={"title": "x", "score": 0.9})
    assert ["recovered" in t for t in ui_tracks(st)] == [False, True]


def test_a_set_behind_a_short_link_is_no_song(tmp_path, monkeypatch):
    class Ydl:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def extract_info(self, url, download):
            return {"_type": "playlist", "entries": [{"title": "One of many"}]}

    monkeypatch.setattr("src.downloaders.ytdlp_engine.open_ydl", lambda params: Ydl())
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    with pytest.raises(RuntimeError) as e:
        engine.fetch_one("https://on.soundcloud.com/x", "n")
    assert "whole playlist" in what_went_wrong(e.value, "https://on.soundcloud.com/x")
    assert isinstance(engine.progress, DownloadProgress)
