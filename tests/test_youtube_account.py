"""A linked YouTube account (#367): used only when YouTube refuses a guest, and never told to anybody. Offline."""

import json
import logging
import os
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient
from test_engine import LINK, FakeYdl, make_engine
from yt_dlp.utils import DownloadError

import web_app
from src import maintenance, try_again, youtube_account, youtube_window
from src.coordinator import Coordinator
from src.downloaders import youtube
from src.downloaders.youtube import YouTubeMatcher
from src.event_bus import EventBus
from src.ratelimit import AdaptiveRateLimiter
from src.web_progress import WebProgress
from src.youtube_account import TOO_MANY, Account, AccountError
from src.youtube_window import SignInWindow


def bot():
    return DownloadError("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies")


def age():
    return DownloadError("ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate")


def cookie(name, value="secret", domain=".youtube.com"):
    return {"domain": domain, "path": "/", "secure": True, "httpOnly": True, "expires": 1900000000.5,
            "name": name, "value": value}


def signed_in(value="secret"):
    return youtube_window.as_cookies_txt([cookie("LOGIN_INFO", value), cookie("SAPISID", value),
                                          cookie("SID", "mail", ".google.com")])


@pytest.fixture(autouse=True)
def no_cookies_file(monkeypatch):
    monkeypatch.delenv("YOUTUBE_COOKIES", raising=False)


# ── What is kept ────────────────────────────────────────────────────────

def test_only_youtubes_cookies_are_kept_and_for_this_user_alone():
    youtube_account.link(signed_in())
    kept = youtube_account.FILE.read_text(encoding="utf-8")
    assert "LOGIN_INFO" in kept and "google.com" not in kept and "mail" not in kept
    assert youtube_account.about()["linked"] and "secret" not in str(youtube_account.about())
    if os.name != "nt":
        assert youtube_account.FILE.stat().st_mode & 0o077 == 0
    youtube_account.unlink()
    youtube_account.unlink()            # twice: another tab
    assert youtube_account.about() == {"linked": None, "refused": False}


@pytest.mark.parametrize("text, why", [
    ("", "no YouTube cookies"),
    ('[{"domain": ".youtube.com"}]', "no YouTube cookies"),
    (youtube_window.as_cookies_txt([cookie("PREF"), cookie("VISITOR_INFO1_LIVE")]), "Nobody was signed in"),
])
def test_a_file_without_a_sign_in_changes_nothing(text, why):
    youtube_account.link(signed_in("first"))
    with pytest.raises(AccountError, match=why):
        youtube_account.link(text)
    assert "first" in youtube_account.FILE.read_text(encoding="utf-8")


# ── When it is used ─────────────────────────────────────────────────────

def test_a_guest_first_and_the_account_once_youtube_refuses(tmp_path):
    youtube_account.link(signed_in())
    told = []
    account = Account(tmp_path, told.append)
    assert account.cookies() == ""
    assert not account.again("HTTP Error 429", "") and account.cookies() == ""      # that is about our speed
    assert account.again("confirm that you’re not a bot", "")
    used = account.cookies()
    assert "LOGIN_INFO" in used and not told
    # Refused with the account too: a few times in a row, and it is no longer accepted
    for _ in range(TOO_MANY - 1):
        assert not account.again("not a bot", used)
    account.worked(used)
    for _ in range(TOO_MANY):
        assert not told and not account.again("not a bot", used)
    assert told == [True] and youtube_account.about()["refused"] and account.cookies() == ""
    # Linked again while the run goes on
    youtube_account.link(signed_in("new"))
    assert "new" in account.cookies() and account.again("not a bot", used)


def test_an_age_limit_is_about_one_song(tmp_path):
    youtube_account.link(signed_in())
    account = Account(tmp_path)
    assert account.again("Sign in to confirm your age", "")
    assert account.cookies(signed_in=True) and account.cookies() == ""
    assert not account.again("Sign in to confirm your age", account.cookies(signed_in=True))


