"""The names under downloads/, and the covers saved there — offline."""

import logging
import re
import threading
from pathlib import Path

import pytest

from src import covers, layout
from src.covers import save_cover
from src.layout import icon_for
from src.state import StateStore

LOG = logging.getLogger("test-layout")
ROOT = Path(__file__).parent.parent


def test_every_name_is_in_claude_mds_table():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    table = re.search(r"^## downloads/ layout\n+```\n(.*?)^```", text, re.M | re.S)
    assert table
    written = set(re.findall(r"^[├└]── ([._][\w-]+)/", table[1], re.M))
    assert written == {v for k, v in vars(layout).items() if k.endswith("_DIR")}
    assert f"{layout.SET_ASIDE}/" in table[1]


def test_nobody_else_writes_the_names():
    names = "|".join(re.escape(v) for k, v in vars(layout).items() if k.endswith("_DIR") or k == "SET_ASIDE")
    files = [ROOT / "main.py", ROOT / "web_app.py", *(ROOT / "src").rglob("*.py")]
    again = [f.name for f in files if f.name != "layout.py"
             and re.search(rf"[\"'](?:{names})[\"'/]", f.read_text(encoding="utf-8"))]
    assert again == []


class Reply:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, limit):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data[:limit]


@pytest.fixture
def st(tmp_path):
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/album/x")
    st.update_meta(folder="Artist/Album")
    return st


def _serve(monkeypatch, data):
    asked = []
    monkeypatch.setattr(covers, "urlopen", lambda req, timeout: asked.append(req.full_url) or Reply(data))
    return asked


def test_a_cover_is_fetched_once_and_named_after_the_folder(tmp_path, monkeypatch, st):
    asked = _serve(monkeypatch, b"jpg")
    for signature in "ab":                                  # YouTube's changes with every request
        save_cover(st, f"https://x/y.jpg?sqp={signature}", LOG)
    assert icon_for(tmp_path, "Artist/Album").read_bytes() == b"jpg"
    assert [p.name for p in (tmp_path / ".icons").iterdir()] == ["Album.jpg"]
    assert asked == ["https://x/y.jpg?sqp=a"]


def test_another_picture_at_the_source_replaces_the_cover(tmp_path, monkeypatch, st):
    icon = icon_for(tmp_path, st.folder)
    icon.parent.mkdir()
    icon.write_bytes(b"from before the record knew")
    asked = _serve(monkeypatch, b"new")
    save_cover(st, "https://x/one.jpg", LOG)                # which one it is can't be told: kept
    assert asked == [] and icon.read_bytes() == b"from before the record knew"
    save_cover(StateStore(tmp_path).load("spotify", st.key), "https://x/two.jpg", LOG)
    assert asked == ["https://x/two.jpg"] and icon.read_bytes() == b"new"


@pytest.mark.parametrize("reply", [OSError("connection reset"), b"x" * (covers.MAX_BYTES + 1)])
def test_a_cut_or_endless_cover_leaves_the_old_one(tmp_path, monkeypatch, st, reply):
    _serve(monkeypatch, reply)
    save_cover(st, "https://x/y.jpg", LOG)
    assert list((tmp_path / ".icons").iterdir()) == [] and st.cover == ""


def test_covers_come_over_https_only(tmp_path, monkeypatch, st):
    asked = _serve(monkeypatch, b"jpg")
    for url in ("http://x/y.jpg", (tmp_path / "secret").as_uri(), "ftp://x/y.jpg"):
        save_cover(st, url, LOG)
    assert asked == [] and not (tmp_path / ".icons").exists()


@pytest.mark.parametrize("data, uri", [
    (b"\xff\xd8\xffx", "data:image/jpeg;base64,/9j/eA=="), (b"<html>", ""), (OSError("reset"), "")])
def test_a_picture_for_the_page_itself(monkeypatch, data, uri):
    asked = _serve(monkeypatch, data)
    assert covers.as_data_uri("https://x/y.jpg", LOG) == uri and len(asked) == 1
    assert covers.as_data_uri("file:///etc/passwd", LOG) == covers.as_data_uri(None, LOG) == "" and len(asked) == 1


def test_no_cover_is_fetched_after_stop(tmp_path, st):
    cancel = threading.Event()
    cancel.set()
    save_cover(st, "https://x/y.jpg", LOG, cancel)
    assert not (tmp_path / ".icons").exists()
