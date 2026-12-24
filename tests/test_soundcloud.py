"""SoundCloud's own API calls, answered by fakes — offline."""

import json
import logging
import threading
from types import SimpleNamespace

from src.downloaders import soundcloud
from src.downloaders.soundcloud import SoundCloudDownloader


def _backfill(tmp_path, monkeypatch, reply):
    d = SoundCloudDownloader(tmp_path, logging.getLogger("t"))
    monkeypatch.setattr(d, "_client_id", lambda refresh=False: "id")
    monkeypatch.setattr(d, "_http_get", lambda url, timeout: json.dumps(reply))
    monkeypatch.setattr(soundcloud.time, "sleep", lambda s: None)
    tracks = [{"id": "1", "title": ""}, {"id": "2", "title": "Known"}]
    d._backfill_titles(SimpleNamespace(cancel=threading.Event()), tracks)
    return tracks


def test_backfill_fills_titles_and_lengths(tmp_path, monkeypatch):
    first, second = _backfill(tmp_path, monkeypatch, [
        {"id": 1, "title": "New", "full_duration": 61000, "user": {"username": "Someone"}}])
    assert (first["title"], first["artists"], first["duration_ms"]) == ("New", ["Someone"], 61000)
    assert (second["title"], second["duration_ms"]) == ("Known", 0)      # asked, not told


def test_an_error_instead_of_tracks_is_not_an_answer(tmp_path, monkeypatch):
    # It used to give all 50 tracks of the batch "no length", which is never asked again.
    tracks = _backfill(tmp_path, monkeypatch, {"errors": [{"error_message": "nope"}]})
    assert all("duration_ms" not in t for t in tracks)
