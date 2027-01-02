"""Open every tab of the web page in a real browser, on a made-up library, and
fail if anything in it breaks.

The page is one big script without a build step: a mistake in it leaves a tab
blank, and no other test would notice (#49). CI runs this; by hand:

    uv run --extra web --extra browser python -X utf8 tests/browser_smoke.py --channel msedge

Not a pytest file: it needs a browser. Nothing is downloaded and nothing of the
owner's is read. The library is the redesign skill's demo one, the running
download is its pretend one, and the browser may only talk to this server.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, Playwright, Route, sync_playwright

# Some of their answers in here are failures, on purpose
MADE_UP = re.compile("/api/state/song/(name|link|again)$|/api/live/(matches|retry)$|/api/system/(places|youtube)$")


def _to_check(playlist: str, title: str, artist: str, length: int,
              *close: tuple[str, str, int, str]) -> dict[str, object]:
    """A song in the answer of /api/matches. The demo library has none."""
    return {"folder": playlist, "playlist": playlist, "provider": "soundcloud", "key": title, "title": title,
            "artist": artist, "length": length,
            "candidates": [{"url": f"https://www.youtube.com/watch?v=demo000000{i}", "title": c[0], "channel": c[1],
                            "length": c[2], "differs": c[3]} for i, c in enumerate(close)]}


def _did(name: str, done: int, total: int, **songs: list[str]) -> dict[str, object]:
    """A playlist in the answer of /api/jobs/<id>/changes."""
    kinds = {k: {"count": len(songs.get(k, [])), "names": songs.get(k, [])}
             for k in ("new", "youtube", "missing", "removed")}
    return {"provider": "soundcloud", "key": "k", "name": name, "url": "https://soundcloud.com/a/sets/b", "done": done,
            "total": total, "failed": kinds["missing"]["count"], "pending": 0, "unavailable": 0,
            "retry": bool(songs.get("missing")), **kinds}


CHANGES = [
    _did("GYM ROTATION", 82, 95, youtube=["Velvet Highway", "Quiet Arcade"],
         new=["Electric Highway", "Golden Signals (Extended Mix)", "Neon Arcade", "Velvet Highway", "Quiet Arcade"],
         missing=["Lucky Signals", "Paper Parade", "Broken Parade", "Faded Motel"]),
    _did("Songs I Found At 3am While Pretending To Study For Finals (Extended Edition)", 36, 48, new=["Paper Lanterns"],
         removed=["Neon Tides", "Slow Arcade"]),
    _did("Late Night Drive", 42, 42), _did("Live Sessions", 12, 12)]
MATCHES = [
    _to_check("GYM ROTATION", "Glass Satellites (Live)", "Kito Vance", 222,
              ("Kito Vance - Glass Satellites (Live at the Harbour)", "Kito Vance", 238, "16 s longer"),
              ("Glass Satellites", "Kito Vance - Topic", 201, "21 s shorter, not live"),
              ("Glass Satellites live cover", "Basement Takes", 224, "Another artist")),
    _to_check("Sunday Morning Coffee", "Hollow Echoes (Live)", "Faded Postcards", 310,
              ("Faded Postcards - Hollow Echoes (Session)", "Faded Postcards", 302, "8 s shorter, not live"))]
ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / ".claude" / "skills" / "mmp-visual-redesign" / "demo"
# What each tab fills in once its data is there.
TABS = {"links": "#link-list", "live": "#provider-accordion", "library": "#file-list",
        "history": "#history-list", "system": "#sys-facts"}
VIEWS = ((1280, 900, "dark"), (390, 844, "light"))


class Problems(list[str]):
    where = ""
    on_purpose = ""         # an answer the test itself asks for, like "422"

    def add(self, what: str) -> None:
        if self.on_purpose and self.on_purpose in what:
            return
        print(f"  ✗ {self.where}: {what}")
        self.append(f"{self.where}: {what}")


def watch(page: Page, base: str, problems: Problems) -> None:
    def only_here(route: Route) -> None:
        if route.request.url.startswith(base):
            route.continue_()
        else:
            problems.add(f"the page asked for {route.request.url}")
            route.abort()

    page.route("**/*", only_here)
    page.on("pageerror", lambda e: problems.add(f"script error: {e}"))
    page.on("console", lambda m: problems.add(f"console: {m.text}")
            if m.type == "error" and not MADE_UP.search(m.location["url"]) else None)
    page.on("response", lambda r: problems.add(f"{r.status} for {r.url}")
            if r.status >= 400 and not MADE_UP.search(r.url) else None)


def visit(page: Page, url: str, filled: str, problems: Problems) -> None:
    page.goto("about:blank")        # from one #tab to the next nothing would be loaded again
    page.goto(url)
    try:
        page.wait_for_function(
            "s => { const el = document.querySelector(s);"
            " return el && el.checkVisibility() && el.children.length && !/Loading/.test(el.textContent); }",
            arg=filled, timeout=15_000)
    except Exception:
        problems.add(f"{filled} was never filled in")
    fits(page, problems)


# Linux's font is a fifth wider than Windows', so what only just fitted passed here and failed in CI
WIDE_FONT = """addEventListener('DOMContentLoaded', () =>
    document.documentElement.style.setProperty('--font-text', 'Verdana, "DejaVu Sans"'))"""


def fits(page: Page, problems: Problems) -> None:
    # Not innerWidth: a phone zooms out to what sticks out, and innerWidth grows with it (#257)
    # Which box: from CI's log alone, "by 4px" was a search through the whole tab
    found = page.evaluate("""() => {
        const over = e => e.scrollWidth - e.clientWidth;
        const root = [document.documentElement, ...document.querySelectorAll('dialog[open]')]
            .reduce((a, b) => over(b) > over(a) ? b : a);
        let end = 0, what = '';
        for (const e of root.querySelectorAll('*')) {
            // The bars are as wide as the page, however wide that is
            if (!e.checkVisibility() || e.closest('.tabs, .run-bar, .sr-only')) continue;
            // Cut off by what it is in ("…"), so it isn't what makes the page wider
            let box = e.parentElement;
            while (box !== root && getComputedStyle(box).overflowX === 'visible') box = box.parentElement;
            const text = document.createRange();        // a word that can't break sticks out of its own box
            text.selectNodeContents(e);
            const right = Math.max(e.getBoundingClientRect().right, text.getBoundingClientRect().right);
            if (box !== root || right < end) continue;
            [end, what] = [right, `${e.tagName} ${e.id || e.className} “${e.textContent.trim().slice(0, 40)}”`];
        }
        return [over(root), what]; }""")
    if found[0] > 0:
        problems.add(f"wider than the screen by {found[0]}px, furthest out: {found[1]}")


def long_word(page: Page, which: str, problems: Problems) -> None:
    """A name that is one word longer than the screen breaks, and the page stays as wide as it was (#321)."""
    page.locator(which).first.evaluate(
        "e => { [...e.childNodes].find(n => n.nodeType === 3 && n.data.trim()).data = 'W'.repeat(90); }")
    fits(page, problems)


def in_sight(page: Page, problems: Problems, stops: int = 60) -> None:
    """Whatever Tab gets to, there and back, isn't behind a bar that lies over the page (#318)."""
    behind = """() => { const e = document.activeElement, r = e.getBoundingClientRect();
        if (e.matches('body, .skip, [role=tabpanel]')) return '';
        return [...document.querySelectorAll('.topbar, .run-bar, .player')].some(b => {
            const o = b.getBoundingClientRect();
            return o.height && !b.contains(e) && r.bottom > o.top + 1 && r.top < o.bottom - 1; })
            ? (e.getAttribute('aria-label') || e.textContent || e.id).trim().slice(0, 40) : ''; }"""
    page.evaluate("() => { document.activeElement.blur(); scrollTo(0, 0); }")
    hidden = []
    for key in ["Tab"] * stops + ["Shift+Tab"] * stops:
        page.keyboard.press(key)
        hidden.append(page.evaluate(behind))
    if any(hidden):
        problems.add(f"the keyboard goes behind a bar at {sorted(set(filter(None, hidden)))[:6]}")


def big_enough(page: Page, which: str, least: int, problems: Problems) -> None:
    """On a touch screen, everything there is to press is at least this high."""
    small = page.locator(which).evaluate_all(
        "(els, least) => matchMedia('(pointer: coarse)').matches ? els.filter(e => e.checkVisibility()"
        " && e.getBoundingClientRect().height < least - 0.5)"
        ".map(e => `${e.className || e.tagName} ${Math.round(e.getBoundingClientRect().height)}px`) : []", least)
    if small:
        problems.add(f"too small to touch: {sorted(set(small))}")


def pretend_run(page: Page, base: str, problems: Problems) -> None:
    """The Live tab in the middle of a run: see demo/live.js."""
    script = (DEMO / "live.js").read_text(encoding="utf-8")
    page.route("**/api/jobs/demo-live/events*", lambda r: r.fulfill(status=204, body=""))
    page.goto("about:blank")
    page.goto(f"{base}/#live")
    page.wait_for_load_state("networkidle")     # or the first status comes in after the demo began, and ends it
    # The same for a real run: Start pressed while an answer is on its way
    state = page.evaluate("""async () => {
        const real = window.fetch, late = [];
        window.fetch = (url, o) => String(url).includes('/api/status')
            ? new Promise(done => late.push(() => done(real(url, o)))) : real(url, o);
        const poll = pollStatus();
        attachToJob('demo-live');
        late.forEach(answer => answer());
        await poll;
        window.fetch = real;
        return runState;
    }""")
    if state != "running":
        problems.add(f"an answer from before the run says it is {state}")
    page.goto("about:blank")
    page.goto(f"{base}/#live")
    page.wait_for_load_state("networkidle")
    page.evaluate(script)
    status = page.evaluate("window.MMP_DEMO_STATUS")
    page.route("**/api/status", lambda r: r.fulfill(json=status))
    page.evaluate("mmpDemoLive()")
    if (n := page.locator("#provider-accordion .playlist, #provider-accordion [aria-controls]").count()) < 5:
        problems.add(f"only {n} parts of the run are shown")
    closed = page.locator('#provider-accordion button[aria-expanded="false"]:not([disabled])')
    while closed.count():
        closed.first.click()
    page.locator(".run-log summary").click()
    if not page.get_by_role("article", name=re.compile(".")).count() or not page.get_by_role("progressbar").count():
        problems.add("a playlist's card or its bar has no name")
    if "Paper Hearts" not in page.locator("#provider-accordion").inner_text():
        problems.add("an opened playlist doesn't list its songs")
    fits(page, problems)
    # What is hidden in the songs' rows made the page 2,200px longer than what is on it (#257)
    blank = page.evaluate("document.documentElement.scrollHeight - document.querySelector('main').offsetHeight")
    if blank > 200:
        problems.add(f"{blank}px of blank page under an opened playlist")
    page.evaluate("""() => { for (const e of [
        { type: 'link.started', provider: 'youtube', link: 'x', name: 'With one ignored', total_tracks: 3 },
        { type: 'link.metadata', provider: 'youtube', link: 'x', tracks: ['downloaded', 'ignored', 'downloaded']
            .map((status, i) => ({ num: i + 1, title: 'Song ' + i, artists: [], status })) },
        { type: 'link.complete', provider: 'youtube', link: 'x', name: 'With one ignored', code: 0 }])
            handleLiveEvent(e); }""")
    page.locator('[role="progressbar"][aria-valuetext="2 of 2 tracks"]').wait_for()       # the ignored one isn't
    # About how long is left (#297): one song every 30 s, and 34 to go of 40
    page.evaluate("""() => {
        const link = 'y', provider = 'applemusic', now = Date.now() / 1000;
        handleLiveEvent({ type: 'link.started', provider, link, name: 'Long', total_tracks: 40 });
        handleLiveEvent({ type: 'link.metadata', provider, link, tracks: [...Array(40)].map((_, i) =>
            ({ num: i + 1, title: 'Song ' + i, artists: [], status: 'pending' })) });
        for (let i = 1; i <= 6; i++) handleLiveEvent({ type: 'track.progress', provider, link, index: i,
            ts: now - (6 - i) * 30, event: i === 3 ? 'track_failed' : 'track_complete', title: 'Song ' + (i - 1) });
    }""")
    page.locator(".lane-rate", has_text="about 15 min left").wait_for()
    page.evaluate("""() => handleLiveEvent({ type: 'provider.cooldown', provider: 'applemusic', seconds: 600, rate: 10,
        ts: Date.now() / 1000 - 60 })""")
    waiting = re.compile(r"resuming in (9:00|8:5\d) at 10/min · about 25 min left")
    page.locator(".lane-rate.cooling", has_text=waiting).wait_for()
    fits(page, problems)
    # The browser's own tab (#298)
    if not re.fullmatch(r"[1-9]\d% · Multi-MP3", page.title()):
        problems.add(f"the tab's title doesn't say how far the run is: {page.title()!r}")
    icon = "document.querySelector('link[rel=icon]').href"
    going = page.evaluate(icon)
    songs = page.locator(".track-list").first
    if songs.evaluate("e => { e.focus(); return document.activeElement !== e || !e.ariaLabel; }"):
        problems.add("the keyboard can't get to an opened playlist's songs")
    big_enough(page, "#panel-live button, #panel-live summary", 44, problems)
    page.unroute("**/api/status")
    page.unroute("**/api/jobs/demo-live/events*")

    problems.where = problems.where.replace("a run", "the end of a run")
    page.evaluate("document.hasFocus = () => false")       # somebody is in another window
    page.evaluate("""() => handleLiveEvent({ type: 'job.partial', status: 'partial', title: 'T', summary: 's',
        counts: { done: 300, failed: 12, pending: 31, unavailable: 9, total: 352, new: 24 },
        started_at: Date.now() / 1000 - 1440, finished_at: Date.now() / 1000 - 180 })""")
    said = page.evaluate("""() => runEndWords({ status: 'cancelled',
        counts: { done: 3, pending: 2, total: 5, new: 1 } })[1]""")
    if not said.endswith("2 are still to do. The next run carries on from there."):
        problems.add(f"after Stop it says {said!r}")
    if (chip := page.locator("#run-status").inner_text().strip()) == "Idle":
        problems.add("the top bar doesn't say how it ended")
    page.evaluate("() => { resultUntil = 0; }")          # a minute later
    page.locator("#run-status", has_text="Idle").wait_for()
    ended = page.evaluate(icon)
    if page.title() != "Finished, with 12 songs failed · Multi-MP3":
        problems.add(f"the tab's title doesn't say how it ended: {page.title()!r}")
    page.evaluate("() => { delete document.hasFocus; window.dispatchEvent(new Event('focus')); }")
    if page.title() != "Multi-MP3" or len({going, ended, page.evaluate(icon)}) != 3:
        problems.add(f"the tab doesn't go back once the page is looked at: {page.title()!r}")
    said = page.locator("#run-end").inner_text()
    for words in ("Finished, with 12 songs failed", "24 new songs. 300 of 352", "3 minutes ago, took 21 minutes"):
        if words not in said:
            problems.add(f"the result doesn't say “{words}”: {said!r}")
    fits(page, problems)
    big_enough(page, "#run-end button", 44, problems)
    page.locator("#btn-show-failed").click()
    page.locator("#failed-report a").first.wait_for()
    if page.locator("#panel-library").is_hidden():
        problems.add("Show failed doesn't open the Library")

    # Refreshed a while later: the run is still there, and nothing says it is new
    problems.where = problems.where.replace("the end of a run", "a run that is over")
    link = "https://soundcloud.com/demo-user/sets/gym-rotation"
    end = {"type": "job.completed", "status": "completed", "title": "T", "summary": "s",
           "started_at": time.time() - 1200, "finished_at": time.time() - 600,
           "counts": {"done": 95, "total": 95, "new": 3}}
    replay = [{"type": "job.started", "links": {"soundcloud": [link]}},
              {"type": "link.complete", "provider": "soundcloud", "link": link, "name": "GYM ROTATION", "code": 0}, end]
    page.route("**/api/jobs/demo-over/events*", lambda r: r.fulfill(
        content_type="text/event-stream", body="".join(f"data: {json.dumps(e)}\n\n" for e in replay)))
    page.route("**/api/status", lambda r: r.fulfill(json={**status, "running": False, "current_job_id": None,
                                                         "last_job_id": "demo-over"}))
    page.goto("about:blank")
    page.goto(f"{base}/#live")
    page.locator("#run-end-when", has_text="Last run, finished 10 minutes ago").wait_for()
    if "GYM ROTATION" not in page.locator("#provider-accordion").inner_text():
        problems.add("its playlists aren't shown")
    if (chip := page.locator("#run-status").inner_text().strip()) != "Idle":
        problems.add(f"the top bar says {chip!r}")
    if page.title() != "Multi-MP3":
        problems.add(f"a run that was over already is in the tab: {page.title()!r}")
    page.unroute("**/api/status")
    page.unroute("**/api/jobs/demo-over/events*")
    a_missing_song(page, base, problems)

    page.goto("about:blank")                             # and once the server has let go of it
    page.goto(f"{base}/#live")
    page.locator("#last-run", has_text="Last run, ").wait_for()
    fits(page, problems)


def a_missing_song(page: Page, base: str, problems: Problems) -> None:
    """The Live tab: the missing songs come first, open to their matches, and one is retried (#356)."""
    where, link = problems.where, "https://soundcloud.com/demo-user/sets/gym-rotation"
    problems.where = where.replace("a run that is over", "a missing song")
    video = "https://www.youtube.com/watch?v=demo000000"
    found = {"title": "Golden Motel", "artist": "Mara Ellis", "length": 222, "candidates": [
        {"url": f"{video}{i}", "title": title, "channel": channel, "length": length, "score": score, "differs": differs}
        for i, (title, channel, length, score, differs) in enumerate((
            ("Mara Ellis - Golden Motel (Live at Harbour Hall)", "Harbour Sessions", 271, 0.69, "49 s longer, live"),
            ("Golden Motel", "Lowtide Covers", 220, 0.61, "Another artist"),
            ("Mara Ellis - Golden Motel (slowed + reverb)", "nightdrive loops", 268, 0.52, "46 s longer, slowed"),
            ("Golden Motel (Extended Mix)", "Mara Ellis", 358, 0.48, "2 min longer, extended"),
            ("Golden Motel (Karaoke Version)", "SingAlong Studio", 223, 0.41, "Karaoke")))]}
    asked: list[dict[str, object]] = []
    answers: list[tuple[int, dict[str, object]]] = []

    def answer(route: Route) -> None:
        asked.append(route.request.post_data_json)
        status, body = answers.pop(0)
        route.fulfill(status=status, json=body)

    page.route("**/api/live/*", answer)
    tell = """([going, link]) => {
        const provider = 'soundcloud', bad = { 27: 'failed', 63: 'failed', 88: 'unavailable' };
        resetLiveDOM(); showRunEnd(null);
        liveState = { providers: {}, currentJobId: 'x' };
        setRunStatus(going ? 'running' : 'idle');
        window.tell = e => { handleLiveEvent({ provider, link, ...e }); syncAccordion(); };
        window.list = () => tell({ type: 'link.metadata', tracks: [...Array(95)].map((_, i) => ({ num: i + 1,
            id: 'i' + i, key: 'k' + (i + 1), title: 'Song ' + (i + 1), artists: ['Mara Ellis'],
            status: bad[i + 1] || 'downloaded',
            error: bad[i + 1] ? 'No YouTube result close enough to this song' : '' })) });
        tell({ type: 'link.started', name: 'GYM ROTATION', total_tracks: 95 });
        list();
        if (going) return;
        tell({ type: 'link.complete', name: 'GYM ROTATION', code: 2 });
        tell({ type: 'job.partial', status: 'partial', started_at: 1, finished_at: 2,
            counts: { done: 92, failed: 2, pending: 0, unavailable: 1, total: 95, new: 5 } });
    }"""
    page.goto("about:blank")
    page.goto(f"{base}/#live")
    page.wait_for_load_state("networkidle")
    page.evaluate(tell, [False, link])
    page.locator("#provider-accordion .pl-toggle").click()
    first = page.locator(".track-list > *").evaluate_all(
        "els => els.slice(1, 6).map(e => (e.querySelector('.trk-num') || e).textContent)")
    if first != ["27", "63", "88", "The other 92", "1"]:
        problems.add(f"the missing songs aren't the first of the list: {first}")

    song = page.locator(".trk", has_text="Song 27")
    arrow = page.get_by_role("button", name="Matches for Song 27")
    answers.append((200, found))
    arrow.focus()
    page.keyboard.press("Enter")
    panel = page.get_by_role("group", name="Matches for Song 27")
    panel.get_by_role("radio").nth(4).wait_for()
    if arrow.get_attribute("aria-expanded") != "true" or not panel.get_by_role("radio").first.is_checked():
        problems.add("an opened song doesn't say it is open, or has nothing picked")
    said = panel.inner_text()
    for words in ("You want: Mara Ellis, 3:42", "69% match · Harbour Sessions · 4:31 · 49 s longer, live"):
        if words not in said:
            problems.add(f"the matches don't say “{words}”: {said!r}")
    fits(page, problems)
    in_sight(page, problems, 20)
    big_enough(page, ".trk-open, .near :is(button, a, label)", 44, problems)
    panel.get_by_role("radio").first.focus()
    page.keyboard.press("ArrowDown")
    page.evaluate("list()")              # the list is built again: it stays open, and so does the keyboard's place
    if not page.evaluate("document.activeElement.matches('.near input:checked')"):
        problems.add("an opened song loses the keyboard when its list is built again")
    answers.append((502, {"detail": "YouTube refused."}))
    panel.get_by_role("button", name="Retry with this one").click()
    panel.locator('[role="alert"]', has_text="YouTube refused").wait_for()
    if asked[-1]["url"] != f"{video}1" or asked[-1]["key"] != "k27" or song.get_attribute("data-s") != "failed":
        problems.add(f"a retry that didn't work: {asked[-1]}, and the song is {song.get_attribute('data-s')}")
    answers.append((200, {"ok": True, "complete": False, "match": {"by_hand": True, "title": "Golden Motel"}}))
    panel.get_by_role("button", name="Retry with this one").click()
    page.locator('.trk[data-s="downloaded"]', has_text="You chose “Golden Motel”").wait_for()
    if panel.count() or arrow.count() or page.locator(".track-list > *").nth(1).get_attribute("data-s") != "downloaded":
        problems.add("a song that is there now is still open, or not where it was")
    if "Finished, with 1 song failed" not in (end := page.locator("#run-end").inner_text()) or "93 of 95" not in end:
        problems.add(f"the run's end doesn't count the song: {end!r}")
    if (at := page.evaluate("document.activeElement.ariaLabel")) != "Matches for Song 63":
        problems.add(f"the keyboard is at {at!r} after a retry")

    # Nothing like it: somebody pastes a link
    answers += [(200, {**found, "candidates": []}), (200, {"ok": True, "complete": True, "match": {
        "by_hand": True, "title": "Pasted"}})]
    page.keyboard.press("Enter")
    field = page.get_by_role("textbox", name="Link to Song 63")
    field.wait_for()
    page.get_by_text("YouTube has nothing like this song.").wait_for()
    fits(page, problems)
    big_enough(page, ".near :is(button, input)", 44, problems)
    field.fill(f"{video}9")
    field.press("Enter")
    page.locator('.trk[data-s="downloaded"]', has_text="You chose “Pasted”").wait_for()
    page.locator('.pl-row[data-state="completed"]').wait_for()
    # YouTube wants to be left alone
    answers.append((503, {"detail": "YouTube is refusing searches for now. Try again in 4 minutes."}))
    page.get_by_role("button", name="Matches for Song 88").click()
    page.locator('.near [role="alert"]', has_text="Try again in 4 minutes").wait_for()

    # While the run goes on it gets in line, and stays there when the list is sent again
    status = page.evaluate("async () => (await fetch('/api/status')).json()")
    page.route("**/api/status", lambda r: r.fulfill(json={**status, "running": True, "current_job_id": "x"}))
    page.evaluate("attachedJobId = 'x'")
    page.evaluate(tell, [True, link])
    page.locator("#provider-accordion .pl-toggle").click()
    if (first := page.locator(".trk .trk-num").first.text_content()) != "1":
        problems.add(f"the songs move while they are being downloaded: {first}")
    answers += [(200, found), (200, {"waiting": True})]
    page.locator(".track-list").evaluate("""e => { const row = [...e.querySelectorAll('.trk')][26];
        e.scrollTop += row.getBoundingClientRect().bottom - e.getBoundingClientRect().bottom; }""")
    arrow.click()
    go = panel.get_by_role("button", name="Retry with this one")
    go.wait_for()
    if below := page.evaluate("""() => { const e = document.querySelector('.track-list');
            const [list, row, near] = [e, e.querySelector('.has-open'), e.querySelector('.near')]
                .map(x => x.getBoundingClientRect());
            return near.bottom > list.bottom + 1 && row.top > list.top + 60; }"""):
        problems.add(f"a song at the end of the list opens out of sight: {below}")
    go.click()
    panel.wait_for(state="detached")
    page.evaluate("tell({ type: 'track.progress', event: 'track_waiting', key: 'k27', title: 'Golden Motel' }); list()")
    page.locator('.trk[data-s="pending"]', has_text="Next in line: “Golden Motel” downloads when").wait_for()
    if arrow.get_attribute("aria-expanded") != "false":
        problems.add("a song in line can't be opened again")
    fits(page, problems)
    page.evaluate("""() => { tell({ type: 'link.complete', code: 2 });
        tell({ type: 'track.progress', event: 'track_picked', key: 'k27', title: 'Golden Motel' }); }""")
    page.locator('.trk[data-s="downloading"]', has_text="Downloading “Golden Motel”").wait_for()
    page.evaluate("""() => tell({ type: 'track.progress', event: 'track_complete', key: 'k27',
        match: { by_hand: true, title: 'Golden Motel' } })""")
    song.locator("text=You chose “Golden Motel”").wait_for()
    page.unroute("**/api/status")
    page.unroute("**/api/live/*")
    problems.where = where


def look_at_links(route: Route) -> None:
    """The server's own answer, but nobody asks SoundCloud about a made-up playlist."""
    lines = route.request.post_data_json["text"].splitlines()
    ours = [line for line in lines if "soundcloud.com/" in line]
    rest = route.fetch(post_data=json.dumps({"text": "\n".join(x for x in lines if x not in ours)})).json()
    seen = [{"url": url, "provider": "soundcloud", "label": "", "enabled": True, "markdown": False, "check": {
        "state": "found", "name": f"Set {url.split('/')[-1]}", "songs": 64, "by": "Slow Afternoon", "cover": ""}}
        for url in ours]
    route.fulfill(json={**rest, "links": [*seen, *rest["links"]]})


def first_run(page: Page, base: str, problems: Problems) -> None:
    """Nothing in Links: what to do, and in the Library once more, until it is closed."""
    visit(page, f"{base}/#library", TABS["library"], problems)
    if page.locator("#first-steps").is_visible():
        problems.add("a library that was there already gets the steps of a first run")
    page.route("**/api/links", lambda r: r.fulfill(json={"entries": [], "text": "", "parsed": {}, "version": "none"}))
    page.goto("about:blank")
    page.goto(f"{base}/#links")
    page.get_by_role("heading", name="Put it on your iPhone").wait_for()
    page.locator(".steps strong", has_text="downloads").wait_for()
    if page.locator("#run-bar").is_visible():
        problems.add("there is nothing to download, and a button to do it")
    fits(page, problems)
    page.unroute("**/api/links")
    visit(page, f"{base}/#library", TABS["library"], problems)
    page.get_by_role("heading", name="Download it (done)").wait_for()
    page.get_by_role("button", name="Got it").click()
    visit(page, f"{base}/#library", TABS["library"], problems)
    if page.locator("#first-steps").is_visible():
        problems.add("the steps are back after they were closed")


def a_key_for_the_phone(page: Page, base: str, problems: Problems) -> None:
    """Shown once, and taken back (#309)."""
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_role("button", name="Make a key").click()
    field = page.get_by_label("Your new key")
    field.wait_for()
    if not (key := field.input_value()).startswith("mm3_") or not page.evaluate(
            "document.activeElement.id === 'key-value' && document.activeElement.selectionEnd > 40"):
        problems.add(f"the new key {key[:4]!r}… isn't there to copy")
    fits(page, problems)
    big_enough(page, "#key-new button, #btn-key-make, #btn-key-drop", 44, problems)
    page.reload()
    page.locator("#key-text", has_text="It hasn’t been used yet").wait_for()
    if field.is_visible() or field.input_value():
        problems.add("a key is shown a second time")
    page.get_by_role("button", name="Take it back").click()
    page.locator("#confirm-ok").click()
    page.locator("#key-text", has_text="There is no key now").wait_for()


def play_silence(page: Page) -> None:
    """The demo's songs are empty files, which nothing can play."""
    sound = io.BytesIO()
    with wave.open(sound, "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(bytes(16000 * 30))
    whole = sound.getvalue()

    def song(route: Route) -> None:             # in parts, as the server does: without them nothing can be jumped in
        start = int(re.sub(r"bytes=(\d+)-.*", r"\1", route.request.headers.get("range", "bytes=0-")))
        route.fulfill(status=206, body=whole[start:], content_type="audio/wav", headers={
            "accept-ranges": "bytes", "content-range": f"bytes {start}-{len(whole) - 1}/{len(whole)}"})

    page.route("**/api/files/**/download", song)


def listen(page: Page, base: str, problems: Problems, view: str) -> None:
    """The page that plays everything: it goes on while you look around (#328)."""
    problems.where = f"{view}, Listen"
    playing = "() => !document.getElementById('audio').paused && document.getElementById('audio').currentTime > 0"
    title = page.locator("#bar-title")
    play_silence(page)
    page.goto(f"{base}/#library")
    page.get_by_role("link", name="Listen", exact=True).click()
    page.locator(".tile").nth(7).wait_for()
    fits(page, problems)
    big_enough(page, ".btn, .tile, input[type=search]", 44, problems)
    page.locator(".tile", has_text="GYM ROTATION").click()
    page.get_by_role("heading", name="GYM ROTATION").wait_for()
    page.get_by_role("button", name="Play", exact=True).first.click()
    page.wait_for_function(playing)
    if page.locator("#tracks .track[aria-current] b").inner_text() != title.inner_text():
        problems.add("the row that plays isn't the one in the bar")
    fits(page, problems)
    big_enough(page, ".btn, .track, .player button", 44, problems)
    page.locator("#bar-open").click()
    full = page.get_by_role("dialog")
    full.locator("#queue li").nth(49).wait_for()
    if [full.locator(f"#{which}").inner_text() for which in ("full-place", "queue-rest")] != [
            "1 of 82", "and 31 more songs"]:
        problems.add(f"the open player says {full.inner_text()[:200]!r}")
    fits(page, problems)
    big_enough(page, "#full button, #bar-open", 44, problems)
    out = full.locator("#queue b").nth(1).inner_text()
    full.get_by_role("button", name=f"Take out {out}").first.click()
    after = [full.locator("#queue b").nth(1).inner_text(), full.locator("#full-place").inner_text()]
    if out == after[0] or after[1] != "1 of 81" or not page.evaluate("document.activeElement.closest('#queue')"):
        problems.add(f"taking out {out!r} leaves {after}")
    line = full.get_by_label("Place in the song")
    line.press("ArrowRight")
    line.press("ArrowRight")
    page.wait_for_function("() => document.getElementById('audio').currentTime >= 10")
    if not re.match(r"0:1\d of 0:30$", line.get_attribute("aria-valuetext") or ""):
        problems.add(f"the line is read out as {line.get_attribute('aria-valuetext')}")
    for said in ("Repeat: off", "Repeat: everything", "Repeat: this song"):
        full.get_by_role("button", name=said).click()
    page.evaluate("() => { document.getElementById('audio').currentTime = 29.5; }")        # and on to the next
    page.wait_for_function("() => document.getElementById('full-place').textContent === '2 of 81'")
    for _ in range(70):
        page.keyboard.press("Tab")
        if not page.evaluate("document.activeElement === document.body || !!document.activeElement.closest('#full')"):
            problems.add("the keyboard leaves the open player")
            break
    page.keyboard.press("Escape")
    page.wait_for_function("() => document.activeElement.id === 'bar-open' && !history.state")
    page.locator("#bar-open").click()
    page.go_back()                              # a phone's Back closes it, and stays on the playlist
    full.wait_for(state="hidden")
    page.get_by_role("heading", name="GYM ROTATION").wait_for()
    first = title.inner_text()
    told = page.evaluate("() => { const m = navigator.mediaSession.metadata; return [m.title, m.artist, m.album]; }")
    page.evaluate("() => lockScreen.seekto({ seekTime: 12 })")
    page.wait_for_function("() => lockScreen.place.position >= 12 && lockScreen.place.duration > 29")
    if [told[0], f"{told[1]}, {told[2]}"] != [first, page.locator("#bar-artist").inner_text()]:
        problems.add(f"the lock screen says {told}, and {first!r} plays")
    page.reload()                               # a phone does this by itself
    page.wait_for_function("() => document.getElementById('audio').currentTime >= 11")
    if title.inner_text() != first or not page.evaluate("document.getElementById('audio').paused"):
        problems.add(f"opened again, {title.inner_text()!r} is there, and it was {first!r}")
    page.locator(".bar-in").get_by_role("button", name="Play", exact=True).click()
    page.wait_for_function("() => document.getElementById('audio').currentTime >= 12.5")
    page.get_by_role("button", name="Next song").click()
    page.wait_for_function("t => document.getElementById('bar-title').textContent !== t", arg=first)
    second = title.inner_text()
    page.go_back()
    page.locator(".tile").first.wait_for()
    page.wait_for_function(playing)
    if title.inner_text() != second:
        problems.add("going back changed the song")
    page.get_by_role("searchbox").fill("WINDOW")
    page.locator("#tracks .track", has_text="Window").nth(3).click()
    page.wait_for_function("t => document.getElementById('bar-title').textContent !== t", arg=second)
    if "Window" not in title.inner_text() or page.locator("#tracks .track:not(:has-text('Window'))").count():
        problems.add(f"searching for window plays {title.inner_text()!r}")
    fits(page, problems)
    page.get_by_role("searchbox").fill("nothing is called this")
    page.locator("#listen-count", has_text="Nothing here is called").wait_for()
    page.get_by_role("searchbox").fill("")
    page.get_by_role("link", name="All songs").click()
    page.locator("#tracks .track").nth(99).wait_for()
    if page.evaluate("scrollY"):
        problems.add("All songs doesn't start at its top")
    page.evaluate("scrollTo(0, document.body.scrollHeight)")
    page.locator("#tracks .track").nth(180).wait_for(state="attached")
    in_sight(page, problems, 25)
    # To the end before the browser has drawn once: the list stopped at 100 songs, now and then, in CI
    page.go_back()
    page.locator(".tile").first.wait_for()
    page.evaluate("""() => new Promise(done => {
        addEventListener('hashchange', () => { scrollTo(0, document.body.scrollHeight); done(); }, { once: true });
        location.hash = '#all'; })""")
    page.locator("#tracks .track").nth(180).wait_for(state="attached")
    # What really comes from the demo can't be played: skipped, and after three it stops
    page.unroute("**/api/files/**/download")
    page.locator("#tracks .track").first.click()
    page.locator("#errors .toast", has_text="3 songs in a row").wait_for()
    if page.locator("#tracks .track .bad").count() != 3:
        problems.add("the songs that won't play don't say so")
    # Five thousand of them
    many = [{"name": f"Mix {n}", "folder": f"Mix {n}", "cover": None, "pinned": False, "songs": [
        {"file": f"({i:04}) Song {i}.m4a", "title": f"Song {n}-{i}", "artist": "Kito"} for i in range(125)]}
        for n in range(40)]
    page.route("**/api/listen", lambda r: r.fulfill(json={"playlists": many}))
    page.reload()
    page.locator("#listen-count", has_text="5000 songs").wait_for()
    page.get_by_role("link", name="Listen", exact=True).click()
    spent = page.evaluate("""() => { const field = document.getElementById('find'), began = performance.now();
        for (const words of ['s', 'so', 'song 3', 'song 39-1']) {
            field.value = words; field.dispatchEvent(new Event('input')); document.body.offsetHeight; }
        return (performance.now() - began) / 4; }""")
    if spent > 250:
        problems.add(f"with 5,000 songs each letter in the search takes {spent:.0f} ms")
    page.route("**/api/listen", lambda r: r.fulfill(json={"playlists": []}))
    page.goto(f"{base}/listen")
    page.reload()
    page.locator("#listen-empty", has_text="No songs here yet").wait_for()
    page.unroute("**/api/listen")


def the_player(page: Page, base: str, problems: Problems) -> None:
    """The bar says what plays and has room to jump along, and so has the lock screen (#325)."""
    page.add_init_script("""if (navigator.mediaSession) {
        const lock = navigator.mediaSession, button = lock.setActionHandler, place = lock.setPositionState;
        window.lockScreen = {};
        lock.setActionHandler = (what, does) => { lockScreen[what] = does; button.call(lock, what, does); };
        lock.setPositionState = s => { lockScreen.place = s; place.call(lock, s); }; }""")
    play_silence(page)
    page.goto(f"{base}/playlist/GYM%20ROTATION")
    page.get_by_role("button", name="Play all").click()
    page.wait_for_function("() => window.lockScreen.place?.duration > 29")
    title, artist = page.locator("#now-playing"), page.locator("#now-artist")
    told = page.evaluate("() => [navigator.mediaSession.metadata.title, navigator.mediaSession.metadata.artist]")
    if not artist.inner_text() or told != [title.inner_text(), artist.inner_text()]:
        problems.add(f"the lock screen says {told}, the bar {title.inner_text()!r} by {artist.inner_text()!r}")
    for what, room in ((title, 80), (page.locator("#audio"), 300)):
        if (box := what.bounding_box()) is None or box["width"] < room:
            problems.add(f"no room in the player for {what}: {box}")
    page.evaluate("() => lockScreen.seekto({ seekTime: 20 })")
    page.wait_for_function("() => window.lockScreen.place.position >= 20")
    big_enough(page, ".player button", 44, problems)
    fits(page, problems)
    bar = page.locator("#player").bounding_box()
    room = page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('main')).paddingBottom)")
    if bar is None or bar["height"] > room:
        problems.add(f"the player is {bar}, and the page leaves {room}px for it")
    page.unroute("**/api/files/**/download")


