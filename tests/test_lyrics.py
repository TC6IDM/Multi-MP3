"""Lyrics: which ones are this song's, and writing them once (#51)."""

import io
import json
import logging
import shutil
import subprocess
from email.message import Message
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from src import lyrics
from src.coordinator import Coordinator
from src.finisher import Finisher
from src.lyrics import LyricsFinder, pick
from src.match import Want, bare_title
from src.songfile import read_tag, seconds, write_tags
from src.state import DONE, StateStore

LOG = logging.getLogger("t")
LINK = "https://soundcloud.com/a/sets/b"


def _result(track="Paper Hearts", artist="Mara Ellis", length=200.0, words="La la\nla", **more):
    return {"trackName": track, "artistName": artist, "duration": length, "instrumental": False,
            "plainLyrics": words, "syncedLyrics": None, **more}


@pytest.fixture
def lrclib(monkeypatch):
    """Answers with what the test puts in .results, by title, and notes what was asked."""
    class Service:
        asked: list = []
        results: dict = {}
        error: Exception | None = None

        def open(self, request, timeout):
            asked = {k: v[0] for k, v in parse_qs(urlsplit(request.full_url).query).items()}
            self.asked.append(asked)
            if self.error:
                raise self.error
            return io.BytesIO(json.dumps(self.results.get(asked["track_name"], [])).encode())
    service = Service()
    service.asked, service.results = [], {}
    monkeypatch.setattr(lyrics, "urlopen", service.open)
    return service


WANT = Want("Paper Hearts", ["Mara Ellis"], 201.0)


@pytest.mark.parametrize("result, right", [
    (_result(), True),
    (_result(artist="Mara Ellis feat. Juno"), True),
    (_result(artist="Somebody Else"), False),           # another song of that name
    (_result(length=240.0), False),                     # another recording
    (_result(track="Paper Hearts (Remix)"), False),
    (_result(track="Paper Planes"), False),
    (_result(instrumental=True), False),
    (_result(words=None), False),
    (_result(length=None), False),
    ("junk", False),
])
def test_only_this_songs_lyrics_are_taken(result, right):
    assert bool(pick(WANT, [result])) is right


def test_lyrics_that_only_exist_with_times_lose_them():
    text = "[00:12.50] First line\n[00:15.00][01:15.00] Twice [sic]\n[01:00.1]\n"
    assert pick(WANT, [_result(words=None, syncedLyrics=text)]) == "First line\nTwice [sic]"


def test_the_title_is_tried_without_what_follows_it(lrclib):
    lrclib.results = {"Paper Hearts": [_result()]}
    want = Want("Paper Hearts (feat. Juno) - Remastered 2011", ["Mara Ellis"], 200.0)
    assert LyricsFinder(LOG).find(want) == "La la\nla"
    assert [a["track_name"] for a in lrclib.asked] == [want.title, "Paper Hearts"]
    assert lrclib.asked[0] == {"track_name": want.title, "artist_name": "Mara Ellis"}      # and nothing else
    assert bare_title("(Intro)") == "(Intro)"


@pytest.mark.parametrize("want", [
    Want("", ["A"], 200.0), Want("Song", [], 200.0), Want("Song", ["A"], None), Want("Mix", ["A"], 3600.0)])
def test_nothing_is_asked_about_what_cant_be_found(lrclib, want):
    assert LyricsFinder(LOG).find(want) == "" and lrclib.asked == []


@pytest.mark.parametrize("error, tries", [
    (URLError("no network"), 3), (TimeoutError(), 3), (HTTPError("u", 429, "slow down", Message(), None), 1)])
def test_a_service_that_is_down_is_left_alone(lrclib, caplog, error, tries):
    lrclib.error = error
    finder = LyricsFinder(LOG)
    assert [finder.find(WANT) for _ in range(6)] == [None] * 6
    assert len(lrclib.asked) == tries
    assert len([r for r in caplog.records if "No lyrics for now" in r.message]) == 1


@pytest.mark.ffmpeg
@pytest.mark.parametrize("suffix", [".mp3", ".m4a"])
def test_a_song_gets_its_lyrics_once(tmp_path, lrclib, suffix):
    song = tmp_path / "Set" / f"(0001) Paper Hearts{suffix}"
    song.parent.mkdir()
    codec = ["-c:a", "aac"] if suffix == ".m4a" else ["-c:a", "libmp3lame"]
    subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "sine=d=3", *codec, str(song)],
                   check=True)
    assert seconds(song) == pytest.approx(3, abs=0.2)
    words = "Første linje\n\n愛/half [x]"
    lrclib.results = {"Paper Hearts": [_result(length=3.0, words=words)]}
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.update_meta(name="Set", folder="Set")
    st.sync_tracks([{"key": "1", "id": "1", "index": 1, "title": "Paper Hearts", "artists": ["Mara Ellis"]}])
    st.mark("1", DONE, file=song)

    def finish():
        fin = Finisher(LOG, level=False, workers=1, lyrics=LyricsFinder(LOG).for_track)
        n = fin.submit_playlist(st)
        fin.close()
        return n
    lrclib.error = URLError("no network")
    assert finish() == 1 and read_tag(song, "TIT2") == "Paper Hearts"
    lrclib.error = None
    assert finish() == 1 and read_tag(song, "USLT") == words
    assert finish() == 0
    # A downloaded copy that brings its own isn't asked about
    asked = len(lrclib.asked)
    st.mark("1", DONE, file=song)
    assert finish() == 1 and len(lrclib.asked) == asked and st.track("1")["lyrics"] is True
    # and other tags leave them alone
    write_tags(song, {"TIT2": "Other"})
    assert read_tag(song, "USLT") == words


def test_a_song_without_lyrics_is_asked_about_once(tmp_path, lrclib, monkeypatch):
    song = tmp_path / "Set" / "(0001) Paper Hearts.mp3"
    song.parent.mkdir()
    song.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 2000)
    monkeypatch.setattr(lyrics, "seconds", lambda path: 200.0)
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.update_meta(name="Set", folder="Set")
    st.sync_tracks([{"key": "1", "id": "1", "index": 1, "title": "Paper Hearts", "artists": ["Mara Ellis"]}])
    st.mark("1", DONE, file=song)
    for expected in (1, 0):
        fin = Finisher(LOG, level=False, workers=1, lyrics=LyricsFinder(LOG).for_track)
        assert fin.submit_playlist(st) == expected
        fin.close()
    assert len(lrclib.asked) == 1 and st.track("1")["lyrics"] is False
    assert Finisher(LOG, level=False).needs(st, st.track("1")) is False     # LYRICS=0


@pytest.mark.parametrize("value, on", [("0", False), ("1", True)])
def test_the_setting(tmp_path, monkeypatch, value, on):
    monkeypatch.setenv("LYRICS", value)
    assert (Coordinator(tmp_path, LOG).finisher.lyrics is not None) is on
