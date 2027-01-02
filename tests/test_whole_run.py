"""One run from start to end (#311): everything is the real thing, except the service.

That one is a small web server on this computer, which yt-dlp really downloads from.
Read a playlist, download, tag, level, tidy, and then again with nothing to do.
"""

import logging
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pytest

from src import loudness, maintenance
from src.combining import delete, save
from src.coordinator import Coordinator
from src.downloaders.ytdlp_engine import YtDlpEngine
from src.models import CODE_OK
from src.songfile import read_tag
from src.state import StateStore, playlist_key
from src.tui import DownloadProgress

GYM = "https://www.youtube.com/playlist?list=PLgym"
CAR = "https://www.youtube.com/playlist?list=PLcar"
# id → its title there, and how loud
SONGS = {"one": ("Artist - First Song (Official Video)", 0.9), "two": ("Second Song [FREE DL].wav", 0.05),
         "three": ("Björk – Jóga | Free Download", 0.3)}


class Service:
    def __init__(self, folder):
        self.asked = []         # the songs, each time one is
        self.playlists = {GYM: ("Gym", ["one", "two", "three"]), CAR: ("Car: 2026", ["three", "one"])}
        for name, (_, volume) in SONGS.items():
            subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=4:sample_rate=44100", "-af", f"volume={volume * 8}",
                            "-c:a", "aac", "-b:a", "96k", str(folder / f"{name}.m4a")], check=True)
        service = self

        class Answer(BaseHTTPRequestHandler):
            def do_GET(self):
                name = self.path.split("/")[1]
                service.asked.append(name)
                body = (folder / f"{name}.m4a").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "audio/mp4")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            do_HEAD = do_GET    # noqa: N815

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def playlist(self, link):
        name, songs = self.playlists[link]
        at = f"http://127.0.0.1:{self.server.server_address[1]}"
        return {"_type": "playlist", "id": link[-5:], "title": name, "uploader": "Me", "webpage_url": link,
                "extractor": "youtube:tab", "extractor_key": "YoutubeTab",
                # yt-dlp takes a file's title from its address
                "entries": [{"_type": "url", "ie_key": "Generic", "url": f"{at}/{s}/{quote(SONGS[s][0])}.m4a", "id": s,
                             "title": SONGS[s][0], "uploader": "Some Channel", "duration": 4} for s in songs]}


@pytest.fixture
def service(tmp_path, monkeypatch):
    (tmp_path / "service").mkdir()
    made = Service(tmp_path / "service")
    monkeypatch.setattr(YtDlpEngine, "_extract", staticmethod(lambda ydl, link: made.playlist(link)))
    monkeypatch.setattr(maintenance, "versions", dict)      # starts spotdl to ask for its own
    monkeypatch.setenv("YOUTUBE_SPONSORBLOCK", "0")
    yield made
    made.server.shutdown()
    made.server.server_close()


def _run(tmp_path):
    links = tmp_path / "some-links.txt"
    links.write_text(f"{GYM}\n{CAR}\n", encoding="utf-8")
    coordinator = Coordinator(tmp_path / "songs", logging.getLogger("test-whole-run"),
                              progress=DownloadProgress(enabled=False))
    return coordinator.process_all(links)


def _library(tmp_path):
    """Every file a person sees, with what is in it and its date."""
    root = tmp_path / "songs"
    return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*"))
            if p.is_file() and not p.relative_to(root).parts[0].startswith(".")}


