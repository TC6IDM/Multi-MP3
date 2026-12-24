"""The YouTube search's place in line, offline."""

import logging
import threading

import pytest
from yt_dlp.utils import DownloadCancelled

from src.coordinator import Coordinator
from src.downloaders.youtube import YouTubeMatcher
from src.ratelimit import AdaptiveRateLimiter
from src.tui import DownloadProgress


def limiter(**kw):
    return AdaptiveRateLimiter("youtube", rate=600, min_rate=1, max_rate=600, burst=9, cooldowns=(0.01,), **kw)


def refuse(matcher, message):
    with pytest.raises(RuntimeError, match=message), matcher.turn():
        raise RuntimeError("HTTP Error 429: Too Many Requests")


def test_searches_take_turns_and_report_a_refusal(tmp_path):
    lim = limiter()
    matcher = YouTubeMatcher(tmp_path, limiter=lim)
    with matcher.turn():
        pass
    assert lim._tokens < 9 and lim.consecutive_hits == 0
    with pytest.raises(ValueError), matcher.turn():
        raise ValueError("no such song")
    assert lim.consecutive_hits == 0                # only a refusal slows us down
    refuse(matcher, "429")
    assert lim.consecutive_hits == 1 and lim.rate == 300


def test_searches_stop_when_youtube_keeps_refusing(tmp_path):
    matcher = YouTubeMatcher(tmp_path, limiter=limiter())
    for _ in range(matcher.GIVE_UP_AFTER):
        refuse(matcher, "429")
    refuse(matcher, "keeps refusing")


def test_stop_ends_the_wait(tmp_path):
    stop = threading.Event()
    stop.set()
    matcher = YouTubeMatcher(tmp_path, stop, limiter=limiter())
    matcher.limiter._tokens = 0
    with pytest.raises(DownloadCancelled), matcher.turn():
        pass


def test_every_lane_shares_youtubes_limiter(tmp_path, caplog):
    coord = Coordinator(tmp_path, logging.getLogger("test-youtube"), progress=DownloadProgress(enabled=False))
    news = []
    coord.progress.provider_status = lambda *args: news.append(args)
    youtube, soundcloud = coord._engine_lane("youtube", 1), coord._engine_lane("soundcloud", 1)
    matchers = [youtube.matcher, soundcloud.matcher, coord._spotify_lane().downloader.matcher]
    assert all(m.limiter is youtube.p.limiter for m in matchers)
    assert soundcloud.p.limiter is not youtube.p.limiter

    # The page hears of it only when it has a YouTube part to show it in
    news.clear()
    youtube.p.limiter.on_rate_limited(reason="429")
    assert news == [] and "YouTube is rate-limiting" in caplog.text
    coord._active = {"youtube"}
    coord._limiter_news("youtube", "rate", {"rate": 5})
    assert news == [("youtube", "rate", {"rate": 5})]
