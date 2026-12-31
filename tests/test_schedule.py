"""schedule.ps1: the daily sync in Windows' Task Scheduler (#15)."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
pytestmark = [pytest.mark.slow, pytest.mark.timeout(300),
              pytest.mark.skipif(os.name != "nt", reason="Windows' own scheduler")]


@pytest.fixture
def app(tmp_path):
    """The script in a folder with an awkward name, beside a main.py that only writes down its arguments."""
    folder = tmp_path / "it's the app"
    (folder / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copy(ROOT / "schedule.ps1", folder)
    (folder / "main.py").write_text("import json, sys, pathlib\n"
                                    "pathlib.Path('asked.json').write_text(json.dumps(sys.argv[1:]))\n")
    return folder


def _run(folder, *args):
    # A second or two, but on GitHub's Windows one never answered, in a minute (#362). A script that
    # hangs does it twice.
    for last in (False, True):
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                   str(folder / "schedule.ps1"), *args], timeout=45,
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
            break
        except subprocess.TimeoutExpired:
            if last:
                raise
    return done.returncode, done.stdout + done.stderr


def test_without_the_set_up_it_says_what_to_run(app):
    code, said = _run(app, "-WhatIf")
    assert code == 1 and "setup.ps1" in said


@pytest.mark.skipif(not (VENV / "Scripts" / "python.exe").exists(), reason="needs .venv")
def test_what_it_would_set_up_works(app):
    # Only looked at, never registered: on somebody's own computer that would be a real daily download
    shutil.copy(VENV / "Scripts" / "python.exe", app / ".venv" / "Scripts")
    shutil.copy(VENV / "pyvenv.cfg", app / ".venv")
    code, said = _run(app, "-WhatIf", "-At", "21:30", "-LinksFile", "my list.txt")
    said = " ".join(said.split())
    assert code == 0 and "every day at 21:30" in said, said
    command = re.search(r'powershell\.exe (-NoProfile .*? -Command ".*?")', said)
    assert command, said
    subprocess.run(f"powershell.exe {command[1]}", cwd=app, check=True, timeout=60)
    assert json.loads((app / "asked.json").read_text()) == ["--skip-if-busy", "-i", "my list.txt"]


@pytest.mark.skipif(not os.environ.get("CI"), reason="registers a real task: only on a computer that is thrown away")
def test_it_is_registered_and_removed(app):
    (app / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    code, said = _run(app, "-At", "03:15")
    assert code == 0 and "Every day at 03:15" in said, said
    code, said = _run(app, "-Remove")
    assert code == 0 and "is off" in said, said
    assert "no daily sync" in _run(app, "-Remove")[1]
