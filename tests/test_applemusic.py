"""Apple Music playlists: the list from the page, the songs from YouTube (#47)."""

import json
import logging
import threading
from urllib.error import HTTPError, URLError

import pytest

from src.coordinator import Coordinator
from src.dedupe import DoneIndex
from src.downloaders import applemusic, ytdlp_engine
from src.downloaders import page as web
from src.downloaders.applemusic import AppleMusicDownloader, read_playlist
from src.downloaders.page import PageError
from src.downloaders.ytdlp_engine import SONG_ARTISTS, YtDlpEngine
from src.finisher import Finisher
from src.match import Candidate, Scored
from src.models import CODE_FAILED, CODE_GONE, CODE_OK, CODE_PARTIAL
from src.ratelimit import AdaptiveRateLimiter
from src.settings import lane
from src.songfile import read_tag
from src.state import DONE, UNAVAILABLE, StateStore, playlist_key
from src.tui import DownloadProgress

LOG = logging.getLogger("t")
LINK = "https://music.apple.com/us/playlist/mix/pl.abc123"


def song(n, artists=("A",), **more):
    return {"title": f"Song {n}", "duration": 200_000 + n, "artistName": " & ".join(artists),
            "subtitleLinks": [{"title": a} for a in artists], "showExplicitBadge": False,
            "contentDescriptor": {"kind": "song", "identifiers": {"storeAdamID": str(n)}, "url": f"https://x/{n}"},
            **more}


def page(*discs, count=None, title="Mix", extra=""):
    sections = [
        {"itemKind": "containerDetailHeaderLockup", "items": [{
            "title": title, "trackCount": count if count is not None else sum(map(len, discs)),
            "subtitleLinks": [{"title": "Someone"}],
            "artwork": {"dictionary": {"url": "https://is1-ssl.mzstatic.com/a.jpg/{w}x{h}bb.{f}"}}}]},
        *({"itemKind": "trackLockup", "items": list(disc)} for disc in discs),
        {"itemKind": "squareLockup", "items": [{"title": "You might also like"}]}]
    data = {"data": [{"data": {"sections": sections}}]}
    return f'<script type="application/json" id="serialized-server-data">{json.dumps(data)}</script>{extra}'


@pytest.fixture
def shows(monkeypatch):
    """What music.apple.com answers, and the addresses it was asked for."""
    def set_to(answer):
        def fetch(url):
            asked.append(url)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(web, "fetch", fetch)
        return asked
    asked: list = []
    monkeypatch.setattr(ytdlp_engine, "save_cover", lambda *a: None)
    return set_to


def test_a_playlist_is_read_in_order_with_every_artist(shows):
    asked = shows(page([song(7, ("Drake", "Don Toliver"), showExplicitBadge=True)],
                       [song(3, artistName="B", subtitleLinks=None)]))
    info = read_playlist("https://music.apple.com/de/playlist/any-name/pl.u-Ab_1.x?ls=1")
    assert asked == ["https://music.apple.com/de/playlist/pl.u-Ab_1.x"]
    assert (info["title"], info["uploader"], info["playlist_count"]) == ("Mix", "Someone", 2)
    assert info["thumbnail"] == "https://is1-ssl.mzstatic.com/a.jpg/600x600bb.jpg"
    assert info["entries"] == [
        {"id": "7", "url": "https://x/7", "title": "Song 7", SONG_ARTISTS: ["Drake", "Don Toliver"],
         "duration": 200.007, "explicit": True, "thumbnail": None},
        {"id": "3", "url": "https://x/3", "title": "Song 3", SONG_ARTISTS: ["B"],
         "duration": 200.003, "explicit": False, "thumbnail": None}]


def test_a_link_to_one_song_is_that_song_alone(shows):
    shows(page([song(1), song(2)], title="Album"))
    info = read_playlist("https://music.apple.com/us/album/song-2/99?i=2")
    assert (info["title"], [e["id"] for e in info["entries"]], info["playlist_count"]) == ("Song 2", ["2"], 1)
    header = {"title": "Solo", "artists": "B", "artistLinks": [{"title": "B"}], "showExplicitBadge": True}
    data = {"data": [{"data": {"sections": [{"itemKind": "songDetailHeader", "items": [header]}]}}]}
    said = {"audio": {"duration": "PT1H4M34S"}}
    shows(f'<script id="serialized-server-data">{json.dumps(data)}</script>'
          f'<script type="application/ld+json">{json.dumps(said)}</script>')
    [entry] = read_playlist("https://music.apple.com/us/song/solo/5")["entries"]
    assert (entry["id"], entry["title"], entry[SONG_ARTISTS], entry["duration"], entry["explicit"]) == (
        "5", "Solo", ["B"], 3874, True)


