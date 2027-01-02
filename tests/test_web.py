import asyncio
import base64
import gc
import json
import logging
import re
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

import web_app
from src import notify
from src.event_bus import EventBus
from src.in_use import in_use
from src.job_manager import OVER, QUEUE_LIMIT, JobManager
from src.models import CODE_PARTIAL
from src.state import DONE, FAILED, StateStore

LINK = "https://www.youtube.com/playlist?list=PL1"
LAUNCH = web_app._launch        # the client fixture puts a stand-in in its place


@pytest.fixture
def client(tmp_path, monkeypatch):
    out = tmp_path / "downloads"
    (out / "My Playlist").mkdir(parents=True)
    (out / "My Playlist" / "01 A - Song.mp3").write_bytes(b"ID3fake")
    # A secret just outside the output dir, like the real .env.
    (tmp_path / ".env").write_text("CLIENTSECRET=hunter2", encoding="utf-8")
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", out.resolve())
    monkeypatch.setattr(web_app, "DEFAULT_LINKS", tmp_path / "links.txt")
    # Jobs are created but never actually run in these tests.
    monkeypatch.setattr(web_app, "_launch", lambda job: None)
    return TestClient(web_app.app, base_url="http://localhost:8080")


@pytest.mark.parametrize("url", [
    "/api/files/..%2F.env/download",
    "/api/files/%2e%2e/%2e%2e/.env/download",
    "/api/files/My%20Playlist/..%2F..%2F.env/download",
])
def test_download_cannot_escape_the_output_dir(client, url):
    r = client.get(url)
    assert r.status_code == 404
    assert "hunter2" not in r.text


def test_file_listing_cannot_escape_the_output_dir(client):
    assert client.get("/api/files", params={"path": ".."}).status_code == 404


def test_playlist_page_cannot_escape_the_output_dir(client):
    assert client.get("/playlist/..%2F..").status_code == 404


@pytest.mark.parametrize("name", ["No such one", "My%20Playlist/01%20A%20-%20Song.mp3", ".state", "", "."])
def test_a_playlist_that_isnt_here_is_a_404_page(client, name):
    r = client.get(f"/playlist/{name}")
    assert r.status_code == 404
    assert "That playlist isn’t here" in r.text and 'href="/#library"' in r.text
    assert "No such one" not in r.text and "<audio" not in r.text


def test_playlist_page_renders(client):
    # Was a TypeError on every request: render_template's own `name` parameter
    # collided with the page's `name=` context variable.
    r = client.get("/playlist/My%20Playlist")
    assert r.status_code == 200
    assert 'aria-label="Play A - Song"' in r.text and "</span> song · <span" in r.text
    assert 'data-file="/api/files/My%20Playlist/01%20A%20-%20Song.mp3"' in r.text


def test_legitimate_download_still_works(client):
    r = client.get("/api/files/My%20Playlist/01%20A%20-%20Song.mp3/download")
    assert r.status_code == 200
    assert r.content == b"ID3fake"


@pytest.mark.parametrize("path", [
    ".web/jobs.json", ".cache/soundcloud-client-id.txt", ".state/youtube/x.json", ".partial/youtube/x.mp3",
    "_removed/.state/01 Old.mp3", "My Playlist/cover.webp", "My Playlist/.01 A.mp3.finishing",
    "My Playlist/.tidy-0123456789.mp3", "My Playlist/../.web/jobs.json",
])
def test_only_songs_in_playlists_are_served(client, path):
    f = web_app.DEFAULT_OUTPUT / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"not for the page")
    assert client.get(f"/api/files/{quote(path, safe='')}/download").status_code == 404
    folder = path.rsplit("/", 1)[0]
    if folder != "My Playlist":
        assert client.get("/api/files", params={"path": folder}).status_code == 404
        assert client.get(f"/playlist/{quote(folder, safe='')}").status_code == 404
    assert [i["name"] for i in client.get("/api/files").json()] == ["My Playlist"]


def test_songs_in_playlists_still_are(client):
    (web_app.DEFAULT_OUTPUT / "My Playlist" / "02 B.m4a").write_bytes(b"m4a")
    r = client.get("/api/files/My%20Playlist/02%20B.m4a/download")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, b"m4a", "audio/mp4")
    assert client.get("/api/files/My%20Playlist/01%20A%20-%20Song.mp3/download").status_code == 200
    assert "Play B" in client.get("/playlist/My%20Playlist").text


def test_nothing_starts_beside_the_daily_sync(client, monkeypatch):
    launched = []
    monkeypatch.setattr(web_app, "_launch", launched.append)
    link = {"links": "https://soundcloud.com/a/sets/b"}
    with in_use(web_app.DEFAULT_OUTPUT):
        for path, body in (("/api/jobs", link), ("/api/queue/resume", {}), ("/api/state/reset", {}),
                           ("/api/system/update-ytdlp", {})):
            r = client.post(path, json=body)
            assert r.status_code == 409 and "daily sync" in r.json()["detail"], path
    assert not launched
    assert client.post("/api/jobs", json=link).status_code == 200 and len(launched) == 1
    # One of our own that runs is no reason to refuse: the next one waits for it
    with in_use(web_app.DEFAULT_OUTPUT):
        assert client.post("/api/jobs", json={"links": "https://soundcloud.com/a/sets/c"}).status_code == 200


def test_closing_the_server_stops_the_run_and_waits_for_it(client, monkeypatch):
    # Its thread died with the server, halfway through whatever it was doing (#167).
    ran = []

    def run(job, output_dir, bus):
        stopped = JobManager().cancel_event.wait(20)
        time.sleep(0.2)                 # putting back what it had set aside
        web_app._end_job(job, CODE_PARTIAL, {}, [], bus, logging.getLogger("test"))
        ran.append((job.job_id, stopped))

    monkeypatch.setattr(web_app, "run_download_job", run)
    monkeypatch.setattr(web_app, "_launch", LAUNCH)
    with client:
        first, waiting = (client.post("/api/jobs", json={"links": LINK, "speed": speed}).json()["job_id"]
                          for speed in ("balanced", "careful"))
    assert ran == [(first, True)]
    assert [JobManager().get_job(j).status for j in (first, waiting)] == ["cancelled", "cancelled"]
    assert not JobManager().is_running()


