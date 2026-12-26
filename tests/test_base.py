"""Running a tool and reading its output (src/downloaders/base.py), with real processes."""

import logging
import sys
import threading
import time
from contextlib import suppress

import psutil
import pytest

from src.downloaders import base
from src.downloaders.spotdl_output import SpotdlOutput, read_errors
from src.downloaders.spotify import SpotifyDownloader

LOG = logging.getLogger("test-base")


def run_child(tmp_path, code, **kwargs):
    return SpotifyDownloader(tmp_path, LOG)._download("spotdl", "https://x", [sys.executable, "-c", code], **kwargs)[0]


def test_a_page_that_cant_be_told_doesnt_stop_the_run(tmp_path, caplog):
    told = []

    def on_progress(event, data):
        told.append(event)
        if event == "log":
            raise RuntimeError("no such page")

    # Far more than a pipe holds: a reader that gave up would leave the child stuck.
    code = run_child(tmp_path, "print('x' * 300 + chr(10), end='', flush=True)\n"
                               "for i in range(3000): print('y' * 300)\n"
                               "print('Downloaded \"Song\"')", on_progress=on_progress)
    assert code == 0 and told.count("log") == 3002 and told[-1] == "track_complete"
    assert caplog.text.count("no such page") == 1


def test_the_song_list_is_answered_even_if_the_page_cant_be_told(tmp_path):
    def broken(*args):
        raise RuntimeError("no such page")

    code = run_child(tmp_path, "import sys; print('@@MULTIMP3_SONGS@@ []', flush=True)\n"
                               "sys.exit(0 if 'abort' in sys.stdin.readline() else 9)",
                     on_progress=broken, on_songs=broken)
    assert code == 1        # refused, not stuck waiting for its answer


SAID = [
    # (what spotdl prints, what the page is told)
    ('Downloaded "Artist - Song": https://youtube.com/watch?v=x', ("track_complete", {"title": "Artist - Song"})),
    ('Downloaded "Artist - The "Real" Song": https://youtube.com/watch?v=x',
     ("track_complete", {"title": 'Artist - The "Real" Song'})),
    ('Downloaded "Artist - Wrapped title    download.py:123', ("track_complete", {"title": "Artist - Wrapped title"})),
    ('Downloaded "Artist - BETA 2 (DEBUG size= 3)": https://youtube.com/watch?v=x',
     ("track_complete", {"title": "Artist - BETA 2 (DEBUG size= 3)"})),
    ("https://open.spotify.com/track/abc124 - LookupError: no video for BETA 2",
     ("track_failed", {"track_id": "abc124", "error": "LookupError: no video for BETA 2"})),
    ("Skipping Artist - Song (file already exists)", ("track_complete", {"title": "Artist - Song"})),
    ('"Artist - Song" is already downloaded', ("track_complete", {"title": "Artist - Song"})),
    ("Artist - Song: Downloading", ("searching", {"query": "Artist - Song"})),
    ("Artist - Song: Done", None),                          # "Downloaded" says it too
    ("7/23 complete", ("tally", {"done": 7, "total": 23})),
    ("https://open.spotify.com/track/abc123 - AudioProviderError: YT-DLP download error",
     ("track_failed", {"track_id": "abc123", "error": "AudioProviderError: YT-DLP download error"})),
    ("LookupError: No results found for song: SHAKING - CARBONE",
     ("track_failed", {"title": "SHAKING - CARBONE", "error": "No match found on YouTube"})),
    ("Processing query: https://open.spotify.com/track/abc123", None),
]


def test_what_spotdl_prints_becomes_progress(tmp_path):
    noise = ["", "[download]  42.0% of 3MiB", "size=  1024kB time=00:01", "[debug] something"]
    told = []
    code = run_child(tmp_path, f"import sys\nfor s in {[*noise, *(s for s, _ in SAID)]!r}: print(s, flush=True)\n"
                               "sys.exit(4)", on_progress=lambda event, data: told.append((event, data)))
    assert code == 4
    assert [d["line"] for e, d in told if e == "log"] == [s for s, _ in SAID]       # none of the noise
    assert [t for t in told if t[0] != "log"] == [event for _, event in SAID if event]


