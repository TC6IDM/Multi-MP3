import json
import re
from pathlib import Path

from src import events
from src.event_bus import EventBus
from src.tui import DownloadProgress
from src.web_progress import WebProgress


def test_replay_from_start_returns_everything_in_order():
    bus = EventBus()
    bus.push("job.started")
    bus.push("log", message="hello")
    bus.push("track.progress", event="track_complete")
    seqs = [s for s, _ in bus.read(0)]
    kinds = [json.loads(p)["type"] for _, p in bus.read(0)]
    assert seqs == [1, 2, 3]
    assert kinds == ["job.started", "log", "track.progress"]


def test_cursor_resumes_without_duplicates():
    bus = EventBus()
    for i in range(10):
        bus.push("track.progress", i=i)
    first = bus.read(0, limit=4)
    rest = bus.read(first[-1][0])
    assert [json.loads(p)["i"] for _, p in first + rest] == list(range(10))


def test_two_readers_each_see_every_event():
    bus = EventBus()
    bus.push("link.started")
    assert bus.read(0) == bus.read(0)       # reading doesn't consume


def test_log_lines_are_capped_but_state_is_kept():
    bus = EventBus(maxlen=1000, log_maxlen=10)
    bus.push("link.started")
    for i in range(50):
        bus.push("log", message=str(i))
    events = [json.loads(p) for _, p in bus.read(0, limit=1000)]
    assert events[0]["type"] == "link.started"
    logs = [e for e in events if e["type"] == "log"]
    assert 10 <= len(logs) <= 11 and logs[-1]["message"] == "49"


def test_closed_bus_still_replays():
    bus = EventBus()
    bus.push("job.completed")
    bus.close()
    bus.push("log", message="too late")
    assert bus.closed and len(bus.read(0)) == 1 and bus.last_seq == 1


def test_the_page_is_sent_only_what_it_draws():
    # The CLI's overall bar used to be sent, stored and replayed here as well.
    bus = EventBus()
    with WebProgress(bus) as progress:
        progress.add_task("SoundCloud", total=2)
        progress.advance("SoundCloud")
        assert len(bus) == 0
        progress.link_started("soundcloud", "https://soundcloud.com/a/sets/b", "B")
    assert [json.loads(p)["type"] for _, p in bus.read(0)] == ["link.started"]


def test_every_type_the_run_can_send_is_listed():
    bus = EventBus()
    progress = WebProgress(bus)
    progress.link_started("youtube", "x", "X")
    progress.link_metadata("youtube", "x", [])
    progress.track_progress("youtube", "x", "track_complete", {})
    progress.track_progress("youtube", "x", "log", {"line": "raw"})
    progress.link_complete("youtube", "x", "X", 0)
    for kind in ("cooldown", "rate"):
        progress.provider_status("youtube", kind, {"rate": 10})
    sent = {json.loads(p)["type"] for _, p in bus.read(0)}
    assert sent == {t for t in events.STATE_EVENTS | events.LOG_EVENTS if t != "log" and not t.startswith("job.")}
    assert events.LOG_EVENTS == {"log", "track.log"} and "track.progress" in events.STATE_EVENTS
    # A new method on WebProgress has to be added above
    own = {n for n in vars(WebProgress) if not n.startswith("_")}
    assert own == {"link_started", "link_metadata", "track_progress", "link_complete", "provider_status"}
    assert all(hasattr(DownloadProgress, n) for n in own)


def test_a_type_nobody_listed_is_kept():
    bus = EventBus(log_maxlen=10)
    bus.push("something.new")
    for i in range(50):
        bus.push("track.log", line=str(i))
    assert json.loads(bus.read(0)[0][1])["type"] == "something.new"


def test_the_page_handles_every_state_event():
    page = (Path(__file__).parent.parent / "templates" / "index.html").read_text(encoding="utf-8")
    handler = re.search(r"^function handleLiveEvent\(d\) \{.*?^\}", page, re.M | re.S)
    assert handler
    ends = set(events.JOB_ENDED.values())
    for kind in (events.STATE_EVENTS | events.LOG_EVENTS | {events.DONE}) - ends:
        assert f"t === '{kind}'" in handler[0], kind
    assert "t.startsWith('job.')" in handler[0]     # every way a run ends
