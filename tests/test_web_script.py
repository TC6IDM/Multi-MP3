"""web.ps1 and web.sh start the real page, on a library of their own."""

import contextlib
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"
SHELL = shutil.which("powershell" if WINDOWS else "bash")
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
pytestmark = [pytest.mark.slow,
              pytest.mark.skipif(SHELL is None or not PYTHON.exists(), reason="needs a shell and .venv")]


def _command(root: Path, port: int) -> list[str]:
    if WINDOWS:
        return [str(SHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / "web.ps1"),
                "-NoBrowser", "-Port", str(port)]
    return [str(SHELL), str(root / "web.sh"), "--no-browser", "--port", str(port)]


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(tmp_path, port, *more, **settings):
    env = {**os.environ, "OUTPUT_DIR": str(tmp_path / "downloads"), "LINKS_FILE": str(tmp_path / "links.txt"),
           "NOTIFY_URL": "", "WEB_USERNAME": "", "WEB_PASSWORD": "", "ALLOWED_HOSTS": "", **settings}
    with open(tmp_path / "said.txt", "wb") as said:
        return env, subprocess.Popen([*_command(ROOT, port), *more], cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
                                     stdout=said, stderr=subprocess.STDOUT)


def _wait_for(tmp_path, port, process):
    deadline = time.monotonic() + 40
    while True:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).close()
            return
        except urllib.error.HTTPError:      # on, and it asks for a login
            return
        except OSError:
            assert process.poll() is None and time.monotonic() < deadline, (tmp_path / "said.txt").read_text()
            time.sleep(0.2)


def _end(*processes):
    for first in processes:
        with contextlib.suppress(psutil.NoSuchProcess):
            for p in [*psutil.Process(first.pid).children(recursive=True), first]:
                with contextlib.suppress(psutil.NoSuchProcess):
                    p.kill()
        first.wait(10)


@pytest.mark.skipif(not WINDOWS, reason="only web.ps1 has it")
def test_restart_replaces_a_copy_that_does_nothing(tmp_path, port):
    _, first = _start(tmp_path, port)
    again = None
    try:
        _wait_for(tmp_path, port, first)
        _, again = _start(tmp_path, port, "-Restart", WEB_USERNAME="me", WEB_PASSWORD="secret")
        first.wait(40)                      # its server was closed
        _wait_for(tmp_path, port, again)
        # This one asks for a login, so nobody can tell whether it is busy
        env, third = _start(tmp_path, port, "-Restart")
        assert third.wait(40) == 0 and again.poll() is None
        assert "Not started again" in (tmp_path / "said.txt").read_text(errors="replace")
    finally:
        _end(*filter(None, (first, again)))


def test_it_starts_on_this_computer_only_and_a_second_one_steps_aside(tmp_path, port):
    env, first = _start(tmp_path, port)
    try:
        _wait_for(tmp_path, port, first)
        assert f"http://127.0.0.1:{port}" in (tmp_path / "said.txt").read_text(errors="replace")
        second = subprocess.run(_command(ROOT, port), cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30)
        assert second.returncode == 0 and "already uses port" in second.stdout
    finally:
        _end(first)


def test_without_the_set_up_it_says_what_to_run(tmp_path, port):
    shutil.copy(ROOT / ("web.ps1" if WINDOWS else "web.sh"), tmp_path)
    done = subprocess.run(_command(tmp_path, port), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 1 and ("setup.ps1" if WINDOWS else "uv sync --extra web") in done.stdout + done.stderr
