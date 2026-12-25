"""What a run did in each playlist, for History (#36)."""

import json
import logging

import web_app
from src.coordinator import Coordinator
from src.job_manager import JobManager
from src.run_report import KEPT, playlists
from src.state import DONE, FAILED, StateStore
from tests.test_engine import LINK, FakeYdl, http_error, make_engine, playlist_info
from tests.test_web import client  # noqa: F401


def _said(report, kind):
    return report[kind]["count"], report[kind]["names"]


def test_a_run_tells_what_was_new_failed_and_left(tmp_path):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"3": [RuntimeError("broken")] * 2}), n=3)
    engine.run([LINK])
    [p] = playlists(store)
    assert (p["name"], p["done"], p["total"], p["url"]) == ("Test Set", 2, 3, LINK)
    assert _said(p, "new") == (2, ["T1", "T2"]) and _said(p, "missing") == (1, ["T3"])
    assert p["removed"]["count"] == p["youtube"]["count"] == 0

    # The next run: song 1 left the playlist, 3 comes from a YouTube search, 2 was there already
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    info = playlist_info(3)
    info["entries"] = info["entries"][1:]
    engine._resolve = lambda pl: (info, "Test Set")
    engine.run([LINK])
    [st] = store.opened()
    st.note("3", match={"url": "u", "title": "x", "score": 0.9})
    [p] = playlists(store)
    assert _said(p, "new") == _said(p, "youtube") == (1, ["T3"])
    assert _said(p, "removed") == (1, ["T1"]) and p["missing"]["count"] == 0


def test_a_long_list_keeps_its_count(tmp_path):
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.sync_tracks([{"key": str(i), "title": f"S{i}", "index": i} for i in range(1, KEPT + 6)])
    st.heal()
    for t in st.ordered():
        st.mark(t["key"], DONE, save=False)

    class Store:
        def opened(self):
            return [st]

    [p] = playlists(Store())
    assert p["new"]["count"] == KEPT + 5 and len(p["new"]["names"]) == KEPT


def test_history_keeps_it_and_gives_it_one_run_at_a_time(client, tmp_path):  # noqa: F811
    mgr = JobManager()
    mgr.set_history_path(tmp_path / "jobs.json")
    changes = [{"name": "Mix", "new": {"count": 1, "names": ["One"]}}]
    job = mgr.create_job([LINK], ["soundcloud"])
    mgr.complete_job(job.job_id, 0, {}, changes)
    old = mgr.create_job([LINK], ["soundcloud"])
    mgr.complete_job(old.job_id, 0)
    assert all("changes" not in j for j in client.get("/api/jobs").json())
    assert client.get(f"/api/jobs/{job.job_id}/changes").json() == {"playlists": changes}
    assert client.get(f"/api/jobs/{old.job_id}/changes").json() == {"playlists": None}
    assert client.get("/api/jobs/nope/changes").status_code == 404
    saved = {j["job_id"]: j["changes"] for j in json.loads((tmp_path / "jobs.json").read_text(encoding="utf-8"))}
    assert saved == {job.job_id: changes, old.job_id: None}


def test_the_run_hands_it_over(client, monkeypatch):  # noqa: F811
    def process_all(self, input_file, providers):
        st = self.store.open("soundcloud", LINK)
        st.sync_tracks([{"key": "1", "title": "One", "index": 1}])
        st.mark("1", FAILED, error="x")
        return 2

    monkeypatch.setattr(Coordinator, "process_all", process_all)
    mgr = JobManager()
    job = mgr.create_job([LINK], ["soundcloud"], on_start=web_app._open_bus)
    web_app.run_download_job(job, web_app.DEFAULT_OUTPUT, web_app._buses[job.job_id])
    assert job.changes and job.changes[0]["missing"] == {"count": 1, "names": ["One"]}
    logging.getLogger(f"job_{job.job_id}").handlers.clear()


def test_a_song_that_is_unavailable_is_not_a_failure(tmp_path):
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {"1": [http_error(404)]}), n=1)
    engine.run([LINK])
    [p] = playlists(store)
    assert p["unavailable"] == 1 and p["missing"]["count"] == 0