@pytest.mark.ffmpeg
def test_a_run_and_then_one_with_nothing_to_do(tmp_path, service):
    assert _run(tmp_path) == CODE_OK
    first = _library(tmp_path)
    gym = ["(0001) First Song.m4a", "(0002) Second Song.m4a", "(0003) Jóga.m4a"]
    car = next(name.split("/")[0] for name in first if name.startswith("Car") and "/" in name)
    assert {name for name in first if name.endswith(".m4a")} == {
        *(f"Gym/{name}" for name in gym), f"{car}/(0001) Jóga.m4a", f"{car}/(0002) First Song.m4a"}
    assert {name for name in first if name.endswith(".m3u8")} == {"Gym.m3u8", f"{car}.m3u8"}

    songs = tmp_path / "songs"
    for number, name in enumerate(gym, 1):
        path = songs / "Gym" / name
        title = name[7:-4]
        assert (read_tag(path, "TIT2"), read_tag(path, "TSOT")) == (title, f"({number:04d}) {title}")
        assert read_tag(path, "TALB") == "Gym" and read_tag(path, "TRCK").startswith(str(number))
        heard = loudness.measure(path)
        assert heard is not None and heard.lufs == pytest.approx(loudness.target_lufs(), abs=1.0), name
    assert read_tag(songs / "Gym" / gym[0], "TPE1") == "Artist"
    assert read_tag(songs / car / "(0001) Jóga.m4a", "TSOT") == "(0001) Jóga"       # its place in this one

    service.asked.clear()
    assert _run(tmp_path) == CODE_OK
    assert service.asked == []
    assert _library(tmp_path) == first

    # A song leaves: the rest move up, and nothing is downloaded or deleted
    service.playlists[GYM] = ("Gym", ["three", "one"])
    assert _run(tmp_path) == CODE_OK
    now = _library(tmp_path)
    assert service.asked == [] and len([n for n in now if n.endswith(".m4a")]) == 5
    assert {n for n in now if n.startswith("Gym/")} == {"Gym/(0001) Jóga.m4a", "Gym/(0002) First Song.m4a"}
    assert [n for n in now if n.startswith("_removed/Gym/")] == ["_removed/Gym/(0002) Second Song.m4a"]


@pytest.mark.ffmpeg
def test_two_playlists_combined_from_the_first_run_on(tmp_path, service):
    """One folder, one numbering, one .m3u8 (#386), and then two playlists again."""
    songs = tmp_path / "songs"
    both = [("youtube", playlist_key("youtube", link)) for link in (GYM, CAR)]
    service.playlists[GYM] = ("Gym", ["one", "two"])
    save(StateStore(songs), "Drive", None, both)
    assert _run(tmp_path) == CODE_OK
    first = _library(tmp_path)
    drive = ["Drive/(0001) First Song.m4a", "Drive/(0002) Second Song.m4a", "Drive/(0003) Jóga.m4a"]
    assert sorted(first) == ["Drive.m3u8", *drive]
    assert sorted(set(service.asked)) == ["one", "three", "two"]
    for number, name in enumerate(drive, 1):
        title = name.split(") ")[1][:-4]
        assert read_tag(songs / name, "TSOT") == f"({number:04d}) {title}"
        assert read_tag(songs / name, "TALB") == "Drive" and read_tag(songs / name, "TRCK").startswith(str(number))
    assert [line for line in (songs / "Drive.m3u8").read_text(encoding="utf-8").splitlines() if line[0] != "#"] == drive

    service.asked.clear()
    assert _run(tmp_path) == CODE_OK
    assert service.asked == [] and _library(tmp_path) == first

    # A song leaves one of them: the other's move up, and only that one goes to _removed/
    service.playlists[GYM] = ("Gym", ["one"])
    assert _run(tmp_path) == CODE_OK
    assert sorted(n for n in _library(tmp_path) if n.endswith(".m4a")) == [
        "Drive/(0001) First Song.m4a", "Drive/(0002) Jóga.m4a", "_removed/Gym/(0002) Second Song.m4a"]
    assert read_tag(songs / "Drive" / "(0002) Jóga.m4a", "TSOT") == "(0002) Jóga"

    delete(StateStore(songs), "Drive")
    assert _run(tmp_path) == CODE_OK
    assert service.asked == []
    now = [n for n in _library(tmp_path) if n.endswith(".m4a") and not n.startswith("_removed")]
    car = next(n.split("/")[0] for n in now if n.startswith("Car"))
    assert sorted(now) == [f"{car}/(0001) Jóga.m4a", f"{car}/(0002) First Song.m4a", "Gym/(0001) First Song.m4a"]
    assert read_tag(songs / car / "(0001) Jóga.m4a", "TALB") == "Car: 2026"
    assert read_tag(songs / car / "(0001) Jóga.m4a", "TSOT") == "(0001) Jóga"
