"""Bodies the page never sends: each one is refused in a sentence, and changes nothing (#157)."""

import json

import pytest
from fastapi.testclient import TestClient

import web_app
from src.job_manager import JobManager
from src.state import DONE, StateStore
from src.web_input import MAX_BODY, MAX_ENTRIES, MAX_TEXT

LINK = "https://soundcloud.com/a/sets/b"
HALF_A_CHARACTER = chr(0xD800)      # JSON can say it, and no file can hold it


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    monkeypatch.setattr(web_app, "DEFAULT_LINKS", tmp_path / "links.txt")
    monkeypatch.setattr(web_app, "_launch", lambda job: None)
    (tmp_path / "links.txt").write_text(LINK, encoding="utf-8")
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.sync_tracks([{"key": "1", "index": 1, "id": "1", "title": "One"}])
    st.mark("1", DONE)
    # Not the default, which raises here what a real server answers with a 500
    return TestClient(web_app.app, base_url="http://localhost:8080", raise_server_exceptions=False)


@pytest.mark.parametrize("method, url, body, where", [
    ("PUT", "/api/links", {"entries": ["x"]}, "entries.0"),
    ("PUT", "/api/links", {"entries": "x"}, "entries"),
    ("PUT", "/api/links", {"entries": [{"line": 0}]}, "entries.0.url"),
    ("PUT", "/api/links", {"entries": [{"url": LINK, "line": "first"}]}, "entries.0.line"),
    ("PUT", "/api/links", {"entries": [{"url": LINK}] * (MAX_ENTRIES + 1)}, "entries"),
    ("PUT", "/api/links", {"text": 5}, "text"),
    ("PUT", "/api/links", {"text": "x" * (MAX_TEXT + 1)}, "text"),
    ("PUT", "/api/links", {"text": HALF_A_CHARACTER}, "text"),
    ("PUT", "/api/links", {}, "send text or entries"),           # this one emptied the file
    ("POST", "/api/links/parse", {"text": ["x"]}, "text"),
    ("POST", "/api/links/parse", [], "dictionary"),
    ("POST", "/api/jobs", {"providers": 5}, "providers"),
    ("POST", "/api/jobs", {"providers": [["soundcloud"]]}, "providers.0"),
    ("POST", "/api/jobs", {"links": [LINK]}, "links"),
    ("POST", "/api/jobs", {"speed": {}}, "speed"),
    ("POST", "/api/state/reset", {"targets": "all"}, "targets"),
    ("POST", "/api/state/reset", {"targets": [{"provider": "soundcloud"}]}, "targets.0.key"),
    ("POST", "/api/state/reset", {"target": []}, "target"),      # and this one reset every playlist
    ("POST", "/api/state/retry", {"targets": [5]}, "targets.0"),
])
def test_a_body_of_the_wrong_shape_is_refused_in_a_sentence(client, tmp_path, method, url, body, where):
    if url == "/api/links":
        body = {"version": client.get(url).json()["version"], **body}
    r = client.request(method, url, content=json.dumps(body), headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert isinstance(detail, str) and where in detail and len(detail) < 200
    assert (tmp_path / "links.txt").read_text(encoding="utf-8") == LINK
    assert not JobManager().is_running()
    assert StateStore(tmp_path).load("soundcloud", web_app.links_file.entries(LINK)[0].key).track("1")["status"] == DONE


def test_something_that_isnt_json(client):
    r = client.post("/api/jobs", content="{links", headers={"content-type": "application/json"})
    assert (r.status_code, r.json()["detail"]) == (422, "The request isn't valid JSON.")


@pytest.mark.parametrize("chunked", [False, True])
def test_a_body_over_the_limit_is_refused(client, tmp_path, chunked):
    big = b'{"text": "' + b"x" * MAX_BODY + b'"}'
    content = (big[i:i + 65536] for i in range(0, len(big), 65536)) if chunked else big
    r = client.post("/api/links/parse", content=content, headers={"content-type": "application/json"})
    assert r.status_code == 413 and "too much" in r.json()["detail"]


def test_a_reset_with_no_body_is_still_every_playlist(client):
    assert client.post("/api/state/reset").json() == {"reset": 1}
    assert client.post("/api/state/retry", json={}).json()["playlists"] == 1