def send_to_iphone(page: Page, base: str, problems: Problems, view: str) -> None:
    """The panel of "Send to iPhone" (#384), with tests/fake_phone.py for a phone."""
    problems.where = f"{view}, Send to iPhone"
    page.goto(f"{base}/playlist/GYM%20ROTATION")
    button, panel = page.locator("#to-iphone"), page.locator("#iphone")
    first = button.inner_text() == "Send to iPhone"         # the next view finds the phone as this one left it
    button.click()
    panel.get_by_role("button", name="Send" if first else "Close", exact=True).wait_for()
    big_enough(page, "#iphone button", 44, problems)
    fits(page, problems)
    if first:
        if "free on the iPhone" not in panel.inner_text():
            problems.add("it doesn't say how much is free")
        panel.get_by_role("button", name="Send", exact=True).click()
        panel.get_by_role("button", name="Stop").wait_for()
        fits(page, problems)
    panel.get_by_role("button", name="Close").wait_for(timeout=60_000)      # 82 songs, ten at a time
    if button.inner_text() != "On your iPhone":
        problems.add(f"after sending it the button says {button.inner_text()!r}")
    panel.get_by_role("button", name="Close").click()
    panel.wait_for(state="hidden")
    if not button.evaluate("b => b === document.activeElement"):
        problems.add("closing the panel loses the keyboard")


