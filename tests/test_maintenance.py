"""Cleanup: what it deletes, and what it must never touch — offline."""

import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from src import maintenance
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


def test_cleanup_deletes_only_old_error_lists(tmp_path):
    old, new = _file(tmp_path / ".errors" / "a.txt", age=31 * 86400), _file(tmp_path / ".errors" / "b.txt")
    job = _file(tmp_path / ".web" / "input_x.txt")
    history = _file(tmp_path / ".web" / "jobs.json", age=400 * 86400)
    assert cleanup(tmp_path) == {"removed": 2, "freed_bytes": 2}
    assert new.exists() and history.exists() and not old.exists() and not job.exists()


# ── The yt-dlp update ────────────────────────────────────────────────

class Machine:
    """Two environments, and what pip and uv do there."""

    def __init__(self, pip=True, uv=True, works=True):
        self.pip, self.uv, self.works = pip, uv, works
        self.dont_start: set[str] = set()       # versions that are installed but broken
        self.stuck = False                      # pip never comes back, with the old version out already
        self.installed = {sys.executable: "2026.8.19", "spotdl-python": "2026.8.19"}
        self.asked = []

    def run(self, cmd, timeout=300):
        self.asked.append(cmd)
        done = lambda code=0, out="", err="": subprocess.CompletedProcess(cmd, code, out, err)  # noqa: E731
        if cmd[1] == "-c":
            if "import yt_dlp" in cmd[2] and self.installed[cmd[0]] in self.dont_start:
                return done(1, err="ImportError")
            return done(out=self.installed[cmd[0]] + "\n")
        if cmd[1:3] == ["-m", "pip"] and not self.pip:
            return done(1, err=f"{cmd[0]}: No module named pip")
        if not self.works:
            return done(1, err="x" * 600 + " no space left on device")
        python, exact = cmd[0] if cmd[1] == "-m" else cmd[4], cmd[-1].partition("==")[2]
        if self.stuck and not exact:
            self.installed[python] = "half"
            raise subprocess.TimeoutExpired(cmd, timeout)
        self.installed[python] = exact or "2026.12.20"
        return done()


@pytest.fixture
def machine(monkeypatch):
    m = Machine()
    maintenance._version_lately.cache_clear()
    monkeypatch.setattr(maintenance, "_run", m.run)
    monkeypatch.setattr(maintenance, "spotdl_python", lambda: "spotdl-python")
    monkeypatch.setattr(maintenance.shutil, "which", lambda name: f"/bin/{name}" if m.uv else None)
    return m


@pytest.mark.parametrize("pip", [True, False])
def test_the_update_reaches_both_environments(machine, pip):
    machine.pip = pip           # an environment that uv made has none
    result = maintenance.update_ytdlp()
    assert result == {"before": "2026.8.19", "after": "2026.12.20", "ok": True, "error": "", "restart_required": True,
                      "spotdl": {"ok": True, "error": "", "before": "2026.8.19", "after": "2026.12.20"}}
    # spotdl's own pins stay: only yt-dlp itself, without the extras the app asks for.
    installs = [c for c in machine.asked if "install" in c and (c[1] == "-m") == pip]
    assert [c[-1] for c in installs] == [maintenance.YTDLP_SPEC, "yt-dlp"]


@pytest.mark.parametrize("pip", [True, False])
def test_a_new_version_that_doesnt_start_is_taken_back(machine, pip):
    machine.pip, machine.dont_start = pip, {"2026.12.20"}
    result = maintenance.update_ytdlp()
    for r in (result, result["spotdl"]):
        assert not r["ok"] and r["after"] == r["before"] == "2026.8.19"
        assert "yt-dlp 2026.12.20 doesn't start" in r["error"] and "(2026.8.19) is back" in r["error"]
    assert not result["restart_required"]
    # Reinstalled whatever pip thinks is there, then what that version needs beside it
    back = [c for c in machine.asked if c[-1].endswith("==2026.8.19") and c[0] != "spotdl-python"
            and "spotdl-python" not in c and (c[1] == "-m") == pip]
    assert [c[-1] for c in back] == ["yt-dlp==2026.8.19", maintenance.YTDLP_SPEC + "==2026.8.19"]
    assert "--force-reinstall" in back[0] and "--no-deps" in back[0] and "--no-deps" not in back[1]


def test_an_update_that_takes_too_long_is_an_answer_not_a_crash(machine):
    # It was a bare HTTP 500, after pip had perhaps taken the old version out
    machine.stuck, machine.dont_start = True, {"half"}
    result = maintenance.update_ytdlp()
    assert not result["ok"] and result["after"] == "2026.8.19"
    assert "longer than 5 minutes" in result["error"] and "is back" in result["error"]


def test_a_version_that_cant_be_put_back_is_said(machine):
    machine.dont_start = {"2026.8.19", "2026.12.20"}
    result = maintenance.update_ytdlp()
    assert not result["ok"] and "couldn't be put back" in result["error"]


def test_an_update_that_fails_says_why_and_asks_for_no_restart(machine):
    machine.works = False
    result = maintenance.update_ytdlp()
    assert not result["ok"] and not result["restart_required"] and result["after"] == "2026.8.19"
    assert result["error"].endswith("no space left on device") and len(result["error"]) == 500


def test_without_pip_or_uv_nothing_is_updated(machine, monkeypatch, tmp_path):
    machine.pip = machine.uv = False
    monkeypatch.setattr(maintenance, "sys", SimpleNamespace(executable=str(tmp_path / "python"), platform=sys.platform))
    machine.installed[str(tmp_path / "python")] = "2026.8.19"
    result = maintenance.update_ytdlp()
    assert not result["ok"] and "No module named pip" in result["error"]


def test_versions_see_an_update_this_server_hasnt_loaded(machine, monkeypatch):
    import yt_dlp.version

    monkeypatch.setattr(yt_dlp.version, "__version__", "2026.08.19")
    monkeypatch.setattr(maintenance, "_deno_version", lambda: "2.9.0")
    v = maintenance.versions()
    assert (v["yt_dlp"], v["yt_dlp_loaded"], v["restart_required"]) == ("2026.8.19", "2026.8.19", False)
    assert v["spotdl_yt_dlp"] == "2026.8.19" and v["deno"] == "2.9.0"
    maintenance.update_ytdlp()
    v = maintenance.versions()
    assert (v["yt_dlp"], v["yt_dlp_loaded"], v["restart_required"]) == ("2026.12.20", "2026.8.19", True)


def test_versions_are_asked_for_once_a_minute(machine, monkeypatch):
    clock = [600.0]
    monkeypatch.setattr(maintenance, "_deno_version", lambda: None)
    monkeypatch.setattr(maintenance.time, "monotonic", lambda: clock[0])
    maintenance.versions()
    assert len(machine.asked) == 3                  # each one starts a Python
    clock[0] += 50
    maintenance.versions()
    assert len(machine.asked) == 3
    clock[0] += 20
    maintenance.versions()
    assert len(machine.asked) == 6


def test_a_python_that_isnt_there_has_no_version(monkeypatch):
    def gone(cmd, timeout):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(maintenance, "_run", gone)
    assert maintenance._package_version("no-such-python", "yt-dlp") is None


def test_the_newest_version_is_unknown_when_pypi_doesnt_answer(monkeypatch):
    def broken(url, timeout):
        raise OSError("offline")

    monkeypatch.setattr(maintenance.urllib.request, "urlopen", broken)
    assert maintenance.latest_ytdlp() is None
