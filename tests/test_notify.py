"""Telling a phone how a run went — offline."""

import json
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
    (PARTIAL, {"done": 1, "total": 6, "failed": 2, "pending": 3}, "Multi-MP3: finished, with tracks to do",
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
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)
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


class Answer:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def server(monkeypatch, *problems):
    """A server that has these problems first and then takes the message."""
    asked, left = [], list(problems)

    def urlopen(req, timeout):
        asked.append(req)
        if left:
            raise left.pop(0)
        return Answer()

    monkeypatch.setattr(notify.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)
    return asked


def refusal(code):
    return urllib.error.HTTPError("https://ntfy.sh/topic", code, "no", {}, None)


@pytest.mark.parametrize("problems, tries, sent", [
    ([TimeoutError("timed out")], 2, True),
    ([refusal(503)], 2, True),
    ([refusal(503), refusal(503)], 2, False),
    ([refusal(401)], 1, False),             # asking again changes nothing
])
def test_one_more_try_when_it_may_help(monkeypatch, problems, tries, sent):
    asked = server(monkeypatch, *problems)
    assert notify.notify("T", "b", url="https://ntfy.sh/topic") is sent
    assert len(asked) == tries


@pytest.mark.parametrize("url", ["file:///C:/secret.txt", "ftp://host/x", "ntfy.sh/topic"])
def test_only_web_addresses_are_asked(monkeypatch, caplog, url):
    asked = server(monkeypatch)
    assert notify.notify("T", "b", LOG, url=url) is False
    assert asked == [] and "https://" in caplog.text


def test_the_token_goes_to_the_server_and_nowhere_else(monkeypatch):
    monkeypatch.setenv("NOTIFY_TOKEN", "tk_abc")
    asked = server(monkeypatch)
    notify.notify("T", "b", url="https://ntfy.example.com/topic")
    notify.notify("T", "b", url="https://discord.com/api/webhooks/1/x")
    assert asked[0].get_header("Authorization") == "Bearer tk_abc"
    assert "Authorization" not in asked[0].headers          # those are what a redirect passes on
    assert asked[1].get_header("Authorization") is None


def test_discord_pings_nobody_and_gets_a_message_it_takes(monkeypatch):
    asked = server(monkeypatch)
    notify.notify("T", "@everyone " + "x" * 5000, url="https://discord.com/api/webhooks/1/x")
    sent = json.loads(asked[0].data)
    assert sent["allowed_mentions"] == {"parse": []} and len(sent["content"]) == 2000
