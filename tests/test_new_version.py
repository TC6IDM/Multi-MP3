"""System's "is there a newer one?" (#308), with GitHub's answers made up."""

import io
import json
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest
from starlette.testclient import TestClient

import web_app
from src import new_version

ROOT = Path(__file__).resolve().parent.parent
NOTES = """For Windows 10 and 11: download **Multi-MP3-setup.exe** below.

## What's Changed
* Pick what {v} is by @TC6IDM in https://github.com/TC6IDM/Multi-MP3/pull/{n}
* Sync claude-workflow 0.40.1: a finished issue by @TC6IDM in https://github.com/TC6IDM/Multi-MP3/pull/304
* Bump yt-dlp from 1 to 2 by @dependabot[bot] in https://github.com/TC6IDM/Multi-MP3/pull/9

**Full Changelog**: https://github.com/TC6IDM/Multi-MP3/compare/a...b
"""


def release(version, days_ago=0.0, commit="c0ffee", **more):
    at = datetime.fromtimestamp(time.time() - days_ago * 86400, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"tag_name": f"v{version}", "created_at": at, "target_commitish": commit,
            "body": NOTES.format(v=version, n=version[-1]), **more}


@pytest.fixture
def github(monkeypatch):
    """What GitHub answers, and how often it was asked."""
    monkeypatch.setenv("UPDATE_CHECK", "1")
    monkeypatch.setattr(new_version, "kind", lambda: "installer")
    monkeypatch.setattr(new_version, "__version__", "2.1.1")

    class GitHub:
        answer: object = [release("2.1.10"), release("2.1.2"), release("2.1.1"), release("2.1.0")]
        asked: list = []

    def urlopen(request, timeout):
        GitHub.asked.append(request)
        if isinstance(GitHub.answer, Exception):
            raise GitHub.answer
        return io.BytesIO(json.dumps(GitHub.answer).encode())

    GitHub.asked = []
    monkeypatch.setattr(new_version, "urlopen", urlopen)
    return GitHub


def test_a_newer_one_is_told_with_what_is_new_since_mine(tmp_path, github):
    a = new_version.look(tmp_path)
    assert (a["state"], a["version"], a["newest"]) == ("newer", "2.1.1", "2.1.10")      # 10 comes after 2
    # Of every version I don't have, without our own housekeeping
    assert a["new"] == ["Pick what 2.1.10 is", "Pick what 2.1.2 is"]
    assert a["url"] == "https://github.com/TC6IDM/Multi-MP3/releases/tag/v2.1.10"


@pytest.mark.parametrize("mine", ["2.1.10", "2.2.0"])
def test_the_newest_or_one_that_isnt_out_yet(tmp_path, github, monkeypatch, mine):
    monkeypatch.setattr(new_version, "__version__", mine)
    a = new_version.look(tmp_path)
    assert (a["state"], a["new"], a["url"]) == ("latest", [], new_version.RELEASES)


def test_github_is_asked_once_a_day_and_told_nothing(tmp_path, github, monkeypatch):
    for _ in range(3):
        assert new_version.look(tmp_path)["state"] == "newer"
    [request] = github.asked
    assert dict(request.header_items()) == {"User-agent": "Multi-MP3", "Accept": "application/vnd.github+json"}
    assert request.data is None and "?per_page=30" in request.full_url
    now = time.time()
    monkeypatch.setattr(new_version.time, "time", lambda: now + 86401)
    new_version.look(tmp_path)
    assert len(github.asked) == 2


