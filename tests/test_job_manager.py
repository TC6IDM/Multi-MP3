import json
import logging
import os
import threading
import time
from pathlib import Path

from src.job_manager import FINISHED, HISTORY_LIMIT, INTERRUPTED, Job, JobManager, job_status
from src.models import CODE_CANCELLED, CODE_FAILED, CODE_OK, CODE_PARTIAL
from src.notify import run_summary


def test_second_job_is_queued_then_promoted():
    mgr = JobManager()
    first = mgr.create_job(["a"], ["soundcloud"])
    second = mgr.create_job(["b"], ["soundcloud"])
    assert (first.status, second.status) == ("running", "queued")
    assert mgr.queue_position(second.job_id) == 1
    assert mgr.start_next() is None             # still busy

    mgr.complete_job(mgr.current_job_id, 0)
    nxt = mgr.start_next()
    assert nxt is not None and nxt.job_id == second.job_id and nxt.status == "running"


def test_cancelling_a_queued_job_removes_it():
    mgr = JobManager()
    mgr.create_job(["a"], ["soundcloud"])
    queued = mgr.create_job(["b"], ["soundcloud"])
    assert mgr.cancel_job(queued.job_id)
    assert queued.status == "cancelled" and mgr.queued() == []


def test_cancelling_the_running_job_keeps_it_current_until_it_stops():
    mgr = JobManager()
    job = mgr.create_job(["a"], ["soundcloud"])
    mgr.cancel_job(job.job_id)
    assert job.status == "cancelling" and mgr.is_running()
    mgr.complete_job(mgr.current_job_id, 3, {"done": 1, "pending": 2, "total": 3})
    assert job.status == "cancelled" and not mgr.is_running()
    assert (job.done, job.pending) == (1, 2)


def test_stop_pauses_the_queue():
    # Stop is pressed to take the load off a provider: the next run used to begin at once.
    mgr = JobManager()
    first, second, third = (mgr.create_job([n], ["soundcloud"]) for n in "abc")
    assert not mgr.queue_paused
    mgr.cancel_job(first.job_id)
    mgr.complete_job(first.job_id, CODE_CANCELLED)
    assert mgr.start_next() is None and mgr.queue_paused
    assert mgr.resume_queue(third.job_id) is third and not mgr.queue_paused      # the one asked for goes first
    assert mgr.resume_queue() is None                                            # busy
    mgr.complete_job(third.job_id, CODE_OK)
    assert mgr.start_next() is second


def test_a_new_run_lets_a_paused_queue_go_on():
    mgr = JobManager()
    first, second = (mgr.create_job([n], ["soundcloud"]) for n in "ab")
    mgr.cancel_job(first.job_id)
    mgr.complete_job(first.job_id, CODE_CANCELLED)
    new = mgr.create_job(["c"], ["soundcloud"])
    assert new.status == "running"
    mgr.complete_job(new.job_id, CODE_OK)
    assert mgr.start_next() is second


def test_partial_status_and_history_reload(tmp_path):
    mgr = JobManager()
    mgr.set_history_path(tmp_path / "jobs.json")
    job = mgr.create_job(["a"], ["spotify"])
    mgr.complete_job(mgr.current_job_id, 2, {"done": 5, "failed": 1, "total": 6})
    assert job.status == "partial"

    JobManager._instance = None
    reloaded = JobManager()
    reloaded.set_history_path(tmp_path / "jobs.json")
    [saved] = reloaded.get_jobs()
    assert saved["status"] == "partial" and saved["failed"] == 1


