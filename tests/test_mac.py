"""The Mac app (mac/, setup.sh): read as text, and setup.sh with stand-ins for what it fetches.
installer.yml really runs it."""

import os
import plistlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
SETUP = (ROOT / "setup.sh").read_text(encoding="utf-8")
BUILD = (ROOT / "mac" / "build.sh").read_text(encoding="utf-8")
APP = (ROOT / "mac" / "main.swift").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8")


def _packed() -> set[str]:
    listed = re.search(r"^FILES=\((.+?)\)$", BUILD, re.M)
    assert listed
    return set(listed[1].split())


def test_the_app_has_every_file_it_needs_and_nothing_of_the_persons_own():
    packed = _packed()
    assert all((ROOT / name).exists() for name in packed)
    docker = {line[1:].rstrip("/") for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
              if line.startswith("!")}
    assert not (docker | {"setup.sh", "README.md", ".env-example", "links.example.txt"}) - packed
    # An update replaces what is in there
    assert not packed & {"links.txt", ".env", "downloads", ".venv", ".venv-spotdl", ".tools"}


def test_a_change_to_anything_in_the_app_is_released():
    push = re.search(r"^  push:.*?^    paths: \[(.+?)\]$", WORKFLOW, re.M | re.S)
    assert push
    listed = {p.strip(' "').removesuffix("/**") for p in push[1].split(",")}
    assert {p for p in _packed() if not p.endswith(".sh")} | {"mac", "*.sh"} <= listed


def test_what_is_fetched_is_pinned():
    urls, sums = re.findall(r"_URL=\$(\w+)/", SETUP), re.findall(r"_SHA256=([0-9a-f]{64})$", SETUP, re.M)
    assert len(urls) == len(sums) == len(set(sums)) == 7
    for where in set(urls):
        base = re.search(rf"^{where}=(\S+)$", SETUP, re.M)
        assert base and re.fullmatch(r"https://github\.com/\S+/releases/download/(?:v|multi-mp3-)?[\d.-]+", base[1])
    # The same uv as on Windows
    windows = re.search(r"/uv/releases/download/([\d.]+)/", (ROOT / "setup.ps1").read_text(encoding="utf-8"))
    assert windows and f"/uv/releases/download/{windows[1]}\n" in SETUP


def test_the_parts_of_the_app_agree():
    info = plistlib.loads((ROOT / "mac" / "Info.plist").read_bytes())
    assert info["LSUIElement"] and info["CFBundleExecutable"] == "Multi-MP3"
    # Compiled for the oldest macOS that it says it runs on
    assert f"-apple-macos{info['LSMinimumSystemVersion']}" in BUILD
    asks = (ROOT / "src" / "new_version.py").read_text(encoding="utf-8")
    assert 'home.appendingPathComponent(".mac-app")' in APP and 'ROOT / ".mac-app"' in asks
    assert "Contents/MacOS/Multi-MP3" in BUILD and "Multi-MP3-mac.dmg" in BUILD


def test_the_app_knows_which_release_it_is():
    pattern = re.search(r's/(__version__ = .+?)/__version__ = ', BUILD)
    assert pattern
    init = (ROOT / "src" / "__init__.py").read_text(encoding="utf-8")
    assert len(re.findall(pattern[1].replace('\\"', '"'), init)) == 1


# ── setup.sh, with stand-ins for the internet and for a Mac ─────────────

