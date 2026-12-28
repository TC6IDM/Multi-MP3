"""Spotify's Liked Songs from a file (#314) — offline, with made-up files."""

import io
import json
import logging
import zipfile

import pytest
from fastapi.testclient import TestClient

import web_app
from src import liked, link_check, links
from src.coordinator import Coordinator
from src.downloaders import spotify_lane, spotify_page
from src.finisher import Finisher
from src.layout import liked_file
from src.match import Candidate, Scored
from src.models import CODE_FAILED, CODE_OK
from src.preview import Preview
from src.state import DONE
from src.tui import DownloadProgress

LOG = logging.getLogger("t")


def sid(n):
    return f"{n:022d}"


def account(*ns, **more):
    """What Spotify sends: the songs, and much else about the person."""
    tracks = [{"artist": f"Artist {n}", "album": "Al", "track": f"Song {n}", "uri": f"spotify:track:{sid(n)}"}
              for n in ns]
    banned = [{"track": "Secret", "uri": "x"}]
    return json.dumps({"tracks": tracks, "albums": [], "bannedTracks": banned, **more}).encode()


def zipped(name, data):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("Spotify Account Data/Userdata.json", '{"email": "secret@example.com"}')
        z.writestr(name, data)
    return out.getvalue()


def exportify(*rows):
    """The newer version's file; a row is (number, day it was liked)."""
    lines = ["Track URI,ISRC,Track Name,Album Name,Artist Name(s),Release Date,Duration (ms),Added At"]
    lines += [f'spotify:track:{sid(n)},QZ{n},"Song {n}","Al","Artist {n};Guest, The",2020,200500,'
              f'2024-01-{day:02d}T00:00:00Z' for n, day in rows]
    return "\n".join(lines).encode()


def kept(root):
    return [s["name"] for s in liked.songs(root)]


def bring(root, data, **how):
    return liked.bring_in(root, data, **{"save": True, "drop": False, **how})


@pytest.mark.parametrize("data", [account(1, 2), zipped("Spotify Account Data/YourLibrary.json", account(1, 2))])
def test_spotifys_own_file_and_only_its_songs(tmp_path, data):
    assert bring(tmp_path, data) == {"url": liked.URL, "name": "Liked Songs", "songs": 2, "new": 2, "known": 0,
                                     "gone": 0, "gone_names": [], "unread": 0, "local": 0}
    assert liked.songs(tmp_path) == [
        {"id": sid(n), "name": f"Song {n}", "artists": [f"Artist {n}"], "seconds": None, "added": ""} for n in (1, 2)]
    [only] = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert only == liked_file(tmp_path) and "ecret" not in only.read_text(encoding="utf-8")


def test_a_look_writes_nothing(tmp_path):
    assert bring(tmp_path, account(1), save=False)["new"] == 1
    assert not list(tmp_path.iterdir())


def test_exportifys_file_starts_with_the_oldest(tmp_path):
    bring(tmp_path, exportify((3, 9), (1, 5), (2, 2)))
    assert kept(tmp_path) == ["Song 2", "Song 1", "Song 3"]
    assert liked.songs(tmp_path)[0] == {"id": sid(2), "name": "Song 2", "artists": ["Artist 2", "Guest, The"],
                                        "seconds": 200.5, "added": "2024-01-02T00:00:00Z"}


def test_exportifys_older_version():
    [song] = liked.read(b'"Track URI","Track Name","Artist Name(s)","Track Duration (ms)","ISRC"\n"spotify:track:'
                        + sid(1).encode() + rb'","Say ""Hi""","Tyler\, The Creator, Kali Uchis","61000",""').songs
    assert (song["name"], song["artists"], song["seconds"]) == ('Say "Hi"', ["Tyler, The Creator", "Kali Uchis"], 61.0)


def test_links_do_as_well_as_uris_and_a_song_counts_once():
    found = liked.read(("﻿title,artist,link\n" + "\n".join(
        [f"One,A,https://open.spotify.com/track/{sid(1)}?si=x"] * 2)).encode())
    assert [s["name"] for s in found.songs] == ["One"]