def test_jobs_a_dead_server_left_are_in_the_history(tmp_path):
    # They were saved only when some other job ended, so a restart in the middle
    # of a run left no trace of it, or of what was queued behind it.
    mgr = JobManager()
    mgr.set_history_path(tmp_path / "jobs.json")
    first, second, third = (mgr.create_job([n], ["spotify"]) for n in "abc")
    mgr.complete_job(first.job_id, CODE_OK)
    mgr.start_next()
    on_disk = {j["job_id"]: j["status"] for j in json.loads((tmp_path / "jobs.json").read_text(encoding="utf-8"))}
    assert on_disk == {first.job_id: "completed", second.job_id: "running", third.job_id: "queued"}

    for _ in range(2):          # and the restart after that changes nothing
        JobManager._instance = None
        reloaded = JobManager()
        reloaded.set_history_path(tmp_path / "jobs.json")
        assert {j["job_id"]: j["status"] for j in reloaded.get_jobs()} == {
            first.job_id: "completed", second.job_id: INTERRUPTED, third.job_id: INTERRUPTED}
        assert not reloaded.is_running() and reloaded.queued() == []
        reloaded._save_history()


def test_the_last_run_that_ended():
    mgr = JobManager()
    assert mgr.last_ended() is None
    first = mgr.create_job(["a"], ["soundcloud"])
    dropped = mgr.create_job(["b"], ["soundcloud"])
    assert mgr.last_ended() is None                 # one runs, one waits
    assert mgr.cancel_job(dropped.job_id)
    assert mgr.last_ended() is None                 # it never ran
    mgr.complete_job(first.job_id, 2, {"done": 1, "failed": 1, "total": 2})
    assert mgr.last_ended() is first


def test_unavailable_tracks_are_kept_and_said():
    counts = {"done": 130, "unavailable": 7, "total": 137, "new": 4}
    mgr = JobManager()
    job = mgr.create_job(["a"], ["soundcloud"])
    mgr.complete_job(mgr.current_job_id, 0, counts)
    assert (job.status, job.unavailable) == ("completed", 7)
    assert (job.to_dict()["unavailable"], job.to_dict()["new"]) == (7, 4)     # what History is sent
    assert run_summary("completed", counts) == ("Multi-MP3: all done", "130/137 tracks downloaded · 7 unavailable")
    assert run_summary("partial", {"done": 1, "failed": 1, "total": 2})[1] == "1/2 tracks downloaded · 1 failed"


def test_every_exit_code_has_its_word():
    assert [job_status(c) for c in (CODE_OK, CODE_PARTIAL, CODE_FAILED, CODE_CANCELLED)] == list(FINISHED)
    assert job_status(CODE_PARTIAL, cancelled=True) == "cancelled"
    assert job_status(CODE_OK, cancelled=True) == "completed"      # Stop came when there was nothing left to stop
    assert job_status(99) == "failed"


def test_only_the_current_job_can_be_completed():
    # It used to take no id and close whichever job was current.
    mgr = JobManager()
    first, second = mgr.create_job(["a"], ["soundcloud"]), mgr.create_job(["b"], ["soundcloud"])
    assert mgr.complete_job(second.job_id, CODE_OK) is None
    assert (first.status, second.status) == ("running", "queued")
    assert mgr.complete_job(first.job_id, CODE_OK) is first


def test_a_job_is_set_up_before_it_says_running():
    # The event log was made after the status changed, and a page that polled
    # in between was told the stream was gone.
    seen = []
    mgr = JobManager()
    first = mgr.create_job(["a"], ["soundcloud"], on_start=lambda j: seen.append((j.job_id, j.status)))
    second = mgr.create_job(["b"], ["soundcloud"], on_start=lambda j: seen.append((j.job_id, j.status)))
    mgr.complete_job(first.job_id, CODE_OK)
    mgr.start_next(on_start=lambda j: seen.append((j.job_id, j.status)))
    assert seen == [(first.job_id, "queued"), (second.job_id, "queued")]


def test_corrupt_history_is_kept_as_bad_and_loads_empty(tmp_path, caplog):
    path = tmp_path / "jobs.json"
    path.write_text("{not json", encoding="utf-8")
    mgr = JobManager()
    with caplog.at_level(logging.WARNING, logger="src.job_manager"):
        mgr.set_history_path(path)
    assert mgr.get_jobs() == []
    assert not path.exists()
    assert (tmp_path / "jobs.json.bad").read_text(encoding="utf-8") == "{not json"
    assert any("Could not read job history" in r.message for r in caplog.records)


