"""Links that lead to something else than a playlist (#305) — offline."""

import logging

import pytest
from yt_dlp.utils import DownloadError

from src import link_check, links
from src.downloaders import ytdlp_engine
from src.downloaders.ytdlp_engine import PEEK_MOST, Peek
from src.link_kinds import cant_read, is_everything, is_list, videos_of, why_not
from src.utils import clean_url
from tests.test_engine import FakeYdl, _quiet_logger, make_engine

LOG = logging.getLogger("test-link-kinds")
YT, SC = "https://www.youtube.com", "https://soundcloud.com"
AM, SP = "https://music.apple.com/us", "https://open.spotify.com"
CHANNEL = f"{YT}/@SomeLabel"


@pytest.mark.parametrize("url", [
    f"{YT}/playlist?list=PLabc", f"{YT}/watch?v=abc&list=PLabc", f"{YT}/watch?v=abc", "https://youtu.be/abc",
    f"{YT}/shorts/abc", CHANNEL, f"{CHANNEL}/videos", f"{YT}/channel/UCabc", f"{YT}/c/SomeLabel/shorts",
    f"{YT}/playlist?list=OLAK5uy_abc", f"{YT}/playlist?list=RDCLAK5uy_abc",         # YouTube Music's album and playlist
    f"{SC}/me/sets/mine", f"{SC}/me/sets/mine/s-secret", f"{SC}/me/song", f"{SC}/me", f"{SC}/me/likes",
    f"{SC}/discover/sets/charts-top", f"{AM}/playlist/x/pl.u-abc", f"{AM}/album/x/123?i=456", f"{AM}/song/x/123",
    f"{SP}/playlist/abc?si=1", f"{SP}/intl-de/album/abc", f"{SP}/artist/abc", f"{SP}/track/abc",
    f"{SP}/user/me/playlist/abc",
])
def test_what_can_be_a_playlist_is_left_alone(url):
    assert clean_url(url) == url and why_not(url) == ""


@pytest.mark.parametrize("url, says", [
    (f"{YT}/playlist?list=LL", "only to you"), (f"{YT}/watch?v=abc&list=WL", "only to you"),
    (f"{YT}/watch?v=abc&list=RDabc", "leave out “&list=”"), (f"{YT}/playlist?list=RDMMabc", "a Mix"),
    (f"{CHANNEL}/playlists", "a list of playlists"), (f"{YT}/channel/UCabc/releases", "a list of playlists"),
    (f"{CHANNEL}/about", "no playlist on this page"), (f"{YT}/results?search_query=x", "no playlist on this page"),
    (f"{YT}/feed/history", "no playlist on this page"),
    (f"{SC}/you/likes", "your-name/likes"), (f"{SC}/me/sets", "a list of playlists"),
    (f"{SC}/me/albums/", "a list of playlists"), (f"{SC}/discover", "no playlist"),
    (f"{SC}/me/followers", "no playlist"),
    (f"{AM}/artist/x/123", "artist pages"), ("https://music.apple.com/library/playlist/p.abc", "Copy Link"),
    (f"{AM}/browse", "no playlist"),
    (f"{SP}/collection/tracks", "Liked Songs"), (f"{SP}/show/abc", "podcast"), (f"{SP}/user/me", "no playlist"),
])
def test_what_cant_be_one_says_why(url, says):
    assert says in why_not(clean_url(url))


def test_a_mix_that_is_in_the_file_already_still_runs():
    assert cant_read(f"{YT}/watch?v=abc&list=RDabc") == ""


def test_what_is_everything_somebody_has():
    for url in (CHANNEL, f"{CHANNEL}/videos", f"{YT}/channel/UCabc", f"{SC}/me", f"{SC}/me/likes", f"{SC}/me/tracks",
                f"{SP}/artist/abc"):
        assert is_everything(url), url
    for url in (f"{YT}/playlist?list=PLabc", f"{YT}/watch?v=abc", f"{SC}/me/sets/mine", f"{SC}/me/song",
                f"{SP}/album/abc", f"{AM}/album/x/123"):
        assert not is_everything(url), url


# Entries as yt-dlp gave them on 2026-12-26, shortened
TAB = {"_type": "playlist", "id": "UCabc", "title": "Some Label - Videos", "webpage_url": f"{CHANNEL}/videos",
       "entries": []}
SHORTS = {"_type": "url", "ie_key": "YoutubeTab", "id": "UCabc", "url": f"{CHANNEL}/shorts"}
VIDEO = {"_type": "url", "ie_key": "Youtube", "id": "vid", "title": "A Song", "url": f"{YT}/watch?v=vid"}
TRACK = {"_type": "url", "ie_key": "Soundcloud", "id": "1", "title": "A Song", "url": f"{SC}/me/song"}
SET = {"_type": "url", "id": "2", "title": "A Set", "url": f"{SC}/me/sets/mine"}


def test_a_playlist_among_the_songs():
    assert [is_list(e) for e in (TAB, SHORTS, SET)] == [True] * 3
    assert [is_list(e) for e in (VIDEO, TRACK, {"id": "3"})] == [False] * 3


