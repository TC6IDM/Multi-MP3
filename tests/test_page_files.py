"""The page's scripts and stylesheet: one version at a time (#312)."""

import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

import web_app
from src.page_files import PageFiles

JS = web_app.static_dir / "js"
client = TestClient(web_app.app, base_url="http://localhost:8080")


def _own(text):
    return re.findall(r'(?:src|href)="(/static/(?:js/\w+\.js|style\.css)[^"]*)"', text)


def test_a_page_gets_the_files_it_was_made_with():
    for path in ("/", "/playlist/none"):
        mine = _own(client.get(path).text)
        assert mine
        for address in mine:
            r = client.get(address)
            assert r.status_code == 200 and "immutable" in r.headers["cache-control"], address
            assert r.headers["content-type"].startswith(("text/javascript", "text/css"))
    named = {name for page in web_app.templates_dir.glob("*.html")
             for name in re.findall(r"own\('([^']+)'\)", page.read_text(encoding="utf-8"))}
    assert named == {"style.css", *(f"js/{p.name}" for p in JS.glob("*.js"))}       # none that no page has


def test_a_script_of_another_version_is_refused():
    r = client.get("/static/js/links.js?v=0123456789abcdef")
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store"
    # Another stylesheet is better than none
    r = client.get("/static/style.css?v=0123456789abcdef")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert client.get("/static/js/links.js").headers["cache-control"] == "no-cache"
    assert client.get("/static/manifest.webmanifest").status_code == 200            # the rest is as it was
    assert client.get("/static/js/none.js").status_code == 404


def test_an_update_under_a_running_server_changes_nothing(tmp_path):
    (tmp_path / "js").mkdir()
    (tmp_path / "style.css").write_text("a {}")
    (tmp_path / "js" / "x.js").write_text("old()")
    app = web_app.FastAPI()
    app.mount("/static", files := PageFiles(tmp_path))
    before = files.own("js/x.js")
    (tmp_path / "js" / "x.js").write_text("made('new')")
    assert files.own("js/x.js") == before and TestClient(app).get(before).text == "old()"
    after = PageFiles(tmp_path)         # started again
    app = web_app.FastAPI()
    app.mount("/static", after)
    assert after.own("js/x.js") != before and TestClient(app).get(before).status_code == 404
    assert TestClient(app).get(after.own("js/x.js")).text == "made('new')"


def test_the_scripts_dont_take_each_others_names():
    # They share them. Two of one name, and the second script doesn't run at all.
    for page, want, many in (
            ("index", ["helpers", "common", "links", "live", "pick", "library", "history", "system", "start"], 200),
            ("listen", ["helpers", "listen"], 60)):
        html = (web_app.templates_dir / f"{page}.html").read_text(encoding="utf-8")
        order = re.findall(r"own\('js/(\w+)\.js'\)", html)
        assert order == want
        names = []
        for text in ((web_app.templates_dir / "_head.html").read_text(encoding="utf-8"),
                     *((JS / f"{name}.js").read_text(encoding="utf-8") for name in order)):
            names += re.findall(r"^(?:async )?(?:function|const|let|class) (\w+)", text, re.M)
        assert len(names) > many and {n for n in names if names.count(n) > 1} == set()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_every_script_can_be_read():
    for path in JS.glob("*.js"):
        done = subprocess.run([str(shutil.which("node")), "--check", str(path)], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert "'use strict';" in path.read_text(encoding="utf-8").splitlines()[1:4], path.name
