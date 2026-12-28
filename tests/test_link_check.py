"""What is behind a link before it is added (#33) — offline."""

import logging

import pytest
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadError, ExtractorError

from src import link_check, links
from src.downloaders import ytdlp_engine
from src.downloaders.ytdlp_engine import Peek
from tests.test_engine import FakeYdl, make_engine

LOG = logging.getLogger("test-link-check")
YT = "https://www.youtube.com/playlist?list=PL"
SC = "https://soundcloud.com/a/sets/b"


def _check(monkeypatch, tmp_path, text, answer=None, running=False):
    asked = []

    class Engine:
        def __init__(self, profile, *args):
            self.provider = profile.provider

        def peek(self, link):
            asked.append(link)
            if isinstance(answer, Exception):
                raise answer
            return answer or Peek("Rainy  Window Jazz", 64, "Slow Afternoon", "https://cdn/x.jpg")

    monkeypatch.setattr(link_check, "YtDlpEngine", Engine)
    monkeypatch.setattr(link_check, "as_data_uri", lambda url, logger: f"data:{url}")
    found, _ = links.pasted(text)
    return link_check.check(found, tmp_path, LOG, running), sorted(asked)


def test_a_playlist_is_asked_what_it_is(monkeypatch, tmp_path):
    [c], asked = _check(monkeypatch, tmp_path, YT)
    assert c == {"state": "found", "name": "Rainy Window Jazz", "songs": 64, "more": False, "by": "Slow Afternoon",
                 "cover": "data:https://cdn/x.jpg", "all": False}
    assert asked == [YT] and not list(tmp_path.rglob("*.json"))       # nothing is recorded


def test_spotify_isnt_asked(monkeypatch, tmp_path):
    checks, asked = _check(monkeypatch, tmp_path, "https://open.spotify.com/playlist/37i9\n"
                           "https://open.spotify.com/album/4aaw\nhttps://open.spotify.com/track/4aaw")
    assert [c["name"] for c in checks] == ["Spotify playlist", "Spotify album", "Spotify song"]
    assert {c["state"] for c in checks} == {"later"} and not asked


def test_soundcloud_is_left_alone_during_a_run(monkeypatch, tmp_path):
    checks, asked = _check(monkeypatch, tmp_path, f"{SC}\n{YT}", running=True)
    assert [c["state"] for c in checks] == ["later", "found"] and asked == [YT]


def test_only_the_first_of_a_long_list_are_asked(monkeypatch, tmp_path):
    checks, asked = _check(monkeypatch, tmp_path, "\n".join(f"{YT}{i}" for i in range(12)))
    assert [c["state"] for c in checks] == ["found"] * link_check.MOST + ["later"] * (12 - link_check.MOST)
    assert len(asked) == link_check.MOST


@pytest.mark.parametrize("error, state", [
    (DownloadError("ERROR: [youtube:tab] PL: YouTube said: The playlist does not exist."), "gone"),
    (OSError("HTTP Error 404: Not Found"), "gone"),
    (DownloadError("ERROR: HTTP Error 429: Too Many Requests"), "later"),
    (OSError("getaddrinfo failed"), "later"),
])
def test_gone_is_told_from_no_answer(monkeypatch, tmp_path, error, state):
    [c], _ = _check(monkeypatch, tmp_path, YT, answer=error)
    assert c["state"] == state and "YouTube" in c["why"]


def test_a_peek_tries_a_new_client_id_once(tmp_path):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))

    class Response:
        status, reason, headers, url = 403, "Forbidden", {}, SC

        def close(self):
            pass

    info = {"_type": "playlist", "extractor": "x", "extractor_key": "X", "title": "Set", "playlist_count": 6,
            "uploader": "someone", "thumbnails": [
        {"url": "https://i/tiny.jpg", "width": 67}, {"url": "https://i/crop.jpg", "width": 400},
        {"url": "https://i/t500.jpg", "width": 500}, {"url": "https://i/original.jpg"}]}
    answers = [ExtractorError("no", cause=HTTPError(Response())), info]
    refreshed = []

    def peek(link):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    engine._peek = peek
    engine.p.refresh_auth = lambda e: refreshed.append(e) or True
    assert engine.peek(SC) == Peek("Set", 6, "someone", "https://i/crop.jpg")
    assert len(refreshed) == 1


def test_a_peek_reads_only_the_first_song(tmp_path, monkeypatch):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    asked = []

    class Ydl:
        _playlist_infodict = staticmethod(ytdlp_engine.yt_dlp.YoutubeDL._playlist_infodict)

        def __init__(self, params):
            asked.append(params)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, link, download):
            assert not download
            return {"id": "1", "title": "One song", "uploader": "someone", "webpage_url": link,
                    "extractor": "soundcloud", "extractor_key": "Soundcloud"}

    monkeypatch.setattr(ytdlp_engine.yt_dlp, "YoutubeDL", Ydl)
    assert engine.peek("https://soundcloud.com/a/b") == Peek("One song", 1, "someone", None)
    assert asked[-1]["playlist_items"] == "1" and asked[-1]["extract_flat"] and asked[-1]["skip_download"]
