"""spotdl_runner.py runs in spotdl's own environment, so it is read here as text, never imported."""

import ast
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.downloaders import base, spotdl_output, spotify
from src.downloaders.spotify import SpotifyDownloader
from tests.test_spotify_state import FakeSpotdl, run_spotify, songs

RUNNER = Path(base.__file__).with_name("spotdl_runner.py")


def _constant(name):
    for node in ast.parse(RUNNER.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} isn't in {RUNNER.name}")


class Song(dict):
    """A song from the handshake that notes which of its fields are read."""

    read: set[str] = set()

    def get(self, key, default=None):
        self.read.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.read.add(key)
        return super().__getitem__(key)


def _fake_spotdl(root):
    """Just enough of spotdl to run the real runner: two songs, one of them twice, and a
    "download" that prints what it was asked for."""
    console = root / "spotdl" / "console"
    console.mkdir(parents=True)
    (root / "spotdl" / "__init__.py").write_text("")
    (console / "__init__.py").write_text("")
    (console / "download.py").write_text(
        "from types import SimpleNamespace as Song\n"
        "class Downloader:\n"
        "    def __init__(self): self.settings = {'output': '{list-name}/x'}\n"
        "    def download_multiple_songs(self, songs):\n"
        "        print('GOT', self.settings['output'], *[s.url for s in songs])\n"
        "def get_simple_songs(query): return [Song(url='u1'), Song(url='u2'), Song(url='u1')]\n"
        "def download(query, downloader):\n"
        "    downloader.download_multiple_songs(get_simple_songs(query))\n")
    (root / "spotdl" / "utils").mkdir()
    (root / "spotdl" / "utils" / "__init__.py").write_text("")
    (root / "spotdl" / "utils" / "formatter.py").write_text(
        "from pathlib import Path\n"
        "def create_file_name(song, template, ext): return Path(template.replace('{list-name}', 'My ' + song.url))\n")
    (console / "entry_point.py").write_text(
        "from spotdl.console import download as d\n"
        "def console_entry_point():\n"
        "    try: d.download([], d.Downloader())\n"
        "    except Exception: raise SystemExit(1)\n")


@pytest.mark.parametrize("answer, code, got", [
    ('{"skip": [0]}', 0, "GOT {list-name}/x u2 u1"),
    ('{"skip": [2]}', 0, "GOT {list-name}/x u1 u2"),        # the song's other place stays
    ('{"skip": [], "folder": "Music (2)"}', 0, "GOT Music (2)/x u1 u2 u1"),
    ('{"abort": true}', 3, None),
    ("{}", 3, None),
    ("garbled", 3, None),
    ("", 3, None),          # the app is gone
])
def test_the_runner_downloads_only_on_a_proper_answer(tmp_path, answer, code, got):
    _fake_spotdl(tmp_path)
    r = subprocess.run([sys.executable, str(RUNNER), "--output", "{list-name}/x"], input=answer,
                       capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(tmp_path)}, timeout=60)
    listed, *rest = r.stdout.splitlines()
    assert [s["url"] for s in json.loads(listed.removeprefix(spotdl_output.SONGS_MARKER))] == ["u1", "u2", "u1"]
    assert json.loads(listed.removeprefix(spotdl_output.SONGS_MARKER))[0]["folder"] == "My u1"
    assert r.returncode == code
    assert [line for line in rest if line.startswith("GOT")] == ([got] if got else [])


def test_the_spotify_secret_is_on_no_command_line(tmp_path, monkeypatch):
    _fake_spotdl(tmp_path)
    entry = tmp_path / "spotdl" / "console" / "entry_point.py"
    entry.write_text("import os, sys\n"
                     "def console_entry_point():\n"
                     "    print('ARGV', *sys.argv)\n"
                     "    print('ENV', *[k for k in os.environ if 'CLIENT' in k.upper()])\n")
    started = []

    class Popen(subprocess.Popen):
        def __init__(self, cmd, **kwargs):
            started.append(cmd)
            super().__init__(cmd, **{**kwargs, "env": {**kwargs["env"], "PYTHONPATH": str(tmp_path)}})

    monkeypatch.setattr(base.subprocess, "Popen", Popen)
    monkeypatch.setattr(spotify, "spotdl_command", lambda: "spotdl")
    monkeypatch.setattr(spotify, "spotdl_python", lambda: sys.executable)
    lines = []
    d = SpotifyDownloader(tmp_path, logging.getLogger("t"), "my-id", "my-secret")
    monkeypatch.setattr(d, "_download", _without_isolation(d._download))
    code, _ = d.download("https://open.spotify.com/playlist/x", on_songs=lambda songs: {"skip": []},
                         on_progress=lambda event, data: lines.append(data.get("line", "")))
    assert code == 0 and not [a for cmd in started for a in cmd if "my-" in a]
    assert lines[0].startswith("ARGV spotdl --client-id my-id --client-secret my-secret --save-errors")
    assert lines[1].strip() == "ENV"


def _without_isolation(download):
    """-I would leave out PYTHONPATH, and with it the fake spotdl."""
    return lambda name, link, cmd, **kwargs: download(name, link, [a for a in cmd if a != "-I"], **kwargs)


def test_the_marker_is_the_one_the_app_looks_for():
    assert _constant("MARKER") == spotdl_output.SONGS_MARKER
    assert _constant("GONE_MARKER") == spotdl_output.GONE_MARKER


def test_the_runner_sends_every_field_the_app_reads(tmp_path):
    Song.read = set()
    listing = [Song(s) for s in songs()]
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", listing))
    for kind in ("playlist", "album", "track", "artist"):
        SpotifyDownloader.tracks_from_songs(listing, kind)
        SpotifyDownloader.list_name(listing, kind, "x")
    assert {"song_id", "track_number", "list_name", "cover_url"} <= Song.read      # the test does see reads
    assert Song.read <= {*_constant("FIELDS"), "folder"}
