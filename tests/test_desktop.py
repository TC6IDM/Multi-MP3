"""Multi-MP3 as an app (#28): the icon by the clock, the server behind it, and what a browser installs."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import web_app

ROOT = Path(__file__).resolve().parent.parent
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
POWERSHELL = shutil.which("powershell")


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def env(tmp_path):
    return {**os.environ, "OUTPUT_DIR": str(tmp_path / "downloads"), "LINKS_FILE": str(tmp_path / "links.txt"),
            "NOTIFY_URL": "", "WEB_USERNAME": "", "WEB_PASSWORD": "", "ALLOWED_HOSTS": ""}


def _answers(port: int) -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).close()
        return True
    except OSError:
        return False


def _wait_for(port: int, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 60
    while not _answers(port):
        assert process.poll() is None and time.monotonic() < deadline
        time.sleep(0.2)


def test_a_browser_can_install_the_page():
    # Not as a context manager: that would run the server's start-up on the real library
    client = TestClient(web_app.app, base_url="http://localhost")
    assert 'rel="manifest" href="/static/manifest.webmanifest"' in client.get("/").text
    answer = client.get("/static/manifest.webmanifest")
    assert answer.status_code == 200 and "manifest+json" in answer.headers["content-type"]
    manifest = json.loads(answer.text)
    assert manifest["start_url"] == "/" and manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        png = client.get(icon["src"]).content
        size = "x".join(str(int.from_bytes(png[at:at + 4], "big")) for at in (16, 20))
        assert png[:4] == b"\x89PNG" and size == icon["sizes"], icon
    assert client.get("/static/icons/apple-touch-icon.png").status_code == 200
    # Listen has an icon of its own, which opens there and not on Links (#330)
    assert 'rel="manifest" href="/static/listen.webmanifest"' in client.get("/listen").text
    listen = json.loads(client.get("/static/listen.webmanifest").text)
    assert listen["start_url"] == listen["id"] == "/listen" and listen["icons"] == manifest["icons"]


@pytest.mark.slow
def test_the_server_stops_when_its_input_closes(tmp_path, env, port):
    server = subprocess.Popen([sys.executable, "-m", "src.desktop", "--port", str(port)], cwd=ROOT, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait_for(port, server)
        server.stdin.close()
        assert server.wait(30) == 0
    finally:
        server.kill()
    said = (tmp_path / "downloads" / ".web" / "server.log").read_text(encoding="utf-8")
    assert "Uvicorn running on" in said and "Finished server process" in said


@pytest.mark.slow
def test_what_it_starts_doesnt_wait_for_that_input():
    # On Windows, a program that inherits a pipe somebody is reading hangs at its start: every spotdl would have
    code = ("import os, subprocess, sys, threading, time\n"
            "from src.desktop import _own_input\n"
            "mine = _own_input()\n"
            "threading.Thread(target=os.read, args=(mine, 1), daemon=True).start()\n"
            "time.sleep(0.5)\n"
            "child = 'import sys; print(repr(sys.stdin.read()))'\n"
            "asked = subprocess.run([sys.executable, '-c', child], stdout=subprocess.PIPE, text=True, timeout=20)\n"
            "print(asked.stdout)\n"
            "sys.stdout.flush(); os._exit(0)\n")
    asked = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True)
    try:
        assert asked.wait(40) == 0 and asked.stdout.read().strip() == "''"
    finally:
        asked.kill()
        asked.stdin.close()
        asked.stdout.close()


@pytest.mark.slow
@pytest.mark.skipif(os.name != "nt", reason="the icon is for Windows")
@pytest.mark.parametrize("script", [*ROOT.glob("*.ps1"), *(ROOT / "installer").glob("*.ps1")], ids=lambda p: p.name)
def test_a_script_has_no_mistakes_in_it(script):
    check = ("$wrong = $null; [void][Management.Automation.Language.Parser]::ParseFile("
             "$env:SCRIPT, [ref]$null, [ref]$wrong); $wrong; exit $wrong.Count")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-Command", check], capture_output=True, text=True,
                          env={**os.environ, "SCRIPT": str(script)})
    assert done.returncode == 0, done.stdout


@pytest.mark.slow
@pytest.mark.skipif(os.name != "nt", reason="the icon is for Windows")
def test_the_icon_shows_what_the_server_says(tmp_path):
    """The real function of tray.ps1, with a made-up icon and a server that also prints something else (#390)."""
    tray = (ROOT / "tray.ps1").read_text(encoding="utf-8")
    shows = tray[tray.index("function Show-Notices"):tray.index("$script:opened")]
    (tmp_path / "server.py").write_text(
        "import sys; sys.path.insert(0, sys.argv[1])\nfrom src.desktop import notice\n"
        "print('not JSON at all', flush=True); print('3', flush=True)\n"
        "notice('Zoë’s iPhone is up to date', '12 songs went over.')\nnotice('Second', 'Text')\n", encoding="utf-8")
    (tmp_path / "try.ps1").write_text("""$ErrorActionPreference = "Stop"
$start = New-Object Diagnostics.ProcessStartInfo $env:PY, "-X utf8 `"$PSScriptRoot\\server.py`" `"$env:ROOT`""
$start.UseShellExecute = $false; $start.CreateNoWindow = $true; $start.RedirectStandardOutput = $true
$server = [Diagnostics.Process]::Start($start)
$script:line = $server.StandardOutput.ReadLineAsync()
$script:shown = @()
$icon = New-Object PSObject
$icon | Add-Member ScriptMethod ShowBalloonTip { $script:shown += "$($args[1])|$($args[2])" }
""" + shows + """
$until = (Get-Date).AddSeconds(40)
while ($script:line -and (Get-Date) -lt $until) { Show-Notices; Start-Sleep -Milliseconds 50 }
[IO.File]::WriteAllLines("$PSScriptRoot\\shown.txt", $script:shown)
""", encoding="utf-8-sig")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "try.ps1")],
                          capture_output=True, text=True, timeout=90,
                          env={**os.environ, "PY": sys.executable, "ROOT": str(ROOT)})
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "shown.txt").read_text(encoding="utf-8").splitlines() == [
        "Zoë’s iPhone is up to date|12 songs went over.", "Second|Text"]


@pytest.mark.slow
@pytest.mark.skipif(os.name != "nt" or not PYTHON.exists() or not os.environ.get("CI"),
                    reason="shows an icon by the clock: only on a computer nobody sits at")
def test_the_icon_runs_the_server_and_takes_it_along(env, port):
    tray = subprocess.Popen([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tray.ps1"),
                             "-Hidden", "-Port", str(port), "-QuitAfter", "25"], env=env, stdin=subprocess.DEVNULL)
    try:
        _wait_for(port, tray)
        assert tray.wait(90) == 0 and not _answers(port)
    finally:
        tray.kill()