def a_script_of_another_version(page: Page, base: str, problems: Problems) -> None:
    """The app was updated between the page and its script: both are loaded again, and only once (#312)."""
    def refuse(times: int, asked: list[str]) -> Callable[[Route], None]:
        def answer(route: Route) -> None:
            asked.append(route.request.url)
            if len(asked) <= times:
                route.fulfill(status=404, body="another version")
            else:
                route.continue_()
        return answer

    for refused, loads in ((1, 2), (99, 2)):
        asked: list[str] = []
        assert page.context.browser
        other = page.context.browser.new_page()     # nobody listens to its errors: they are the point
        other.route("**/static/js/links.js*", refuse(refused, asked))
        other.goto(f"{base}/#links")
        if refused == 1:
            other.locator(TABS["links"]).wait_for()
        other.wait_for_timeout(1500)
        if len(asked) != loads:
            problems.add(f"with a script refused {refused} time(s), the page was loaded {len(asked)} times")
        other.close()


def a_tab_nobody_sees(page: Page, base: str, problems: Problems) -> None:
    """Hidden, a tab gives its stream back when two others have theirs, and goes on by asking (#306)."""
    asked = []

    def events(route: Route) -> None:
        asked.append(route.request.url.partition("?")[2])
        n = len(asked)
        route.fulfill(content_type="text/event-stream",
                      body=f'id: {n}\ndata: {{"type": "log", "message": "line {n}"}}\n\n')

    page.route("**/api/jobs/tabs/events*", events)
    status = {**page.request.get(f"{base}/api/status").json(), "running": True, "current_job_id": "tabs",
              "current_status": "running"}
    page.route("**/api/status", lambda r: r.fulfill(json=status))
    page.goto("about:blank")
    page.goto(f"{base}/#live")
    page.wait_for_function("() => lastSeq > 0")
    page.evaluate("""() => {
        for (const n of [1, 2]) navigator.locks.request('mm3-live-' + n, () => new Promise(() => {}));
        Object.defineProperty(document, 'visibilityState', { get: () => window.hiddenNow ? 'hidden' : 'visible' });
        window.hiddenNow = true;
        document.dispatchEvent(new Event('visibilitychange')); }""")
    page.wait_for_function("() => !es")
    before = page.evaluate("lastSeq")
    page.wait_for_function("n => lastSeq > n + 1", arg=before)          # with two polls
    if es := page.evaluate("!!es") or not all(q.endswith("once=true") for q in asked[-2:]):
        problems.add(f"a hidden tab still has a stream ({es}), or asked {asked[-2:]}")
    if f"after={before}&once=true" not in asked:
        problems.add(f"a hidden tab didn't go on from {before}: {asked}")
    page.evaluate("() => { window.hiddenNow = false; document.dispatchEvent(new Event('visibilitychange')); }")
    page.wait_for_function("() => es && !leavePlace")
    for route in ("**/api/jobs/tabs/events*", "**/api/status"):
        page.unroute(route)


