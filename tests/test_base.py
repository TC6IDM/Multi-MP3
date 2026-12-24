"""Running a tool and reading its output (src/downloaders/base.py), with real processes."""

import logging
import sys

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