def test_a_handshake_that_goes_well(tmp_path):
    asked = []
    code = run_child(tmp_path, "import json, sys\n"
                               "print('@@MULTIMP3_SONGS@@ [{\"url\": \"u1\", \"name\": \"ETA 3 [download] 5%\"}]')\n"
                               "sys.stdout.flush()\n"
                               "sys.exit(0 if json.loads(sys.stdin.readline()) == {'skip': [0]} else 9)",
                     on_songs=lambda songs: asked.append(songs) or {"skip": [0]})
    assert code == 0 and asked == [[{"url": "u1", "name": "ETA 3 [download] 5%"}]]


def test_a_tool_that_says_nothing_is_stopped(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(base, "IDLE_TIMEOUT", 0.5)
    told, began = [], time.monotonic()
    assert run_child(tmp_path, "import time; time.sleep(60)", on_progress=lambda *a: told.append(a)) == 1
    assert time.monotonic() - began < 20 and "printed nothing" in caplog.text
    assert [event for event, _ in told] == ["error"]


def test_a_tool_that_isnt_there(tmp_path, caplog):
    told, d = [], SpotifyDownloader(tmp_path, LOG)
    code, _ = d._download("spotdl", "https://x", [str(tmp_path / "no-such-tool")],
                          on_progress=lambda *a: told.append(a))
    assert code == 1 and told[0][0] == "error" and "spotdl error" in caplog.text


def test_failures_are_read_from_spotdls_own_list(tmp_path):
    errors = tmp_path / "errors.txt"
    errors.write_text("2026-12-24-10-00-00\n"
                      "https://open.spotify.com/track/abc - LookupError: No results\n"
                      "https://open.spotify.com/track/def?si=1 - AudioProviderError: x\n"
                      "https://open.spotify.com/track/abc - LookupError: again\n", encoding="utf-8")
    assert read_errors(errors) == {"abc": "LookupError: No results", "def": "AudioProviderError: x"}
    assert read_errors(tmp_path / "none.txt") == read_errors(None) == {}


def test_a_line_is_read_without_running_anything():
    out = SpotdlOutput()
    assert [out.parse(line) for line, _ in SAID] == [event for _, event in SAID]
    assert out.errors == sum(event is not None and event[0] == "track_failed" for _, event in SAID)
    assert not any(out.is_noise(line) for line, _ in SAID) and out.is_noise("frame= 12 fps=3")
    out.parse("LookupError: No results found for song: SHAKING - CARBONE")
    assert out.last_error == "No match found on YouTube"        # the log's last line was empty


def still_running(pids):
    # On Linux a process that was killed keeps its number until somebody clears it away.
    until = time.monotonic() + 5
    while left := [int(p) for p in pids.read_text().split() if psutil.pid_exists(int(p))]:
        if time.monotonic() > until:
            break
        time.sleep(0.05)
    return left


def stop_them(pids):
    for pid in still_running(pids):
        with suppress(psutil.Error):
            psutil.Process(pid).kill()


@pytest.mark.slow
def test_a_helper_that_outlives_the_tool_doesnt_hold_up_the_run(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(base, "LINGER_TIMEOUT", 0.5)
    pids = tmp_path / "pids.txt"
    code = f"""
import subprocess, sys, time
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])     # holds our output open
open({str(pids)!r}, "w").write(str(p.pid))
print('Downloaded "Song"', flush=True)
time.sleep(1.5)
"""
    told = []
    began = time.monotonic()
    try:
        assert run_child(tmp_path, code, on_progress=lambda event, data: told.append(event)) == 0
        assert time.monotonic() - began < 30 and told == ["log", "track_complete"]
        assert "is still running" in caplog.text and "python" in caplog.text.lower()
        assert still_running(pids) == []
    finally:
        stop_them(pids)


@pytest.mark.slow
def test_stop_leaves_none_of_its_processes_behind(tmp_path):
    pids = tmp_path / "pids.txt"
    # Like spotdl: several threads that start one short tool after another.
    code = f"""
import subprocess, sys, threading, time
out = open({str(pids)!r}, "a")
def work():
    while True:
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
        out.write(f"{{p.pid}} "); out.flush()
        time.sleep(0.05)
for _ in range(3): threading.Thread(target=work, daemon=True).start()
time.sleep(1)
print("busy", flush=True)
time.sleep(60)
"""
    d = SpotifyDownloader(tmp_path, LOG, cancel=threading.Event())
    try:
        result, _ = d._download("spotdl", "https://x", [sys.executable, "-c", code],
                                on_progress=lambda event, data: d.cancel.set())
        assert result == 130 and len(pids.read_text().split()) > 5
        assert still_running(pids) == []
    finally:
        stop_them(pids)