def another_order(page: Page, base: str, problems: Problems) -> None:
    """The rows of Links moved with the keys, the buttons and by dragging (#301), and links.txt with them."""
    def names() -> list[str]:
        return [str(n)[6:-1] for n in page.locator(".link-grip").evaluate_all(
            "all => all.map(b => b.getAttribute('aria-label'))")]

    def saved(want: list[str]) -> bool:
        for _ in range(30):             # each step is saved after the one before it
            if [e["url"] for e in page.request.get(f"{base}/api/links").json()["entries"]] == want:
                return True
            page.wait_for_timeout(100)
        return False

    before = page.request.get(f"{base}/api/links").json()
    urls, first = [e["url"] for e in before["entries"]], names()
    if not page.locator(".link-row img.cover").count() or not page.locator(".link-row div.cover .brand-svg").count():
        problems.add("Links shows no covers, or no logo where there is none")
    big_enough(page, ".link-grip", 44, problems)
    grip = page.locator(".link-grip")
    grip.nth(1).focus()
    for key, at in (("ArrowUp", 0), ("ArrowUp", 0), ("ArrowDown", 1), ("End", len(first) - 1), ("Home", 0)):
        page.keyboard.press(key)
        if names()[at] != first[1] or not grip.nth(at).evaluate("b => b === document.activeElement"):
            problems.add(f"{key} on a handle: the order is {names()}, or the keyboard isn't at it")
    if not saved([urls[1], urls[0], *urls[2:]]):
        problems.add("after moving with the keys links.txt has another order than the page")
    page.keyboard.press("Enter")
    big_enough(page, ".link-move button", 44, problems)
    fits(page, problems)
    page.get_by_role("button", name=f"Down: {first[1]}").press("Enter")
    if names() != first or not page.evaluate("document.activeElement.matches('.link-row:nth-child(2) .move-down')"):
        problems.add("Down didn't move the row back, or the keyboard lost its place")
    grip.nth(1).click()
    if page.locator(".link-move").count():
        problems.add("a second press on a handle doesn't close its buttons")
    # Dragged from the third place to the first, with one stop on the way
    grip.nth(0).scroll_into_view_if_needed()
    page.locator(".link-row").nth(0).evaluate("r => scrollBy(0, r.getBoundingClientRect().top - 160)")
    start, end = grip.nth(2).bounding_box(), page.locator(".link-row").nth(0).bounding_box()
    page.mouse.move(start["x"] + 10, start["y"] + 10)
    page.mouse.down()
    page.mouse.move(start["x"] + 10, start["y"] - 20, steps=4)
    page.mouse.move(start["x"] + 10, end["y"] + 8, steps=6)
    page.locator(".link-row.drop-above").wait_for()
    page.mouse.up()
    if names()[0] != first[2] or not saved([urls[2], *urls[:2], *urls[3:]]):
        problems.add(f"dragging the third playlist to the top gave {names()}, or wasn't saved")
    if page.locator(".link-move, .dragging, .drop-above").count():
        problems.add("the end of a drag was taken for a press, or left its marks")
    now = page.request.get(f"{base}/api/links").json()
    page.request.put(f"{base}/api/links", data={"version": now["version"], "text": before["text"]})
    page.reload()
    page.locator(".link-row").first.wait_for()


def group_of_playlists(page: Page, base: str, problems: Problems, view: str) -> None:
    """A group is made, shown in Links and Library, renamed and deleted, and the run bar follows it (#292)."""
    problems.where = f"{view}, a group"
    visit(page, f"{base}/#links", TABS["links"], problems)
    everything = page.locator("#btn-start-label").inner_text()
    dialog = page.get_by_role("dialog", name="Groups of playlists")
    page.get_by_role("button", name="Groups", exact=True).press("Enter")
    dialog.wait_for()
    fits(page, problems)
    big_enough(page, "#groups select, #groups input[type=text], #groups .btn, .group-playlists label", 44, problems)
    problems.on_purpose = "409"
    page.keyboard.press("Enter")        # it opens at the name
    dialog.get_by_text("Give the group a name.").wait_for()
    problems.on_purpose = ""
    dialog.get_by_label("Name", exact=True).fill("Gym")
    chosen = page.locator(".link-row").filter(has=page.locator(".switch input:checked")).first
    name = chosen.locator(".link-label").evaluate("e => e.value || e.placeholder")
    dialog.get_by_role("checkbox", name=re.compile(re.escape(name) + "$")).first.check()
    dialog.get_by_role("button", name="Save").click()
    dialog.wait_for(state="hidden")
    page.get_by_label("Show and download").select_option("Group: Gym")
    if page.locator(".link-row:visible").count() != 1:
        problems.add(f"a group of one shows {page.locator('.link-row:visible').count()} rows")
    bar = page.locator("#btn-start").inner_text().split("\n")
    if bar != ["Download 1 playlist", "in Gym"]:
        problems.add(f"the button for a group says {bar}")
    with page.expect_request("**/api/preview") as asked:
        page.get_by_role("button", name="Preview").click()
    if len(asked.value.post_data_json["links"].split()) != 1:
        problems.add(f"a preview of the group asks for {asked.value.post_data_json['links']!r}")
    page.get_by_role("button", name="Close preview").click()
    fits(page, problems)
    page.get_by_role("button", name="Groups", exact=True).click()
    dialog.get_by_label("Name", exact=True).fill("Weights")
    dialog.get_by_role("button", name="Save").click()
    dialog.wait_for(state="hidden")
    if not page.locator("#btn-start").inner_text().endswith("in Weights"):
        problems.add("a renamed group isn't shown any more")
    visit(page, f"{base}/#library", TABS["library"], problems)
    page.get_by_label("Show", exact=True).select_option("Group: Weights")
    if page.locator(".lib-row").count() > 1:
        problems.add("the Library shows more than the group")
    visit(page, f"{base}/#links", TABS["links"], problems)
    if page.locator("#btn-start-label").inner_text() != everything:
        problems.add("after a reload a run still leaves playlists out")
    page.get_by_role("button", name="Groups", exact=True).click()
    dialog.get_by_role("button", name="Delete group").click()
    page.get_by_role("dialog", name="Delete the group “Weights”?").get_by_role("button", name="Delete group").click()
    dialog.wait_for(state="hidden")
    if page.get_by_label("Show and download").is_visible():
        problems.add("a deleted group can still be chosen")


def playlists_as_one(page: Page, base: str, problems: Problems, view: str) -> None:
    """Three playlists become one row, move and switch as one, have a page together, and are taken apart (#387)."""
    problems.where = f"{view}, combined playlists"
    visit(page, f"{base}/#links", TABS["links"], problems)
    before = page.request.get(f"{base}/api/links").json()
    rows = page.locator(".link-row:visible")
    first, button = rows.count(), page.locator("#btn-start-label").inner_text()
    dialog = page.get_by_role("dialog", name="Combine playlists")
    page.get_by_role("button", name="Combine", exact=True).press("Enter")
    dialog.wait_for()
    problems.on_purpose = "409"
    page.keyboard.press("Enter")        # it opens at the name
    dialog.get_by_text("Give it a name.").wait_for()
    problems.on_purpose = ""
    names = ["Lo-fi Study Mix", "Café Électrique", "GYM ROTATION"]
    for name in names:
        dialog.get_by_role("checkbox", name=re.compile(re.escape(name))).press("Space")
    if (order := dialog.locator(".combine-nr:not(:empty)").all_inner_texts()) != ["2", "1", "3"]:
        problems.add(f"ticked as 1, 2 and 3, the rows say {order}")
    dialog.get_by_label("Name", exact=True).fill("Night Mix")
    fits(page, problems)
    big_enough(page, "#combine input[type=text], #combine .btn, #combine label:has(input)", 44, problems)
    dialog.get_by_role("button", name="Combine 3 playlists").click()
    dialog.wait_for(state="hidden")
    if rows.count() != first - 2 or page.locator("#btn-start-label").inner_text() == button:
        problems.add(f"three of {first} rows became one, and there are {rows.count()}")
    page.get_by_role("button", name="Move “Night Mix”").press("Home")
    page.wait_for_timeout(600)          # saved by then
    links = [e["label"] for e in page.request.get(f"{base}/api/links").json()["entries"]]
    if sorted(links[:3]) != sorted(names):
        problems.add(f"moved to the top, links.txt begins with {links[:3]}")
    page.get_by_role("button", name="Playlists in “Night Mix”").press("Enter")
    fits(page, problems)
    big_enough(page, ".link-inside .btn, .link-open", 44, problems)
    visit(page, f"{base}/#library", TABS["library"], problems)
    page.get_by_role("link", name="Night Mix").click()
    page.locator(".song-from").first.wait_for()
    if (heads := page.locator(".song-from h2").all_text_contents()) != [
            "Lo-fi Study Mix, from YouTube", "Café Électrique, from Spotify", "GYM ROTATION, from SoundCloud"]:
        problems.add(f"the headings on its page are {heads}")
    if page.locator(".song-from .brand-svg").count() != 3:
        problems.add("a heading has no logo")
    fits(page, problems)
    page.get_by_role("link", name="Combined from 3").click()
    page.get_by_role("button", name="Take apart: Night Mix").click()
    page.get_by_role("dialog", name="Take “Night Mix” apart?").get_by_role("button", name="Take apart").click()
    page.locator(".link-row.combined").wait_for(state="detached")
    while page.request.post(f"{base}/api/state/reset", data={"targets": []}).status == 409:
        page.wait_for_timeout(500)      # the demo's songs are no songs, so their tags take a while
    now = page.request.get(f"{base}/api/links").json()
    page.request.put(f"{base}/api/links", data={"version": now["version"], "text": before["text"]})
    page.reload()
    page.locator(".link-row").first.wait_for()