STAND_INS = {
    "uname": 'if [ "$1" = -s ]; then echo Darwin; else echo arm64; fi',
    "sysctl": "echo 1",
    # What is asked for, as an archive with that program in it
    "curl": 'while [ "$1" != -o ]; do shift; done; to="$2"; url="$3"; echo "$url" >> "$ASKED"\n'
            'work="$(mktemp -d)"; mkdir "$work/in"\n'
            'case "$url" in */uv-*) cp "$FAKE_UV" "$work/in/uv" ;; '
            '*ffmpeg*) touch "$work/in/ffmpeg" "$work/in/ffprobe" ;; '
            '*rustunes*) touch "$work/in/rustunes" ;; *) touch "$work/in/fpcalc" ;; esac\n'
            'tar -cf "$to" -C "$work/in" .; echo "$url" > "$to.url"',
    "shasum": 'case "$(cat "$3.url")" in */uv-*) n=UV ;; *ffmpeg*) n=FFMPEG ;; '
              '*rustunes*) n=RUSTUNES ;; *) n=FPCALC ;; esac\n'
              'if [ -n "$TAMPERED" ]; then echo "0000  $3"; exit; fi\n'
              'echo "$(grep -m 1 "\\b${n}_SHA256=" setup.sh | cut -d = -f 2)  $3"',
}
UV = """#!/bin/sh
echo "$@" >> "$ASKED"
case "$1" in venv) mkdir -p .venv-spotdl/bin; touch .venv-spotdl/bin/python; chmod +x .venv-spotdl/bin/python ;; esac
"""

on_unix = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="a script for a Mac")


@pytest.fixture
def mac(tmp_path):
    here, bin_, home = tmp_path / "Application Support", tmp_path / "bin", tmp_path / "home"
    for folder in (here, bin_, home):
        folder.mkdir()
    shutil.copy(ROOT / "setup.sh", here)
    for name, does in STAND_INS.items():
        (bin_ / name).write_text(f"#!/bin/bash\n{does}\n")
        (bin_ / name).chmod(0o755)
    (tmp_path / "uv").write_text(UV)

    def run(*args: str, **env: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        asked = tmp_path / "asked.txt"
        asked.write_text("")
        done = subprocess.run(["bash", str(here / "setup.sh"), *args], capture_output=True, text=True, timeout=50, env={
            **os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "HOME": str(home), "ASKED": str(asked),
            "FAKE_UV": str(tmp_path / "uv"), "TAMPERED": "", **env})
        return done, asked.read_text().splitlines()

    run.here, run.home = here, home
    return run


@on_unix
def test_the_set_up_fetches_everything_once_and_keeps_the_settings(mac):
    music = "/tmp/Zoë's \\ music"
    done, asked = mac("--music", music)
    assert done.returncode == 0, done.stderr
    assert sum(a.startswith("https://") for a in asked) == 4 and any(a.startswith("sync --locked") for a in asked)
    assert all(os.access(mac.here / ".tools" / name, os.X_OK) for name in ("uv", "ffmpeg", "ffprobe", "fpcalc"))
    assert (mac.here / ".tools" / "rustunes" / "rustunes").is_file()
    assert dotenv_values(mac.here / ".env")["OUTPUT_DIR"] == music
    shutil.rmtree(music)
    done, asked = mac("--music", "/somewhere/else")
    assert done.returncode == 0 and not [a for a in asked if a.startswith(("https://", "venv"))]
    assert dotenv_values(mac.here / ".env")["OUTPUT_DIR"] == music


@on_unix
def test_songs_go_to_the_music_folder_unless_there_are_some_already(mac):
    assert mac()[0].returncode == 0
    assert dotenv_values(mac.here / ".env")["OUTPUT_DIR"] == str(mac.home / "Music" / "Multi-MP3")
    (mac.here / ".env").unlink()
    (mac.here / "downloads").mkdir()
    assert mac()[0].returncode == 0 and not (mac.here / ".env").exists()


@on_unix
def test_a_download_that_is_something_else_is_not_used(mac):
    done, asked = mac(TAMPERED="yes")
    assert done.returncode == 1 and "isn't the file it should be" in done.stderr
    assert len(asked) == 1 and not (mac.here / ".tools" / "uv").exists()


@on_unix
@pytest.mark.parametrize("script", ["setup.sh", "mac/build.sh", "mac/build-linux.sh", "mac/try.sh"])
def test_a_script_has_no_mistakes_in_it(script):
    assert subprocess.run(["bash", "-n", str(ROOT / script)], capture_output=True).returncode == 0
    if os.environ.get("CI"):            # on Windows, git has to be told
        assert os.access(ROOT / script, os.X_OK)
