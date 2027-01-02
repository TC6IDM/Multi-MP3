"""setup.ps1 and the Windows installer (#269), read as text: installer.yml really runs them."""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ISS = (ROOT / "installer" / "multi-mp3.iss").read_text(encoding="utf-8")
SETUP = (ROOT / "setup.ps1").read_text(encoding="utf-8")


def test_the_installer_has_every_file_the_app_needs():
    packed = {name.replace("\\*", "") for name in re.findall(r'^Source: "\.\.\\(.+?)"', ISS, re.M)}
    assert all((ROOT / name).exists() for name in packed)
    # What Docker gets, and what only Windows uses
    docker = {line[1:].rstrip("/") for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
              if line.startswith("!")}
    scripts = {p.name for p in ROOT.glob("*.ps1")} - {"run.ps1"}        # that one is Docker's
    missing = (docker | scripts | {"Multi-MP3.cmd", "README.md", "links.example.txt"}) - packed
    assert not missing


def test_a_change_to_anything_in_the_installer_is_released():
    # One that is missing here is merged and never reaches the people who use the installer
    workflow = (ROOT / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8")
    push = re.search(r"^  push:.*?^    paths: \[(.+?)\]$", workflow, re.M | re.S)
    assert push
    listed = {p.strip(' "').replace("/**", "\\*") for p in push[1].split(",")}
    packed = set(re.findall(r'^Source: "\.\.\\(.+?)"', ISS, re.M))
    assert {p for p in packed if not p.endswith(".ps1")} <= listed and "*.ps1" in listed


def test_windows_lets_the_set_up_follow_its_own_folder_links():
    # GitHub's Windows installs as an administrator, whose links are trusted: only the text shows it there (#344)
    assert re.search(r"^RedirectionGuard=no$", ISS, re.M)


def test_uninstalling_leaves_what_is_the_persons_own():
    deleted = re.findall(r'^Type: \w+; Name: "(.+?)"', ISS.split("[UninstallDelete]")[1], re.M)
    assert deleted and "{app}\\.venv" in deleted
    assert not [d for d in deleted if re.search(r"links|\.env$|downloads|[*?]", d)]
    assert "Type: dirifempty; Name: \"{app}\"" in ISS and 'filesandordirs; Name: "{app}"' not in ISS


@pytest.mark.skipif(os.name != "nt", reason="needs Windows PowerShell")       # GitHub's Macs have one too
@pytest.mark.parametrize("documents, music", [
    ("C:\\Users\\Zoe\\Documents", "C:\\Users\\Zoe\\Documents\\Multi-MP3"),
    ("C:\\Users\\Zoe\\OneDrive\\Documents", "C:\\Users\\Zoe\\Music\\Multi-MP3")])
def test_new_songs_go_to_documents_but_not_into_onedrive(documents, music):
    function = re.search(r"^function Get-MusicFolder \{.+?^\}", SETUP, re.M | re.S)
    assert function
    script = function[0].replace('[Environment]::GetFolderPath("MyDocuments")', f"'{documents}'")
    said = subprocess.run(["powershell", "-NoProfile", "-Command",
                           f"$env:USERPROFILE = 'C:\\Users\\Zoe'\n{script}\nGet-MusicFolder"],
                          capture_output=True, text=True, timeout=60)
    assert said.stdout.strip() == music


def test_a_set_up_that_exists_keeps_its_folder():
    assert 'if (-not $Music -and -not (Test-Path "downloads")) { $Music = Get-MusicFolder }\n' \
           '    if ($Music -and -not (Test-Path ".env")) {' in SETUP


def test_what_is_fetched_is_pinned():
    urls, sums = re.findall(r'Url = "(.+?)"', SETUP), re.findall(r'Sha256 = "([0-9a-f]{64})"', SETUP)
    assert len(urls) == len(sums) == 4 and all(u.startswith("https://github.com/") and "latest" not in u for u in urls)
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    version = re.search(r'UV_VERSION: "(.+?)"', ci)
    assert version and f"/uv/releases/download/{version[1]}/" in SETUP


def test_the_icon_and_the_installer_agree_on_the_name_that_says_it_runs():
    tray = (ROOT / "tray.ps1").read_text(encoding="utf-8")
    assert "AppMutex=Multi-MP3-tray-8080" in ISS and '"Local\\Multi-MP3-tray-$Port"' in tray and "$Port = 8080" in tray