def several_at_once(page: Page, base: str, problems: Problems, view: str) -> None:
    """Playlists are chosen with the keyboard, and one run is asked for all of them (#294)."""
    problems.where = f"{view}, several playlists"
    visit(page, f"{base}/#library", TABS["library"], problems)
    items = [i for i in page.request.get(f"{base}/api/library").json()["items"] if i["key"] and not i["gone_at"]]
    failing = [i for i in items if i["failed"] or i["unavailable"]]
    good = next(i for i in items if i not in failing)
    page.get_by_role("button", name="Select", exact=True).press("Enter")
    if not page.locator("#pick-retry").is_disabled() or page.locator('[data-act="reset"]').count():
        problems.add("with nothing selected there is something to press")
    for i in (*failing[:2], good):
        page.get_by_role("checkbox", name=f"Select {i['name']}", exact=True).press("Space")
    if (said := page.locator("#pick-count").inner_text()) != "3 playlists selected":
        problems.add(f"three were selected, and it says {said!r}")
    big_enough(page, ".lib-pick, #pick-bar button", 44, problems)
    if (narrow := page.locator("#lib-sort").bounding_box()["width"]) < 120:
        problems.add(f"the sort order can't be read: its box is {narrow:.0f}px wide")
    fits(page, problems)
    page.locator("#lib-search").fill(good["name"])      # what isn't on the screen isn't touched
    page.locator("#pick-count", has_text="1 playlist selected").wait_for()
    page.locator("#lib-search").fill("")
    page.locator("#pick-reset").click()
    page.get_by_role("dialog", name="Reset 3 playlists?").get_by_role("button", name="Cancel").click()
    asked: list = []

    def answer(route) -> None:
        asked.append((route.request.url.rsplit("/", 1)[1], route.request.post_data_json))
        route.fulfill(json={"tracks": 2, "status": "queued", "position": 1, "job_id": "x"})

    for path in ("state/retry", "jobs"):
        page.route(f"**/api/{path}", answer)
    page.locator("#pick-retry").click()
    page.locator("#pick-bar").wait_for(state="hidden")
    page.unroute("**/api/state/retry")
    page.unroute("**/api/jobs")
    if ([what for what, _ in asked] != ["retry", "jobs"] or len(asked[0][1]["targets"]) != 2
            or sorted(asked[1][1]["links"].split()) != sorted(i["url"] for i in failing[:2])):
        problems.add(f"retrying two that failed asked for {asked}")
    page.get_by_role("button", name="Select", exact=True).click()
    page.get_by_role("button", name="Select all shown").press("Enter")
    if page.locator("#pick-count").inner_text() != f"{len(items)} playlists selected":
        problems.add("Select all shown doesn't select all")
    page.keyboard.press("Escape")
    if page.locator("#pick-bar").is_visible() or not page.evaluate("document.activeElement.id === 'btn-pick'"):
        problems.add("Escape doesn't end it, or the keyboard lost its place")


def sort_and_filter(page: Page, base: str, problems: Problems, view: str) -> None:
    """The Library in another order and with less in it, and still so after a reload (#290)."""
    problems.where = f"{view}, sorting the Library"
    visit(page, f"{base}/#library", TABS["library"], problems)
    items = page.request.get(f"{base}/api/library").json()["items"]
    names = page.locator(".lib-row .lib-name")
    by_name = names.all_inner_texts()
    # Pinned with the keyboard, which goes along to the top (#291)
    big_enough(page, ".lib-pin", 44, problems)
    last = by_name[-1]
    for on in (True, False):
        with page.expect_response(re.compile("/api/library/pin")):
            page.get_by_role("button", name=f"Pin {last}", exact=True).press("Enter")
        at = page.evaluate("[document.activeElement.ariaLabel, document.activeElement.ariaPressed]")
        wanted = [last, *by_name[:-1]] if on else by_name
        if at != [f"Pin {last}", str(on).lower()] or names.all_inner_texts() != wanted:
            problems.add(f"pinned: {on}, and the list is {names.all_inner_texts()} with the keyboard on {at}")
        if on:
            visit(page, f"{base}/#library", TABS["library"], problems)
            if names.first.inner_text() != last:
                problems.add("a pinned playlist isn't on top any more after a reload")
    page.get_by_label("Sort playlists").select_option("Largest first")
    largest = [i["name"] for i in sorted(items, key=lambda i: -i["size_bytes"])]
    if names.all_inner_texts() != largest or largest == by_name:
        problems.add(f"largest first gives {names.all_inner_texts()}")
    page.get_by_label("Show", exact=True).select_option("With failures")
    failing = [i["name"] for i in sorted(items, key=lambda i: -i["size_bytes"])
               if i.get("failed") or i.get("unavailable")]
    visit(page, f"{base}/#library", TABS["library"], problems)
    if names.all_inner_texts() != failing or len(failing) == len(items):
        problems.add(f"after a reload it isn't what was chosen: {names.all_inner_texts()}")
    big_enough(page, ".lib-view select, .lib-view .btn", 44, problems)
    with page.expect_download() as saved:
        page.get_by_role("link", name="Save as spreadsheet").click()
    if "Late Night Drive" not in Path(saved.value.path()).read_text(encoding="utf-8-sig"):
        problems.add("the spreadsheet doesn't have the playlists")
    page.locator("#lib-search").fill("no such playlist")
    page.get_by_text("No shown playlists match that search.").wait_for()
    fits(page, problems)
    page.get_by_role("button", name="Show all playlists").press("Enter")
    if not page.evaluate("document.activeElement.id === 'lib-show'"):
        problems.add("after Show all playlists the keyboard starts over")
    page.locator("#lib-search").fill("")
    page.get_by_label("Sort playlists").select_option("By name")
    if names.all_inner_texts() != by_name:
        problems.add("back to every playlist by name isn't the list it was")


