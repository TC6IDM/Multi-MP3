"""Starting the lanes and adding up how they ended — offline."""

import logging

import pytest

from src import coordinator, health, maintenance
from src.coordinator import Coordinator, LinkResult
from src.in_use import is_in_use
from src.models import CODE_CANCELLED, CODE_FAILED, CODE_OK, CODE_PARTIAL, PROVIDERS
from src.state import DONE, FAILED, StateStore
from src.tui import DownloadProgress

LINKS = {"spotify": "https://open.spotify.com/playlist/0SeWUhJeF037ZDWZeBxEZl",
         "youtube": "https://www.youtube.com/playlist?list=PL1",
         "soundcloud": "https://soundcloud.com/a/sets/b",
         "applemusic": "https://music.apple.com/us/playlist/x/pl.1"}


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_lane_that_cant_start_ends_its_links(tmp_path, monkeypatch, provider):
    coord = Coordinator(tmp_path, logging.getLogger("test-coordinator"), progress=DownloadProgress(enabled=False))
    ended = []
    monkeypatch.setattr(coord.progress, "link_complete", lambda *args: ended.append(args))

    def broken(*args):
        raise RuntimeError("no spotdl, no yt-dlp")

    monkeypatch.setattr(coord, "_spotify_lane", broken)
    monkeypatch.setattr(coord, "_engine_lane", broken)
    monkeypatch.setattr(coord, "_check_health", lambda providers: None)
    links = tmp_path / "some-links.txt"
    links.write_text(LINKS[provider], encoding="utf-8")
    assert coord.process_all(links) == CODE_FAILED
    assert ended == [(provider, LINKS[provider], "", CODE_FAILED)]


class Lane:
    """A provider's lane that ends as told, once `until` is set."""

    def __init__(self, provider, code, until=None, seen=None):
        self.provider, self.code, self.until, self.seen = provider, code, until, seen

    def run(self, links):
        if self.seen is not None:
            self.seen.append(self.provider)
        if self.until is not None:
            assert self.until.wait(20)
        if isinstance(self.code, Exception):
            raise self.code
        return [LinkResult(self.provider, link, link, self.code) for link in links]


def _run(tmp_path, monkeypatch, codes, providers=None, until=None):
    coord = Coordinator(tmp_path, logging.getLogger("test-coordinator"), progress=DownloadProgress(enabled=False))
    seen = []
    monkeypatch.setattr(coord, "_spotify_lane", lambda: Lane("spotify", codes["spotify"], until, seen))
    monkeypatch.setattr(coord, "_engine_lane", lambda p, n: Lane(p, codes.get(p, CODE_OK), until, seen))
    monkeypatch.setattr(maintenance, "versions", dict)
    links = tmp_path / "some-links.txt"
    links.write_text("\n".join(LINKS.values()), encoding="utf-8")
    return coord, seen, lambda: coord.process_all(links, providers)


@pytest.mark.parametrize("spotify, youtube, soundcloud, worst", [
    (CODE_OK, CODE_OK, CODE_OK, CODE_OK),
    (CODE_OK, CODE_PARTIAL, CODE_FAILED, CODE_PARTIAL),
    (CODE_OK, RuntimeError("a bug"), CODE_OK, CODE_FAILED),         # and the others still finish
])
def test_every_lane_runs_and_the_worst_one_counts(tmp_path, monkeypatch, caplog, spotify, youtube, soundcloud, worst):
    codes = {"spotify": spotify, "youtube": youtube, "soundcloud": soundcloud}
    _, seen, process = _run(tmp_path, monkeypatch, codes)
    assert process() == worst and sorted(seen) == sorted(PROVIDERS)
    assert ("youtube lane crashed: a bug" in caplog.text) == isinstance(youtube, Exception)


def test_a_run_says_that_the_folder_is_in_use(tmp_path, monkeypatch):
    coord, _, process = _run(tmp_path, monkeypatch, dict.fromkeys(PROVIDERS, CODE_OK), ["youtube"])
    during = []
    close = coord.finisher.close
    monkeypatch.setattr(coord.finisher, "close", lambda: during.append(is_in_use(tmp_path)) or close())
    process()
    assert during == [True] and not is_in_use(tmp_path)         # to the last tag written