def test_non_ascii_filenames_download(client):
    # The old hand-built Content-Disposition header couldn't carry "å".
    path = web_app.DEFAULT_OUTPUT / "My Playlist" / "02 Måneskin - Zitti.mp3"
    path.write_bytes(b"x")
    r = client.get("/api/files/My%20Playlist/02%20M%C3%A5neskin%20-%20Zitti.mp3/download")
    assert r.status_code == 200


def test_state_listing_and_reset(client):
    store = StateStore(web_app.DEFAULT_OUTPUT)
    st = store.open("soundcloud", "https://soundcloud.com/a/sets/b")
    st.update_meta(name="B", folder="My Playlist")
    st.sync_tracks([{"key": "1", "index": 1, "title": "x"}, {"key": "2", "index": 2, "title": "y"}])
    st.mark("1", DONE)

    [row] = client.get("/api/state").json()
    assert (row["done"], row["left"], row["has_folder"]) == (1, 1, True)

    detail = client.get(f"/api/state/soundcloud/{row['key']}").json()
    assert [t["key"] for t in detail["tracks"]] == ["1", "2"]

    r = client.post("/api/state/reset",
                    json={"targets": [{"provider": "soundcloud", "key": row["key"]}]})
    assert r.json() == {"reset": 1}
    assert client.get("/api/state").json()[0]["done"] == 0


def test_reset_is_refused_while_a_job_runs(client):
    mgr = JobManager()
    job = mgr.create_job(["https://soundcloud.com/a/sets/b"], ["soundcloud"])
    try:
        assert client.post("/api/state/reset", json={}).status_code == 409
    finally:
        mgr.complete_job(mgr.current_job_id, 0)
    assert mgr.get_job(job.job_id).status == "completed"


def test_a_missing_tool_is_told_about_before_a_run(client, monkeypatch):
    monkeypatch.setattr(web_app, "deno_path", lambda: None)
    monkeypatch.setattr(web_app, "_spotdl_found", lambda minute: False)
    said = [n["message"] for n in client.get("/api/status").json()["notices"]]
    assert ["spotdl" in said[0], "Deno" in said[1], len(said)] == [True, True, 2]


def test_the_page_says_where_the_songs_are_saved(client, monkeypatch):
    from src import maintenance
    for path in ("/api/status", "/api/system"):
        assert client.get(path).json()["songs_folder"] == str(web_app.DEFAULT_OUTPUT)
    # "/app/downloads" is nowhere to be found on the computer Docker runs on
    monkeypatch.setattr(maintenance, "in_docker", lambda: True)
    assert client.get("/api/status").json()["songs_folder"] == "downloads, in the app's folder"


def test_status_reports_tooling(client):
    s = client.get("/api/status").json()
    assert {"spotdl", "deno", "speeds", "queue"} <= set(s)
    assert s["speeds"] == ["careful", "balanced", "fast"]


def test_a_job_carries_its_quality(client, monkeypatch):
    monkeypatch.delenv("AUDIO_QUALITY", raising=False)
    assert client.get("/api/status").json()["qualities"] == ["small", "standard", "best"]
    body = {"links": "https://soundcloud.com/a/sets/b", "providers": ["soundcloud"]}
    asked = client.post("/api/jobs", json={**body, "quality": "best"}).json()
    monkeypatch.setenv("AUDIO_QUALITY", "small")
    default = client.post("/api/jobs", json={**body, "quality": "nonsense"}).json()
    assert (asked["quality"], default["quality"]) == ("best", "small")
    monkeypatch.setenv("AUDIO_FORMAT", "m4a")
    mp3 = client.post("/api/jobs", json={**body, "format": "mp3"}).json()
    assert (default["format"], mp3["format"], mp3["existing"]) == ("m4a", "mp3", False)
    assert JobManager().get_job(mp3["job_id"]).format == "mp3"
    s = client.get("/api/status").json()
    assert s["default_format"] == "m4a" and set(s["mb_a_minute"]) == {"m4a", "small", "standard", "best"}
    assert JobManager().get_job(default["job_id"]).quality == "small"


def test_a_link_is_looked_at_before_it_is_added(client, monkeypatch):
    monkeypatch.setattr(web_app.link_check, "check", lambda found, root, logger, running: [
        {"state": "later", "name": e.provider, "why": str(running)} for e in found])
    r = client.post("/api/links/check", json={"text": f"{LINK} Mine\nhttps://youtub.com/x"}).json()
    [link], [bad] = r["links"], r["rejected"]
    assert (link["url"], link["label"], link["check"]["why"]) == (LINK, "Mine", "False")
    assert "youtube.com" in bad["why"]


# ── Job queue + replayable events ─────────────────────────────────────

def test_second_job_is_queued_instead_of_refused(client):
    body = {"links": "https://soundcloud.com/a/sets/b", "providers": ["soundcloud"]}
    first = client.post("/api/jobs", json=body).json()
    second = client.post("/api/jobs", json={**body, "speed": "careful"}).json()
    assert (first["status"], second["status"], second["position"]) == ("running", "queued", 1)
    assert [q["job_id"] for q in client.get("/api/status").json()["queue"]] == [second["job_id"]]
    assert client.delete(f"/api/jobs/{second['job_id']}").status_code == 200
    assert client.get("/api/status").json()["queue"] == []