def look_around(page: Page, base: str, problems: Problems, view: str) -> None:
    for tab, filled in TABS.items():
        problems.where = f"{view}, {tab}"
        visit(page, f"{base}/#{tab}", filled, problems)
        page.locator(".skip").press("Enter")
        if (at := page.evaluate("() => [location.hash, document.activeElement.id]")) != [f"#{tab}", f"panel-{tab}"]:
            problems.add(f"Skip to content goes to {at}")
        if page.locator(f"#tab-{tab}").get_attribute("aria-selected") != "true":
            problems.add("isn't the open tab")

    problems.where = f"{view}, the first run"
    first_run(page, base, problems)

    problems.where = f"{view}, a run"
    pretend_run(page, base, problems)

    problems.where = f"{view}, a newer version"
    newer = {"version": "2.1.0", "kind": "installer", "state": "newer", "newest": "2.1.4", "asked": 1798300000,
             "new": ["Sprint: a new look, AAC songs and Apple Music", "W" * 90],
             "url": "https://github.com/TC6IDM/Multi-MP3/releases/tag/v2.1.4",
             "update": {"can": False, "auto": False, "state": "idle", "error": ""}}
    page.route("**/api/system/app*", lambda r: r.fulfill(json=newer))
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_text("Version 2.1.4 is out. You have 2.1.0.").wait_for()
    page.locator("#app-new summary").click()
    page.get_by_text("Sprint: a new look").wait_for()
    fits(page, problems)
    if page.get_by_role("link", name="Get 2.1.4").get_attribute("href") != newer["url"]:
        problems.add("the button doesn't lead to that version")
    # The Windows and the Mac app get it themselves (#336): closed for a moment, then there as the new one
    newer["update"] = {"can": True, "auto": True, "state": "idle", "error": ""}
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_text("It updates by itself").wait_for()
    fits(page, problems)
    page.route("**/api/system/update-app", lambda r: r.fulfill(status=202, json=newer["update"]))
    newer["update"] = {**newer["update"], "state": "installing"}
    page.get_by_role("button", name="Download and install 2.1.4").click()
    page.get_by_text("This page comes back by itself").wait_for()
    newer["update"] = {**newer["update"], "state": "idle", "error": "The installer of the new version ended with 5."}
    page.get_by_text("The update didn’t work. The installer").wait_for()
    page.get_by_role("link", name="Get 2.1.4").wait_for()
    # And on every tab a button at the top right (#347)
    newer["update"] = {"can": True, "auto": True, "state": "idle", "error": ""}
    page.goto(f"{base}/?updates")           # the menu of the icon
    page.get_by_text("Version 2.1.4 is out.").wait_for()
    page.get_by_role("button", name="Check for updates").click()
    page.get_by_role("tab", name="Library").click()
    fits(page, problems)
    newer["update"] = {**newer["update"], "state": "installing"}
    page.get_by_role("button", name="Update available").click()
    page.get_by_text("This page comes back by itself").wait_for()
    if not page.get_by_role("button", name="Updating…").is_disabled():
        problems.add("it can be pressed again while it updates")
    newer["update"] = {"can": False, "auto": False, "state": "idle", "error": ""}
    page.get_by_role("link", name="Get 2.1.4").wait_for()
    page.get_by_role("tab", name="Library").click()
    page.get_by_role("button", name="Update available").click()          # Docker, git: only the way to get it
    page.get_by_role("link", name="Get 2.1.4").wait_for()
    newer["state"] = "latest"
    page.reload()
    page.wait_for_load_state("networkidle")
    if page.locator("#btn-newer").is_visible():
        problems.add("there is an update for the newest version")
    page.unroute("**/api/system/update-app")
    page.unroute("**/api/system/app*")
    # Where the songs and the links file are (#348). Made up: this one is about to be used by all that follows
    where = {"library": "C:\\Users\\zoe\\Documents\\" + "A long folder name " * 5 + "Multi-MP3", "why": "",
             "links": "C:\\Users\\zoe\\links.txt", "can_pick": True}
    asked: list[dict] = []

    def places(route):
        if route.request.method == "GET":
            return route.fulfill(json=where)
        asked.append(route.request.post_data_json)
        if len(asked) == 1:
            return route.fulfill(status=400, json={"detail": "That is only a part of a path: " + "D" * 90})
        return route.fulfill(json={**where, "ask": 12} if not asked[-1]["sure"] else
                             {**where, "changed": True, "copied": True, "playlists": 0})
    page.route("**/api/system/places", places)
    page.route("**/api/system/places/pick", lambda r: r.fulfill(json={"path": "D:\\Music"}))
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_role("button", name="Browse for the songs folder").click()
    page.get_by_text("Press “Use these” to change it.").wait_for()
    if page.get_by_label("Songs folder", exact=True).input_value() != "D:\\Music":
        problems.add("the folder that was chosen isn't filled in")
    fits(page, problems)
    page.get_by_role("button", name="Use these").click()
    page.get_by_text("only a part of a path").wait_for()
    fits(page, problems)
    page.get_by_role("button", name="Use these").click()
    page.get_by_text("Your 12 playlists would stay in").wait_for()
    fits(page, problems)
    page.get_by_role("button", name="Use the empty folder").click()
    page.get_by_text("your list was copied into it").wait_for()
    if [a["sure"] for a in asked] != [False, False, True] or asked[-1]["library"] != "D:\\Music":
        problems.add(f"the folder is asked for like this: {asked}")
    where.update(why="To change them, open this page on the computer Multi-MP3 runs on.", can_pick=False)
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_text("To change them, open this page").wait_for()
    if page.get_by_role("button", name="Use these").is_visible() or page.locator("#place-library").is_editable():
        problems.add("the folder can be changed from another device")
    page.unroute("**/api/system/places")
    page.unroute("**/api/system/places/pick")
    # A YouTube account (#367): what each state shows, and that a wrong file is told
    account = {"linked": None, "refused": False, "why": "", "window": "", "error": "", "can_open": True, "mac": False}

    def youtube(route):
        if route.request.method == "POST":
            return route.fulfill(status=400, json={"detail": "Nobody was signed in to YouTube there."})
        if route.request.method == "DELETE":
            account.update(linked=None, refused=False)
        return route.fulfill(json=account)

    def opened(route):
        account.update(window="open" if route.request.method == "POST" else "")
        return route.fulfill(json=account)
    page.route("**/api/system/youtube", youtube)
    page.route("**/api/system/youtube/window", opened)
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_text("Use a spare Google account").wait_for()
    page.locator("#yt-file").set_input_files({"name": "cookies.txt", "mimeType": "text/plain", "buffer": b"x"})
    page.get_by_text("Nobody was signed in").wait_for()
    fits(page, problems)
    page.get_by_role("button", name="Link YouTube").click()
    page.get_by_text("Waiting for you to close that window…").wait_for()
    fits(page, problems)
    account.update(window="", linked=1_790_000_000)
    page.get_by_text("Used only when YouTube refuses a guest").wait_for()
    if page.get_by_role("button", name="Link YouTube").is_visible():
        problems.add("a linked YouTube account can be linked once more")
    fits(page, problems)
    account.update(refused=True)
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_text("YouTube no longer accepts this sign-in").wait_for()
    fits(page, problems)
    page.get_by_role("button", name="Unlink").click()
    page.get_by_role("button", name="Link YouTube").wait_for()
    account.update(why="To link or unlink one, open this page on the computer Multi-MP3 runs on.", can_open=False)
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.get_by_text("To link or unlink one").wait_for()
    if page.get_by_role("button", name="Use a cookies.txt").is_visible():
        problems.add("a YouTube account can be linked from another device")
    page.unroute("**/api/system/youtube")
    page.unroute("**/api/system/youtube/window")
    # Only a Mac has the Music app's block (#338)
    assert page.locator("#music-app").is_hidden() or sys.platform == "darwin"
    told = {"can": True, "on": False, "running": False, "said": "", "error": ""}

    def music_app(route):
        if route.request.method == "POST":
            told.update(on=route.request.post_data_json["on"], said="3 new songs went into 1 playlist.")
        route.fulfill(json=told)

    page.route("**/api/system/music-app", music_app)
    page.evaluate("loadMusicApp()")
    page.get_by_role("button", name="Do this from now on").click()
    page.get_by_text("3 new songs went into 1 playlist.").wait_for()
    page.get_by_role("button", name="Stop doing this").click()
    page.get_by_role("button", name="Do this from now on").wait_for()
    page.unroute("**/api/system/music-app")

    problems.where = f"{view}, the iPhone that is updated by itself"     # (#390)
    there = {"id": "iphone-1", "name": "Test iPhone", "on": False, "at": 1798850000, "said": "12 songs went over.",
             "failed": False, "left": ["Slow Garden", "Paper Highway"]}
    asked_phone = []

    def auto_phone(route):
        if route.request.method == "POST":
            asked_phone.append(route.request.post_data_json)
            there.update({"on": True} if "on" in asked_phone[-1] else {"left": []})
        route.fulfill(json={"can": True, "why": "", "waiting": "", "phones": [there]})

    page.route("**/api/iphone/auto", auto_phone)
    page.route("**/api/iphone/left", auto_phone)
    page.evaluate("loadAutoPhone()")
    page.get_by_text("12 songs went over.").wait_for()
    fits(page, problems)
    page.get_by_text("Update Test iPhone when it is plugged in").click()
    page.locator("#auto-iphones input:checked").wait_for()
    page.get_by_role("button", name="Delete 2 songs").click()
    page.get_by_text("Paper Highway").wait_for(state="detached")
    if asked_phone != [{"id": "iphone-1", "on": True}, {"id": "iphone-1", "delete": True}]:
        problems.add(f"the iPhone's switch asked for {asked_phone}")
    page.unroute("**/api/iphone/auto")
    page.unroute("**/api/iphone/left")
    page.evaluate("loadAutoPhone()")

    problems.where = f"{view}, removed songs"
    visit(page, f"{base}/#system", TABS["system"], problems)
    page.locator("#space-facts dt", has_text="Unfinished downloads").wait_for()
    page.locator("#removed-text", has_text="left their playlists").wait_for()
    page.locator(".segmented label", has_text="1 year").click()
    page.locator("#btn-empty-removed", has_text="None that old").wait_for()
    page.get_by_text("Show the folders").click()
    page.locator("#removed-folders a").first.click()
    page.locator("h1", has_text=": removed songs").wait_for()

    problems.where = f"{view}, adding a playlist"
    visit(page, f"{base}/#links", TABS["links"], problems)
    page.route("**/api/links/check", look_at_links)
    rows = page.locator("#link-list > *").count()
    page.locator("#add-url").fill(f"https://soundcloud.com/demo-user/sets/added-{page.viewport_size['width']}")
    page.locator("#add-link button").click()
    page.locator("#add-found p", has_text="SoundCloud · 64 songs · by Slow Afternoon").wait_for()
    fits(page, problems)
    big_enough(page, "#add-found button", 44, problems)
    page.get_by_role("button", name="Cancel").click()
    if page.locator("#add-found").is_visible() or not page.locator("#add-url").input_value():
        problems.add("Cancel should drop the look and leave the link in the field")
    if page.locator("#link-list > *").count() != rows:
        problems.add("a link is added before Add playlist was pressed")
    page.locator("#add-url").press("Enter")
    page.get_by_role("button", name="Add playlist").click()
    page.wait_for_function("n => document.querySelector('#link-list').children.length > n", arg=rows)
    if not page.evaluate("""() => { const at = document.activeElement, b = at.getBoundingClientRect();
            return at.closest('#link-list > :last-child') && at.classList.contains('link-label')
                && b.top > 0 && b.bottom < document.querySelector('.run-bar').getBoundingClientRect().top; }"""):
        problems.add("the new playlist isn't in sight, ready to be named")
    page.locator("#announcer", has_text="Added “Set added-").wait_for(state="attached")
    # A link pasted on another tab, outside a field (#300)
    paste = """text => { const data = new DataTransfer(); data.setData('text/plain', text);
        document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true})); }"""
    for tab in list(TABS)[1:]:
        page.goto(f"{base}/#{tab}")
        page.locator(f"#tab-{tab}").click()
        page.evaluate(paste, "Paper Boats")
        if not page.locator(f"#panel-{tab}").is_visible():
            problems.add(f"text without a link was taken for one on {tab}")
        page.evaluate(paste, f"https://soundcloud.com/demo-user/sets/pasted-{tab}")
        page.locator("#add-found h2", has_text=f"Set pasted-{tab}").wait_for()
        if not page.locator("#panel-links").is_visible():
            problems.add(f"the link pasted on {tab} doesn't open Links")
        page.get_by_role("button", name="Cancel").click()
        page.locator("#add-url").fill("")
    page.locator("#add-url").focus()
    page.evaluate(paste, "https://soundcloud.com/demo-user/sets/in-a-field")
    if page.locator("#btn-check").is_disabled() or page.locator("#add-found").is_visible():
        problems.add("a paste in the field itself is taken away from it")
    # Liked Songs, from a file (#314)
    rows = page.locator("#link-list > *").count()
    page.locator("#liked summary").click()
    big_enough(page, "#btn-liked", 44, problems)
    problems.on_purpose = "422"
    page.locator("#liked-file").set_input_files({"name": "x.csv", "mimeType": "text/csv", "buffer": b"a,b\n1,2\n"})
    page.locator("#liked-error", has_text="There are no Spotify songs in this file").wait_for()
    fits(page, problems)
    tracks = [{"artist": "A", "album": "B", "track": f"Song {n}", "uri": f"spotify:track:{n:022d}"} for n in range(3)]
    page.locator("#liked-file").set_input_files({"name": "YourLibrary.json", "mimeType": "application/json",
                                                 "buffer": json.dumps({"tracks": tracks}).encode()})
    page.locator("#add-found p", has_text="Spotify · 3 songs").wait_for()
    problems.on_purpose = ""
    if page.locator("#liked-error").is_visible():
        problems.add("the file before this one was wrong, and it still says so")
    fits(page, problems)
    big_enough(page, "#add-found button", 44, problems)
    page.get_by_role("button", name="Cancel").click()
    page.locator("#liked summary").click()
    if page.locator("#link-list > *").count() != rows:
        problems.add("Cancel should not add Liked Songs")
    # Not a playlist at all, and everything somebody has, which is asked about once more (#305)
    rows = page.locator("#link-list > *").count()
    page.locator("#add-url").fill("https://open.spotify.com/collection/tracks")
    page.locator("#add-url").press("Enter")
    page.locator("#add-found p", has_text="Spotify shows Liked Songs only to you").wait_for()
    fits(page, problems)
    page.locator("#add-url").fill("https://open.spotify.com/artist/06HL4z0CvFAxyc27GXpf02")
    page.locator("#add-url").press("Enter")
    page.get_by_role("button", name="Add playlist").click()
    page.get_by_role("dialog", name="Add everything on this page?").wait_for()
    fits(page, problems)
    page.keyboard.press("Escape")
    if page.locator("#link-list > *").count() != rows or page.locator("#add-found").is_hidden():
        problems.add("an artist's page is added though the question was closed")
    page.get_by_role("button", name="Cancel").click()
    page.locator("#add-url").fill("https://example.com/music")
    page.locator("#add-link button").click()
    page.get_by_role("alert").get_by_text("That isn’t a").wait_for()
    if page.locator("#add-url").input_value() != "https://example.com/music":
        problems.add("a link it didn't take is gone from the box")
    rows = page.locator("#link-list > *").count()
    page.locator("#add-url").fill(f"https://soundcloud.com/demo-user/sets/one-{view[:3]}\n"
                                  f"https://youtub.com/playlist?list=PLx\nhttps://soundcloud.com/demo-user/sets/two-{view[:3]}")
    page.locator("#add-url").press("Enter")
    page.locator("#add-found li").get_by_text("Not a link we know").wait_for()
    if not page.evaluate("""() => document.activeElement.closest('#add-found') && document.activeElement
            .getBoundingClientRect().bottom < document.querySelector('.run-bar').getBoundingClientRect().top"""):
        problems.add("the button that adds the links is out of sight")
    fits(page, problems)
    page.get_by_role("button", name="Add 2 playlists").click()
    page.get_by_role("alert").get_by_text("Added 2 playlists. That isn’t a").get_by_text("youtube.com?").wait_for()
    if page.locator("#link-list > *").count() != rows + 2 or "youtub.com" not in page.locator("#add-url").input_value():
        problems.add("a pasted list of links isn't added line by line")
    fits(page, problems)
    page.unroute("**/api/links/check")

    problems.where = f"{view}, running one playlist"
    asked: list[dict] = []
    page.route("**/api/jobs", lambda r: (asked.append(r.request.post_data_json),
                                         r.fulfill(json={"status": "queued", "position": 2})) and None)
    page.get_by_role("button", name="Run only “GYM ROTATION”").click()
    page.get_by_text("Queued", exact=False).first.wait_for()
    if len(asked) != 1 or asked[0]["providers"] != ["soundcloud"] or asked[0]["format"] != "m4a" \
            or asked[0]["links"].split("/")[-1] != "gym-rotation":
        problems.add(f"Run asked for something else than that playlist: {asked}")
    page.unroute("**/api/jobs")

    problems.where = f"{view}, a server that is gone"
    page.evaluate("() => { window.realFetch = fetch; window.fetch = () => Promise.reject(new TypeError('no')); }")
    page.locator("#offline", has_text="Can’t reach the server.").filter(has_text="What you see is from").wait_for()
    page.locator("#run-status", has_text="Disconnected").wait_for()
    fits(page, problems)
    big_enough(page, "#offline button", 44, problems)
    page.evaluate("() => { window.fetch = window.realFetch; }")
    page.get_by_role("button", name="Try now").click()
    page.locator("#offline").wait_for(state="hidden")
    page.locator("#run-status", has_text="Idle").wait_for()

    problems.where = f"{view}, an old yt-dlp"
    page.route("**/api/status", lambda r: r.fulfill(json={**r.fetch().json(), "ytdlp_days": 43}))
    page.route("**/api/system/update-ytdlp", lambda r: r.fulfill(
        json={"ok": True, "before": "2026.11.1", "after": "2026.12.20", "restart": "Restart the app to use it."}))
    visit(page, f"{base}/#links", TABS["links"], problems)
    page.get_by_text("yt-dlp is 43 days old").wait_for()
    fits(page, problems)
    page.get_by_role("button", name="Update it").click()
    page.locator("#run-old", has_text="Restart the app to use it.").wait_for()
    if page.locator("#btn-update-old").is_visible():
        problems.add("yt-dlp is updated, and it still asks to")
    page.unroute("**/api/system/update-ytdlp")
    page.unroute("**/api/status")
    visit(page, f"{base}/#links", TABS["links"], problems)

    problems.where = f"{view}, Links with the keyboard"
    in_sight(page, problems)
    # Removed one by one, the focus stays at the row. The answer is made up: links.txt is left alone

    def saved(route: Route) -> None:
        if route.request.method != "PUT":
            return route.continue_()
        entries = [{**e, "record": None} for e in route.request.post_data_json["entries"]]
        route.fulfill(json={"version": "x", "text": "", "entries": entries})

    page.route("**/api/links", saved)
    rows = page.locator(".link-row").count()
    page.locator(".link-row").nth(rows - 2).get_by_role("button", name=re.compile("^Remove")).focus()
    for left in range(rows - 1, -1, -1):
        page.keyboard.press("Enter")
        page.wait_for_function("n => document.querySelectorAll('.link-row').length === n", arg=left)
        page.wait_for_load_state("networkidle")
        at = page.evaluate("document.activeElement.getAttribute('aria-label') || document.activeElement.id")
        if not (at.startswith("Remove") if left else at == "add-url"):
            problems.add(f"with {left} playlists left, the focus is at {at or 'nothing'}")
    page.unroute("**/api/links")
    visit(page, f"{base}/#links", TABS["links"], problems)
    # One really removed, and put back with the keyboard, then with the button (#299)
    was = page.request.get(f"{base}/api/links").json()["text"]
    for undo in ("Control+z", "Enter"):
        page.locator(".link-row").nth(1).get_by_role("button", name=re.compile("^Remove")).press("Enter")
        button = page.get_by_role("button", name=re.compile("^Undo: put “.+” back$"))
        button.wait_for()
        fits(page, problems)
        big_enough(page, ".toast .btn", 44, problems)
        if page.evaluate("""() => document.querySelector('.toasts .btn').getBoundingClientRect().bottom
                            > document.querySelector('.run-bar').getBoundingClientRect().top"""):
            problems.add("the Undo lies over the run bar")
        page.keyboard.press(undo) if undo != "Enter" else button.press(undo)
        page.wait_for_function("n => document.querySelectorAll('.link-row').length === n", arg=rows)
        page.get_by_text("is back in the list").wait_for()
        now = page.request.get(f"{base}/api/links").json()["text"]
        if now != was or page.locator(".link-row").count() != rows or button.count():
            problems.add(f"Undo with {undo} didn't give links.txt back as it was")
        if not page.evaluate("document.activeElement.matches('.link-row:nth-child(2) .icon-btn')"):
            problems.add(f"after Undo with {undo} the keyboard isn't at the row")

    another_order(page, base, problems)
    a_key_for_the_phone(page, base, problems)
    a_script_of_another_version(page, base, problems)
    a_tab_nobody_sees(page, base, problems)
    visit(page, f"{base}/#links", TABS["links"], problems)

    problems.where = f"{view}, the run's settings"
    page.locator("#run-settings").click()
    big_enough(page, ".chip, .segmented span", 40, problems)
    fits(page, problems)
    page.locator("#chip-soundcloud").click()
    page.locator(".run-option .segmented label", has_text="Fast").click()
    page.locator(".run-option .segmented label", has_text="MP3").click()
    page.locator("#run-quality .segmented label", has_text="Best").click()
    fits(page, problems)
    page.reload()
    page.locator("#run-settings", has_text="Fast, MP3").filter(has_text="Without SoundCloud · about 1.8 MB").wait_for()
    if "SoundCloud" in (page.locator("#btn-start-from").text_content() or ""):
        problems.add("a service that was switched off is back after a refresh")
    page.locator("#run-settings").click()
    page.locator("#chip-soundcloud").click()
    page.locator(".run-option .segmented label", has_text="Balanced").click()
    page.locator(".run-option .segmented label", has_text="AAC").click()
    if page.locator("#run-quality").is_visible():
        problems.add("a quality to choose for AAC, which has none")

    problems.where = f"{view}, a preview of the run"
    plan = {"provider": "youtube", "link": "a", "name": "Live Sessions", "state": "ok", "nothing": False,
            "download": 12, "details": "12 to download", "songs": [f"Quiet Harbour {i}" for i in range(10)],
            "removed": ["Neon Tides"]}
    said = {"id": "p1", "error": "", "stopped": False, "asked": 2, "summary": "Download 12 songs, about 45 MB."}
    asked: list[str] = []

    def preview(route):
        asked.append(route.request.method)
        done = asked.count("GET") > 0
        route.fulfill(json={**said, "running": not done,
                            "playlists": [plan, {**plan, "link": "b", "nothing": True}][:1 + done]})

    page.route("**/api/preview**", preview)
    page.get_by_role("button", name="Preview", exact=True).click()
    page.get_by_text("Reading your playlists: 1 of 2. Nothing is downloaded.").wait_for()
    page.locator("summary.preview-row").click()
    page.get_by_text("Download 12 songs, about 45 MB.").wait_for()
    page.get_by_text("1 playlist is up to date").wait_for()
    page.get_by_text("and 2 more", exact=True).wait_for()       # still open, with the songs named
    page.get_by_text("To _removed: Neon Tides").wait_for()
    fits(page, problems)
    big_enough(page, "summary.preview-row, #btn-preview", 40, problems)
    page.locator("#run-settings").click()
    if page.locator("#run-preview").is_visible() or not page.locator("#run-options").is_visible():
        problems.add("the settings don't take the preview's place")
    page.locator("#run-settings").click()
    page.get_by_role("button", name="Preview", exact=True).click()
    page.locator("#run-preview summary").wait_for()
    page.get_by_role("button", name="Close preview").click()
    if page.locator("#run-preview").is_visible() or asked[-1] != "DELETE":
        problems.add(f"the preview isn't closed: {asked}")
    page.unroute("**/api/preview**")

    problems.where = f"{view}, the text editor"
    visit(page, f"{base}/#links", TABS["links"], problems)
    page.locator("#raw-editor summary").click()
    if "http" not in page.locator("#links-input").input_value():
        problems.add("links.txt isn't in it")
    big_enough(page, "[role=tab], #panel-links :is(button, summary, input[type=text])", 44, problems)

    problems.where = f"{view}, an error"
    page.evaluate("toast('It broke', 'bad'); toast('It broke', 'bad')")
    if page.get_by_role("alert").inner_text().strip() != "It broke":
        problems.add("the same error is shown twice, or not at all")
    fits(page, problems)
    page.get_by_role("button", name="Close this message").click()
    if page.locator("#errors .toast").count():
        problems.add("an error can't be closed")

    sort_and_filter(page, base, problems, view)
    group_of_playlists(page, base, problems, view)
    playlists_as_one(page, base, problems, view)
    several_at_once(page, base, problems, view)

    problems.where = f"{view}, the failed tracks"
    visit(page, f"{base}/#library", TABS["library"], problems)
    page.locator("#btn-report").click()
    page.locator("#failed-report a").first.wait_for()
    said = page.locator("#panel-library button:visible").evaluate_all(
        "els => els.map(e => e.getAttribute('aria-label') || e.textContent.trim())")
    if twice := {name for name in said if said.count(name) > 1}:
        problems.add(f"buttons that don't say for which playlist: {sorted(twice)}")
    if (page.locator("#failed-count").bounding_box() or {"height": 99})["height"] > 24:
        problems.add("the number on the Library tab is broken over two lines")
    page.locator("#panel-library .segmented label", has_text="Careful").click()
    said = page.locator(".lib-row [data-act=go]").first.get_attribute("title") or ""
    if page.evaluate("selectedSpeed()") != "careful" or "at Careful speed" not in said:
        problems.add("the Library's speed isn't the one its buttons use")
    page.locator("#panel-library .segmented label", has_text="Balanced").click()
    bars = page.locator(".lib-row .bar").evaluate_all("els => els.map(e => Math.round(e.getBoundingClientRect().left))")
    if len(set(bars)) != 1:
        problems.add(f"the Library's bars don't line up: {bars}")
    if page.locator(".tabs").evaluate("e => e.scrollWidth > e.clientWidth"):
        problems.add("the tabs don't all fit")
    if not page.get_by_role("tab", name=re.compile(r"^Library ?, \d+ failed tracks$")).count():
        problems.add("the Library tab doesn't say what its number is")
    if (hidden := page.locator(".lib-meta [title], .link-row .sync[title], fieldset[title]").count()):
        problems.add(f"{hidden} explanations are only in a tooltip")       # which a phone never shows (#197)
    names = page.locator("#failed-report .report-track a").evaluate_all("els => els.map(e => e.ariaLabel)")
    if len(set(names)) < len(names) or not all(re.match(r"Search \w+ for .+ \(opens in a new tab\)", n) for n in names):
        problems.add(f"search links that don't say for what: {names[:4]}")
    big_enough(page, "#failed-report .report-track a, #failed-report button", 44, problems)
    fits(page, problems)
    long_word(page, ".report-group h3", problems)
    # One song looked for again, twice. The answers are made up: nothing here downloads
    tries: list[dict[str, str]] = []

    def one_song(route: Route) -> None:
        tries.append(route.request.post_data_json)
        route.fulfill(**({"status": 502, "json": {"detail": "There is nothing for it on YouTube."}}
                         if len(tries) % 2 else {"json": {"ok": True}}))

    page.route("**/api/state/song/again", one_song)
    button = page.locator("#failed-report .as-link").nth(1)
    button.press("Enter")
    page.locator('#failed-report .why[role="alert"]', has_text="nothing for it on YouTube").wait_for()
    fits(page, problems)
    if not button.evaluate("b => b === document.activeElement && b.textContent === 'Try again'"):
        problems.add("a song that is still missing can't be tried again from the same place")
    button.press("Enter")
    page.get_by_text("is downloaded.").wait_for()
    if [set(t) >= {"folder", "provider", "key", "format"} and bool(t["key"]) for t in tries] != [True, True]:
        problems.add(f"Try again asked for {tries}")

    problems.where = f"{view}, the matches to check"
    page.route("**/api/matches", lambda r: r.fulfill(json=MATCHES))
    page.route("**/api/state/song", lambda r: r.fulfill(json={"playlists": 1}))
    page.route("**/api/state/song/link", lambda r: r.fulfill(status=502, json={"detail": "YouTube refused."}))
    page.evaluate("loadMatches()")
    page.get_by_role("button", name="Check matches (2)").click()
    fits(page, problems)
    big_enough(page, "#match-list button, #match-list a", 44, problems)
    page.get_by_role("button", name=re.compile("^Use this for Glass Satellites")).nth(1).click()
    page.locator('#match-list [role="alert"]', has_text="YouTube refused").wait_for()
    if page.locator("#match-list button:disabled").count():
        problems.add("a match that didn't download can't be tried again")
    page.get_by_role("button", name="None of these is Glass Satellites (Live)").click()
    page.get_by_text("1 song to check").wait_for()
    if not page.evaluate("document.activeElement.matches('#match-list button')"):
        problems.add("the keyboard lost its place after a song was checked")
    page.get_by_role("button", name=re.compile("^None of these is Hollow")).click()
    page.locator("#btn-matches").wait_for(state="hidden")
    page.evaluate("loadMatches()")
    page.get_by_role("button", name="Check matches (2)").click()
    long_word(page, ".match-want h3", problems)
    page.locator("#btn-matches").click()
    for route in ("**/api/matches", "**/api/state/song", "**/api/state/song/link"):
        page.unroute(route)

    problems.where = f"{view}, a run in History"
    page.route("**/api/jobs/*/changes", lambda r: r.fulfill(json={"kept": True, "playlists": CHANGES}))
    page.locator("#tab-history").click()
    opener = page.locator(".run-open").first
    opener.click()
    page.get_by_text("Nothing changed in the other 2 playlists.").wait_for()
    fits(page, problems)
    big_enough(page, "#history-list button", 44, problems)
    if page.get_by_role("button", name=re.compile("^Retry failed: ")).count() != 1:
        problems.add("Retry failed isn't offered for just the playlist with failed songs")
    page.get_by_role("button", name="and 2 more").click()
    page.get_by_text("Velvet Highway, Quiet Arcade").first.wait_for()
    page.evaluate("loadHistory()")                              # drawn again, it stays open
    page.locator(".run-detail .run-playlist").first.wait_for()
    page.locator(".run-open").first.click()
    if page.locator(".run-detail").count() or page.locator('.run-open[aria-expanded="true"]').count():
        problems.add("a run in History doesn't close")
    page.unroute("**/api/jobs/*/changes")
    opener.click()                                              # the demo's runs are from before that was kept
    page.get_by_text("This run is from an older version").wait_for()
    fits(page, problems)
    opener.click()
    page.locator("#tab-library").click()

    problems.where = f"{view}, a question"
    page.locator("#btn-reset-all").click()
    page.locator("dialog[open]").wait_for()
    big_enough(page, "dialog button, #panel-library button", 44, problems)
    if "downloads" not in str(page.locator("#confirm").evaluate("d => d.ariaDescribedByElements[0].textContent")):
        problems.add("the question isn't read out, only its title")
    long_word(page, "dialog h2", problems)
    page.keyboard.press("Escape")               # and never OK

    problems.where = f"{view}, after a reset"   # of the made-up library
    page.locator('#file-list [data-act="reset"]').nth(2).click()
    with page.expect_response(re.compile("/api/report/failed")):
        page.locator("#confirm-ok").click()
    if not page.evaluate("document.activeElement === document.querySelectorAll('#file-list [data-act=reset]')[2]"):
        problems.add("the keyboard lost its place in the list")

    problems.where = f"{view}, a playlist's page"
    link = page.locator('#file-list a[href^="/playlist/"]').first.get_attribute("href")
    page.goto(f"{base}{link}")
    page.locator("main button, main a").first.wait_for()
    fits(page, problems)
    page.goto(f"{base}/playlist/GYM%20ROTATION")
    long_word(page, "h1", problems)
    names = page.locator(".song-title").all_text_contents()
    if not names or any(re.match(r"\(\d+\)", name) for name in names):
        problems.add(f"the songs are listed by their files' names: {names[:3]}")
    the_player(page, base, problems)
    page.goto(f"{base}/playlist/Sunday%20Morning%20Coffee")        # the one before was reset above
    page.get_by_role("link", name="2 failed").click()
    page.locator('#filters [data-show="missing"][aria-pressed="true"]').wait_for()       # it follows the address
    if (n := page.locator(".song:visible").count()) != 3 or n != page.locator(".song.missing:visible").count():
        problems.add(f"Missing shows {n} songs, not the 3")
    fits(page, problems)
    page.get_by_role("button", name="All 18").click()
    if page.locator(".song:visible").count() != 18:
        problems.add("All doesn't show every song")
    page.evaluate("() => { document.getElementById('player').hidden = false; }")
    in_sight(page, problems, 45)
    page.evaluate("() => { document.getElementById('player').hidden = true; }")
    opener = page.get_by_role("button", name=re.compile("^Details of ")).first
    opener.dblclick()               # closed and open again before the first answer is in
    opener.click()
    page.locator(".song-more:visible dt", has_text="Sorts as").wait_for()
    page.wait_for_load_state("networkidle")
    if (n := page.locator(".song-more:visible dt", has_text="Sorts as").count()) != 1:
        problems.add(f"a song opened twice quickly lists its tags {n} times")
    big_enough(page, ".song button", 44, problems)
    fits(page, problems)
    # Another title for it (#295). The answers are made up: the demo's songs are no real ones to write tags in
    names = []
    told = [{"status": 502, "json": {"detail": "Is it open in a player?"}}, {"json": {"ok": True}}]
    page.route("**/api/state/song/name", lambda r: (names.append(r.request.post_data_json),
                                                    r.fulfill(**told[len(names) - 1])))
    first = page.locator(".song[data-key]:not(.missing)").first
    if first.locator(".song-more").is_hidden():
        first.locator(".song-open").click()
    was = first.locator(".song-title").inner_text()
    first.get_by_role("button", name="Change title or artist").click()
    title = first.get_by_label("Title", exact=True)
    if title.input_value() != was or not title.evaluate("f => f === document.activeElement"):
        problems.add("changing a title doesn't start with the one it has, with the keyboard in it")
    big_enough(page, ".rename :is(input, button)", 44, problems)
    title.fill("A title of my own")
    title.press("Enter")
    page.locator('.rename [role="alert"]', has_text="Is it open in a player?").wait_for()
    fits(page, problems)
    beside = first.get_by_role("button", name="Use another source").bounding_box()
    form = first.locator(".rename").bounding_box()
    if beside["y"] + beside["height"] > form["y"]:
        problems.add("the form for a title is beside a button, not under it")
    if title.input_value() != "A title of my own":
        problems.add("a title that couldn't be saved is gone")
    first.get_by_role("button", name="Save").click()
    page.get_by_text("Saved. Later runs keep it.").wait_for()
    if len(names) != 2 or names[1]["title"] != "A title of my own" or not names[1]["artist"] or not names[1]["key"]:
        problems.add(f"a title typed for a song was sent as {names}")
    if first.locator(".rename").count():
        problems.add("the form for a title is still there after it was saved")
    fits(page, problems)
    page.goto(f"{base}/playlist/Sunday%20Morning%20Coffee#missing")
    row = page.locator(".song.missing:visible")
    row.first.locator(".song-open").click()
    fits(page, problems)
    big_enough(page, ".song.missing button", 44, problems)
    # Another source for it. The answers are made up: nothing here downloads
    answers = [{"status": 502, "json": {"detail": "There is no song at that link."}}, {"json": {"ok": True}}]
    given = []
    page.route("**/api/state/song/link", lambda r: (given.append(r.request.post_data_json),
                                                    r.fulfill(**answers[len(given) - 1])))
    field = row.first.get_by_label("Use another source")
    big_enough(page, ".song.missing input", 44, problems)
    field.fill("https://youtu.be/dQw4w9WgXcQ")
    field.press("Enter")
    page.locator('.another [role="alert"]', has_text="There is no song at that link").wait_for()
    fits(page, problems)
    if field.input_value() != "https://youtu.be/dQw4w9WgXcQ" or not field.evaluate("f => f === document.activeElement"):
        problems.add("a link that didn't work is gone, or the keyboard lost its place")
    row.first.get_by_role("button", name="Download", exact=True).click()
    page.get_by_text("is downloaded from that link").wait_for()
    if len(given) != 2 or given[0]["url"] != "https://youtu.be/dQw4w9WgXcQ" or not given[0]["key"]:
        problems.add(f"the link given for a song was sent as {given}")
    row.first.locator(".song-open").click()             # drawn again, so it is closed
    row.first.get_by_role("button", name="Try again").click()
    page.locator('.song-more > [role="alert"]', has_text="nothing for it on YouTube").wait_for()
    fits(page, problems)
    row.first.get_by_role("button", name="Try again").click()
    page.get_by_text("is downloaded.").wait_for()
    row.first.locator(".song-open").click()
    row.first.get_by_role("button", name="Ignore this song").click()
    page.get_by_text("is ignored: runs leave it out").wait_for()
    left, said = row.count(), page.locator("#meta").inner_text()
    if left != 2 or "of 17 downloaded" not in said or "1 ignored" not in said:
        problems.add(f"after ignoring one of 3 missing songs the page shows {left}, and says {said}")
    if not page.evaluate("document.activeElement.matches('.song:not([hidden]) .song-open')"):
        problems.add("the keyboard lost its place after ignoring a song")
    page.get_by_role("button", name="All 18").click()
    page.locator(".song.ignored .song-open").click()
    page.get_by_role("button", name="Stop ignoring").click()
    page.get_by_text("is back: the next run looks for it").wait_for()
    if "of 18 downloaded" not in page.locator("#meta").inner_text():
        problems.add("a song that is no longer ignored doesn't count again")
    asked = []
    page.route("**/api/jobs", lambda r: (asked.append(r.request.post_data_json),
                                         r.fulfill(json={"status": "queued", "position": 1})))
    page.get_by_role("button", name="Resume").click()
    page.get_by_text("Queued: it starts after the current run").wait_for()
    if asked[0]["providers"] != ["spotify"] or not asked[0]["links"].endswith("37i9demoSundayCof02"):
        problems.add(f"Resume asked for something else than this playlist: {asked}")
    page.unroute("**/api/jobs")


