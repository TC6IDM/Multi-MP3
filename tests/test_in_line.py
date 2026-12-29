"""A match picked on the Live tab for a missing song (#356). Nothing here goes on the network."""

import json
import logging
import threading
import time

import pytest

import web_app
from src import events
from src.coordinator import Coordinator, LinkResult
from src.downloaders.youtube import YouTubeMatcher
from src.event_bus import EventBus
from src.in_line import InLine, Pick
from src.job_manager import JobManager
from src.layout import staging
from src.match import Candidate, Scored
from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL
from src.state import DONE, FAILED, PENDING, UNAVAILABLE, StateStore
from src.tui import DownloadProgress
from tests.test_chosen import VIDEO, source  # noqa: F401
from tests.test_engine import LINK, FakeYdl, http_error, make_engine
from tests.test_playlist_page import SET, library
from tests.test_web import _sse_data, client  # noqa: F401

LOG = logging.getLogger("test-in-line")
OTHER = "https://soundcloud.com/a/sets/other"


class Heard(DownloadProgress):
    """What the page is told."""

    def __init__(self):
        super().__init__(enabled=False)
        self.said = []

    def track_progress(self, provider, link, event, data):
        self.said.append((event, data))

    def link_complete(self, provider, link, name, code):
        self.said.append(("link", code))

    def names(self):
        return [event for event, _ in self.said]


def wait_for(what):
    for _ in range(400):
        if what():
            return
        time.sleep(0.01)
    raise AssertionError("it never came")


@pytest.fixture
def line(tmp_path):
    """The queue, with a download that is only noted down. fails: raise these, one per try."""
    said = Heard()
    said.fetched, said.fails = [], []

    def fetch(pick):
        said.fetched.append((pick.key, pick.url))
        if said.fails and (e := said.fails.pop(0)):
            raise e
        pick.records[0].mark(pick.key, DONE)

    cancel = threading.Event()
    queue = InLine(fetch, said, LOG, cancel)
    yield queue, said, cancel
    cancel.set()
    queue.close()


def test_a_pick_waits_for_the_songs_of_its_playlist(tmp_path, line):
    queue, said, _ = line
    st = library(tmp_path, ("One", "", FAILED), ("Two", "", UNAVAILABLE))
    other = library(tmp_path, ("Three", "", FAILED), folder="Other", link=OTHER)
    queue.expect("soundcloud", [SET, OTHER])
    assert queue.add(Pick([st], "1", "first", "First", SET))
    assert queue.add(Pick([st], "1", VIDEO, "Second", SET))          # changed their mind
    assert queue.add(Pick([other], "1", "third", "Third", OTHER))
    queue.ended("soundcloud", OTHER)
    wait_for(lambda: said.fetched)
    time.sleep(0.05)
    assert said.fetched == [("1", "third")]                         # that playlist is done, the first isn't
    queue.ended("soundcloud", SET + "?utm_source=x")
    wait_for(lambda: len(said.fetched) == 2)
    queue.close()
    assert said.fetched[1] == ("1", VIDEO)
    # Every song that could still be fetched is there, so the playlist is done after all
    assert said.said[-1] == ("link", CODE_OK) and queue.completed == {("soundcloud", st.key), ("soundcloud", other.key)}
    assert said.said[0] == ("track_waiting", {"key": "1", "title": "First"})
    assert not queue.add(Pick([st], "2", "late", "Late", SET))       # the run is over


def test_what_is_left_goes_when_the_lanes_have_ended(tmp_path, line):
    queue, said, _ = line
    st = library(tmp_path, ("One", "", FAILED), ("Two", "", FAILED), ("Three", "", PENDING))
    queue.expect("soundcloud", [SET])
    for key in ("1", "2"):
        queue.add(Pick([st], key, VIDEO, "It", SET))
    said.fails = [RuntimeError("boom"), None]
    queue.close()                       # its lane broke, and never said that the playlist is over
    assert [k for k, _ in said.fetched] == ["1", "2"]
    assert said.names() == ["track_waiting", "track_waiting", "track_picked", "track_failed", "track_picked",
                            "track_complete"]                       # and no "done": the third is still to do
    failed = dict(said.said)["track_failed"]
    assert failed["error"].startswith("The one you picked didn’t work.") and not failed["unavailable"]
    assert st.track("1")["error"] == failed["error"] and st.track("1")["status"] == FAILED


def test_a_rate_limit_is_waited_out_once(tmp_path, line):
    queue, said, _ = line
    st = library(tmp_path, ("One", "", FAILED))
    said.fails = [http_error(429)] * 3
    queue.add(Pick([st], "1", VIDEO, "It", SET))
    queue.close()
    assert len(said.fetched) == 2 and "refusing downloads" in st.track("1")["error"]