def test_the_same_run_is_never_started_twice(client):
    # A double click, or Start on the phone and on the computer.
    one, two = "https://soundcloud.com/a/sets/b", "https://soundcloud.com/a/sets/c"

    def start(*links, **more):
        return client.post("/api/jobs", json={"links": "\n".join(links), "providers": ["soundcloud"], **more}).json()

    first = start(one, two)
    again = start(two, one)                 # the order in the file doesn't make it another run
    assert (first["existing"], again["existing"], again["status"]) == (False, True, "running")
    assert again["job_id"] == first["job_id"]
    waiting = start(one)
    assert (waiting["existing"], waiting["status"]) == (False, "queued")
    assert (start(one)["job_id"], start(one)["position"]) == (waiting["job_id"], 1)
    assert start(one, quality="small")["job_id"] != waiting["job_id"]
    assert len(client.get("/api/status").json()["queue"]) == 2

    # Start after Stop is a new run, though the old one is still stopping.
    client.delete(f"/api/jobs/{first['job_id']}")
    assert start(one, two)["existing"] is False


def test_the_same_run_started_at_the_same_moment_is_one_run(client, monkeypatch):
    # Start is answered in worker threads, so two of them can look for the run at once
    look = JobManager.same_job

    def slowly(self, *args):
        found = look(self, *args)
        time.sleep(0.02)
        return found

    monkeypatch.setattr(JobManager, "same_job", slowly)
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: client.post("/api/jobs", json={"links": LINK}).json(), range(8)))
    assert len({a["job_id"] for a in answers}) == 1
    assert [a["existing"] for a in answers].count(False) == 1


def test_nothing_starts_while_yt_dlp_is_being_replaced(client, monkeypatch):
    seen = {}

    def update(logger):
        for method, path, body in (("post", "/api/jobs", {"links": LINK}), ("post", "/api/queue/resume", None),
                                   ("post", "/api/system/update-ytdlp", None)):
            r = client.request(method, path, json=body)
            seen[path] = (r.status_code, r.json()["detail"])
        raise RuntimeError("pip broke")

    monkeypatch.setattr(web_app.maintenance, "update_ytdlp", update)
    with pytest.raises(RuntimeError):
        client.post("/api/system/update-ytdlp")
    assert len(seen) == 3 and set(seen.values()) == {(409, "yt-dlp is being updated. Try again in a minute.")}
    assert client.post("/api/jobs", json={"links": LINK}).status_code == 200      # and over again after it


def test_the_queue_has_an_end(client):
    def start(n):
        return client.post("/api/jobs", json={"links": f"https://soundcloud.com/a/sets/{n}"})

    assert [start(n).status_code for n in range(QUEUE_LIMIT + 1)] == [200] * (QUEUE_LIMIT + 1)
    refused = start("one-more")
    assert refused.status_code == 409 and "already waiting" in refused.json()["detail"]
    assert start(3).json()["existing"] is True          # one that is in it is still found


def test_job_history_loads_once_at_startup(tmp_path, monkeypatch):
    out = tmp_path / "downloads"
    (out / ".web").mkdir(parents=True)
    history = out / ".web" / "jobs.json"

    def write_history(job_id, created_at):
        history.write_text(json.dumps([{
            "job_id": job_id, "status": "completed", "links": [], "providers": [],
            "created_at": created_at,
        }]), encoding="utf-8")

    write_history("saved1", 1.0)
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", out.resolve())
    monkeypatch.setattr(web_app, "DEFAULT_LINKS", tmp_path / "links.txt")
    monkeypatch.setattr(web_app, "_launch", lambda job: None)

    with TestClient(web_app.app) as c:
        assert [j["job_id"] for j in c.get("/api/jobs").json()] == ["saved1"]
        # A change on disk after startup is not re-read on every request.
        write_history("saved2", 2.0)
        assert [j["job_id"] for j in c.get("/api/jobs").json()] == ["saved1"]
        created = c.post("/api/jobs", json={"links": "https://soundcloud.com/a/sets/b",
                                            "providers": ["soundcloud"]})
        assert created.status_code == 200
        c.delete(f"/api/jobs/{created.json()['job_id']}")

    saved_ids = [j["job_id"] for j in json.loads(history.read_text(encoding="utf-8"))]
    assert "saved1" in saved_ids and created.json()["job_id"] in saved_ids


def _bus_with(job_id, n):
    from src.event_bus import EventBus
    bus = EventBus()
    for i in range(n):
        bus.push("track.progress", i=i)
    bus.close()
    web_app._buses[job_id] = bus
    return bus