def test_the_file_in_the_settings_goes_before_it(tmp_path, monkeypatch):
    youtube_account.link(signed_in("linked"))
    (tmp_path / "own.txt").write_text(signed_in("own"), encoding="utf-8")
    monkeypatch.setenv("YOUTUBE_COOKIES", "own.txt")
    account = Account(tmp_path)
    assert "own" in account.cookies() and "linked" not in account.cookies()
    assert not account.again("not a bot", account.cookies()) and not youtube_account.about()["refused"]


@pytest.mark.parametrize("why, who", [(bot(), [False, True, True, True]), (age(), [False, True, False, False])])
def test_the_engine_asks_again_with_the_account_and_without_a_pause(tmp_path, why, who):
    youtube_account.link(signed_in())
    fake = FakeYdl(tmp_path, {"1": [why]})
    engine, store = make_engine(tmp_path, fake, n=3, workers=1)
    engine.p.account = Account(tmp_path)
    asked = []
    engine._ydl = lambda cookies="": asked.append(bool(cookies)) or fake
    engine.run([LINK])
    assert store.open("soundcloud", LINK).summary()["done"] == 3
    assert engine.p.limiter.consecutive_hits == 0
    assert fake.calls == ["1", "1", "2", "3"] and asked == who


def test_without_an_account_it_is_said_once_and_the_reason_stays(tmp_path):
    fake = FakeYdl(tmp_path, {str(i): [bot()] * 9 for i in (1, 2)})
    engine, store = make_engine(tmp_path, fake, n=3)
    told = []
    engine.p.account = Account(tmp_path, told.append)
    engine.p.pauses_per_track = 0
    engine.run([LINK])
    st = store.open("soundcloud", LINK)
    assert told == [False] and st.summary()["done"] == 1
    assert "not a bot" in st.track("1")["error"]


def test_the_search_downloads_with_it_too_and_spotdl_after_that(tmp_path, monkeypatch):
    youtube_account.link(signed_in())
    limiter = AdaptiveRateLimiter("youtube", rate=600, min_rate=1, max_rate=600, burst=9, cooldowns=(0.01,))
    matcher = YouTubeMatcher(tmp_path, limiter=limiter)
    asked = []

    class Ydl:
        def __init__(self, params):
            self.signed_in = bool(params.get("cookiefile"))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def extract_info(self, url, download):
            asked.append(self.signed_in)
            if not self.signed_in:
                raise bot()
            return {}

    monkeypatch.setattr(youtube, "open_ydl", Ydl)
    assert matcher.account.cookies() == ""
    matcher.download("https://youtu.be/x", tmp_path / "PL", "x")
    matcher.download("https://youtu.be/y", tmp_path / "PL", "y")
    assert asked == [False, True, True] and limiter.consecutive_hits == 0
    assert "LOGIN_INFO" in matcher.account.cookies()            # what spotdl gets from here on


def test_a_run_has_one_account_and_tells_the_page(tmp_path, caplog):
    bus = EventBus()
    coord = Coordinator(tmp_path, logging.getLogger("t"), progress=WebProgress(bus))
    lane, soundcloud = coord._engine_lane("youtube", 1), coord._engine_lane("soundcloud", 1)
    spotify = coord._spotify_lane().downloader
    assert lane.p.account is coord.account is soundcloud.matcher.account is spotify.matcher.account
    assert soundcloud.p.account is None                         # its own site never gets the sign-in
    assert coord._link_engine("youtube").p.account is coord.account
    lane.p.account.again("not a bot", "")
    soundcloud.matcher.account.again("not a bot", "")
    said = [json.loads(p) for _, p in bus.read(0) if "youtube.refused" in p]
    assert [s["linked"] for s in said] == [False] and caplog.text.count("often helps") == 1


# ── The page ────────────────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", tmp_path)
    monkeypatch.setattr(web_app, "_sign_in", SignInWindow(web_app._youtube_linked))
    monkeypatch.setattr(maintenance, "in_docker", lambda: False)
    monkeypatch.setattr(web_app, "browser", lambda: tmp_path)
    return TestClient(web_app.app, base_url="http://localhost", client=("127.0.0.1", 5000))