def test_the_button_asks_at_once_but_not_every_second(tmp_path, github, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    client = TestClient(web_app.app, base_url="http://localhost")
    github.answer = [release("2.1.1")]
    assert client.get("/api/system/app").json()["state"] == "latest"
    github.answer = [release("2.1.2")]
    now = time.time()
    monkeypatch.setattr(new_version.time, "time", lambda: now + 61)
    assert client.get("/api/system/app").json()["state"] == "latest"
    assert client.get("/api/system/app?check=true").json()["newest"] == "2.1.2"
    client.get("/api/system/app?check=true")
    assert len(github.asked) == 2
    # Without an answer the next press asks again, and what was known stays
    monkeypatch.setattr(new_version.time, "time", lambda: now + 200)
    github.answer = URLError("no address")
    for _ in range(2):
        a = client.get("/api/system/app?check=true").json()
        assert (a["state"], a["answered"]) == ("newer", False)
    assert len(github.asked) == 4


def test_switched_off_it_never_asks(tmp_path, github, monkeypatch):
    monkeypatch.setenv("UPDATE_CHECK", "0")
    assert new_version.look(tmp_path)["state"] == "off" and not github.asked


def test_no_release_yet_and_try_outs_dont_count(tmp_path, github):
    github.answer = [release("3.0.0", draft=True), release("3.0.0", prerelease=True), {"tag_name": "nightly"}]
    assert new_version.look(tmp_path)["state"] == "none"


def test_no_internet_is_said_and_tried_again_an_hour_later(tmp_path, github, monkeypatch):
    github.answer = URLError("no address")
    assert new_version.look(tmp_path)["state"] == "unknown"
    assert new_version.look(tmp_path)["state"] == "unknown" and len(github.asked) == 1
    now = time.time()
    monkeypatch.setattr(new_version.time, "time", lambda: now + 3601)
    github.answer = [release("2.1.2")]
    assert new_version.look(tmp_path)["state"] == "newer"


def test_what_github_said_before_counts_while_it_doesnt_answer(tmp_path, github, monkeypatch):
    new_version.look(tmp_path)
    now = time.time()
    monkeypatch.setattr(new_version.time, "time", lambda: now + 90000)
    for answer in (URLError("no address"), HTTPError("u", 403, "rate limit", {}, None)):     # type: ignore[arg-type]
        github.answer = answer
        assert new_version.look(tmp_path)["newest"] == "2.1.10"
    (tmp_path / ".cache" / "releases.json").write_text("[1", encoding="utf-8")
    assert new_version.look(tmp_path)["state"] == "none"       # refused: it was asked, so not again today


@pytest.mark.parametrize("contained, state", [({"old"}, "newer"), ({"old", "new"}, "latest"), (set(), "newer")])
def test_a_checkout_asks_git(tmp_path, github, monkeypatch, contained, state):
    # Its number stays 2.1.0 for many releases, so that says nothing
    monkeypatch.setattr(new_version, "kind", lambda: "git")
    github.answer = [release("2.1.1", commit="new"), release("2.1.0", commit="old")]
    monkeypatch.setattr(new_version, "_git",
                        lambda *args: 0 if args[0] == "rev-parse" else int(args[2] not in contained))
    a = new_version.look(tmp_path)
    assert a["state"] == state and len(a["new"]) == {"latest": 0}.get(state, 2 - len(contained))


@pytest.mark.parametrize("how", ["docker", "copy", "git"])
def test_without_git_the_dates_of_the_files_say_it(tmp_path, github, monkeypatch, how):
    monkeypatch.setattr(new_version, "kind", lambda: how)
    monkeypatch.setattr(new_version, "_git", lambda *args: None)
    monkeypatch.setattr(new_version, "_files_from", lambda: time.time() - 3 * 86400)
    github.answer = [release("2.1.1", days_ago=5)]
    assert new_version.look(tmp_path)["state"] == "latest"
    github.answer = [release("2.1.2", days_ago=1), release("2.1.1", days_ago=5)]
    (tmp_path / ".cache" / "releases.json").unlink()
    a = new_version.look(tmp_path)
    assert (a["state"], a["new"]) == ("newer", ["Pick what 2.1.2 is"])


def test_a_real_checkout(tmp_path, monkeypatch):
    def git(*args):
        me = ("-c", "user.name=x", "-c", "user.email=x@example.com")
        return subprocess.run(["git", "-C", str(tmp_path), *me, *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "one")
    old = git("rev-parse", "HEAD")
    git("commit", "-q", "--allow-empty", "-m", "two")
    new = git("rev-parse", "HEAD")
    git("checkout", "-q", old)
    monkeypatch.setattr(new_version, "ROOT", tmp_path)
    monkeypatch.setattr(new_version, "in_docker", lambda: False)
    assert new_version.kind() == "git"
    has = new_version._has("git")
    assert [has({"commit": c}) for c in (old, new, "0" * 40, "")] == [True, False, False, False]


@pytest.mark.parametrize("there, how", [(".git", "git"), ("unins000.exe", "installer"),
                                        (".mac-app", "mac"), ("main.py", "copy")])
def test_how_this_copy_got_here(tmp_path, monkeypatch, there, how):
    monkeypatch.setattr(new_version, "ROOT", tmp_path)
    monkeypatch.setattr(new_version, "in_docker", lambda: False)
    (tmp_path / there).touch()
    assert new_version.kind() == how
    monkeypatch.setattr(new_version, "in_docker", lambda: True)
    assert new_version.kind() == "docker"


def test_the_page_gets_it_apart_from_the_rest(tmp_path, github, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    client = TestClient(web_app.app, base_url="http://localhost:8080")
    assert client.get("/api/system/app").json()["newest"] == "2.1.10"


def test_the_installer_tells_the_app_which_release_it_is():
    # It said 2.1.0 whatever was released, so every installed copy would have been told for ever to update
    build = (ROOT / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8").split("\n  release:\n")[0]
    write, iscc = build.index("Set-Content src/__init__.py"), build.index("& $iscc")
    assert build.index("$version = [version]::new") < write < iscc
    pattern = re.search(r"-replace '(.+?)', ", build)
    assert pattern
    init = (ROOT / "src" / "__init__.py").read_text(encoding="utf-8")
    changed, n = re.subn(pattern[1], '__version__ = "9.9.9"', init)
    assert n == 1 and '__version__ = "9.9.9"  ' in changed
