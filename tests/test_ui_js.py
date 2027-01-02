"""Small pure functions from the page's own script, run in Node — offline.

The page has no build step, so its functions are cut out of its scripts as
they are. Skipped where Node isn't installed.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
# In the order the page loads them
SCRIPTS = re.findall(r"own\('js/(\w+)\.js'\)", HTML)
PAGE = "\n".join([HTML, *((ROOT / "static" / "js" / f"{name}.js").read_text(encoding="utf-8")
                          for name in [*SCRIPTS, "listen"])])
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node")


def js(name: str, *calls: list) -> list:
    """What the page's top-level `function name(…)` returns for each argument list."""
    found = re.search(rf"^function {name}\(.*?^\}}", PAGE, re.S | re.M)
    assert found, f"{name} isn't on the page"
    script = f"{found.group(0)}\nconsole.log(JSON.stringify({json.dumps(calls)}.map(a => {name}(...a))));"
    out = subprocess.run([str(NODE), "-e", script], capture_output=True, encoding="utf-8", timeout=30, check=True)
    return json.loads(out.stdout)


def run(*names: str, script: str) -> object:
    """What `script` returns, with these functions of the page to call."""
    parts = [re.search(rf"^function {name}\(.*?(?:^\}}|\}}$)", PAGE, re.S | re.M) for name in names]
    assert all(parts), names
    code = "\n".join(p.group(0) for p in parts if p) + f"\nconsole.log(JSON.stringify((() => {{ {script} }})()));"
    out = subprocess.run([str(NODE), "-e", code], capture_output=True, encoding="utf-8", timeout=30, check=True)
    return json.loads(out.stdout)


def minutes_left(script: str) -> object:
    """Of a made-up run. T is when it began, and s(n) is n seconds after that."""
    return run("paceTime", "songEnded", "coolDown", "timeLeft", script=(
        "const T = 1.8e12, s = n => T + n * 1000, p = {}, min = ms => ms === null ? null : Math.round(ms / 6000) / 10;"
        + script))


def test_the_time_left_of_a_steady_run():
    steady = "for (let i = 1; i <= 30; i++) songEnded(p, s(i * 10)); "
    assert minutes_left(steady + "return min(timeLeft(p, s(300), 60))") == 10
    # Nothing has ended for five minutes: it is slower than it was
    assert minutes_left(steady + "return min(timeLeft(p, s(600), 60))") > 20
    # It got faster: only the last 20 count
    assert minutes_left(steady + "for (let i = 1; i <= 20; i++) songEnded(p, s(300 + i * 5));"
                                 "return min(timeLeft(p, s(400), 60))") == 5
    assert minutes_left(steady + "return timeLeft(p, s(300), 0)") is None


def test_a_song_is_found_by_any_of_its_words_and_without_its_accents():
    songs = ("const songs = [['Café del Mar', 'Énergie 52', 'Trance'], ['Mar', 'Kito', 'Gym']]"
             ".map(([title, artist, list]) => ({ title, words: plain(title + ' ' + artist + ' ' + list) }));")
    for words, titles in (("cafe", ["Café del Mar"]), ("MAR gym", ["Mar"]), ("mar", ["Café del Mar", "Mar"]),
                          ("energie  del", ["Café del Mar"]), ("nothing", [])):
        assert run("plain", "found", script=f"{songs} return found(songs, {words!r}).map(s => s.title)") == titles


def test_a_song_in_two_playlists_is_there_once():
    songs = "[['One', 'Kito', 1], ['one', 'KITO', 2], ['Intro', '', 1], ['Intro', '', 2]]"
    assert run("plain", "once", script=(
        f"return once({songs}.map(([title, artist, list]) => ({{ title, artist, list }}))).map(s => [s.title, s.list])")
    ) == [["One", 1], ["Intro", 1], ["Intro", 2]]


def test_shuffled_keeps_every_song_and_starts_with_the_one_that_was_chosen():
    every = list(range(50))
    chosen, mixed = js("shuffled", [every, 7], [every, -1])
    assert chosen[0] == 7 and sorted(chosen) == sorted(mixed) == every != mixed


def test_nothing_is_said_before_there_is_enough_to_go_on():
    assert minutes_left("return timeLeft(p, s(60), 100)") is None
    assert minutes_left("for (let i = 1; i <= 4; i++) songEnded(p, s(i * 20)); return timeLeft(p, s(80), 100)") is None
    assert minutes_left("for (let i = 1; i <= 9; i++) songEnded(p, s(i)); return timeLeft(p, s(10), 100)") is None


