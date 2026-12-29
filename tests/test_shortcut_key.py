"""The key for a Shortcut on the iPhone (#309): one address, and nothing else."""

import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import web_app
from src import shortcut_key
from src.job_manager import JobManager
from tests.test_web import LINK, client  # noqa: F401

AT = shortcut_key.ADDRESS


@pytest.fixture
def key(client, monkeypatch):  # noqa: F811
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(web_app.asyncio, "sleep", sleep)
    web_app.DEFAULT_LINKS.write_text(f"{LINK}\n#https://soundcloud.com/a/sets/off\n", encoding="utf-8")
    made = client.post("/api/system/shortcut").json()
    made["waited"] = waited
    return made


def _with(key):
    return {"Authorization": f"Bearer {key}"}


def test_the_key_starts_a_run_and_asks_how_it_goes(client, key, monkeypatch):  # noqa: F811
    assert client.get(AT, headers=_with(key["key"])).text == "Nothing has run yet."
    r = client.post(AT, headers=_with(key["key"]))
    assert (r.status_code, r.text) == (200, "Started: 1 playlist.")
    assert r.headers["content-type"].startswith("text/plain")
    assert JobManager().get_job(JobManager().current_job_id).links == [LINK]        # not the one that is off
    assert client.get(AT, headers=_with(key["key"])).text == "Downloading: reading the playlists."
    monkeypatch.setattr(web_app, "_run_now", SimpleNamespace(totals=lambda: {"done": 1034, "total": 1200, "failed": 2}))
    # "Bearer" is easily forgotten in a Shortcut
    assert client.get(AT, headers={"Authorization": key["key"]}).text == "Downloading: 1,034 of 1,200 songs, 2 failed."
    again = client.post(AT, headers=_with(key["key"]))
    assert again.text == "Already running. Downloading: 1,034 of 1,200 songs, 2 failed."
    assert not JobManager().queued() and key["waited"] == []

    monkeypatch.setattr(web_app, "_run_now", None)
    JobManager().complete_job(JobManager().current_job_id, 2, {"done": 1100, "total": 1200, "failed": 100})
    said = client.get(AT, headers=_with(key["key"])).text
    assert said.startswith("Last run, 20") and "Finished, with tracks to do. 1100/1200 tracks" in said


def test_it_waits_behind_another_run(client, key):  # noqa: F811
    client.post("/api/jobs", json={"links": "https://soundcloud.com/a/sets/other"})
    assert client.post(AT, headers=_with(key["key"])).text == "It starts when the run that is going now is done."


def test_nothing_to_download_is_said_in_words(client, key):  # noqa: F811
    web_app.DEFAULT_LINKS.write_text("", encoding="utf-8")
    r = client.post(AT, headers=_with(key["key"]))
    assert (r.status_code, r.text) == (400, "No valid links provided")


@pytest.mark.parametrize("given", ["", "Bearer", "Bearer ", "Bearer mm3_wrong", "Basic bWU6cHc=", "Bearer pässword"])
def test_a_wrong_key_is_refused_and_waits(client, key, given):  # noqa: F811
    headers = {"Authorization": given.encode("latin-1")} if given else {}
    for ask in (client.get, client.post):
        r = ask(AT, headers=headers)
        assert r.status_code == 401 and "doesn't know this key" in r.text
    assert key["waited"] == ([web_app.WRONG_LOGIN_SECONDS] * 2 if given else [])
    assert not JobManager().is_running()


def test_no_key_no_way_in(client, key):  # noqa: F811
    assert client.delete("/api/system/shortcut").json() == {"made": None, "used": None}
    assert client.post(AT, headers=_with(key["key"])).status_code == 401
    assert client.delete("/api/system/shortcut").status_code == 200         # twice is fine
    assert client.post(AT, headers=_with("")).status_code == 401
    kept = web_app.DEFAULT_OUTPUT / ".web" / "shortcut-key.json"
    for damaged in ("", "[]", "{}", '{"sha256": null}'):
        kept.write_text(damaged, encoding="utf-8")
        assert client.post(AT, headers=_with(key["key"])).status_code == 401, damaged


def test_only_its_fingerprint_is_kept(client, key):  # noqa: F811
    kept = (web_app.DEFAULT_OUTPUT / ".web" / "shortcut-key.json").read_text(encoding="utf-8")
    assert key["key"] not in kept and set(json.loads(kept)) == {"sha256", "made"}
    about = client.get("/api/system/shortcut").json()
    assert about["used"] is None and abs(about["made"] - time.time()) < 60 and "key" not in about
    client.get(AT, headers=_with(key["key"]))
    assert client.get("/api/system/shortcut").json()["used"]
    new = client.post("/api/system/shortcut").json()["key"]                 # ends the old one
    assert client.get(AT, headers=_with(key["key"])).status_code == 401
    assert client.get(AT, headers=_with(new)).status_code == 200


def test_with_a_login_the_key_opens_its_own_address_only(client, key):  # noqa: F811
    guarded = TestClient(web_app.BasicAuth(web_app.app, "me", "pw"), base_url="http://localhost:8080")
    assert guarded.get(AT, headers=_with(key["key"])).status_code == 200
    for address in ("/", "/api/status", "/api/jobs", "/api/links", "/api/system/shortcut",
                    f"{AT}/", f"{AT}/x", f"/{AT}"):
        assert guarded.get(address, headers=_with(key["key"])).status_code == 401, address
    assert guarded.post("/api/jobs", headers=_with(key["key"])).status_code == 401
    assert guarded.post("/api/system/shortcut", headers=_with(key["key"])).status_code == 401
    assert guarded.get(AT, auth=("me", "pw")).status_code == 401            # nor is the login a key


def test_another_website_is_still_refused(client, key):  # noqa: F811
    for more in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}, {"Host": "evil.example"}):
        r = client.post(AT, headers={**_with(key["key"]), **more})
        assert r.status_code == 403, more
    assert not JobManager().is_running()
