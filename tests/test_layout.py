"""The names under downloads/, and the covers saved there — offline."""

import logging
import re
import threading
from pathlib import Path

from src import covers, layout
from src.covers import save_cover
from src.layout import icon_for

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

    def read(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def test_a_cover_is_fetched_once_and_named_after_the_folder(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(covers, "urlopen", lambda req, timeout: asked.append(req.full_url) or Reply(b"jpg"))
    for _ in range(2):
        save_cover(tmp_path, "Artist/Album", "https://x/y.jpg", LOG)
    assert icon_for(tmp_path, "Artist/Album").read_bytes() == b"jpg"
    assert [p.name for p in (tmp_path / ".icons").iterdir()] == ["Album.jpg"]
    assert asked == ["https://x/y.jpg"]


def test_a_cut_cover_download_leaves_no_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(covers, "urlopen", lambda req, timeout: Reply(OSError("connection reset")))
    save_cover(tmp_path, "Folder", "https://x/y.jpg", LOG)
    assert list((tmp_path / ".icons").iterdir()) == []


def test_no_cover_is_fetched_after_stop(tmp_path):
    cancel = threading.Event()
    cancel.set()
    save_cover(tmp_path, "Folder", "https://x/y.jpg", LOG, cancel)
    assert not (tmp_path / ".icons").exists()
