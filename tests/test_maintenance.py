"""Cleanup: what it deletes, and what it must never touch — offline."""

import os
import time

from src.maintenance import cleanup, folder_stats


def _file(path, age=0.0, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    t = time.time() - age
    os.utime(path, (t, t))
    return path


def test_cleanup_removes_old_spotdl_leftovers_but_never_an_mp3(tmp_path):
    day = 86400
    old_webm = _file(tmp_path / "PL" / "Song - A.webm", age=2 * day)
    old_webp = _file(tmp_path / "PL" / "Song - A.webp", age=2 * day)
    fresh_webm = _file(tmp_path / "PL" / "Other - A.webm", age=60)     # a run may still be on it
    mp3 = _file(tmp_path / "PL" / "(0001) Song.mp3", age=2 * day)
    removed = _file(tmp_path / "_removed" / "PL" / "Gone.webm", age=2 * day)
    hidden = _file(tmp_path / ".icons" / "PL.webp", age=2 * day)

    result = cleanup(tmp_path)

    assert not old_webm.exists() and not old_webp.exists()
    assert fresh_webm.exists() and mp3.exists()
    assert removed.exists() and hidden.exists()
    assert result["removed"] == 2


def test_cleanup_sweeps_every_kind_of_temp_file_but_never_a_parked_song(tmp_path):
    for name in (".(0001) Song.m4a.finishing", ".(0001) Song.mp3.copying", ".1 Song - A.recovering.m4a",
                 ".1 Song - A.recovering.webm.part"):
        _file(tmp_path / "PL" / name)
    song = _file(tmp_path / "PL" / "(0001) Song.mp3")
    parked = _file(tmp_path / "PL" / ".tidy-0123456789.mp3")       # mid-swap: the only copy of a song
    assert folder_stats(tmp_path / "PL")[0] == 1
    assert cleanup(tmp_path)["removed"] == 4
    assert sorted((tmp_path / "PL").iterdir()) == sorted([song, parked])


def test_cleanup_leaves_everything_while_a_job_runs(tmp_path):
    old_webm = _file(tmp_path / "PL" / "Song - A.webm", age=2 * 86400)
    cleanup(tmp_path, busy=True)
    assert old_webm.exists()