def light_or_dark(p: Playwright, channel: str, base: str, problems: Problems) -> None:
    """The theme chosen on System wins over the device's, on both pages and from the first paint (#302)."""
    print("light or dark")
    browser = p.chromium.launch(channel=channel)
    page = browser.new_page(viewport={"width": 390, "height": 844}, color_scheme="dark")
    look = """() => { const c = document.createElement('canvas').getContext('2d');
        c.fillStyle = getComputedStyle(document.body).backgroundColor; c.fillRect(0, 0, 1, 1);
        const px = [...c.getImageData(0, 0, 1, 1).data].slice(0, 3);
        c.fillStyle = document.querySelector('meta[name=theme-color]').content; c.fillRect(0, 0, 1, 1);
        const bar = [...c.getImageData(0, 0, 1, 1).data].slice(0, 3);
        return { light: px[0] > 128, follows: px.every((v, i) => Math.abs(v - bar[i]) < 3),
                 controls: getComputedStyle(document.documentElement).colorScheme }; }"""

    def expect(light: bool, when: str) -> None:
        got = page.evaluate(look)
        if got != {"light": light, "follows": True, "controls": "light" if light else "dark"}:
            problems.add(f"{when}: {got}")

    problems.where = "light or dark"
    visit(page, f"{base}/#system", TABS["system"], problems)
    expect(False, "as the device is, dark")
    page.emulate_media(color_scheme="light")
    page.locator("html[data-theme=light]").wait_for()
    expect(True, "the device turned light")
    page.emulate_media(color_scheme="dark")
    page.get_by_role("radio", name="Light").check(force=True)
    expect(True, "Light was chosen")
    fits(page, problems)
    # What the page is before its stylesheet and its own script are there
    page.route("**/static/style.css", lambda r: r.abort())
    page.goto(f"{base}/playlist/GYM%20ROTATION")
    if page.evaluate("document.documentElement.dataset.theme") != "light":
        problems.add("the playlist page starts in the other theme")
    page.unroute("**/static/style.css")
    page.goto(f"{base}/playlist/GYM%20ROTATION")
    expect(True, "Light, on the playlist page")
    visit(page, f"{base}/#system", TABS["system"], problems)
    if not page.get_by_role("radio", name="Light").is_checked():
        problems.add("System doesn't show what was chosen")
    page.get_by_role("radio", name="Automatic").check(force=True)
    expect(False, "Automatic again")
    browser.close()


