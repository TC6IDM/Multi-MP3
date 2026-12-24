"""Telling a phone how a run went — offline."""

import logging
import urllib.error

import pytest

from src import notify
from src.job_manager import CANCELLED, COMPLETED, FAILED, PARTIAL

LOG = logging.getLogger("test-notify")


@pytest.mark.parametrize("status, counts, title, said", [
    (COMPLETED, {"done": 3, "total": 3}, "Multi-MP3: all done", "3/3 tracks downloaded"),
    (COMPLETED, {"done": 130, "total": 137, "unavailable": 7}, "Multi-MP3: all done",
     "130/137 tracks downloaded · 7 unavailable"),
    (PARTIAL, {"done": 1, "total": 6, "failed": 2, "pending": 3}, "Multi-MP3: finished with tracks left",
     "1/6 tracks downloaded · 2 failed · 3 still to do"),
    (CANCELLED, {"done": 1, "total": 2, "pending": 1}, "Multi-MP3: stopped", "1/2 tracks downloaded · 1 still to do"),
    (FAILED, {}, "Multi-MP3: run failed", "Run failed."),
])
def test_what_a_finished_run_says(status, counts, title, said):
    assert notify.run_summary(status, counts) == (title, said)


@pytest.mark.parametrize("problem", [
    urllib.error.URLError("no such host"), TimeoutError("timed out"), ValueError("unknown url type")])
def test_a_ping_that_fails_is_one_line_in_the_log(monkeypatch, caplog, problem):
    def broken(req, timeout):
        raise problem

    monkeypatch.setattr(notify.urllib.request, "urlopen", broken)
    monkeypatch.setenv("NOTIFY_URL", "https://ntfy.sh/topic")
    assert notify.configured()
    assert notify.ping(notify.run_end(COMPLETED, {}, []), LOG) is False
    assert len(caplog.records) == 1 and str(problem) in caplog.text
    assert notify.notify("T", "b", url="not an address") is False       # and without a log


def test_advice_says_where_the_button_is(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "notify", lambda title, message, logger: sent.append(message) or True)
    notify.ping(notify.run_end(PARTIAL, {"done": 1, "total": 2}, ["Update yt-dlp."]))
    assert sent == ["1/2 tracks downloaded\nUpdate yt-dlp.\nThe button is on the web page's System tab."]
