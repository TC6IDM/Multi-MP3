"""Starting the lanes and adding up how they ended — offline."""

import logging

import pytest

from src.coordinator import Coordinator
from src.models import CODE_FAILED, PROVIDERS
from src.tui import DownloadProgress

LINKS = {"spotify": "https://open.spotify.com/playlist/0SeWUhJeF037ZDWZeBxEZl",
         "youtube": "https://www.youtube.com/playlist?list=PL1",
         "soundcloud": "https://soundcloud.com/a/sets/b"}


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
