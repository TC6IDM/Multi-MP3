"""Running a tool and reading its output (src/downloaders/base.py), with real processes."""

import logging
import sys
import threading
import time
from contextlib import suppress

import psutil

from src.downloaders import base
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
