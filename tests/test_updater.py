"""The Windows and the Mac app update themselves (#336), with GitHub and the download made up."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError

import pytest
from fastapi import HTTPException
from starlette.testclient import TestClient

import web_app
from src import new_version, updater
from src.desktop import LastUse
from src.updater import EXIT_CODE, QUIET_FOR, Updater

ROOT = Path(__file__).resolve().parent.parent
NEW = b"the new version" * 1000


@pytest.fixture
def up(tmp_path, monkeypatch):
    """An installed 2.1.1, with 2.1.2 out. up.sent is what the download gives, up.left whether it closed."""
    monkeypatch.setenv("UPDATE_CHECK", "1")
    monkeypatch.setenv("AUTO_UPDATE", "1")
    monkeypatch.setattr(new_version, "kind", lambda: "installer")
    monkeypatch.setattr(new_version, "__version__", "2.1.1")
    monkeypatch.setattr(updater, "FOLDER", tmp_path / "update")
    file = {"name": "Multi-MP3-setup.exe", "digest": f"sha256:{hashlib.sha256(NEW).hexdigest()}"}
    out = [{"tag_name": f"v{v}", "created_at": "2026-12-28T05:00:00Z", "body": "", "assets": [file]}
           for v in ("2.1.2", "2.1.1")]
    monkeypatch.setattr(new_version, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(out).encode()))
    it = Updater()
    it.out, it.sent, it.asked, it.left = out, NEW, [], []       # type: ignore[attr-defined]

    def download(request, timeout):
        it.asked.append(request.full_url)
        if isinstance(it.sent, Exception):
            raise it.sent
        return io.BytesIO(it.sent)
    monkeypatch.setattr(updater, "urlopen", download)
    it.leave = lambda: it.left.append(True)
    return it


def nothing_on() -> None:
    pass


def something_on() -> None:
    raise HTTPException(status_code=409, detail="Wait for the current download to finish first.")


def test_it_gets_our_own_file_and_closes(tmp_path, up):
    assert up.run(tmp_path, nothing_on) and up.left == [True] and up.about()["state"] == "installing"
    assert up.asked == ["https://github.com/TC6IDM/Multi-MP3/releases/download/v2.1.2/Multi-MP3-setup.exe"]
    assert (tmp_path / "update" / "Multi-MP3-setup.exe").read_bytes() == NEW


@pytest.mark.parametrize("sent, says", [(b"something else", "isn't the file GitHub lists"),
                                        (URLError("no address"), "Is the internet working?")])
def test_a_wrong_file_or_none_is_never_opened(tmp_path, up, sent, says):
    up.sent = sent
    assert not up.run(tmp_path, nothing_on) and not up.left
    assert says in up.about()["error"] and up.about()["state"] == "idle"
    assert not [p for p in (tmp_path / "update").iterdir() if p.name != "tried.json"]


def test_not_while_something_is_going_on(tmp_path, up):
    assert not up.run(tmp_path, something_on) and not up.left
    assert up.about()["error"] == "Wait for the current download to finish first."
    # What is there already isn't fetched twice
    assert up.run(tmp_path, nothing_on) and len(up.asked) == 1


def test_a_release_without_our_file_isnt_there_yet(tmp_path, up):
    up.out[0]["assets"] = []
    assert not up.run(tmp_path, nothing_on) and not up.asked and "nothing newer" in up.about()["error"]


def test_by_itself_only_when_nobody_uses_it(tmp_path, up):
    assert not up.look(tmp_path, lambda: QUIET_FOR - 1, nothing_on, nothing_on)
    assert not up.look(tmp_path, lambda: QUIET_FOR, something_on, nothing_on) and not up.asked
    # Somebody comes back while it downloads: nobody asked for it, so nothing is said
    quiet = iter([QUIET_FOR, 0.0])
    assert not up.look(tmp_path, lambda: next(quiet), nothing_on, nothing_on) and up.about()["error"] == ""
    assert up.look(tmp_path, lambda: QUIET_FOR, nothing_on, nothing_on) and up.left == [True]


def test_a_version_that_doesnt_get_in_place_isnt_tried_all_day(tmp_path, up, monkeypatch):
    def look():
        return up.look(tmp_path, lambda: QUIET_FOR, nothing_on, nothing_on)
    assert look() and not look()
    now = time.time()
    monkeypatch.setattr(updater.time, "time", lambda: now + 90000)
    assert look() and up.run(tmp_path, nothing_on)      # the button always tries


@pytest.mark.parametrize("name, how", [("AUTO_UPDATE", "auto"), ("UPDATE_CHECK", "asks")])
def test_switched_off(tmp_path, up, monkeypatch, name, how):
    monkeypatch.setenv(name, "0")
    assert not up.look(tmp_path, lambda: QUIET_FOR, nothing_on, nothing_on) and not up.asked
    assert up.run(tmp_path, nothing_on) is (how == "auto")


def test_other_copies_dont_update_themselves(tmp_path, up, monkeypatch):
    monkeypatch.setattr(new_version, "kind", lambda: "docker")
    assert not up.about()["can"] and not up.run(tmp_path, nothing_on)
    monkeypatch.setattr(new_version, "kind", lambda: "installer")
    up.leave = None                     # started by web.ps1: nobody there to put it in place
    assert not up.about()["can"] and not up.run(tmp_path, nothing_on)


def test_what_went_wrong_last_time_is_told_once(tmp_path, up):
    up.run(tmp_path, nothing_on)
    (tmp_path / "update" / "failed.txt").write_text("The installer of the new version ended with 5.", encoding="utf-8")
    after = Updater()
    after.tidy()
    assert after.about()["error"] == "The installer of the new version ended with 5."
    assert [p.name for p in (tmp_path / "update").iterdir()] == ["tried.json"]
    after.tidy()
    again = Updater()
    again.tidy()
    assert again.about()["error"] == ""


def test_the_page_asks_for_it(tmp_path, up, monkeypatch):
    monkeypatch.setattr(web_app, "updater", up)
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    client = TestClient(web_app.app, base_url="http://localhost")
    assert client.get("/api/system/app").json()["update"] == {"can": True, "auto": True, "state": "idle", "error": ""}
    assert client.post("/api/system/update-app").status_code == 202
    deadline = time.monotonic() + 10
    while not up.left and time.monotonic() < deadline:
        time.sleep(0.02)
    assert up.left == [True]
    # From here on nothing starts
    refused = client.post("/api/system/update-ytdlp")
    assert refused.status_code == 409 and "being updated" in refused.json()["detail"]
    up.leave = None
    assert client.post("/api/system/update-app").status_code == 409


def test_an_open_page_isnt_somebody_using_it():
    import asyncio

    async def app(scope, receive, send):
        seen.append(use.quiet_for())
    seen: list[float] = []
    use = LastUse(app)
    use.at -= 5000
    asyncio.run(use({"type": "http", "path": "/api/status"}, None, None))
    assert seen.pop() >= 5000 and use.quiet_for() >= 5000
    asyncio.run(use({"type": "http", "path": "/api/song"}, None, None))
    assert seen == [0.0] and use.quiet_for() < 5000         # a song that plays is one long request


def test_the_three_of_them_agree():
    tray, mac = ((ROOT / name).read_text(encoding="utf-8") for name in ("tray.ps1", "mac/main.swift"))
    assert f"ExitCode -eq {EXIT_CODE})" in tray and f"code == {EXIT_CODE} " in mac
    assert "--updates" in tray and '"--updates"' in mac
    assert "update\\Multi-MP3-setup.exe" in tray and "update/Multi-MP3-mac.dmg" in mac
    assert "update\\failed.txt" in tray and "update/failed.txt" in mac and updater.FOLDER == ROOT / "update"
    assert re.search(r'Name: "\{app\}\\update"', (ROOT / "installer" / "multi-mp3.iss").read_text(encoding="utf-8"))
    # setup.ps1 takes any program under "<app>\\." for the app itself, still running
    assert not updater.FOLDER.name.startswith(".")


@pytest.mark.slow
def test_the_server_ends_with_the_code_that_says_so(tmp_path):
    code = ("import sys, threading, time, web_app\n"
            "from src import desktop\n"
            "sys.argv = ['desktop', '--port', '0', '--updates']\n"
            "def go():\n"
            "    while web_app.updater.leave is None: time.sleep(0.05)\n"
            "    time.sleep(1)\n"
            "    web_app.updater.leave()\n"
            "threading.Thread(target=go, daemon=True).start()\n"
            "desktop.main()\n")
    env = {**os.environ, "OUTPUT_DIR": str(tmp_path / "downloads"), "LINKS_FILE": str(tmp_path / "links.txt")}
    server = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert server.wait(60) == EXIT_CODE
    finally:
        server.kill()
        server.stdin.close()