def _sse_data(text):
    import json as _json
    return [_json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def test_events_replay_from_the_start_for_a_fresh_page(client):
    _bus_with("replayjob", 3)
    events = _sse_data(client.get("/api/jobs/replayjob/events").text)
    assert [e.get("i") for e in events[:3]] == [0, 1, 2]
    assert events[-1]["type"] == "done"


def test_events_resume_after_last_event_id(client):
    _bus_with("resumejob", 5)
    r = client.get("/api/jobs/resumejob/events", headers={"Last-Event-ID": "3"})
    events = _sse_data(r.text)
    assert [e.get("i") for e in events if "i" in e] == [3, 4]
    assert "id: 4" in r.text


def test_a_hidden_tab_asks_once_and_goes(client):
    """Its stream took one of the browser's six connections, and the seventh tab never loaded (#306)."""
    bus = _bus_with("oncejob", 3)
    bus._closed = False             # the run goes on: without `once` this answer never ends
    events = _sse_data(client.get("/api/jobs/oncejob/events?after=1&once=true").text)
    assert [e["i"] for e in events] == [1, 2]
    assert client.get("/api/jobs/oncejob/events?after=3&once=true").text == ""
    bus.close()
    assert [e["type"] for e in _sse_data(client.get("/api/jobs/oncejob/events?after=3&once=true").text)] == ["done"]


# ── Link manager ──────────────────────────────────────────────────────

def test_links_entries_and_structured_save(client):
    web_app.DEFAULT_LINKS.write_text(
        "# mixes\nhttps://soundcloud.com/a/sets/b old label\n#https://open.spotify.com/playlist/X\n",
        encoding="utf-8")
    data = client.get("/api/links").json()
    assert [(e["provider"], e["enabled"], e["label"]) for e in data["entries"]] == [
        ("soundcloud", True, "old label"), ("spotify", False, "")]
    entries = data["entries"]
    entries[0]["label"] = "new label"
    entries[1]["enabled"] = True
    saved = client.put("/api/links", json={"entries": entries, "version": data["version"]}).json()
    assert saved["text"] == ("# mixes\nhttps://soundcloud.com/a/sets/b new label\n"
                             "https://open.spotify.com/playlist/X\n")
    assert saved["parsed"]["total"] == 2
    assert saved["version"] == client.get("/api/links").json()["version"] != data["version"]


@pytest.mark.parametrize("save", ["entries", "text"])
def test_a_save_from_an_older_page_changes_nothing(client, save):
    path = web_app.DEFAULT_LINKS
    path.write_text("https://soundcloud.com/a/sets/b\nhttps://soundcloud.com/a/sets/c\n", encoding="utf-8")
    page = client.get("/api/links").json()
    by_hand = "# a note\nhttps://soundcloud.com/a/sets/new\n" + path.read_text(encoding="utf-8")
    path.write_text(by_hand, encoding="utf-8")
    for version in ({"version": page["version"]}, {}):
        r = client.put("/api/links", json={save: page[save], **version})
        assert r.status_code == 409 and "somewhere else" in r.json()["detail"]
        assert r.json()["text"] == by_hand and len(r.json()["entries"]) == 3
        assert path.read_text(encoding="utf-8") == by_hand
    assert client.put("/api/links", json={save: r.json()[save], "version": r.json()["version"]}).status_code == 200
    assert path.read_text(encoding="utf-8") == by_hand


# ── Library, covers, failed-tracks report ─────────────────────────────

def _record(client, statuses):
    store = StateStore(web_app.DEFAULT_OUTPUT)
    st = store.open("soundcloud", "https://soundcloud.com/a/sets/b")
    st.update_meta(name="My Playlist", folder="My Playlist")
    st.sync_tracks([{"key": str(i), "index": i, "title": f"T{i}", "artists": ["Art"]}
                    for i in range(1, len(statuses) + 1)])
    for i, status in enumerate(statuses, 1):
        st.mark(str(i), status, error="HTTP Error 404" if status != DONE else None)
    return st


def test_library_merges_records_with_folders_and_sizes(client):
    _record(client, [DONE, "failed"])
    (web_app.DEFAULT_OUTPUT / "Old Download").mkdir()
    (web_app.DEFAULT_OUTPUT / ".icons").mkdir()
    (web_app.DEFAULT_OUTPUT / ".icons" / "My Playlist.jpg").write_bytes(b"jpg")
    lib = client.get("/api/library").json()
    by_name = {i["name"]: i for i in lib["items"]}
    assert by_name["My Playlist"]["done"] == 1 and by_name["My Playlist"]["files"] == 1
    assert by_name["My Playlist"]["cover"] == "/api/covers/My%20Playlist.jpg"
    assert by_name["Old Download"]["key"] is None
    assert client.get(by_name["My Playlist"]["cover"]).content == b"jpg"
    assert client.get("/api/covers/..%2F..%2F.env").status_code == 404


def test_a_playlist_that_is_gone_says_so_until_retry(client):
    st = _record(client, [DONE, "failed"])
    st.update_meta(gone_at=1.0)
    st.save()
    web_app.DEFAULT_LINKS.write_text("https://soundcloud.com/a/sets/b\n", encoding="utf-8")
    assert client.get("/api/library").json()["items"][0]["gone_at"] == 1.0
    assert client.get("/api/links").json()["entries"][0]["record"]["gone"] is True
    client.post("/api/state/retry", json={"targets": [{"provider": "soundcloud", "key": st.key}]})
    assert client.get("/api/library").json()["items"][0]["gone_at"] is None


def test_library_keeps_removed_songs_out_of_the_playlists(client):
    removed = web_app.DEFAULT_OUTPUT / "_removed" / "My Playlist"
    removed.mkdir(parents=True)
    (removed / "(0002) Gone.mp3").write_bytes(b"x" * 10)
    lib = client.get("/api/library").json()
    assert "_removed" not in {i["name"] for i in lib["items"]}
    assert (lib["removed_files"], lib["removed_bytes"]) == (1, 10)


def test_system_reports_health_and_levelling(client, monkeypatch):
    from src import health, maintenance
    monkeypatch.setattr(maintenance, "versions", lambda: {"yt_dlp": "2026.1.1", "spotdl_yt_dlp": None,
                                                          "ffmpeg": True})
    for _ in range(3):
        health.record(web_app.DEFAULT_OUTPUT, "youtube", 40, [])
    health.record(web_app.DEFAULT_OUTPUT, "youtube", 10, ["Unable to extract"] * 10)
    info = client.get("/api/system").json()
    assert [h["provider"] for h in info["health"]] == ["youtube"]
    assert info["level"]["enabled"] is True
    assert info["settings"]["New songs"] == ".m4a"
    assert [n["message"] for n in info["notices"]] == [info["health"][0]["message"]]
    monkeypatch.setenv("SOUNDCLOUD_WORKERS", "300")
    assert "In .env: SOUNDCLOUD_WORKERS=300" in client.get("/api/system").json()["notices"][-1]["message"]


def test_failed_report_and_retry(client):
    _record(client, [DONE, "failed", "unavailable"])
    [group] = client.get("/api/report/failed").json()
    assert [t["status"] for t in group["tracks"]] == ["failed", "unavailable"]
    assert group["tracks"][0]["query"] == "Art T2"
    text = client.get("/api/report/failed.txt").text
    assert "https://www.youtube.com/results?search_query=Art+T2" in text

    r = client.post("/api/state/retry", json={"targets": [{"provider": "soundcloud", "key": group["key"]}]})
    assert r.json()["tracks"] == 2
    assert client.get("/api/report/failed").json() == []
    assert client.get("/api/report/failed.txt").text.endswith("Nothing failed.\n")


# ── Optional login ────────────────────────────────────────────────────

def test_basic_auth_middleware(monkeypatch):
    from fastapi import FastAPI

    inner = FastAPI()

    @inner.get("/x")
    def x():
        return {"ok": True}

    inner.add_middleware(web_app.BasicAuth, username="me", password="pw")
    c = TestClient(inner)
    assert c.get("/x").status_code == 401
    monkeypatch.setattr(web_app, "WRONG_LOGIN_SECONDS", 0)
    bad = base64.b64encode(b"me:nope").decode()
    assert c.get("/x", headers={"Authorization": f"Basic {bad}"}).status_code == 401
    good = base64.b64encode(b"me:pw").decode()
    assert c.get("/x", headers={"Authorization": f"Basic {good}"}).json() == {"ok": True}


@pytest.mark.parametrize("user, password", [("me", "pässword"), ("zoë", "пароль"), ("me", "a:b")])
def test_a_login_can_have_any_letters(user, password):
    from base64 import b64encode

    auth = web_app.BasicAuth(None, user, password)

    def ok(text):
        return auth._ok("Basic " + b64encode(text.encode()).decode())

    assert ok(f"{user}:{password}")
    assert not ok(f"é{user}:{password}") and not ok(f"{user}:é") and not ok("é:é") and not ok(user)


def test_half_a_login_doesnt_start(monkeypatch):
    def login(user, password):
        monkeypatch.setenv("WEB_USERNAME", user)
        monkeypatch.setenv("WEB_PASSWORD", password)
        return web_app._login()

    assert login("me", "pw") == ("me", "pw") and login("", "") is None
    with pytest.raises(SystemExit, match="WEB_USERNAME isn't"):
        login("", "pw")
    with pytest.raises(SystemExit, match="WEB_PASSWORD isn't"):
        login("me", "")


# ── Notifications ─────────────────────────────────────────────────────

def test_notify_formats_discord_and_ntfy(monkeypatch):
    import json as _json

    from src import notify as notify_mod

    sent = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(notify_mod.urllib.request, "urlopen", lambda req, timeout: sent.append(req) or Resp())
    assert notify_mod.notify("T", "body", url="https://discord.com/api/webhooks/1/abc")
    assert _json.loads(sent[-1].data)["content"] == "**T**\nbody"
    assert notify_mod.notify("Multi-MP3: done", "3/3", url="https://ntfy.sh/topic")
    assert sent[-1].data == b"3/3" and sent[-1].get_header("Title") == "Multi-MP3: done"
    assert notify_mod.notify("T", "b", url="") is False


def test_a_started_job_has_its_event_log_and_a_queued_one_waits(client):
    # A page that polled "running" before the log existed was told the run was over.
    body = {"links": "https://soundcloud.com/a/sets/b", "providers": ["soundcloud"]}
    first = client.post("/api/jobs", json=body).json()["job_id"]
    second = client.post("/api/jobs", json={**body, "speed": "careful"}).json()["job_id"]
    assert first in web_app._buses and second not in web_app._buses
    assert '"reason": "no stream"' in client.get(f"/api/jobs/{second}/events").text


def test_the_failed_report_sends_the_search_links(client):
    st = StateStore(web_app.DEFAULT_OUTPUT).open("youtube", "https://www.youtube.com/playlist?list=PL1")
    st.sync_tracks([{"key": "1", "index": 1, "title": "Rock & Roll", "artists": ["Me", "You"]}])
    st.mark("1", FAILED, error="HTTP 403")
    [track] = client.get("/api/report/failed").json()[0]["tracks"]
    assert track["youtube_url"] == "https://www.youtube.com/results?search_query=Me+Rock+%26+Roll"
    assert track["soundcloud_url"] in client.get("/api/report/failed.txt").text


def test_both_pages_share_the_head_and_have_every_icon_they_use(client):
    main, playlist = client.get("/").text, client.get("/playlist/My%20Playlist").text
    listen = client.get("/listen").text
    assert '<div class="brand">' in main and '<a class="brand" href="/#library"' in playlist
    assert 'href="/listen"' in main and 'href="/#library"' in listen
    for page in (main, playlist, listen):
        assert page.count('rel="icon"') == page.count("/static/style.css") == 1
        drawn = set(re.findall(r'id="i-([\w-]+)" viewBox', page))
        used = set(re.findall(r'href="#i-([\w-]+)"', page)) | set(re.findall(r"\bicon(?:\(|: )'([\w-]+)'", page))
        assert used and used <= drawn


def test_the_page_about_the_iphone_opens_on_the_right_computer(client, monkeypatch):
    for platform, title in (("win32", "With CopyTrans Manager"), ("darwin", "Into the Music app, by itself")):
        monkeypatch.setattr(web_app.sys, "platform", platform)
        page = client.get("/iphone").text
        assert title in page and page.count('aria-current="page"') == 1 and str(web_app.DEFAULT_OUTPUT) in page
        assert "With CopyTrans Manager" in client.get("/iphone?from=windows").text
    assert set(re.findall(r'href="#i-([\w-]+)"', page)) <= set(re.findall(r'id="i-([\w-]+)" viewBox', page))
    # In Docker the server doesn't know: the browser does. The iPhone's own says "like Mac OS X"
    monkeypatch.setattr(web_app.maintenance, "in_docker", lambda: True)
    for browser, title in (("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", "Into the Music app"),
                           ("Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)", "CopyTrans Manager")):
        assert title in client.get("/iphone", headers={"User-Agent": browser}).text
    assert 'href="/iphone"' in client.get("/").text


def test_the_page_about_the_iphone_says_what_apples_own_way_does_to_it(client, monkeypatch):
    """A later sync by Apple's program can delete what was sent straight to the phone (#389)."""
    assert "sync music onto this iPhone?" not in client.get("/iphone?from=mac").text     # no button, nothing to warn of
    monkeypatch.setattr(web_app.iphone, "available", lambda: True)
    for computer, program in (("mac", "the Finder"), ("windows", "Apple Devices")):
        page = client.get(f"/iphone?from={computer}").text
        assert f"Does {program} sync music onto this iPhone?" in page
        assert ("accessory may connect" in page) == (computer == "mac")
    assert "both ways onto your iPhone" in client.get("/").text


def test_the_page_has_words_for_every_way_a_run_ends():
    page = (web_app.static_dir / "js" / "common.js").read_text(encoding="utf-8")
    table = page[page.index("const STATES = {"):]
    table = table[:table.index("\n};")]
    for status in OVER:
        assert re.search(rf"^  {status}: .*run: '", table, re.M), status


def _run(client, monkeypatch, code, totals, advice=()):
    """One run through run_download_job, with a coordinator that downloads nothing."""
    class Coordinator:
        def __init__(self, *args, **kwargs):
            self.advice = list(advice)

        def process_all(self, input_file, providers):
            assert input_file.read_text(encoding="utf-8") == LINK
            return code

        def totals(self):
            return totals

        def changes(self):
            return []

    monkeypatch.setattr(web_app, "Coordinator", Coordinator)
    job_id = client.post("/api/jobs", json={"links": LINK}).json()["job_id"]
    queued = client.post("/api/jobs", json={"links": LINK, "speed": "careful"}).json()["job_id"]
    pings = []

    def ping(title, message, logger):       # never the real one: NOTIFY_URL may be set here
        assert web_app._buses[job_id].closed and JobManager().current_job_id == queued
        pings.append((title, message))

    monkeypatch.setattr(notify, "notify", ping)
    web_app.run_download_job(JobManager().get_job(job_id), web_app.DEFAULT_OUTPUT, web_app._buses[job_id])
    return _sse_data(client.get(f"/api/jobs/{job_id}/events").text), pings


def test_a_run_starts_and_ends_with_its_job_events(client, monkeypatch):
    (first, *_, last, done), pings = _run(client, monkeypatch, CODE_PARTIAL,
                                          {"done": 1, "total": 2, "pending": 1}, ["Update yt-dlp."])
    assert first["type"] == "job.started" and first["links"]["youtube"] == [LINK]
    assert (last["type"], last["status"], last["advice"]) == (
        "job.partial", "partial", [{"message": "Update yt-dlp.", "action": "system"}])
    assert last["summary"] == "1/2 tracks downloaded · 1 still to do"
    # What the panel on Live says it from (#195)
    assert last["counts"] == {"done": 1, "total": 2, "pending": 1} and last["started_at"] <= last["finished_at"]
    assert (done["type"], done["status"]) == ("done", "partial")
    # After the page has its result and the next run has started
    assert pings == [("Multi-MP3: finished, with tracks to do", "1/2 tracks downloaded · 1 still to do\n"
                      "Update yt-dlp.\nThe button is on the web page's System tab.")]


def test_the_last_run_can_be_shown_again_while_its_log_is_kept(client, monkeypatch):
    assert client.get("/api/status").json()["last_job_id"] is None
    _run(client, monkeypatch, CODE_PARTIAL, {"done": 1})
    first = client.get("/api/status").json()
    ended, going = first["last_job_id"], first["current_job_id"]
    assert ended and going and ended != going           # the queued one runs, so it isn't the last yet
    monkeypatch.setattr(notify, "notify", lambda *args: False)
    web_app._end_job(JobManager().get_job(going), CODE_PARTIAL, {}, [], web_app._buses[going], logging.getLogger("t"))
    assert client.get("/api/status").json()["last_job_id"] == going
    web_app._buses.clear()                              # 15 minutes later
    s = client.get("/api/status").json()
    assert s["last_job_id"] is None and s["last_run"]["job_id"] == going


def test_a_finished_runs_event_log_is_let_go(client, monkeypatch):
    monkeypatch.setattr(web_app, "BUS_GRACE_SECONDS", 0.2)
    kept = []
    monkeypatch.setattr(web_app, "EventBus", lambda: kept.append(weakref.ref(bus := EventBus())) or bus)
    _run(client, monkeypatch, CODE_PARTIAL, {"done": 1})
    first = kept[0]
    until = time.monotonic() + 10
    while first() is not None and time.monotonic() < until:
        time.sleep(0.05)
        gc.collect()
    assert first() is None


@pytest.mark.parametrize("broken", ["get_spotify_creds", "Coordinator", "_group_links", "totals"])
def test_a_run_that_cant_start_ends_and_lets_the_next_one_go(client, monkeypatch, broken):
    class Coordinator:
        advice: list[str] = []

        def __init__(self, *args, **kwargs):
            pass

        def process_all(self, input_file, providers):
            return CODE_PARTIAL

        def totals(self):
            raise OSError("no space left on device")

    def full_disk(*args, **kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr(web_app, "Coordinator", Coordinator)
    monkeypatch.setattr(notify, "notify", lambda *args: False)      # NOTIFY_URL may be set here
    job_id = client.post("/api/jobs", json={"links": LINK}).json()["job_id"]
    queued = client.post("/api/jobs", json={"links": LINK, "speed": "careful"}).json()["job_id"]

    if broken != "totals":
        monkeypatch.setattr(web_app, broken, full_disk)
    web_app.run_download_job(JobManager().get_job(job_id), web_app.DEFAULT_OUTPUT, web_app._buses[job_id])

    assert JobManager().get_job(job_id).status == "failed"
    assert JobManager().current_job_id == queued
    *_, ended, done = _sse_data(client.get(f"/api/jobs/{job_id}/events").text)
    assert (ended["type"], ended["status"], done["type"]) == ("job.failed", "failed", "done")
    assert not list(web_app.DEFAULT_OUTPUT.rglob("input_*.txt"))


# ── Starting and stopping, by the API ─────────────────────────────────

MIXED = "https://soundcloud.com/a/sets/b\nhttps://www.youtube.com/playlist?list=PL1\n#https://youtu.be/off\nnot a link"


def test_what_a_run_is_started_with(client):
    asked = client.post("/api/jobs", json={"links": MIXED, "providers": ["youtube", "napster"], "speed": "warp"}).json()
    assert (asked["speed"], asked["total_links"]) == ("balanced", 1)
    assert asked["links"] == {"spotify": [], "applemusic": [], "youtube": [LINK], "soundcloud": []}
    job = JobManager().get_job(asked["job_id"])
    assert (job.links, job.providers) == ([LINK], ["youtube"])
    # A script from before there were speeds
    for flag, speed in ((False, "careful"), (True, "balanced")):
        assert client.post("/api/jobs", json={"links": MIXED, "parallel": flag}).json()["speed"] == speed


def test_a_run_uses_links_txt_when_it_is_sent_none(client):
    assert client.post("/api/jobs", json={}).status_code == 400         # and there is no file
    web_app.DEFAULT_LINKS.write_text(MIXED, encoding="utf-8")
    assert client.post("/api/jobs", json={}).json()["total_links"] == 2


@pytest.mark.parametrize("body, why", [
    ({"links": "nothing here"}, "No valid links"),
    ({"links": MIXED, "providers": ["spotify"]}, "selected provider(s): spotify"),
    ({"links": MIXED, "providers": []}, "selected provider(s): none"),
])
def test_a_run_with_nothing_to_do_is_refused(client, body, why):
    r = client.post("/api/jobs", json=body)
    assert r.status_code == 400 and why in r.json()["detail"]
    assert not JobManager().is_running() and client.get("/api/jobs").json() == []


def test_stopping_a_run(client):
    running, queued = (client.post("/api/jobs", json={"links": LINK, "speed": speed}).json()["job_id"]
                       for speed in ("balanced", "careful"))
    assert client.delete(f"/api/jobs/{running}").json() == {"cancelling": True}
    # Still the current one until its thread has stopped, or a second could start beside it
    assert client.get("/api/status").json()["current_status"] == "cancelling"
    assert JobManager().cancel_event.is_set()
    client.delete(f"/api/jobs/{queued}")
    JobManager().complete_job(running, CODE_PARTIAL)
    assert {j["job_id"]: j["status"] for j in client.get("/api/jobs").json()} == {
        running: "cancelled", queued: "cancelled"}
    for job_id in (running, queued, "no-such-job"):
        assert client.delete(f"/api/jobs/{job_id}").status_code == 400
    assert client.get(f"/api/jobs/{running}").json()["status"] == "cancelled"
    assert client.get("/api/jobs/no-such-job").status_code == 404


def test_stop_holds_back_the_queue_until_resume_or_start(client, monkeypatch):
    launched = []
    monkeypatch.setattr(web_app, "_launch", lambda job: launched.append(job.job_id))

    def start(speed):
        return client.post("/api/jobs", json={"links": LINK, "speed": speed}).json()

    def stop(job_id):
        client.delete(f"/api/jobs/{job_id}")
        JobManager().complete_job(job_id, CODE_PARTIAL)

    first, second, third = (start(speed)["job_id"] for speed in ("balanced", "careful", "fast"))
    assert client.get("/api/status").json()["queue_paused"] is False
    stop(first)
    assert client.get("/api/status").json()["queue_paused"] is True
    # Start on a run that is already waiting starts that one, ahead of the others.
    again = start("fast")
    assert (again["job_id"], again["existing"], again["status"]) == (third, True, "running")
    stop(third)
    assert client.post("/api/queue/resume").json() == {"started": second}
    assert client.post("/api/queue/resume").json() == {"started": None}
    assert launched == [first, third, second]


# ── The stream's odd cases ────────────────────────────────────────────

@pytest.mark.parametrize("last, left", [("junk", [0, 1, 2]), ("", [0, 1, 2]), ("3", []), ("999", [])])
def test_events_from_wherever_a_page_says_it_was(client, last, left):
    _bus_with("oddjob", 3)
    *events, done = _sse_data(client.get("/api/jobs/oddjob/events", headers={"Last-Event-ID": last}).text)
    assert [e["i"] for e in events] == left and done["type"] == "done"


def test_a_job_nobody_knows_ends_the_stream(client):
    [done] = _sse_data(client.get("/api/jobs/no-such-job/events").text)
    assert (done["type"], done["status"]) == ("done", "unknown")


# ── Behind a login ────────────────────────────────────────────────────

def test_a_wrong_password_waits_and_a_right_one_doesnt(monkeypatch):
    seen = []

    async def sleep(seconds):
        seen.append(seconds)

    async def app(scope, receive, send):
        seen.append("in")

    async def send(message):
        seen.append(message.get("status") or message.get("code"))

    monkeypatch.setattr(web_app.asyncio, "sleep", sleep)
    auth = web_app.BasicAuth(app, "me", "pw")

    def ask(kind, login=None):
        seen.clear()
        headers = [(b"authorization", b"Basic " + base64.b64encode(login))] if login else []
        asyncio.run(auth({"type": kind, "headers": headers}, None, send))
        return [s for s in seen if s is not None]

    assert ask("http", b"me:pw") == ["in"]
    assert ask("http") == [401]                     # a browser's first try, before it asks for the login
    assert ask("http", b"me:nope") == [web_app.WRONG_LOGIN_SECONDS, 401]
    # A WebSocket went past the login. Nothing uses one yet; the first that did would have been open.
    assert ask("websocket") == [1008] and ask("websocket", b"me:pw") == ["in"]
    assert ask("lifespan") == ["in"]


def test_a_login_covers_every_address(client, monkeypatch):
    monkeypatch.setattr(web_app, "WRONG_LOGIN_SECONDS", 0)
    guarded = TestClient(web_app.BasicAuth(web_app.app, "me", "pw"), base_url="http://localhost:8080")
    _bus_with("secretjob", 1)
    pages = ["/", "/static/style.css", "/api/status", "/api/jobs/secretjob/events", "/docs", "/openapi.json",
             "/api/files/My%20Playlist/01%20A%20-%20Song.mp3/download", "/no/such/page"]
    for page in pages:
        r = guarded.get(page)
        assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic"), page
        assert guarded.get(page, auth=("me", "pw")).status_code == (404 if "such" in page else 200), page
    assert guarded.post("/api/state/reset").status_code == 401
    for header in ("Bearer x", "Basic", "Basic !!!", "Basic /w=="):
        assert guarded.get("/", headers={"Authorization": header}).status_code == 401


# ── The System tab's buttons ──────────────────────────────────────────

def test_the_system_buttons(client, monkeypatch):
    calls = []
    monkeypatch.setattr(web_app.maintenance, "update_ytdlp", lambda logger: calls.append("update") or {"ok": True})
    monkeypatch.setattr(web_app.maintenance, "cleanup",
                        lambda out, busy=False: calls.append(("cleanup", busy)) or {"removed": 0, "freed_bytes": 0})
    monkeypatch.setattr(web_app, "notify", lambda *args, tries: calls.append("notify") or True)
    assert client.post("/api/system/update-ytdlp").json() == {"ok": True}
    client.post("/api/system/cleanup")
    assert client.post("/api/system/test-notification").status_code == 400      # nowhere to send it
    monkeypatch.setenv("NOTIFY_URL", "https://ntfy.sh/topic")
    assert client.post("/api/system/test-notification").json() == {"sent": True}
    assert calls == ["update", ("cleanup", False), "notify"]

    client.post("/api/jobs", json={"links": LINK})          # a run needs its yt-dlp and its temp files
    assert client.post("/api/system/update-ytdlp").status_code == 409
    client.post("/api/system/cleanup")
    assert calls[3:] == [("cleanup", True)]


# ── Paths ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    "/etc/passwd", "C:/Windows/win.ini", "C:\\Windows\\win.ini", "C:secret.mp3", "\\\\server\\share\\x.mp3",
    "//server/share/x.mp3", "..\\.env", "My Playlist/../../secret.mp3", "My Playlist\\..\\..\\secret.mp3",
    "My Playlist/01 A - Song.mp3::$DATA", "x\0.mp3", "My Playlist/01 A - Song.mp3/", "", ".", "CON",
])
def test_no_spelling_of_a_path_gets_out(client, path):
    (web_app.DEFAULT_OUTPUT.parent / "secret.mp3").write_bytes(b"secret")
    r = client.get(f"/api/files/{quote(path, safe='')}/download")
    assert b"secret" not in r.content and b"[fonts]" not in r.content
    assert r.status_code == 404 or r.content == b"ID3fake"          # the song itself, spelled oddly