@pytest.mark.parametrize("link, answer, why", [
    ("https://music.apple.com/library/playlist/p.abc", "", "only shared Apple Music playlists"),
    ("https://music.apple.com/us/artist/x/5", "", "only shared Apple Music playlists"),
    (LINK, page([]), "no songs"),
    (LINK, "<html>", "looks different"),
    (LINK, page([{"title": "x"}]), "looks different"),
    ("https://music.apple.com/us/album/x/9?i=5", page([song(1)]), "no songs"),
])
def test_what_cant_be_read_says_why(shows, link, answer, why):
    shows(answer)
    with pytest.raises(PageError, match=why):
        read_playlist(link)


def test_one_playlist_has_one_record_however_it_was_shared():
    def key(path):
        return playlist_key("applemusic", f"https://music.apple.com/{path}")
    assert key("us/playlist/mix/pl.abc") == key("de/playlist/new-name/pl.abc?l=en") == key("playlist/pl.abc/")
    assert len({key("us/album/x/1"), key("us/album/y/1?i=2"), key("us/album/z/1?i=3"), key("us/song/x/1")}) == 4


class Matcher:
    """YouTube, which has every song but `misses`."""

    def __init__(self, misses=(), error=None):
        self.misses, self.error, self.wanted = misses, error, []

    def find(self, want, exclude=None):
        self.wanted.append(want)
        if self.error:
            raise self.error
        found = Scored(Candidate("https://youtu.be/x", want.title, "Up Loader"), 0.9)
        return (None if want.title in self.misses else found), found

    def download(self, url, folder, stem):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{stem}.mp3"
        path.write_bytes(b"\xff\xfb\x90\x00" + b"\0" * 413)
        return path


def run(tmp_path, matcher, done_index=None):
    limiter = AdaptiveRateLimiter("youtube", rate=6000, min_rate=1, max_rate=6000, burst=100, cooldowns=(0.05,))
    profile = AppleMusicDownloader(tmp_path, LOG).profile(lane("applemusic"), limiter)
    profile.retry_waits = ()
    store = StateStore(tmp_path)
    engine = YtDlpEngine(profile, tmp_path, LOG, store, DownloadProgress(enabled=False), threading.Event(),
                         matcher=matcher, done_index=done_index)
    engine._stop.wait = lambda seconds: False       # type: ignore[method-assign]
    [result] = engine.run([LINK])
    return result.code, store.open("applemusic", LINK), engine


def files(root):
    return sorted(p.name for p in (root / "Mix").iterdir())


def test_every_song_comes_from_youtube_with_apples_names(tmp_path, shows):
    shows(page([song(1, ("Drake", "Don Toliver"), showExplicitBadge=True), song(2)]))
    matcher = Matcher()
    code, st, engine = run(tmp_path, matcher)
    assert code == CODE_OK and files(tmp_path) == ["(0001) Song 1.mp3", "(0002) Song 2.mp3"]
    want = next(w for w in matcher.wanted if w.title == "Song 1")
    assert (want.artists, want.duration, want.explicit, want.by_uploader) == (
        ["Drake", "Don Toliver"], 200.001, True, False)
    path = tmp_path / "Mix" / "(0001) Song 1.mp3"
    assert [read_tag(path, f) for f in ("TIT2", "TPE1", "TALB", "TPE2", "TRCK", "TSOT")] == [
        "Song 1", "Drake, Don Toliver", "Mix", "Someone", "1", "(0001) Song 1"]
    assert all(t["status"] == DONE and t["match"] for t in st.ordered()) and not engine._failures
    again = Matcher()
    assert run(tmp_path, again)[0] == CODE_OK and not again.wanted


def test_a_song_keeps_apples_cover_on_record(tmp_path, shows):
    art = {"artwork": {"dictionary": {"url": "https://is1-ssl.mzstatic.com/one.jpg/{w}x{h}bb.{f}"}}}
    shows(page([song(1, **art), song(2)]))
    _, st, _ = run(tmp_path, Matcher())
    # The playlist's picture is nobody's cover. An album's is every song's: the page gives those none
    assert [t.get("cover_url") for t in st.ordered()] == ["https://is1-ssl.mzstatic.com/one.jpg/600x600bb.jpg", None]
    album = read_playlist("https://music.apple.com/us/album/x/99")
    assert album["entries"][1]["thumbnail"] == "https://is1-ssl.mzstatic.com/a.jpg/600x600bb.jpg"


