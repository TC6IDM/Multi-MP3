"""SoundCloud's own API calls, answered by fakes — offline."""

import json
import logging
import os
import threading
import time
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


HOME = "".join(f'<script src="https://a-v2.sndcdn.com/assets/{n}.js"></script>' for n in (1, 2, 3))


class FakeWeb:
    """soundcloud.com, its scripts, and an API that knows one id."""

    def __init__(self, monkeypatch, scripts, good="real", takes=0.0, api_error=None):
        self.scripts, self.good, self.takes, self.api_error = scripts, good, takes, api_error
        self.asked, self.now = [], 1000.0
        monkeypatch.delenv("SOUNDCLOUD_CLIENT_ID", raising=False)
        monkeypatch.delenv("SOUNDCLOUD_CLIENT_ID_TIMEOUT", raising=False)
        monkeypatch.setattr(soundcloud.time, "monotonic", lambda: self.now)

    def get(self, url, timeout):
        self.asked.append(url)
        self.now += min(self.takes, timeout)
        if self.takes > timeout:
            raise TimeoutError("timed out")
        if "api-v2" in url:
            if self.api_error or not url.endswith(f"client_id={self.good}"):
                raise OSError(self.api_error or "HTTP Error 401: Unauthorized")
            return "[]"
        if url.endswith(".js"):
            return self.scripts.get(url.split("/")[-1][0], "")
        return HOME

    def downloader(self, tmp_path):
        d = SoundCloudDownloader(tmp_path, logging.getLogger("t"))
        d._http_get = self.get                      # type: ignore[method-assign]
        return d


def test_an_id_that_isnt_soundclouds_is_passed_over(tmp_path, monkeypatch):
    web = FakeWeb(monkeypatch, {"3": 'x={client_id:"other"},y={client_id:"real"}'})
    assert web.downloader(tmp_path)._client_id() == "real"
    assert (tmp_path / ".cache" / "soundcloud-client-id.txt").read_text() == "real"
    asked = len(web.asked)
    assert web.downloader(tmp_path)._client_id() == "real" and len(web.asked) == asked      # from the cache


def test_an_id_that_cant_be_tried_is_still_used(tmp_path, monkeypatch):
    web = FakeWeb(monkeypatch, {"3": 'client_id:"real"'}, api_error="HTTP Error 429: Too Many Requests")
    assert web.downloader(tmp_path)._client_id() == "real"


def test_a_lookup_that_found_nothing_isnt_repeated_for_every_playlist(tmp_path, monkeypatch, caplog):
    web = FakeWeb(monkeypatch, {})
    d = web.downloader(tmp_path)
    assert [d._client_id() for _ in range(5)] == [""] * 5 and d._client_id(refresh=True) == ""
    assert web.downloader(tmp_path)._client_id() == ""          # nor by a run started right after
    assert len(web.asked) == 4 and caplog.text.count("Could not pre-fetch") == 1
    old = time.time() - 600
    os.utime(tmp_path / ".cache" / "soundcloud-client-id.failed", (old, old))
    web.scripts["1"] = 'client_id:"real"'
    assert web.downloader(tmp_path)._client_id() == "real"


def test_a_slow_soundcloud_costs_one_timeout_in_all(tmp_path, monkeypatch):
    web = FakeWeb(monkeypatch, {}, takes=40)
    assert web.downloader(tmp_path)._client_id() == ""
    assert web.now - 1000 <= 90