@pytest.mark.parametrize("data, why", [
    (account(1, 2)[:-30], "only half there"),
    (exportify((1, 1), (2, 2))[:-40], "only half there"),       # in the middle of a line
    (exportify((1, 1), (2, 2))[:-75], "only half there"),       # in the middle of a name
    (zipped("YourLibrary.json", account(1))[:200], "only half there"),
    (zipped("StreamingHistory_music_0.json", b"[]"), "Account data"),
    (b'{"playlists": []}', "YourLibrary.json"),
    (b"[" * 100_000, "only half there"),
    (account(), "no Spotify songs"),
    (b"", "no Spotify songs"),
    (b"\xff\xfe\x00", "isn’t a file with songs"),
    (b"Track Name,Artist\nOne,A\n", "Spotify link"),
    (f"Titel-URI,Titelname\nspotify:track:{sid(1)},Eins\n".encode(), "English"),
])
def test_another_file_says_what_is_wrong_and_changes_nothing(tmp_path, data, why):
    bring(tmp_path, account(1, 2, 3))
    with pytest.raises(liked.FileError, match=why):
        bring(tmp_path, data, drop=True)
    assert kept(tmp_path) == ["Song 1", "Song 2", "Song 3"]


def test_a_huge_list_in_a_small_zip_is_refused(monkeypatch):
    monkeypatch.setattr(liked, "MOST_BYTES", 1000)
    with pytest.raises(liked.FileError, match="too much"):
        liked.read(zipped("YourLibrary.json", b" " * 5000))


def test_a_newer_file_adds_at_the_end(tmp_path):
    bring(tmp_path, account(1, 2, 3))
    seen = bring(tmp_path, account(4, 3, 1))        # Spotify's order means nothing
    assert (seen["new"], seen["gone"], seen["gone_names"]) == (1, 1, ["Song 2"])
    assert kept(tmp_path) == ["Song 1", "Song 2", "Song 3", "Song 4"]


def test_songs_only_leave_when_the_person_says_so(tmp_path):
    bring(tmp_path, account(1, 2, 3))
    bring(tmp_path, account(3, 1), drop=True)
    assert kept(tmp_path) == ["Song 1", "Song 3"]


def test_a_file_with_lines_it_cant_read_takes_nothing_out(tmp_path):
    bring(tmp_path, account(1, 2))
    odd = json.loads(account(1))["tracks"] + [{"track": "?"}, {"uri": "spotify:local:a:b:c:1", "track": "Mine"}, None]
    seen = bring(tmp_path, account(tracks=odd), drop=True)
    assert (seen["unread"], seen["local"], seen["gone"]) == (2, 1, 1)
    assert kept(tmp_path) == ["Song 1", "Song 2"]


def test_what_one_file_knows_survives_the_other(tmp_path):
    bring(tmp_path, exportify((2, 2), (1, 1)))
    bring(tmp_path, account(2, 1, 3))
    assert kept(tmp_path) == ["Song 1", "Song 2", "Song 3"]
    assert liked.songs(tmp_path)[0]["seconds"] == 200.5


# ── The web page ─────────────────────────────────────────────────────


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    with TestClient(web_app.app, base_url="http://localhost") as c:
        yield c


def test_the_page_looks_first_and_then_saves(client, tmp_path):
    assert client.post("/api/liked", content=account(1, 2)).json()["new"] == 2 and not kept(tmp_path)
    assert client.post("/api/liked?save=true", content=account(1, 2)).status_code == 200
    assert client.post("/api/liked?save=true&drop=true", content=account(2)).json()["gone"] == 1
    assert kept(tmp_path) == ["Song 2"]
    r = client.post("/api/liked", content=b"{}")
    assert r.status_code == 422 and "YourLibrary.json" in r.json()["detail"]


def test_a_long_list_fits_and_an_endless_one_doesnt(client, monkeypatch):
    assert client.post("/api/liked", content=account(*range(12_000))).json()["songs"] == 12_000     # 1.3 MB
    r = client.post("/api/liked", content=b"x" * (liked.MOST_BYTES + 1))
    assert r.status_code == 413 and "30 MB" in r.json()["detail"]


def test_the_link_is_unfit_until_there_is_a_file(tmp_path):
    found, _ = links.pasted(liked.URL)
    [before] = link_check.check(found, tmp_path, LOG, False)
    assert before["state"] == "unfit" and "from a file" in before["why"]
    bring(tmp_path, account(1, 2))
    [after] = link_check.check(found, tmp_path, LOG, False)
    assert (after["state"], after["name"], after["songs"]) == ("found", "Liked Songs", 2)


# ── A run ────────────────────────────────────────────────────────────