def short_window(p: Playwright, channel: str, base: str, problems: Problems) -> None:
    """A phone held sideways, and a small laptop at 200%: the open bar leaves the list to be read (#324)."""
    print("short window")
    browser = p.chromium.launch(channel=channel)
    top = "document.getElementById('run-bar').getBoundingClientRect().top"
    for width, height in ((844, 390), (640, 400)):
        page = browser.new_page(viewport={"width": width, "height": height})
        problems.where = f"{width}x{height}, the run's settings"
        visit(page, f"{base}/#links", TABS["links"], problems)
        for panel, button in (("#run-options", "#run-settings"), ("#run-preview", "#btn-preview")):
            page.evaluate("scrollTo(0, 150)")
            if page.evaluate(f"{top} >= innerHeight"):
                problems.add("the closed bar isn't at the bottom of the window")
            page.locator(button).click()
            page.wait_for_function("which => { const r = document.querySelector(which).getBoundingClientRect();"
                                   " return r.height && r.top >= 0 && r.top < innerHeight / 2 + 60; }", arg=panel)
            page.evaluate("scrollTo(0, 150)")
            if page.evaluate(f"{top} < innerHeight"):
                problems.add(f"{panel} still lies over the list")
            if panel == "#run-options":
                in_sight(page, problems, 30)
                page.locator(button).click()
                page.wait_for_function("() => scrollY === 150")
            else:
                page.locator("#btn-preview-close").click()
        fits(page, problems)
        page.close()
    browser.close()


def high_contrast(p: Playwright, channel: str, base: str, problems: Problems) -> None:
    """In Windows' contrast themes, what is on or chosen still looks different from what isn't (#323)."""
    print("high contrast")
    browser = p.chromium.launch(channel=channel)
    for theme in ("dark", "light"):
        page = browser.new_page(viewport={"width": 1280, "height": 900}, forced_colors="active",
                                color_scheme="dark" if theme == "dark" else "light")
        problems.where = f"high contrast, {theme}"
        visit(page, f"{base}/#links", TABS["links"], problems)
        page.locator("#run-settings").click()
        page.locator("#chip-soundcloud").click()
        page.wait_for_timeout(400)              # the colours fade in
        for what, on, off, paint in (
                ("tab", "#tab-links", "#tab-live", "borderBottomColor"),
                ("switch", ".switch input:checked + span", ".switch input:not(:checked) + span", "backgroundColor"),
                ("speed", ".segmented input:checked + span", ".segmented input:not(:checked) + span",
                 "backgroundColor"),
                ("service", ".chip:has(input:checked)", ".chip:has(input:not(:checked))", "backgroundColor")):
            same = page.evaluate("([on, off, paint]) => getComputedStyle(document.querySelector(on))[paint]"
                                 " === getComputedStyle(document.querySelector(off))[paint]", [on, off, paint])
            if same:
                problems.add(f"the chosen {what} looks like the others")
        visit(page, f"{base}/#library", TABS["library"], problems)
        if page.locator(".bar").first.evaluate(
                "b => getComputedStyle(b).backgroundColor === getComputedStyle(b.firstChild).backgroundColor"):
            problems.add("a progress bar doesn't show how far it is")
        page.close()
    browser.close()


def large_text(p: Playwright, channel: str, base: str, problems: Problems) -> None:
    """The browser's own text size at 200%, on a phone: all of it grows, and nothing goes off the side (#320).

    In a wide font, whatever this computer has: without it this failed in CI alone, for two days."""
    print("text at 200%")
    browser = p.chromium.launch(channel=channel, args=["--blink-settings=defaultFontSize=32"])
    for width in (320, 390):
        page = browser.new_page(viewport={"width": width, "height": 844}, has_touch=True, is_mobile=True)
        page.add_init_script(WIDE_FONT)
        for tab, filled in TABS.items():
            problems.where = f"{width}px, text at 200%, {tab}"
            visit(page, f"{base}/#{tab}", filled, problems)
        problems.where = f"{width}px, text at 200%, onto the iPhone"
        visit(page, f"{base}/iphone?from=mac", "#main", problems)
        problems.where = f"{width}px, text at 200%, Listen"
        page.goto(f"{base}/listen")
        page.locator(".tile").first.wait_for()
        fits(page, problems)
        page.evaluate("() => { document.getElementById('player').hidden = false; location.hash = '#all'; }")
        page.locator("#tracks .track").first.wait_for()
        fits(page, problems)
        play_silence(page)
        page.locator("#tracks .track").first.click()
        page.locator("#bar-open").click()
        fits(page, problems)
        problems.where = f"{width}px, text at 200%, a playlist's page"
        page.goto(f"{base}/playlist/GYM%20ROTATION")
        page.locator(".song-open").first.click()
        fits(page, problems)
        if (size := page.evaluate("getComputedStyle(document.body).fontSize")) != "30px":
            problems.add(f"the text is still {size}")
        page.close()
    browser.close()


def fake_phone(folder: Path) -> dict[str, str]:
    """An empty iPhone, and a program in rustunes' place that knows it."""
    at, script = folder / "phone.json", ROOT / "tests" / "fake_phone.py"
    at.write_text('{"songs": {}, "lists": {}, "slow": 0.05}', encoding="utf-8")
    if os.name == "nt":
        program = folder / "rustunes.cmd"
        program.write_text(f'@"{sys.executable}" -X utf8 "{script}" %*\n', encoding="utf-8")
    else:
        program = folder / "rustunes"
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" -X utf8 "{script}" "$@"\n', encoding="utf-8")
        program.chmod(0o755)
    return {"RUSTUNES_BIN": str(program), "FAKE_PHONE": str(at)}


def serve(folder: Path) -> tuple[subprocess.Popen[bytes], str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Set, not left out: web_app reads .env for whatever is missing.
    env = {**os.environ, "OUTPUT_DIR": str(folder / "downloads"), "LINKS_FILE": str(folder / "links.txt"),
           "NOTIFY_URL": "", "WEB_USERNAME": "", "WEB_PASSWORD": "", "ALLOWED_HOSTS": "",
           "UPDATE_CHECK": "0"}
    env |= fake_phone(folder)
    server = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "uvicorn", "web_app:app", "--host", "127.0.0.1",
                               "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    for _ in range(150):
        try:
            urllib.request.urlopen(f"{base}/api/status", timeout=5).close()
            return server, base
        except OSError:
            if server.poll() is not None:
                break
            time.sleep(0.2)
    server.kill()
    raise SystemExit("the web server didn't start")


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--channel", default="chrome", help="which installed browser: chrome (default) or msedge")
    args = ap.parse_args()
    problems = Problems()
    with tempfile.TemporaryDirectory(prefix="mmp-smoke-", ignore_cleanup_errors=True) as tmp:
        demo = Path(tmp) / "demo"
        subprocess.run([sys.executable, "-X", "utf8", str(DEMO / "seed_demo.py"), str(demo)], check=True,
                       stdout=subprocess.DEVNULL)
        server, base = serve(demo)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(channel=args.channel)
                for width, height, theme in VIEWS:
                    view = f"{width}px {theme}"
                    print(view)
                    page = browser.new_page(viewport={"width": width, "height": height},
                                            color_scheme="dark" if theme == "dark" else "light",
                                            has_touch=width < 700, is_mobile=width < 700)
                    page.set_default_timeout(10_000)
                    if width < 700:
                        page.add_init_script(WIDE_FONT)
                    watch(page, base, problems)
                    try:
                        look_around(page, base, problems, view)
                        listen(page, base, problems, view)
                        send_to_iphone(page, base, problems, view)
                        for computer in ("windows", "mac"):
                            problems.where = f"{view}, onto the iPhone from {computer}"
                            visit(page, f"{base}/iphone?from={computer}", "#main", problems)
                            big_enough(page, ".filters a", 44, problems)
                    except Exception as e:      # a button that isn't there: the other view still gets its turn
                        problems.add(re.sub(r"\s+", " ", str(e))[:400])
                    page.close()
                browser.close()
                large_text(p, args.channel, base, problems)
                short_window(p, args.channel, base, problems)
                high_contrast(p, args.channel, base, problems)
                light_or_dark(p, args.channel, base, problems)
        finally:
            server.terminate()
            server.wait(20)
    print(f"{len(problems)} problem(s)" if problems else "Every tab works.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