def test_a_song_youtube_doesnt_have_says_so_and_one_it_didnt_answer_for_stays_to_do(tmp_path, shows):
    shows(page([song(1), song(2)]))
    code, st, _ = run(tmp_path, Matcher(misses=("Song 2",)))
    assert code == CODE_OK and st.track("2")["status"] == UNAVAILABLE       # like every other service's
    assert st.track("2")["error"].startswith("No sure match on YouTube (closest: ")
    # A week later it is searched for again, not only asked for
    st.data["tracks"]["2"]["updated_at"] = 1.0
    st.save()
    code, st, _ = run(tmp_path, Matcher())
    assert st.track("2")["status"] == DONE
    shows(page([song(1), song(2), song(3)]))
    code, st, _ = run(tmp_path, Matcher(error=OSError("no internet")))
    assert code == CODE_PARTIAL and st.track("3")["status"] == "failed"
    assert st.track("3")["error"].startswith("The YouTube match failed (no internet")


def test_a_page_that_leaves_songs_out_takes_none_away(tmp_path, shows, caplog):
    shows(page([song(n) for n in (1, 2, 3)]))
    run(tmp_path, Matcher())
    shows(page([song(9), song(1)], count=4))
    code, st, _ = run(tmp_path, Matcher())
    assert "2 more song(s) than its page shows" in caplog.text
    assert [t["key"] for t in st.ordered()] == ["9", "1", "2", "3"] and len(files(tmp_path)) == 4
    # A page that shows them all does say what left
    shows(page([song(9), song(1)]))
    _, st, _ = run(tmp_path, Matcher())
    assert files(tmp_path) == ["(0001) Song 9.mp3", "(0002) Song 1.mp3"]
    assert len(list((tmp_path / "_removed" / "Mix").iterdir())) == 2


def test_a_playlist_that_is_gone_keeps_its_files(tmp_path, shows):
    gone = HTTPError(LINK, 404, "Not Found", {}, None)      # type: ignore[arg-type]
    shows(gone)
    assert run(tmp_path, Matcher())[0] == CODE_FAILED       # never seen: a wrong link as likely
    shows(page([song(1)]))
    run(tmp_path, Matcher())
    shows(gone)
    code, st, _ = run(tmp_path, Matcher())
    assert code == CODE_GONE and st.gone_at and files(tmp_path) == ["(0001) Song 1.mp3"]


@pytest.mark.parametrize("error", [URLError("no internet"), PageError("looks different from before")])
def test_a_page_that_fails_changes_nothing(tmp_path, shows, error):
    shows(page([song(1)]))
    run(tmp_path, Matcher())
    shows(error)
    code, st, _ = run(tmp_path, Matcher())
    assert code == CODE_FAILED and not st.gone_at and st.track("1")["status"] == DONE and files(tmp_path)


def test_a_song_spotify_already_has_is_copied(tmp_path, shows):
    store = StateStore(tmp_path)
    st = store.open("spotify", "https://open.spotify.com/playlist/x")
    st.update_meta(name="S", folder="S")
    st.sync_tracks([{"key": "s1", "id": "s1", "index": 1, "title": "Song 1", "artists": ["Mara Ellis"],
                     "duration_ms": 200_000}])
    path = tmp_path / "S" / "1.mp3"
    path.parent.mkdir()
    path.write_bytes(b"\xff\xfb\x90\x00" + b"\0" * 413)
    st.mark("s1", DONE, file=path)
    st.save()
    shows(page([song(1, ("Mara Ellis",)), song(2)]))
    matcher = Matcher()
    code, st, _ = run(tmp_path, matcher, DoneIndex(StateStore(tmp_path)))
    assert code == CODE_OK and [w.title for w in matcher.wanted] == ["Song 2"]
    assert st.track("1")["spotify_id"] == "s1"


def test_its_lane_waits_when_youtube_does(tmp_path):
    coord = Coordinator(tmp_path, LOG, progress=DownloadProgress(enabled=False))
    coord.finisher = Finisher(LOG, coord.cancel, level=False, workers=1)
    engine = coord._engine_lane("applemusic", 1)
    assert engine.p.limiter is coord._limiter("youtube") and engine.p.read_playlist is applemusic.read_playlist
    assert engine.p.workers == 3
    coord.finisher.close()
