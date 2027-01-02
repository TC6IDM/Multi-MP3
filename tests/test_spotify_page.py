"""Spotify playlists when spotdl doesn't work: Spotify's page and YouTube (#48)."""

import json
import logging

import pytest

from src.coordinator import Coordinator
from src.downloaders import page as web
from src.downloaders import spotify, spotify_lane, spotify_page
from src.downloaders.base import GONE
from src.downloaders.page import PageError
from src.downloaders.spotify_page import songs_from
from src.finisher import Finisher
from src.lanes import with_known
from src.match import Candidate, Scored
from src.models import CODE_CANCELLED, CODE_FAILED, CODE_GONE, CODE_OK, CODE_PARTIAL
from src.songfile import read_tag
from src.state import DONE, FAILED
from src.tui import DownloadProgress

LOG = logging.getLogger("t")
LINK = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=x"
NBSP = chr(0xA0)


def page(entity=None, **props):
    data = {"props": {"pageProps": {**({"state": {"data": {"entity": entity}}} if entity else {}), **props}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def entry(n, **more):
    return {"uri": f"spotify:track:id{n}", "title": f"Song {n}", "subtitle": "A", "duration": 200_000,
            "isExplicit": False, "entityType": "track", **more}


def listing(*ns, name="PL"):
    return songs_from(page({"name": name, "trackList": [entry(n) for n in ns]}), "playlist")


def test_the_pages_songs_read_like_spotdls():
    songs = songs_from(page({
        "name": "Mix", "visualIdentity": {"image": [{"url": "https://i.scdn.co/x"}]},
        "trackList": [entry(1, subtitle=f"Gwen Stefani,{NBSP}Akon", isExplicit=True),
                      entry(2, entityType="episode"),
                      entry(3, subtitle="Earth, Wind & Fire", title=f"Let's{NBSP}Groove")]}), "playlist")
    assert [(s["name"], s["artists"], s["list_position"]) for s in songs] == [
        ("Song 1", ["Gwen Stefani", "Akon"], 1), ("Let's Groove", ["Earth, Wind & Fire"], 3)]
    assert songs[0] == {
        "name": "Song 1", "artists": ["Gwen Stefani", "Akon"], "song_id": "id1", "duration": 200.0,
        "url": "https://open.spotify.com/track/id1", "explicit": True, "list_name": "Mix", "list_position": 1,
        "track_number": 1, "cover_url": "https://i.scdn.co/x"}
    [one] = songs_from(page({"uri": "spotify:track:id9", "title": "Solo", "name": "Solo", "duration": 1000,
                             "artists": [{"name": "B"}, {"name": "C"}]}), "track")
    assert (one["name"], one["artists"], one["song_id"]) == ("Solo", ["B", "C"], "id9")


@pytest.mark.parametrize("html, why", [
    (page(status=404), "private, gone"),
    (page({"name": "PL", "trackList": []}), "no songs"),
    (page({"name": "PL"}), "looks different"),
    (page({"name": "PL", "trackList": [{"title": "x"}]}), "looks different"),
    ("<html>", "looks different"),
    ('<script id="__NEXT_DATA__">{oops</script>', "looks different"),
])
def test_a_page_without_the_songs_says_why(html, why):
    with pytest.raises(PageError, match=why):
        songs_from(html, "playlist")


def test_only_spotifys_own_page_is_asked(monkeypatch):
    asked = []

    def answer(request, timeout):
        asked.append(request.full_url)
        raise OSError("offline")
    monkeypatch.setattr(web, "urlopen", answer)
    for link in (LINK, "https://open.spotify.com/intl-de/album/4LH4d3cOWNNsVw41Gqt2kv"):
        with pytest.raises(OSError):
            spotify_page.read_songs(link)
    with pytest.raises(PageError):
        spotify_page.read_songs("https://open.spotify.com/playlist/../../x")
    assert asked == ["https://open.spotify.com/embed/playlist/37i9dQZF1DXcBWIGoYBM5M",
                     "https://open.spotify.com/embed/album/4LH4d3cOWNNsVw41Gqt2kv"]


def _tracks(*places, **more):
    return [{"key": f"id{n}", "index": i, "num": i, "file_index": i, "disc": 1, **more} for n, i in places]


def test_songs_the_page_doesnt_show_stay_where_they_are():
    page_has = _tracks((3, 1), (1, 2))
    known = _tracks((1, 1), (2, 2), (101, 101), (103, 103))
    merged = with_known(page_has, known, numbered=True)
    assert [(t["key"], t["index"], t["file_index"]) for t in merged] == [
        ("id3", 1, 1), ("id1", 2, 2), ("id2", 3, 3), ("id101", 101, 101), ("id103", 103, 103)]
    # An album's numbers are the record's: the page can leave out a song that isn't sold here
    [t] = with_known(_tracks((1, 1)), _tracks((1, 4), disc=2), numbered=False)
    assert (t["index"], t["file_index"], t["disc"]) == (1, 4, 2)


class Fakes:
    """spotdl that ends with this code before listing anything, Spotify's page and YouTube."""

    def __init__(self, tmp_path, monkeypatch, code=1, shown=(1, 2, 3), misses=(), refuses=()):
        self.root, self.code, self.shown, self.misses, self.refuses = tmp_path, code, shown, misses, refuses
        self.searched, self.read, self.tries = [], 0, 0
        monkeypatch.setattr(spotify_page, "read_songs", self.songs)
        monkeypatch.setattr(spotify_lane, "spotdl_command", lambda: "spotdl")
        monkeypatch.setattr(spotify_lane, "AGAIN_AFTER", 0)

    def spotdl(self, link, on_progress=None, on_songs=None):
        self.tries += 1
        return self.code, self.root / "none.txt"

    def songs(self, link):
        self.read += 1
        if isinstance(self.shown, Exception):
            raise self.shown
        return listing(*self.shown)

    def search(self, title, artists, playlist_dir, position, padding, **kwargs):
        self.searched.append(title)
        n = int(title.split()[-1])
        if n in self.refuses:
            raise spotify.SearchError("the YouTube search failed (bot check)")
        if n in self.misses:
            return None, "nothing for it on YouTube"
        folder = self.root / playlist_dir
        folder.mkdir(exist_ok=True)
        (folder / f"{position:0{padding}d} {title} - A.mp3").write_bytes(b"from youtube")
        return Scored(Candidate("https://youtu.be/x", title, "A"), 0.9), ""

    def run(self, prepare=None, links=(LINK,)):
        coord = Coordinator(self.root, LOG, progress=DownloadProgress(enabled=False))
        coord.finisher = Finisher(LOG, coord.cancel, level=False, workers=1)
        lane = coord._spotify_lane()
        lane.downloader.download = self.spotdl                  # type: ignore[method-assign]
        lane.downloader.search_and_download = self.search       # type: ignore[method-assign]
        if prepare:
            prepare(coord, lane)
        results = lane.run(list(links))
        coord.finisher.close()
        return results[0].code, coord.store.open("spotify", LINK), lane


def names(root, folder="PL"):
    return sorted(p.name for p in (root / folder).iterdir())


def test_a_playlist_arrives_without_spotdl(tmp_path, monkeypatch, caplog):
    fakes = Fakes(tmp_path, monkeypatch)
    code, st, lane = fakes.run()
    assert code == CODE_OK and fakes.searched == ["Song 1", "Song 2", "Song 3"]
    assert names(tmp_path) == ["(0001) Song 1.mp3", "(0002) Song 2.mp3", "(0003) Song 3.mp3"]
    assert all(t["status"] == DONE and t["match"]["url"] == "https://youtu.be/x" for t in st.ordered())
    path = tmp_path / "PL" / "(0001) Song 1.mp3"
    assert (read_tag(path, "TIT2"), read_tag(path, "TPE1")) == ("Song 1", "A")
    [advice] = lane.advice
    assert "1 Spotify playlist(s)" in advice and "docs/troubleshooting.md" in advice and advice in caplog.text
    fakes.run()
    assert len(fakes.searched) == 3         # it has them all: nothing is searched for twice


def test_the_pages_picture_is_only_an_albums_songs_own(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch)
    picture = {"visualIdentity": {"image": [{"url": "https://i.scdn.co/image/x"}]}}

    def read(kind):
        entity = {"name": kind, **picture, "trackList": [entry(1)]}
        monkeypatch.setattr(spotify_page, "read_songs", lambda link: songs_from(page(entity), kind))
        link = f"https://open.spotify.com/{kind}/37i9dQZF1DXcBWIGoYBM5M"
        seen = []

        def look(coord, lane):
            monkeypatch.setattr(spotify_lane, "save_cover", lambda *a: seen.append(coord.store.open("spotify", link)))
        fakes.run(look, [link])
        return seen[0].ordered()[0].get("cover_url")
    assert read("playlist") is None and read("artist") is None      # the list's, or the singer's portrait
    assert read("album") == "https://i.scdn.co/image/x"


def test_spotdl_gets_a_second_try_after_a_dropped_connection(tmp_path, monkeypatch, caplog):
    fakes = Fakes(tmp_path, monkeypatch)

    def drops_once(coord, lane):
        def download(link, on_progress=None, on_songs=None):
            fakes.tries += 1
            if fakes.tries == 1:
                return 1, tmp_path / "none.txt"
            on_songs(listing(1, 2))
            for n in (1, 2):
                (tmp_path / "PL").mkdir(exist_ok=True)
                (tmp_path / "PL" / f"{n:03d} Song {n} - A.mp3").write_bytes(b"from spotdl")
            return 0, tmp_path / "none.txt"
        lane.downloader.download = download
    code, st, lane = fakes.run(drops_once)
    assert code == CODE_OK and fakes.tries == 2 and not fakes.read and not lane.advice
    assert all(t["status"] == DONE and "match" not in t for t in st.ordered()) and "once more" in caplog.text


def test_a_spotdl_that_is_broken_isnt_tried_twice_for_every_playlist(tmp_path, monkeypatch):
    monkeypatch.setenv("SPOTIFY_WORKERS", "1")
    fakes = Fakes(tmp_path, monkeypatch)
    fakes.run(links=[LINK, LINK.replace("37i9", "38i9"), LINK.replace("37i9", "39i9")])
    assert fakes.tries == 4 and fakes.read == 3
    fakes.tries = 0
    monkeypatch.setattr(spotify_lane, "AGAIN_WITHIN", 0)        # it hung, and was stopped
    fakes.run()
    monkeypatch.setattr(spotify_lane, "spotdl_command", lambda: None)
    fakes.run()
    assert fakes.tries == 2


def test_songs_that_arent_found_say_why_and_are_tried_again(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch, misses=(2,))
    code, st, _ = fakes.run()
    assert code == CODE_PARTIAL
    assert st.track("id2")["status"] == FAILED
    assert st.track("id2")["error"] == "spotdl isn't working, and a search found nothing for it on YouTube"
    fakes.misses = ()
    assert fakes.run()[0] == CODE_OK and fakes.searched[3:] == ["Song 2"]


def test_it_stops_when_youtube_stops_answering(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch, shown=range(1, 9), refuses=range(2, 9))
    _, st, _ = fakes.run()
    assert len(fakes.searched) == 4
    assert "bot check" in st.track("id4")["error"] and "stopped answering" in st.track("id8")["error"]


def test_nothing_leaves_a_playlist_because_the_page_doesnt_show_it(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch, shown=(1, 2, 3, 4))
    fakes.run()
    fakes.shown = (5, 1, 2)
    code, st, _ = fakes.run()
    assert code == CODE_OK and [t["key"] for t in st.ordered()] == ["id5", "id1", "id2", "id3", "id4"]
    assert names(tmp_path) == [f"(000{i}) Song {n}.mp3" for i, n in enumerate((5, 1, 2, 3, 4), 1)]
    assert not (tmp_path / "_removed").exists()


def test_a_reset_song_keeps_its_old_copy_until_the_new_one_is_there(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch, shown=(1, 2))
    fakes.run()
    (tmp_path / "PL" / "(0001) Song 1.mp3").write_bytes(b"the only copy")
    fakes.misses = (1,)
    fakes.run(lambda coord, lane: coord.store.reset())
    assert (tmp_path / "PL" / "(0001) Song 1.mp3").read_bytes().startswith((b"the only copy", b"ID3"))
    assert names(tmp_path) == ["(0001) Song 1.mp3", "(0002) Song 2.mp3"]


def test_a_known_playlist_keeps_its_folder_whatever_the_page_calls_it(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch, shown=(1,))
    fakes.run()
    monkeypatch.setattr(spotify_page, "read_songs", lambda link: listing(1, 2, name="Another name"))
    _, st, _ = fakes.run()
    assert st.folder == "PL" and len(names(tmp_path)) == 2


@pytest.mark.parametrize("ends, code", [
    (0, CODE_OK), (GONE, CODE_FAILED), (130, CODE_FAILED)])
def test_it_only_steps_in_when_spotdl_broke(tmp_path, monkeypatch, ends, code):
    fakes = Fakes(tmp_path, monkeypatch, code=ends)
    assert fakes.run()[0] == code and not fakes.read


def test_a_playlist_that_is_gone_isnt_searched_for(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch)
    fakes.run()
    fakes.code, fakes.read = GONE, 0
    assert fakes.run()[0] == CODE_GONE and not fakes.read


def test_spotdl_without_a_record_may_have_fetched_songs(tmp_path, monkeypatch):
    monkeypatch.setattr(spotify, "spotdl_python", lambda: None)
    monkeypatch.setattr(spotify, "spotdl_command", lambda: "spotdl")
    fakes = Fakes(tmp_path, monkeypatch)
    assert fakes.run()[0] == CODE_FAILED and not fakes.read


@pytest.mark.parametrize("why", [PageError("private"), OSError("offline")])
def test_a_page_that_doesnt_help_leaves_everything_as_it_was(tmp_path, monkeypatch, caplog, why):
    fakes = Fakes(tmp_path, monkeypatch, shown=(1,))
    fakes.run()
    fakes.shown = why
    code, st, lane = fakes.run()
    assert code == CODE_FAILED and st.track("id1")["status"] == DONE and names(tmp_path) == ["(0001) Song 1.mp3"]
    assert f"that didn't work either: {why}" in caplog.text and not lane.advice


def test_stop_leaves_the_rest_to_do(tmp_path, monkeypatch):
    fakes = Fakes(tmp_path, monkeypatch)

    def stop_after_one(coord, lane):
        def search(**kwargs):
            coord.cancel.set()
            return fakes.search(**kwargs)
        lane.downloader.search_and_download = search
    code, st, _ = fakes.run(stop_after_one)
    assert code == CODE_CANCELLED and fakes.searched == ["Song 1"]
    assert [t["status"] for t in st.ordered()] == ["done", "pending", "pending"]


def test_a_long_playlist_says_that_there_may_be_more(tmp_path, monkeypatch, caplog):
    Fakes(tmp_path, monkeypatch, shown=range(1, 101), refuses=range(1, 101)).run()
    assert "shows only the first 100 songs" in caplog.text
