"""The library as a CSV (#296) — offline."""

import csv
import io

import pytest
from fastapi.testclient import TestClient

import web_app
from src.spreadsheet import COLUMNS, as_csv
from src.state import DONE, FAILED, IGNORED, UNAVAILABLE, StateStore


def record(root, provider, link, name, *tracks):
    """A playlist; a track is (status, what its record has)."""
    st = StateStore(root).open(provider, link)
    st.update_meta(name=name, folder=name, url=link)
    st.sync_tracks([{"key": str(i), "index": i, "id": f"id{i}", "title": f"Song {i}", "artists": ["A"], **more}
                    for i, (_, more) in enumerate(tracks, 1)])
    for i, (status, _) in enumerate(tracks, 1):
        if status:
            st.mark(str(i), status)
    st.save()


def rows(root):
    data = as_csv(StateStore(root))
    assert data.startswith(b"\xef\xbb\xbf")          # what makes Excel read it as UTF-8
    head, *rest = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    assert tuple(head) == COLUMNS
    return rest


def test_every_song_with_its_status_and_link(tmp_path):
    record(tmp_path, "youtube", "https://www.youtube.com/playlist?list=PLb", "b side",
           (DONE, {"title": "Rosalía - Despechá (Official Video)"}), (FAILED, {}), (None, {}))
    record(tmp_path, "spotify", "https://open.spotify.com/playlist/a", "Añejo", (
        IGNORED, {"title": "Hawái", "artists": ["Maluma", "The Weeknd"], "url": "https://open.spotify.com/track/x"}))
    record(tmp_path, "soundcloud", "https://soundcloud.com/a/sets/c", "C", (UNAVAILABLE, {"id": "123"}))
    assert rows(tmp_path) == [
        ["Añejo", "1", "Hawái", "Maluma, The Weeknd", "Spotify", "Ignored", "https://open.spotify.com/track/x"],
        ["b side", "1", "Despechá", "Rosalía", "YouTube", "Downloaded", "https://www.youtube.com/watch?v=id1"],
        ["b side", "2", "Song 2", "A", "YouTube", "Failed", "https://www.youtube.com/watch?v=id2"],
        ["b side", "3", "Song 3", "A", "YouTube", "To do", "https://www.youtube.com/watch?v=id3"],
        ["C", "1", "Song 1", "A", "SoundCloud", "Unavailable",
         "https://w.soundcloud.com/player/?url=https%3A//api.soundcloud.com/tracks/123"]]


@pytest.mark.parametrize("title", ["=HYPERLINK(\"http://x\",\"y\")", "+1", "-1", "@SUM(A1)"])
def test_a_name_never_runs_as_a_formula(tmp_path, title):
    record(tmp_path, "spotify", "https://open.spotify.com/playlist/a", title,
           (DONE, {"title": title, "artists": [title]}))
    [[playlist, _, song, artist, *_]] = rows(tmp_path)
    assert playlist == song == artist == "'" + title


def test_commas_quotes_and_lines_stay_in_their_cell(tmp_path):
    odd = 'Say "Hi",\nWorld'
    record(tmp_path, "spotify", "https://open.spotify.com/playlist/a", "P", (DONE, {"title": odd}))
    assert rows(tmp_path)[0][2] == odd


def test_the_page_gives_it_as_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    r = TestClient(web_app.app, base_url="http://localhost").get("/api/library.csv")
    assert r.status_code == 200 and r.headers["content-type"] == "text/csv; charset=utf-8"
    assert r.headers["content-disposition"].startswith('attachment; filename="multi-mp3-library-2')
    assert r.content.decode("utf-8-sig").strip() == ",".join(COLUMNS)
