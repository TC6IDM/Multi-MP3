"""spotdl_runner.py runs in spotdl's own environment, so it is read here as text, never imported."""

import ast
from pathlib import Path

from src.downloaders import base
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


def test_the_marker_is_the_one_the_app_looks_for():
    assert _constant("MARKER") == base.SONGS_MARKER


def test_the_runner_sends_every_field_the_app_reads(tmp_path):
    Song.read = set()
    listing = [Song(s) for s in songs()]
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", listing))
    for kind in ("playlist", "album", "track", "artist"):
        SpotifyDownloader.tracks_from_songs(listing, kind)
        SpotifyDownloader.list_name(listing, kind, "x")
    assert {"song_id", "track_number", "list_name", "cover_url"} <= Song.read      # the test does see reads
    assert Song.read <= set(_constant("FIELDS"))