def test_a_run_doesnt_start_when_nothing_can_be_saved(client, monkeypatch):
    monkeypatch.setattr(web_app.maintenance, "cant_write", lambda folder: "The app can't write in there")
    r = client.post("/api/jobs", json={"links": MIXED})
    assert r.status_code == 503 and r.json()["detail"] == "The app can't write in there"
    assert client.get("/api/jobs").json() == []


def test_a_removed_link_is_put_back(client):
    before = b"# mine\r\n#https://soundcloud.com/me/sets/a  Off for now\r\n# more\r\nhttps://soundcloud.com/me/sets/b\r\n"
    web_app.DEFAULT_LINKS.write_bytes(before)
    page = client.get("/api/links").json()
    saved = client.put("/api/links", json={"entries": page["entries"][1:], "version": page["version"]}).json()
    [gone] = saved["removed"]
    assert gone["url"] == "https://soundcloud.com/me/sets/a" and [e["label"] for e in saved["entries"]] == [""]
    back = client.post("/api/links/restore", json=gone).json()
    assert web_app.DEFAULT_LINKS.read_bytes() == before
    assert back["version"] == page["version"] and back["entries"] == page["entries"]
    # Only a line a save could have taken out
    for raw in ("no link", "https://soundcloud.com/me/sets/c\nhttps://soundcloud.com/me/sets/d", ""):
        assert client.post("/api/links/restore", json={"raw": raw, "line": 0}).status_code == 422
    assert web_app.DEFAULT_LINKS.read_bytes() == before


def test_every_icon_on_the_pages_exists():
    # One that doesn't is an empty square, and nothing says so
    pages = {p.name: p.read_text(encoding="utf-8")
             for p in [*web_app.templates_dir.glob("*.html"), *web_app.static_dir.glob("js/*.js")]}
    there = set(re.findall(r'<symbol id="i-([a-z]+)"', pages["_icons.html"]))
    use = re.compile(r"""#i-([a-z]+)["']|\bicon(?:\(|: )'([a-z]+)'""")
    used = {name for text in pages.values() for name in use.findall(text)}
    assert there and {a or b for a, b in used} <= there
