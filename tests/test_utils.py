"""Finding spotdl and deno, and the other small helpers — offline."""

import logging
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from src import tools, utils

LOG = logging.getLogger("test-utils")
EXE = ".exe" if os.name == "nt" else ""


@pytest.fixture
def nothing_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    return tmp_path


def test_what_the_set_up_fetched_is_found_after_what_is_there(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("PATH", "mine")
    tools.use_own_tools()
    assert os.environ["PATH"] == "mine"
    (tmp_path / ".tools").mkdir()
    tools.use_own_tools()
    assert os.environ["PATH"].split(os.pathsep) == ["mine", str(tmp_path / ".tools")]


def _program(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return str(path)


def test_spotdl_is_looked_for_in_order(nothing_installed, monkeypatch):
    assert tools.spotdl_command() is None and tools.spotdl_python() is None
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    assert tools.spotdl_command() == "/usr/bin/spotdl"
    own = _program(nothing_installed / ".venv-spotdl" / ("Scripts" if EXE else "bin") / f"spotdl{EXE}")
    assert tools.spotdl_command() == own
    monkeypatch.setenv("SPOTDL_BIN", " /opt/spotdl/bin/spotdl ")
    assert tools.spotdl_command() == "/opt/spotdl/bin/spotdl"


def test_spotdls_python_is_the_one_beside_it(nothing_installed, monkeypatch):
    # Without it a run has no handshake: no skip list, and no exact record.
    folder = nothing_installed / "tool" / "bin"
    monkeypatch.setenv("SPOTDL_BIN", _program(folder / "spotdl"))
    assert tools.spotdl_python() is None                    # pipx, a system package
    python = _program(folder / "python3")
    assert tools.spotdl_python() == python
    monkeypatch.setenv("SPOTDL_PYTHON", "/elsewhere/python")
    assert tools.spotdl_python() == "/elsewhere/python"


def test_child_tools_find_our_deno_first(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "deno_path", lambda: str(tmp_path / "wheel" / "deno"))
    monkeypatch.setenv("PATH", "before")
    assert tools.subprocess_env()["PATH"] == f"{tmp_path / 'wheel'}{os.pathsep}before"
    assert os.environ["PATH"] == "before"                   # the app's own stays as it was
    monkeypatch.setattr(tools, "deno_path", lambda: None)
    assert tools.subprocess_env()["PATH"] == "before"


@pytest.fixture
def root_logger():
    """The root logger, put back as it was."""
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    yield root
    for handler in [h for h in root.handlers if h not in before]:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)


def test_the_log_stops_growing(tmp_path, monkeypatch, root_logger):
    monkeypatch.setattr(utils, "LOG_BYTES", 2_000)
    (tmp_path / "spotdl.log").write_text("from an older version\n", encoding="utf-8")
    # pytest has handlers on the root logger already, which made basicConfig do nothing
    assert root_logger.handlers
    log = utils.setup_logging(tmp_path)
    assert "from an older version" in (tmp_path / "multi-mp3.log").read_text(encoding="utf-8")
    for i in range(200):
        log.info(f"✅ song {i}")
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["multi-mp3.log", "multi-mp3.log.1", "multi-mp3.log.2", "multi-mp3.log.3"]
    assert all(p.stat().st_size <= 2_000 for p in tmp_path.iterdir())
    assert "✅ song 199" in (tmp_path / "multi-mp3.log").read_text(encoding="utf-8")


def test_child_tools_get_none_of_the_secrets(monkeypatch):
    # Every one .env-example lists that is a password, a token or an address only we may post to
    example = (tools.PROJECT_ROOT / ".env-example").read_text(encoding="utf-8")
    names = r"^#?\s*(\w*(?:PASSWORD|USERNAME|TOKEN|SECRET|CLIENTID|NOTIFY_URL|YTDLP_OPTS)\w*)="
    ours = re.findall(names, example, re.M)
    assert {"WEB_PASSWORD", "NOTIFY_URL", "CLIENTSECRET"} <= set(ours)
    for name in ours:
        monkeypatch.setenv(name, "hunter2")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy")
    env = tools.subprocess_env()
    assert "hunter2" not in env.values() and env["HTTPS_PROXY"] == "http://proxy"
    assert os.environ["WEB_PASSWORD"] == "hunter2"


def test_deno_comes_from_the_wheel_or_from_path(monkeypatch):
    found = tools.deno_path.__wrapped__
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    assert Path(found()).is_file()                          # the wheel that uv.lock pins
    monkeypatch.setitem(sys.modules, "deno", None)          # not installed
    assert found() == "/usr/bin/deno"


@pytest.mark.parametrize("url, provider", [
    ("https://open.spotify.com/playlist/x", "spotify"),
    ("https://soundcloud.com/a/sets/b", "soundcloud"),
    ("https://www.youtube.com/playlist?list=x", "youtube"),
    ("https://youtu.be/x", "youtube"),
    ("https://example.com/playlist/x", None),
])
def test_whose_link_it_is(url, provider):
    assert utils.provider_for(url) == provider


def test_spotify_credentials_count_only_as_a_pair(monkeypatch):
    monkeypatch.setenv("CLIENTID", " id ")
    assert utils.get_spotify_creds(LOG) == ("", "")
    monkeypatch.setenv("CLIENTSECRET", "secret")
    assert utils.get_spotify_creds(LOG) == ("id", "secret")


def test_a_file_that_cant_be_replaced_stays_and_leaves_no_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "new folder" / "record.json"
    utils.write_safely(path, b"one")
    waits = []
    monkeypatch.setattr(utils.time, "sleep", waits.append)
    replace, busy = os.replace, [PermissionError("open elsewhere")] * 2

    def sometimes(src, dst):
        if busy:
            raise busy.pop()
        replace(src, dst)

    monkeypatch.setattr(os, "replace", sometimes)
    utils.write_safely(path, b"two")
    assert path.read_bytes() == b"two" and len(waits) == 2
    busy += [PermissionError("open elsewhere")] * 99
    with pytest.raises(PermissionError):
        utils.write_safely(path, b"three")
    assert path.read_bytes() == b"two" and os.listdir(path.parent) == ["record.json"]