def test_stop_keeps_a_pick_for_the_next_run(tmp_path, line):
    queue, said, cancel = line
    st = library(tmp_path, ("One", "", FAILED))
    queue.expect("soundcloud", [SET])
    queue.add(Pick([st], "1", VIDEO, "It", SET))
    cancel.set()
    assert not queue.add(Pick([st], "1", "x", "Later", SET))
    queue.close()
    t = StateStore(tmp_path).all()[0].track("1")
    assert not said.fetched and (t["chosen"], t["status"]) == (VIDEO, PENDING)


@pytest.mark.parametrize("stopped", [False, True])
def test_a_run_takes_the_song_along(tmp_path, monkeypatch, source, stopped):  # noqa: F811
    st = library(tmp_path, ("One", "(0001) One.m4a", DONE), ("Two", "", FAILED))
    said = Heard()
    run = Coordinator(tmp_path, LOG, progress=said)

    class Lane:
        def run(self, links):
            own = run.store.open("soundcloud", SET)
            assert run.records_of("soundcloud", SET) == [own]        # not a second copy of the record
            assert run.is_missing(own, "2") and not run.is_missing(own, "1")
            assert run.pick(Pick([own], "2", VIDEO, "It", SET))
            assert not source["asked"]
            if stopped:
                run.cancel.set()
            return [LinkResult("soundcloud", SET, "Mix", CODE_CANCELLED if stopped else CODE_PARTIAL)]

    monkeypatch.setattr(run, "_engine_lane", lambda p, n: Lane())
    monkeypatch.setattr(run, "_check_health", lambda providers: None)
    links = tmp_path / "some-links.txt"
    links.write_text(SET, encoding="utf-8")
    code = run.process_all(links)
    t = StateStore(tmp_path).load("soundcloud", st.key).track("2")
    if stopped:
        assert code == CODE_CANCELLED and t["chosen"] == VIDEO and t["status"] == PENDING and not source["asked"]
        return
    assert code == CODE_OK              # the one song that was missing is there
    assert (t["status"], t["file"], t["chosen"]) == (DONE, "Mix/(0002) Two.mp3", VIDEO)
    assert (tmp_path / t["file"]).is_file() and "(0002) Two.mp3" in (tmp_path / "Mix.m3u8").read_text(encoding="utf-8")
    assert run.totals()["failed"] == 0 and said.names()[-2:] == ["track_complete", "link"]
    assert not staging(tmp_path, "chosen").exists()


def test_a_playlist_under_two_links_has_it_in_both(tmp_path, source):  # noqa: F811
    for link in (SET, SET + "2"):
        library(tmp_path, ("One", "", FAILED), link=link)
    run = Coordinator(tmp_path, LOG, progress=Heard())
    records = run.records_of("soundcloud", SET)
    assert len(records) == 2 and run.pick(Pick(records, "1", VIDEO, "It", SET))
    run.in_line.close()
    run.finisher.close()
    assert [st.track("1")["status"] for st in StateStore(tmp_path).all()] == [DONE, DONE]


def test_a_lane_that_ends_says_so_and_leaves_the_picked_song_alone(tmp_path):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=1)
    ended = []
    engine.ended = lambda *which: ended.append(which)
    half_done = staging(tmp_path, "chosen") / "song.part"
    half_done.parent.mkdir(parents=True)
    half_done.write_bytes(b"x")
    engine.run([LINK])
    assert ended == [(engine.provider, LINK)] and half_done.is_file()


# ── From the page ────────────────────────────────────────────────────

@pytest.fixture
def youtube(monkeypatch):
    """What a search finds: these scores, best first."""
    said = {"asked": [], "scores": [0.69, 0.61, 0.52, 0.48, 0.41, 0.35, 0.1], "fails": None}

    def find(self, want, exclude=None):
        said["asked"].append((want.title, exclude))
        if said["fails"]:
            raise said["fails"]
        ranked = [Scored(Candidate(f"https://www.youtube.com/watch?v=video00000{i}", f"Two {i}", "Up", 200,
                                   id=f"video00000{i}"), s) for i, s in enumerate(said["scores"])]
        if ranked:
            ranked[0].others = ranked[1:]
        return None, ranked[0] if ranked else None

    monkeypatch.setattr(YouTubeMatcher, "find", find)
    monkeypatch.setattr("src.try_again._until", {})
    return said


def matches(client, key="2", **more):  # noqa: F811
    return client.post("/api/live/matches", json={"provider": "soundcloud", "link": SET, "key": key, **more})


def retry(client, key="2", url=VIDEO, **more):  # noqa: F811
    return client.post("/api/live/retry", json={"provider": "soundcloud", "link": SET, "key": key, "url": url, **more})


