"""Small pure functions from the page's own script, run in Node — offline.

The page has no build step, so its functions are cut out of the template as
they are. Skipped where Node isn't installed.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).parent.parent / "templates" / "index.html"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node")


def js(name: str, *calls: list) -> list:
    """What the page's top-level `function name(…)` returns for each argument list."""
    found = re.search(rf"^function {name}\(.*?^\}}", PAGE.read_text(encoding="utf-8"), re.S | re.M)
    assert found, f"{name} isn't in {PAGE.name}"
    script = f"{found.group(0)}\nconsole.log(JSON.stringify({json.dumps(calls)}.map(a => {name}(...a))));"
    out = subprocess.run([str(NODE), "-e", script], capture_output=True, encoding="utf-8", timeout=30, check=True)
    return json.loads(out.stdout)


def test_a_duration_never_shows_sixty_seconds():
    # 119.6 s used to print "1m 60s": the seconds were rounded after the split.
    assert js("fmtDuration", [59.4], [59.6], [119.6], [3599.6], [3600], [0], [None], [5400]) == [
        "59s", "1m 00s", "2m 00s", "1h 0m", "1h 0m", "0s", "—", "1h 30m"]


def test_a_song_really_called_track_1_is_not_a_placeholder():
    # Its title used to be overwritten by the first file name that arrived.
    assert js("isPlaceholder", [{"title": "Track 1"}], [{"title": "Track 1", "placeholder": False}],
              [{"title": "Track 1", "placeholder": True}], [{"title": ""}]) == [False, False, True, True]


def test_the_playlist_totals_arent_recounted_for_every_song():
    # 5,000 songs times 25,000 events: the header's own loop over the list (#160).
    page = PAGE.read_text(encoding="utf-8")
    for name in ("renderTrackHeader", "setTrackStatus", "changeTrack", "tallyTrack"):
        body = re.search(rf"^function {name}\(.*?^\}}", page, re.S | re.M)
        assert body and not re.search(r"\bfor\b|\.(?:filter|forEach|reduce|map)\(", body.group(0)), name


def test_a_run_never_starts_when_the_typed_links_couldnt_be_saved():
    # It ran with the file's links instead of the ones on screen (#200).
    page = PAGE.read_text(encoding="utf-8")
    start = page[page.index("$('btn-start').addEventListener("):]
    assert 0 < start.index("await saveRaw();") < start.index("if (rawDirty) return;") < start.index("launchJob(")


def test_starting_and_stopping_a_run_keeps_your_place_and_says_so():
    # Both buttons go away when pressed: the keyboard started over at the top (#194).
    page = PAGE.read_text(encoding="utf-8")
    launch = page[page.index("async function launchJob("):]
    launch = launch[:launch.index("\n}\n")]
    assert launch.index("attachToJob(") < launch.index("$('live-heading').focus()") < launch.index("toast(`Started ")
    stop = page[page.index("$('btn-cancel').addEventListener("):]
    assert "$('live-heading').focus()" in stop[:stop.index("\n});")]
    assert re.search(r'id="live-heading" tabindex="-1"', page) and re.search(r'id="run-status"[^>]*role="status"', page)


def test_a_question_starts_without_the_last_answer():
    # Escape after an earlier OK used to reset every playlist (#147). Only a
    # browser can press it, so this just keeps the line from being lost.
    page = PAGE.read_text(encoding="utf-8")
    ask = page[page.index("function confirmDialog("):]
    assert 0 < ask.index("dlg.returnValue = ''") < ask.index("dlg.showModal()")


def test_the_library_sorted_and_filtered():
    items = [
        {"name": "a", "key": "1", "provider": "youtube", "size_bytes": 5, "changed_at": 10, "failed": 1},
        {"name": "b", "key": None, "provider": None, "size_bytes": 9},             # a folder without a record
        {"name": "c", "key": "3", "provider": "spotify", "size_bytes": 5, "changed_at": 30, "unavailable": 2},
        {"name": "d", "key": "4", "provider": "youtube", "size_bytes": 0, "changed_at": 0, "failed": 0},
    ]
    def names(sort, show="all"):
        return "".join(i["name"] for i in js("libraryView", [items, sort, show])[0])

    assert [names(s) for s in ("name", "size", "changed", "failures")] == ["abcd", "bacd", "cadb", "cabd"]
    assert [names("name", s) for s in ("failed", "youtube", "spotify", "soundcloud")] == ["ac", "ad", "c", ""]
    assert names("changed", "youtube") == "ad" and names("made up") == "abcd"
    items[3]["pinned"] = items[2]["pinned"] = True          # at the top in every order, and sorted among themselves
    assert [names(s) for s in ("name", "size", "failures")] == ["cdab", "cdba", "cdab"]
    assert names("name", "failed") == "ca"
    gym = [{"provider": p, "key": k} for p, k in (("youtube", "1"), ("spotify", "3"), ("youtube", "3"))]
    assert "".join(i["name"] for i in js("libraryView", [items, "name", "group:Gym", gym])[0]) == "ca"
    assert js("libraryView", [items, "name", "group:Gym", []]) == [[]]


def test_the_percentage_in_the_tab():
    def part(songs, settled=0, over=False):
        return {"songs": songs, "settled": settled, "over": over}

    assert js("runPercent",
              [[]], [[part(0), part(0)]],                       # nothing is known yet
              [[part(100, 42)]], [[part(100, 100)]],            # never 100% while it runs
              [[part(100, 100), part(0)]],                      # the other one isn't read yet
              [[part(50, 20, over=True), part(50)]],            # over: nothing left to do in it
              [[part(0, over=True), part(10, 5)]],              # an empty or deleted playlist
              ) == [None, None, 42, 99, 50, 50, 50]


def test_which_pasted_text_has_a_playlist_link():
    ours = ["https://open.spotify.com/playlist/37i9", "My mix: http://soundcloud.com/a/sets/b?si=x",
            "one\nhttps://music.youtube.com/playlist?list=PL", "https://youtu.be/x", "https://music.apple.com/ca/album/x/1"]
    others = ["", "Glass Satellites", "youtube.com", "https://example.com/youtube.com/x", "https://notspotify.com/x",
              "https://support.apple.com/x", "https://soundcloud.com", "C:/Music/soundcloud.com/x"]
    assert js("holdsLink", *([t] for t in ours + others)) == [True] * len(ours) + [False] * len(others)