def test_non_list_history_is_kept_as_bad(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text('{"job_id": "x"}', encoding="utf-8")
    mgr = JobManager()
    mgr.set_history_path(path)
    assert mgr.get_jobs() == []
    assert (tmp_path / "jobs.json.bad").exists()


def test_history_saves_are_serialized_and_atomic(tmp_path, monkeypatch):
    path = tmp_path / "jobs.json"
    mgr = JobManager()
    mgr.set_history_path(path)
    mgr._jobs["a"] = Job(job_id="a", status="completed", created_at=2.0)
    mgr._jobs["b"] = Job(job_id="b", status="completed", created_at=1.0)

    writes = {"active": 0, "max": 0}
    real_write_text = Path.write_text

    def slow_write(self, data, *args, **kwargs):
        writes["active"] += 1
        writes["max"] = max(writes["max"], writes["active"])
        try:
            time.sleep(0.1)
            return real_write_text(self, data, *args, **kwargs)
        finally:
            writes["active"] -= 1

    monkeypatch.setattr(Path, "write_text", slow_write)
    replaced = []
    real_replace = os.replace

    def spy_replace(src, dst, *args, **kwargs):
        replaced.append((Path(src).name, Path(dst).name))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr("src.songfile.os.replace", spy_replace)

    threads = [threading.Thread(target=mgr._save_history) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert writes["max"] == 1
    assert replaced == [("jobs.json.tmp", "jobs.json")] * 2
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert [j["job_id"] for j in saved] == ["a", "b"]
    assert not (tmp_path / "jobs.json.tmp").exists()


def test_a_save_waits_for_a_file_something_has_open(tmp_path, monkeypatch):
    # Windows refuses to replace an open file: the save used to be lost.
    mgr = JobManager()
    mgr.set_history_path(tmp_path / "jobs.json")
    mgr._jobs["a"] = Job(job_id="a", status="completed", created_at=1.0)
    real_replace, refusals = os.replace, [PermissionError("in use")]

    def busy_once(src, dst):
        if refusals:
            raise refusals.pop()
        real_replace(src, dst)

    monkeypatch.setattr("src.songfile.os.replace", busy_once)
    monkeypatch.setattr("src.songfile.time.sleep", lambda s: None)
    mgr._save_history()
    assert [j["job_id"] for j in json.loads((tmp_path / "jobs.json").read_text(encoding="utf-8"))] == ["a"]


def test_save_failure_is_logged_not_raised(tmp_path, caplog):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    mgr = JobManager()
    mgr.set_history_path(blocker / "jobs.json")   # parent is a file
    mgr._jobs["a"] = Job(job_id="a", status="completed", created_at=1.0)
    with caplog.at_level(logging.WARNING, logger="src.job_manager"):
        mgr._save_history()
    assert any("Could not save job history" in r.message for r in caplog.records)


def test_history_keeps_only_the_newest_jobs(tmp_path):
    path = tmp_path / "jobs.json"
    mgr = JobManager()
    mgr.set_history_path(path)
    for i in range(HISTORY_LIMIT + 5):
        mgr._jobs[f"job{i}"] = Job(job_id=f"job{i}", status="completed", created_at=float(i))
    mgr._save_history()

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved) == HISTORY_LIMIT
    assert {j["job_id"] for j in saved} == {f"job{i}" for i in range(5, HISTORY_LIMIT + 5)}
    assert len(mgr.get_jobs()) == HISTORY_LIMIT


def test_history_trim_never_drops_an_unfinished_job(tmp_path):
    path = tmp_path / "jobs.json"
    mgr = JobManager()
    mgr.set_history_path(path)
    mgr._jobs["live"] = Job(job_id="live", status="running", created_at=0.0)
    mgr._current_job_id = "live"
    for i in range(HISTORY_LIMIT):
        mgr._jobs[f"job{i}"] = Job(job_id=f"job{i}", status="completed", created_at=float(i + 1))
    mgr._save_history()

    saved = {j["job_id"] for j in json.loads(path.read_text(encoding="utf-8"))}
    assert len(saved) == HISTORY_LIMIT
    assert "live" in saved
    assert "job0" not in saved and f"job{HISTORY_LIMIT - 1}" in saved