class Spotdl:
    """spotdl, which lists the songs in the file it is given and downloads what it is told to."""

    def __init__(self, tmp_path, monkeypatch, works=True):
        self.root, self.works, self.asked, self.searched = tmp_path, works, [], []
        monkeypatch.setattr(spotify_lane, "spotdl_command", lambda: "spotdl")
        monkeypatch.setattr(spotify_lane, "AGAIN_AFTER", 0)
        monkeypatch.setattr(spotify_page, "read_songs", lambda link: pytest.fail("there is no such page"))

    def download(self, link, on_progress=None, on_songs=None, query=None):
        if not self.works:
            return 1, self.root / "none.txt"
        songs = json.loads(query.read_text(encoding="utf-8"))
        assert query.suffix == ".spotdl" and songs[0]["artists"] is None and "genres" in songs[0]
        answer = on_songs([{**s, "folder": ""} for s in songs])
        for i, s in enumerate(songs):
            if not answer.get("abort") and i not in answer["skip"]:
                self.asked.append(s["name"])
                (self.root / "Liked Songs").mkdir(exist_ok=True)
                (self.root / "Liked Songs" / f"{s['list_position']} {s['name']} - Somebody.mp3").write_bytes(b"spotdl")
        return 0, self.root / "none.txt"

    def search(self, title, artists, playlist_dir, position, padding, **kwargs):
        self.searched.append((title, artists))
        (self.root / playlist_dir).mkdir(exist_ok=True)
        (self.root / playlist_dir / f"{position:0{padding}d} {title} - A.mp3").write_bytes(b"youtube")
        return Scored(Candidate("https://youtu.be/x", title, "A"), 0.9), ""

    def run(self):
        coord = Coordinator(self.root, LOG, progress=DownloadProgress(enabled=False))
        coord.finisher = Finisher(LOG, coord.cancel, level=False, workers=1)
        lane = coord._spotify_lane()
        lane.downloader.download = self.download                # type: ignore[method-assign]
        lane.downloader.search_and_download = self.search       # type: ignore[method-assign]
        [result] = lane.run([liked.URL])
        coord.finisher.close()
        return result, coord.store.open("spotify", liked.URL)


def names(root, folder="Liked Songs"):
    return sorted(p.name for p in (root / folder).glob("*.mp3"))


def test_it_is_a_playlist_like_the_others(tmp_path, monkeypatch):
    spotdl = Spotdl(tmp_path, monkeypatch)
    bring(tmp_path, account(1, 2))
    result, st = spotdl.run()
    assert result.code == CODE_OK and st.summary()["name"] == "Liked Songs"
    assert names(tmp_path) == ["(0001) Song 1.mp3", "(0002) Song 2.mp3"]
    assert [(t["status"], t["artists"]) for t in st.ordered()] == [(DONE, ["Artist 1"]), (DONE, ["Artist 2"])]
    # A newer file: one song more, and one that was taken out
    bring(tmp_path, account(3, 2), drop=True)
    spotdl.asked.clear()
    result, st = spotdl.run()
    assert result.code == CODE_OK and spotdl.asked == ["Song 3"]
    assert names(tmp_path) == ["(0001) Song 2.mp3", "(0002) Song 3.mp3"]
    assert names(tmp_path / "_removed") == ["(0001) Song 1.mp3"]


def test_without_spotdl_its_songs_are_searched_for(tmp_path, monkeypatch, caplog):
    spotdl = Spotdl(tmp_path, monkeypatch, works=False)
    bring(tmp_path, account(1, 2))
    result, _ = spotdl.run()
    assert result.code == CODE_OK and spotdl.searched == [("Song 1", ["Artist 1"]), ("Song 2", ["Artist 2"])]
    bring(tmp_path, account(2), drop=True)
    spotdl.run()
    assert names(tmp_path) == ["(0001) Song 2.mp3"]         # our list is all of it, unlike Spotify's page


def test_the_link_without_a_file_fails_at_once(tmp_path, monkeypatch, caplog):
    spotdl = Spotdl(tmp_path, monkeypatch)
    monkeypatch.setattr(spotdl, "download", lambda *a, **k: pytest.fail("nothing to ask it"))
    result, _ = spotdl.run()
    assert result.code == CODE_FAILED and "from a file" in caplog.text


def test_a_preview_reads_the_same_list(tmp_path, monkeypatch):
    spotdl = Spotdl(tmp_path, monkeypatch)
    from src.downloaders.spotify import SpotifyDownloader
    monkeypatch.setattr(SpotifyDownloader, "download", lambda self, *a, **k: spotdl.download(*a, **k))
    monkeypatch.setattr(SpotifyDownloader, "keeps_a_record", staticmethod(lambda: True))
    bring(tmp_path, account(1, 2))
    look = Preview(tmp_path, {"spotify": [liked.URL]})
    look.run()
    assert not look.error
    [plan] = look.plans()
    assert (plan.name, plan.state, plan.download) == ("Liked Songs", "ok", 2)
    assert not (tmp_path / "Liked Songs").exists()
