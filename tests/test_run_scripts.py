"""run.ps1 and run.sh, in a folder of their own and with a docker that only writes down what it is asked."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"
SHELL = shutil.which("powershell" if WINDOWS else "bash")
pytestmark = [pytest.mark.slow, pytest.mark.skipif(SHELL is None, reason="no shell to run it with")]


@pytest.fixture
def run(tmp_path):
    """run(*args, build=0, run=0, cwd=…) -> (exit code, what it said, what docker was asked)."""
    app, tools = tmp_path / "the app", tmp_path / "tools"
    app.mkdir()
    tools.mkdir()
    script = "run.ps1" if WINDOWS else "run.sh"
    for name in (script, "links.example.txt"):
        shutil.copy(ROOT / name, app)
    asked = tools / "asked.txt"
    if WINDOWS:
        (tools / "docker.cmd").write_text('@echo off\n>>"%~dp0asked.txt" echo %*\n'
                                          'if "%1"=="build" exit /b %BUILD%\nexit /b %RUN%\n')
    else:
        (tools / "docker").write_text(f'#!/bin/sh\necho "$*" >> "{asked}"\n'
                                      '[ "$1" = build ] && exit $BUILD\nexit $RUN\n')
        (tools / "docker").chmod(0o755)

    def start(*args, build=0, run=0, cwd=app):
        env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "BUILD": str(build), "RUN": str(run)}
        how = [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"] if WINDOWS else [SHELL]
        done = subprocess.run([*how, str(app / script), *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace")
        return done.returncode, done.stdout + done.stderr, asked.read_text().splitlines() if asked.exists() else []

    start.app = app
    return start


def test_options_reach_the_app_with_or_without_a_links_file(run):
    (run.app / "links.txt").write_text("x")
    (run.app / "gym.txt").write_text("x")
    code, said, asked = run("--speed", "fast", "--providers", "youtube")
    assert code == 0, said
    assert "links.txt:/app/input_links.txt:ro" in asked[1]
    assert asked[1].endswith("input_links.txt /app/music --speed fast --providers youtube")
    _, _, asked = run("gym.txt", "--speed", "careful")
    assert "gym.txt:/app/input_links.txt:ro" in asked[3] and asked[3].endswith("/app/music --speed careful")


def test_a_failed_build_runs_nothing(run):
    (run.app / "links.txt").write_text("x")
    code, _, asked = run(build=1)
    assert code == 1 and len(asked) == 1


def test_how_the_run_ended_is_passed_on(run):
    (run.app / "links.txt").write_text("x")
    assert run(run=3)[0] == 3


def test_it_works_from_another_folder(run, tmp_path):
    (run.app / "links.txt").write_text("x")
    (run.app / ".env").write_text("")
    (tmp_path / "mine.txt").write_text("x")
    code, said, asked = run("mine.txt", cwd=tmp_path)
    assert code == 0, said
    assert "the app/downloads:/app/music" in asked[1] and "the app/.env:/app/.env:ro" in asked[1]
    assert "the app" not in asked[1].split("mine.txt:/app/")[0].rsplit(" -v ", 1)[-1]
    assert "links.txt:/app/input_links.txt" in run(cwd=tmp_path)[2][3]
    assert (run.app / "downloads").is_dir() and not (tmp_path / "downloads").exists()


def test_without_a_links_file_it_says_so_before_building(run):
    code, said, asked = run()
    assert code == 1 and "here is an empty one" in said and not asked
    assert (run.app / "links.txt").read_text() == (run.app / "links.example.txt").read_text()
    code, said, asked = run("nope.txt")
    assert code == 1 and "There is no nope.txt here" in said and not asked