def test_only_the_chosen_providers_run(tmp_path, monkeypatch):
    _, seen, process = _run(tmp_path, monkeypatch, dict.fromkeys(PROVIDERS, CODE_OK), ["youtube"])
    assert process() == CODE_OK and seen == ["youtube"]
    (tmp_path / "some-links.txt").write_text("# nothing\n")
    assert Coordinator(tmp_path, logging.getLogger("t")).process_all(tmp_path / "some-links.txt") == CODE_OK


def test_ctrl_c_stops_the_lanes_and_waits_for_them(tmp_path, monkeypatch, caplog):
    coord, seen, process = _run(tmp_path, monkeypatch, dict.fromkeys(PROVIDERS, CODE_CANCELLED))
    # Every lane ends only when it is told to stop.
    monkeypatch.setattr(coord, "_spotify_lane", lambda: Lane("spotify", CODE_CANCELLED, coord.cancel, seen))
    monkeypatch.setattr(coord, "_engine_lane", lambda p, n: Lane(p, CODE_CANCELLED, coord.cancel, seen))
    real, presses = coordinator.as_completed, [KeyboardInterrupt()]

    def as_completed(futures, timeout):
        if presses:
            raise presses.pop()
        return real(futures, timeout=timeout)

    monkeypatch.setattr(coordinator, "as_completed", as_completed)
    closed, close = [KeyboardInterrupt()], coord.finisher.close
    monkeypatch.setattr(coord.finisher, "close", lambda: (_ for _ in ()).throw(closed.pop()) if closed else close())
    assert process() == CODE_CANCELLED and len(seen) == len(PROVIDERS)
    assert coord.cancel.is_set() and "saving progress" in caplog.text


def test_a_run_ends_with_its_totals_and_any_advice(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    coord, _, process = _run(tmp_path, monkeypatch, dict.fromkeys(PROVIDERS, CODE_OK))
    st = coord.store.open("youtube", LINKS["youtube"])
    st.sync_tracks([{"key": k, "id": k, "index": i, "title": k} for i, k in enumerate("abc", 1)])
    st.mark("a", DONE, save=False)
    st.mark("b", FAILED, save=False)            # the run saves it at the end
    monkeypatch.setattr(health, "assess", lambda *args: [{"message": "Update yt-dlp."}])
    process()
    assert coord.totals() == {"done": 1, "failed": 1, "pending": 1, "unavailable": 0, "total": 3, "new": 0}
    assert "1/3 tracks done · 1 failed · 1 still to do" in caplog.text and coord.advice == ["Update yt-dlp."]
    assert StateStore(tmp_path).open("youtube", LINKS["youtube"]).track("b")["status"] == FAILED

    def broken():
        raise OSError("no python")

    monkeypatch.setattr(maintenance, "versions", broken)        # advice is never worth a run
    assert process() == CODE_OK
    assert "Couldn't check whether yt-dlp needs an update: no python" in caplog.text


@pytest.mark.parametrize("failed, more", [(0, None), (20, None), (23, "and 3 more failed songs")])
def test_a_run_ends_with_the_songs_that_failed(tmp_path, monkeypatch, caplog, failed, more):
    coord, _, process = _run(tmp_path, monkeypatch, dict.fromkeys(PROVIDERS, CODE_OK))
    st = coord.store.open("youtube", LINKS["youtube"])
    st.update_meta(name="Mix")
    st.sync_tracks([{"key": str(i), "id": str(i), "index": i, "title": f"Song {i}"} for i in range(1, 26)])
    for i in range(1, failed + 1):
        st.mark(str(i), FAILED, save=False, error="HTTP Error 500:\nserver")
    process()
    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("❌")]
    assert len(said) == min(failed, 20) + bool(more)
    if failed:
        assert said[0] == "❌ Mix #1 Song 1: HTTP Error 500: server"
    if more:
        assert said[-1].endswith(more)
