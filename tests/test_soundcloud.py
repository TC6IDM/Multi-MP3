"""SoundCloud's own API calls, answered by fakes — offline."""

import json
import logging
import os
import re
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


def test_backfill_notes_where_the_songs_own_cover_is(tmp_path, monkeypatch):
    art = "https://i1.sndcdn.com/artworks-abc-large.jpg"
    first, second = _backfill(tmp_path, monkeypatch, [
        {"id": 1, "title": "New", "artwork_url": art},
        {"id": 2, "artwork_url": None, "user": {"avatar_url": "https://i1.sndcdn.com/avatars-x-large.jpg"}}])
    assert first["cover_url"] == "https://i1.sndcdn.com/artworks-abc-t500x500.jpg"
    assert second["cover_url"] == ""            # the uploader's portrait isn't the song's; not asked for again


def test_of_the_songs_it_knows_only_those_from_youtube_are_asked_about(tmp_path, monkeypatch):
    d, asked = SoundCloudDownloader(tmp_path, logging.getLogger("t")), []
    monkeypatch.setattr(d, "_client_id", lambda refresh=False: "id")
    monkeypatch.setattr(d, "_http_get", lambda url, timeout: asked.append(re.search(r"ids=([\d,]+)", url)[1]) or "[]")
    monkeypatch.setattr(soundcloud.time, "sleep", lambda s: None)
    known = {"title": "T", "duration_ms": 5}
    tracks = [{"id": "1", **known}, {"id": "2", **known, "matched": True},
              {"id": "3", **known, "matched": True, "cover_url": "https://x/y.jpg"}, {"id": "4", "title": ""}]
    for _ in range(2):
        d._backfill_titles(Engine(), tracks)
    assert asked == ["2,4", "4"] and tracks[1] == {"id": "2", **known, "matched": True, "cover_url": ""}


class Engine:
    def __init__(self):
        self.cancel = threading.Event()
        self.refused = []
        self.p = SimpleNamespace(limiter=SimpleNamespace(on_rate_limited=lambda reason: self.refused.append(reason)))


def test_titles_are_asked_for_fifty_at_a_time(tmp_path, monkeypatch):
    d, engine, asked = SoundCloudDownloader(tmp_path, logging.getLogger("t")), Engine(), []

    def answer(url, timeout):
        ids = re.search(r"ids=([\d,]+)&client_id=id$", url)[1].split(",")
        asked.append(len(ids))
        return json.dumps([{"id": int(i), "title": f"Song {i}", "duration": 1000} for i in ids])

    monkeypatch.setattr(d, "_client_id", lambda refresh=False: "id")
    monkeypatch.setattr(d, "_http_get", answer)
    monkeypatch.setattr(soundcloud.time, "sleep", lambda s: None)
    tracks = [{"id": str(i), "title": ""} for i in range(1, 121)]
    tracks += [{"id": "900", "title": "Known", "duration_ms": 5}, {"id": "not-a-number", "title": ""}]
    d._backfill_titles(engine, tracks)
    assert asked == [50, 50, 20] and all(t["title"] == f"Song {t['id']}" for t in tracks[:120])
    d._backfill_titles(engine, tracks)
    assert len(asked) == 3                                  # nothing left to ask


def test_a_refusal_during_the_titles_slows_the_downloads_down(tmp_path, monkeypatch):
    d, engine, asked = SoundCloudDownloader(tmp_path, logging.getLogger("t")), Engine(), []

    def refuse(url, timeout):
        asked.append(url)
        raise OSError("HTTP Error 429: Too Many Requests")

    monkeypatch.setattr(d, "_client_id", lambda refresh=False: "id")
    monkeypatch.setattr(d, "_http_get", refuse)
    tracks = [{"id": str(i), "title": ""} for i in range(120)]
    d._backfill_titles(engine, tracks)
    assert len(asked) == 1 and len(engine.refused) == 1     # not once more per batch
    assert all("duration_ms" not in t for t in tracks)      # and asked again next time
    engine.cancel.set()
    d._backfill_titles(engine, tracks)
    assert len(asked) == 1


def test_an_expired_id_is_renewed_once_during_the_titles(tmp_path, monkeypatch, caplog):
    d, engine, asked = SoundCloudDownloader(tmp_path, logging.getLogger("t")), Engine(), []
    ids = ["old"]

    def answer(url, timeout):
        asked.append(url.rsplit("=", 1)[1])
        if asked[-1] != "new":
            raise OSError("HTTP Error 401: ")
        return json.dumps([{"id": i, "title": "T", "duration": 1000} for i in range(120)])

    monkeypatch.setattr(d, "_client_id", lambda refresh=False: ids[-1])
    monkeypatch.setattr(d, "_refresh_client_id", lambda engine: ids.append("new") or True)
    monkeypatch.setattr(d, "_http_get", answer)
    monkeypatch.setattr(soundcloud.time, "sleep", lambda s: None)
    tracks = [{"id": str(i), "title": ""} for i in range(120)]
    d._backfill_titles(engine, tracks)
    assert asked == ["old", "new", "new", "new"] and all(t["title"] for t in tracks)
    assert not caplog.records

    # When the new one is refused as well, that's it: one line, and no more requests
    ids[:], asked[:] = ["old"], []
    monkeypatch.setattr(d, "_refresh_client_id", lambda engine: ids.append("newer") or True)
    d._backfill_titles(engine, [{"id": str(i), "title": ""} for i in range(120)])
    assert asked == ["old", "newer"] and len(ids) == 2
    [line] = [r.getMessage() for r in caplog.records]
    assert "120 song(s) (HTTP Error 401)" in line and not engine.refused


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


def test_an_id_is_looked_up_again_after_a_day_or_a_refusal(tmp_path, monkeypatch):
    web = FakeWeb(monkeypatch, {"3": 'client_id:"real"'})
    d, cache = web.downloader(tmp_path), tmp_path / ".cache" / "soundcloud-client-id.txt"
    cache.parent.mkdir()
    cache.write_text("yesterdays")
    assert d._client_id() == "yesterdays" and not web.asked
    old = time.time() - d.CLIENT_ID_TTL - 60
    os.utime(cache, (old, old))
    assert d._client_id() == "real" == cache.read_text()
    cache.write_text("refused with a 403")
    assert d._client_id(refresh=True) == "real" == cache.read_text()
    monkeypatch.setenv("SOUNDCLOUD_CLIENT_ID", "my own")
    assert d._client_id(refresh=True) == "my own"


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