def test_a_cooldown_is_waited_for_and_isnt_the_pace():
    before = "for (let i = 1; i <= 10; i++) songEnded(p, s(i * 10)); coolDown(p, s(100), 180000); "
    assert minutes_left(before + "return min(timeLeft(p, s(100), 60))") == 13
    assert minutes_left(before + "return min(timeLeft(p, s(220), 60))") == 11
    # A song that was on its way when it began, and the first ones after it
    after = before + "songEnded(p, s(105)); for (let i = 1; i <= 5; i++) songEnded(p, s(280 + i * 10)); "
    assert 9 <= minutes_left(after + "return min(timeLeft(p, s(330), 60))") <= 10
    # A second one before the first is over counts once
    twice = before + "coolDown(p, s(160), 180000); return [p.paused, (p.cooldownUntil - T) / 1000]"
    assert minutes_left(twice) == [240000, 340]


def test_the_time_left_in_words():
    def words(*minutes, more=False):
        return js("timeWords", *[[m * 60000, more] for m in minutes])

    assert words(0.2, 1.4, 1.6, 9.4) == ["about a minute left"] * 2 + ["about 2 min left", "about 9 min left"]
    assert words(9.6, 12.4, 13, 57) == ["about 10 min left"] * 2 + ["about 15 min left", "about 55 min left"]
    assert words(58, 80, 119, 610) == ["about 1 h left", "about 1 h 30 min left", "about 2 h left", "about 10 h left"]
    assert words(20, more=True) == ["over 20 min left"]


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
    page = PAGE
    for name in ("renderTrackHeader", "setTrackStatus", "changeTrack", "tallyTrack"):
        body = re.search(rf"^function {name}\(.*?^\}}", page, re.S | re.M)
        assert body and not re.search(r"\bfor\b|\.(?:filter|forEach|reduce|map)\(", body.group(0)), name


def test_a_run_never_starts_when_the_typed_links_couldnt_be_saved():
    # It ran with the file's links instead of the ones on screen (#200).
    page = PAGE
    start = page[page.index("$('btn-start').addEventListener("):]
    assert 0 < start.index("await saveRaw();") < start.index("if (rawDirty) return;") < start.index("launchJob(")


def test_starting_and_stopping_a_run_keeps_your_place_and_says_so():
    # Both buttons go away when pressed: the keyboard started over at the top (#194).
    page = PAGE
    launch = page[page.index("async function launchJob("):]
    launch = launch[:launch.index("\n}\n")]
    assert launch.index("attachToJob(") < launch.index("$('live-heading').focus()") < launch.index("toast(`Started ")
    stop = page[page.index("$('btn-cancel').addEventListener("):]
    assert "$('live-heading').focus()" in stop[:stop.index("\n});")]
    assert re.search(r'id="live-heading" tabindex="-1"', page) and re.search(r'id="run-status"[^>]*role="status"', page)


def test_a_question_starts_without_the_last_answer():
    # Escape after an earlier OK used to reset every playlist (#147). Only a
    # browser can press it, so this just keeps the line from being lost.
    page = PAGE
    ask = page[page.index("function confirmDialog("):]
    assert 0 < ask.index("dlg.returnValue = ''") < ask.index("dlg.showModal()")


def test_the_library_sorted_and_filtered():
    items = [
        {"name": "a", "key": "1", "provider": "youtube", "size_bytes": 5, "changed_at": 10, "failed": 1},
        {"name": "b", "key": None, "provider": None, "size_bytes": 9},             # a folder without a record
        {"name": "c", "key": "3", "provider": "spotify", "size_bytes": 5, "changed_at": 30, "unavailable": 2},
        {"name": "d", "key": "4", "provider": "youtube", "size_bytes": 0, "changed_at": 0, "failed": 0},
    ]
    def view(*args):
        return "".join(i["name"] for i in run("partsOf", "isIn", "libraryView",
                                              script=f"return libraryView(...{json.dumps([items, *args])})"))

    def names(sort, show="all"):
        return view(sort, show)

    assert [names(s) for s in ("name", "size", "changed", "failures")] == ["abcd", "bacd", "cadb", "cabd"]
    assert [names("name", s) for s in ("failed", "youtube", "spotify", "soundcloud")] == ["ac", "ad", "c", ""]
    assert names("changed", "youtube") == "ad" and names("made up") == "abcd"
    items[3]["pinned"] = items[2]["pinned"] = True          # at the top in every order, and sorted among themselves
    assert [names(s) for s in ("name", "size", "failures")] == ["cdab", "cdba", "cdab"]
    assert names("name", "failed") == "ca"
    gym = [{"provider": p, "key": k} for p, k in (("youtube", "1"), ("spotify", "3"), ("youtube", "3"))]
    assert view("name", "group:Gym", gym) == "ca" and view("name", "group:Gym", []) == ""
    # Combined playlists are one row, found by each of them (#387)
    items.append({"name": "e", "key": "Mix", "provider": "", "parts": [{"provider": "soundcloud", "key": "5"},
                                                                       {"provider": "spotify", "key": "6"}]})
    assert names("name", "soundcloud") == "e" and names("name", "spotify") == "ce"
    assert view("name", "group:Gym", [{"provider": "spotify", "key": "6"}]) == "e"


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