def _page(entries, title="Some Label", **more):
    return {"_type": "playlist", "id": "UCabc", "title": title, "extractor": "x", "extractor_key": "X",
            "entries": entries, "playlist_count": len(entries), "channel": "Some Label", **more}


def _real(monkeypatch, engine, pages):
    """The engine's own reading, with pages: what yt-dlp says to each address."""
    asked = []

    class Ydl(FakeYdl):
        _playlist_infodict = staticmethod(ytdlp_engine.yt_dlp.YoutubeDL._playlist_infodict)

        def __init__(self, params):
            self.params = params

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, link, download):
            asked.append((link, self.params.get("playlist_items")))
            if isinstance(pages[link], Exception):
                raise pages[link]
            return pages[link]

    monkeypatch.setattr(ytdlp_engine.yt_dlp, "YoutubeDL", Ydl)
    return asked


def test_a_channel_is_its_videos_not_its_tabs(tmp_path, monkeypatch):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    videos = [{**VIDEO, "id": f"v{i}"} for i in range(PEEK_MOST)]
    pages = {CHANNEL: _page([TAB, SHORTS]), f"{CHANNEL}/videos": _page(videos, "Some Label - Videos")}
    asked = _real(monkeypatch, engine, pages)
    assert engine.peek(CHANNEL) == Peek("Some Label - Videos", PEEK_MOST, "Some Label", None, more=True)
    assert asked == [(f"{CHANNEL}/videos", f"1-{PEEK_MOST}")]
    pages[f"{CHANNEL}/videos"] = _page(videos[:3], "Some Label - Videos")
    assert engine.peek(CHANNEL) == Peek("Some Label - Videos", 3, "Some Label", None)


def test_an_artists_topic_channel_has_only_its_first_page(tmp_path, monkeypatch):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    no_tab = DownloadError("ERROR: [youtube:tab] UCabc: This channel does not have a videos tab")
    pages = {CHANNEL: _page([VIDEO]), f"{CHANNEL}/videos": no_tab}
    _real(monkeypatch, engine, pages)
    assert engine.peek(CHANNEL).songs == 1
    pages[f"{CHANNEL}/videos"] = DownloadError("ERROR: HTTP Error 429: Too Many Requests")
    with pytest.raises(DownloadError):
        engine.peek(CHANNEL)


def test_the_videos_of_a_channel():
    for home in (CHANNEL, f"{CHANNEL}/", f"{CHANNEL}/featured", f"{CHANNEL}?si=1"):
        assert videos_of(home) == f"{CHANNEL}/videos"
    assert videos_of(f"{YT}/channel/UCabc") == f"{YT}/channel/UCabc/videos"
    for url in (f"{CHANNEL}/shorts", f"{CHANNEL}/videos", f"{YT}/watch?v=abc", f"{YT}/playlist?list=PLabc", f"{SC}/me"):
        assert videos_of(url) == ""


def test_a_run_downloads_the_songs_of_a_page_and_not_its_playlists(tmp_path):
    # A set among somebody's likes was one "song", with everything in it downloaded into one file.
    fake = FakeYdl(tmp_path, {})
    engine, store = make_engine(tmp_path, fake)
    likes = f"{SC}/me/likes"
    engine._resolve = lambda pl: (_page([TRACK, SET, {**TRACK, "id": "3"}], "me (Likes)"), "me (Likes)")
    [result] = engine.run([likes])
    assert result.code == 0 and sorted(fake.calls) == ["1", "3"]
    assert store.open("soundcloud", likes).summary()["total"] == 2


def test_a_run_doesnt_ask_for_what_cant_be_read(tmp_path, caplog):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    del engine._resolve
    engine._extract = lambda *a: pytest.fail("asked")
    engine.logger = LOG
    with caplog.at_level(logging.INFO):
        [result] = engine.run([f"{SC}/me/sets"])
    assert result.code == 1 and "Open one of them, and paste its link" in caplog.text
    assert not store.summaries()


def test_check_says_it_before_anybody_is_asked(monkeypatch, tmp_path):
    asked = []

    class Engine:
        def __init__(self, *args):
            pass

        def peek(self, link):
            asked.append(link)
            if "empty" in link:
                return Peek("empty (Tracks)", None, "", None)
            return Peek("me (Likes)", PEEK_MOST, "", None, more=True)

    monkeypatch.setattr(link_check, "YtDlpEngine", Engine)
    found, _ = links.pasted("\n".join([f"{SC}/me/sets", f"{SP}/collection/tracks", f"{SP}/artist/abc", f"{SC}/me/likes",
                                       f"{SP}/playlist/abc"]))
    checks = link_check.check(found, tmp_path, _quiet_logger(), False)
    assert [(c["state"], c["all"]) for c in checks] == [
        ("unfit", False), ("unfit", False), ("later", True), ("found", True), ("later", False)]
    assert checks[3]["songs"] == PEEK_MOST and checks[3]["more"] and asked == [f"{SC}/me/likes"]
    assert "Liked Songs" in checks[1]["why"] and "hundreds" in checks[2]["why"]
    [c] = link_check.check(links.entries(f"{SC}/empty/tracks"), tmp_path, _quiet_logger(), False)
    assert c["state"] == "unfit" and "no songs" in c["why"]