def test_the_best_five_with_one_search_each_time(client, youtube):  # noqa: F811
    st = library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE), ("Two", "", UNAVAILABLE))
    st.note("2", not_these=["nope"], duration_ms=180_000)
    st.save()
    found = matches(client).json()
    assert (found["title"], found["length"]) == ("Two", 180) and youtube["asked"] == [("Two", {"nope"})]
    assert [c["score"] for c in found["candidates"]] == [0.69, 0.61, 0.52, 0.48, 0.41]
    assert found["candidates"][0]["differs"].startswith("20 s longer")
    # On record: no search, unless it is asked for
    st.note("2", close=[{"url": VIDEO, "title": "Kept", "channel": "Up", "score": 0.6, "id": "x", "duration": 200}])
    st.save()
    assert [c["title"] for c in matches(client).json()["candidates"]] == ["Kept"] and len(youtube["asked"]) == 1
    assert len(matches(client, again=True).json()["candidates"]) == 5 and len(youtube["asked"]) == 2
    youtube["scores"] = [0.2]
    assert matches(client, again=True).json()["candidates"] == []
    for key in ("1", "9"):              # it is here, and there is no such song
        assert matches(client, key).status_code == 404


def test_youtube_that_refuses_is_left_alone(client, youtube):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", FAILED))
    youtube["fails"] = RuntimeError("no such host")
    r = matches(client)
    assert r.status_code == 502 and r.json()["detail"] == "YouTube couldn’t be searched: no such host"
    youtube["fails"] = http_error(429)
    for _ in range(3):
        r = matches(client)
        assert r.status_code == 503 and r.json()["detail"].startswith("YouTube is refusing searches for now. Try again")
    assert len(youtube["asked"]) == 2


def test_a_search_never_waits_for_a_runs_cooldown(client, youtube, monkeypatch):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "", DONE), ("Two", "", FAILED))
    run = Coordinator(web_app.DEFAULT_OUTPUT, LOG, progress=Heard())
    run._limiter("youtube").on_rate_limited(300, issued_at=run._limiter("youtube").stamp())
    monkeypatch.setattr(web_app, "_run_now", run)
    assert matches(client).status_code == 503 and not youtube["asked"]


def test_after_the_run_it_is_downloaded_at_once(client, source):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    library(root, ("One", "(0001) One.m4a", DONE), ("Two", "", FAILED))
    bus = web_app._buses["over"] = EventBus()
    counts = {"done": 1, "failed": 1, "pending": 0, "unavailable": 0, "total": 2, "new": 0}
    bus.push(events.JOB_STARTED, links={})
    bus.push(events.JOB_ENDED["partial"], status="partial", counts=counts)
    bus.close()
    source["fails"] = http_error(404)
    r = retry(client, job="over")
    assert r.status_code == 502 and "no song at that link" in r.json()["detail"]
    assert len(bus) == 2 and StateStore(root).all()[0].track("2")["status"] == FAILED
    source["fails"] = None
    r = retry(client, job="over").json()
    assert r["complete"] and r["match"]["by_hand"] and r["match"]["title"] == "The real one"
    assert StateStore(root).all()[0].track("2")["file"] == "Mix/(0002) Two.mp3"
    # A page that is opened now replays the run with the song in it
    said = _sse_data(client.get("/api/jobs/over/events").text)
    assert [e["type"] for e in said] == ["job.started", "track.progress", "link.complete", "job.partial", "done"]
    assert (said[1]["event"], said[1]["key"], said[2]["code"]) == ("track_complete", "2", CODE_OK)
    assert said[3]["status"] == "completed" and said[3]["counts"] == {**counts, "done": 2, "failed": 0, "new": 1}
    assert retry(client).status_code == 404         # nothing missing any more
    assert retry(client, url="https://example.com/x").status_code == 400


def test_during_the_run_it_gets_in_line(client, source, monkeypatch):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    library(root, ("One", "(0001) One.m4a", DONE), ("Two", "", FAILED))
    job = JobManager().create_job([SET], ["soundcloud"])
    run = Coordinator(root, LOG, progress=Heard())
    run.in_line.expect("soundcloud", [SET])
    monkeypatch.setattr(web_app, "_run_now", run)
    try:
        assert retry(client, title="It").json() == {"waiting": True} and not source["asked"]
        run.in_line.close()
        assert source["asked"] == [("youtube", VIDEO)]
        # It has just ended: neither in line nor beside it
        run.store.opened()
        library(root, ("One", "(0001) One.m4a", DONE), ("Two", "", FAILED))
        assert retry(client).status_code == 409
    finally:
        JobManager().complete_job(job.job_id, CODE_OK)


def test_an_event_after_the_end_only_goes_in_a_log_that_has_one():
    bus = EventBus()
    bus.push(events.JOB_STARTED)
    bus.add_before_end(events.TRACK_PROGRESS, key="1")       # still going
    bus.close()
    bus.add_before_end(events.TRACK_PROGRESS, key="1")       # it never said how it ended
    assert [json.loads(p)["type"] for _, p in bus.read()] == [events.JOB_STARTED]
