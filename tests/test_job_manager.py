from src.job_manager import FINISHED, JobManager, job_status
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


def test_jobs_left_running_by_a_dead_server_load_as_cancelled(tmp_path):
    mgr = JobManager()
    mgr.set_history_path(tmp_path / "jobs.json")
    mgr.create_job(["a"], ["spotify"])
    mgr._save_history()

    JobManager._instance = None
    reloaded = JobManager()
    reloaded.set_history_path(tmp_path / "jobs.json")
    assert reloaded.get_jobs()[0]["status"] == "cancelled"


def test_unavailable_tracks_are_kept_and_said():
    counts = {"done": 130, "unavailable": 7, "total": 137}
    mgr = JobManager()
    job = mgr.create_job(["a"], ["soundcloud"])
    mgr.complete_job(mgr.current_job_id, 0, counts)
    assert (job.status, job.unavailable) == ("completed", 7)
    assert job.to_dict()["unavailable"] == 7          # what History is sent
    assert run_summary("completed", counts) == ("Multi-MP3: all done", "130/137 tracks downloaded · 7 unavailable")
    assert run_summary("partial", {"done": 1, "failed": 1, "total": 2})[1] == "1/2 tracks downloaded · 1 failed"


def test_every_exit_code_has_its_word():
    assert [job_status(c) for c in (CODE_OK, CODE_PARTIAL, CODE_FAILED, CODE_CANCELLED)] == list(FINISHED)
    assert job_status(CODE_PARTIAL, cancelled=True) == "cancelled"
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