def test_link_and_unlink_with_a_file(client):
    try_again.refused("youtube", 600)
    assert client.get("/api/system/youtube").json()["linked"] is None
    r = client.post("/api/system/youtube", json={"text": signed_in()})
    assert r.json()["linked"] and "secret" not in r.text + client.get("/api/system/youtube").text
    try_again.ask_first("youtube")          # it refused a guest: the account may ask at once
    r = client.post("/api/system/youtube", json={"text": "secret"})
    assert r.status_code == 400 and "secret" not in r.text
    assert client.delete("/api/system/youtube").json()["linked"] is None


def test_only_from_this_computer(client, monkeypatch):
    phone = TestClient(web_app.app, base_url="http://localhost", client=("192.168.1.20", 5000))
    calls = [("post", "", {"json": {"text": signed_in()}}), ("delete", "", {}), ("post", "/window", {}),
             ("delete", "/window", {})]
    for how, path, body in calls:
        assert getattr(phone, how)("/api/system/youtube" + path, **body).status_code == 403
    assert "on the computer" in phone.get("/api/system/youtube").json()["why"]
    assert not youtube_account.FILE.exists()
    monkeypatch.setattr(maintenance, "in_docker", lambda: True)
    assert "YOUTUBE_COOKIES" in client.get("/api/system/youtube").json()["why"]
    monkeypatch.setattr(maintenance, "in_docker", lambda: False)
    monkeypatch.setenv("YOUTUBE_COOKIES", "x.txt")
    now = client.get("/api/system/youtube").json()
    assert "every song" in now["why"] and not now["can_open"]


# ── The window ──────────────────────────────────────────────────────────

@pytest.fixture
def window(tmp_path, monkeypatch):
    """A stand-in for the browser: a program that ends when the file "closed" is there."""
    monkeypatch.setattr(youtube_window, "browser", lambda: tmp_path / "browser")
    monkeypatch.setattr(youtube_window.tempfile, "tempdir", str(tmp_path))
    code = f"import os, time\nwhile not os.path.exists({str(tmp_path / 'closed')!r}): time.sleep(0.02)"
    monkeypatch.setattr(youtube_window, "_start", lambda *a: subprocess.Popen([sys.executable, "-c", code]))
    return tmp_path


def until_over(client):
    deadline = time.monotonic() + 20
    while (now := client.get("/api/system/youtube").json())["window"] and time.monotonic() < deadline:
        time.sleep(0.05)
    return now


@pytest.mark.parametrize("found, error", [
    ([cookie("LOGIN_INFO"), cookie("SAPISID")], ""),
    ([cookie("PREF")], "Nobody was signed in"),
    ([cookie("NID", domain=".google.com")], "Nobody was signed in"),
    (RuntimeError("secret"), "couldn't be read from that window (RuntimeError)"),
])
def test_signing_in_in_a_window(client, window, monkeypatch, found, error):
    def read(exe, profile):
        assert profile.is_dir()
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(youtube_window, "_cookies_of", read)
    assert client.post("/api/system/youtube/window").json()["window"] == "open"
    client.post("/api/system/youtube/window")           # pressed twice: still one window
    assert len(list(window.glob("multi-mp3-youtube-*"))) == 1
    (window / "closed").touch()
    now = until_over(client)
    assert error in now["error"] and bool(now["error"]) == bool(error) and "secret" not in str(now)
    assert bool(now["linked"]) != bool(error)
    assert not list(window.glob("multi-mp3-youtube-*"))


def test_cancel_closes_the_window_and_keeps_nothing(client, window, monkeypatch):
    monkeypatch.setattr(youtube_window, "_cookies_of", lambda *a: pytest.fail("it was cancelled"))
    client.post("/api/system/youtube/window")
    now = client.delete("/api/system/youtube/window").json()
    assert now["window"] == now["error"] == "" and now["linked"] is None
    assert not list(window.glob("multi-mp3-youtube-*"))


def test_a_computer_without_such_a_browser(client, monkeypatch):
    monkeypatch.setattr(youtube_window, "browser", lambda: None)
    r = client.post("/api/system/youtube/window")
    assert r.status_code == 409 and "cookies.txt" in r.json()["detail"]
