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
    progress.youtube_refused(False)
    sent = {json.loads(p)["type"] for _, p in bus.read(0)}
    assert sent == {t for t in events.STATE_EVENTS | events.LOG_EVENTS if t != "log" and not t.startswith("job.")}
    assert events.LOG_EVENTS == {"log", "track.log"} and "track.progress" in events.STATE_EVENTS
    # A new method on WebProgress has to be added above
    own = {n for n in vars(WebProgress) if not n.startswith("_")}
    assert own == {"link_started", "link_metadata", "track_progress", "link_complete", "provider_status",
                   "youtube_refused"}
    assert all(hasattr(DownloadProgress, n) for n in own)


def test_what_each_event_carries():
    # The Live tab reads these names (CLAUDE.md, "Event protocol"): one renamed here
    # left it empty with every test green (#182).
    bus = EventBus()
    progress, link = WebProgress(bus), "https://soundcloud.com/a/sets/my-set?si=x"
    tracks = [{"num": 1, "title": "One", "status": "pending"}]
    progress.link_started("soundcloud", link, "", 12, queued=True)
    progress.link_metadata("soundcloud", link, tracks)
    progress.track_progress("soundcloud", link, "track_complete", {"index": 3, "title": "Three"})
    progress.track_progress("soundcloud", link, "log", {"line": "raw"})
    progress.provider_status("soundcloud", "cooldown", {"seconds": 60, "rate": 5, "reason": "429"})
    progress.provider_status("soundcloud", "rate", {"rate": 20})
    progress.link_complete("soundcloud", link, "My set", 2)
    sent = [json.loads(p) for _, p in bus.read(0)]
    assert all(e.pop("ts") > 0 and e.pop("provider") == "soundcloud" for e in sent)
    assert all(e.pop("link") == link for e in sent if not e["type"].startswith("provider."))
    assert sent == [
        {"type": "link.started", "name": "my-set", "total_tracks": 12, "queued": True},
        {"type": "link.metadata", "tracks": tracks},
        {"type": "track.progress", "event": "track_complete", "index": 3, "title": "Three"},
        {"type": "track.log", "event": "log", "line": "raw"},
        {"type": "provider.cooldown", "seconds": 60, "rate": 5, "reason": "429"},
        {"type": "provider.rate", "rate": 20},
        {"type": "link.complete", "name": "My set", "code": 2},
    ]


def test_the_page_going_away_never_reaches_the_run():
    WebProgress(None).link_complete("youtube", "x", "X", 0)
    bus = EventBus()
    bus.push = None         # broken in whatever way
    WebProgress(bus).link_complete("youtube", "x", "X", 0)


def test_past_the_cap_the_log_stays_bounded_and_readable():
    bus = EventBus(maxlen=100, log_maxlen=10)
    for i in range(1000):
        bus.push("track.progress", i=i)
    assert 100 <= len(bus) <= 110 and bus.dropped == 1000 - len(bus)
    got = [seq for seq, _ in bus.read(0, limit=2000)]
    assert got == list(range(got[0], 1001))             # the newest, with no gaps


def test_a_very_long_run_still_replays_the_page():
    # The oldest events went first past the cap, and those are the run's layout.
    bus = EventBus(log_maxlen=10)
    progress = WebProgress(bus)
    link, other = "https://soundcloud.com/a/sets/b", "https://soundcloud.com/a/sets/c"
    bus.push(events.JOB_STARTED, links={"soundcloud": [link, other]})
    progress.link_started("soundcloud", link, "B", 3, queued=True)
    for title in ("before", "after"):
        progress.link_metadata("soundcloud", link, [{"num": 1, "title": title}])
    progress.link_started("soundcloud", link, "B", 3)
    progress.track_progress("soundcloud", link, "track_failed", {"index": 1, "error": "HTTP 403"})
    progress.track_progress("soundcloud", link, "track_complete", {"index": 1})
    progress.track_progress("soundcloud", link, "track_failed", {"index": 2, "error": "gone"})
    for _ in range(2):
        progress.track_progress("soundcloud", link, "track_complete", {"title": "Intro"})     # two of one name
    progress.link_complete("soundcloud", link, "B", 2)
    for i in range(70_000):
        progress.track_progress("soundcloud", other, "track_active", {"filename": str(i)})

    got, cursor = [], 0
    while batch := bus.read(cursor):
        got += batch
        cursor = batch[-1][0]
    seqs = [seq for seq, _ in got]
    assert seqs == sorted(set(seqs)) and seqs[-1] == bus.last_seq
    assert len(got) == len(bus) == bus.last_seq - bus.dropped
    kept = [json.loads(p) for _, p in got[:9]]
    assert [(e["type"], e.get("event")) for e in kept] == [
        ("job.started", None), ("link.metadata", None), ("link.started", None),
        ("track.progress", "track_complete"), ("track.progress", "track_failed"),
        ("track.progress", "track_complete"), ("track.progress", "track_complete"),
        ("link.complete", None), ("track.progress", "track_active")]
    assert kept[1]["tracks"][0]["title"] == "after" and kept[2]["queued"] is False
    assert bus.read(seqs[2], limit=1) == [got[3]]         # a dropped connection resumes among them


def test_a_type_nobody_listed_is_kept():
    bus = EventBus(log_maxlen=10)
    bus.push("something.new")
    for i in range(50):
        bus.push("track.log", line=str(i))
    assert json.loads(bus.read(0)[0][1])["type"] == "something.new"


def test_the_page_handles_every_state_event():
    page = (Path(__file__).parent.parent / "static" / "js" / "live.js").read_text(encoding="utf-8")
    handler = re.search(r"^function handleLiveEvent\(d\) \{.*?^\}", page, re.M | re.S)
    assert handler
    ends = set(events.JOB_ENDED.values())
    for kind in (events.STATE_EVENTS | events.LOG_EVENTS | {events.DONE}) - ends:
        assert f"t === '{kind}'" in handler[0], kind
    assert "t.startsWith('job.')" in handler[0]     # every way a run ends
