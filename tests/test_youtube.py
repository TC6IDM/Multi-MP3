"""The YouTube search's place in line, and the signed-in session, offline."""

import logging
import threading
from contextlib import nullcontext
from pathlib import Path

import pytest
import yt_dlp
from yt_dlp.utils import DownloadCancelled

from src.coordinator import Coordinator
from src.downloaders import sponsorblock, spotify
from src.downloaders.soundcloud import SoundCloudDownloader
from src.downloaders.youtube import YouTubeDownloader, YouTubeMatcher, youtube_args
from src.downloaders.ytdlp_engine import YtDlpEngine
from src.match import Want
from src.ratelimit import AdaptiveRateLimiter
from src.settings import Audio, lane
from src.state import StateStore
from src.tui import DownloadProgress
from src.youtube_account import youtube_cookies


def limiter(**kw):
    return AdaptiveRateLimiter("youtube", rate=600, min_rate=1, max_rate=600, burst=9, cooldowns=(0.01,), **kw)


def refuse(matcher, message):
    with pytest.raises(RuntimeError, match=message), matcher.turn():
        raise RuntimeError("HTTP Error 429: Too Many Requests")


def test_searches_take_turns_and_report_a_refusal(tmp_path):
    lim = limiter()
    matcher = YouTubeMatcher(tmp_path, limiter=lim)
    with matcher.turn():
        pass
    assert lim._tokens < 9 and lim.consecutive_hits == 0
    with pytest.raises(ValueError), matcher.turn():
        raise ValueError("no such song")
    assert lim.consecutive_hits == 0                # only a refusal slows us down
    refuse(matcher, "429")
    assert lim.consecutive_hits == 1 and lim.rate == 300


def test_searches_stop_when_youtube_keeps_refusing(tmp_path):
    matcher = YouTubeMatcher(tmp_path, limiter=limiter())
    for _ in range(matcher.GIVE_UP_AFTER):
        refuse(matcher, "429")
    refuse(matcher, "keeps refusing")


def test_stop_ends_the_wait(tmp_path):
    stop = threading.Event()
    stop.set()
    matcher = YouTubeMatcher(tmp_path, stop, limiter=limiter())
    matcher.limiter._tokens = 0
    with pytest.raises(DownloadCancelled), matcher.turn():
        pass


def test_every_lane_shares_youtubes_limiter(tmp_path, caplog):
    coord = Coordinator(tmp_path, logging.getLogger("test-youtube"), progress=DownloadProgress(enabled=False))
    news = []
    coord.progress.provider_status = lambda *args: news.append(args)
    youtube, soundcloud = coord._engine_lane("youtube", 1), coord._engine_lane("soundcloud", 1)
    matchers = [youtube.matcher, soundcloud.matcher, coord._spotify_lane().downloader.matcher]
    assert all(m.limiter is youtube.p.limiter for m in matchers)
    assert soundcloud.p.limiter is not youtube.p.limiter

    # The page hears of it only when it has a YouTube part to show it in
    news.clear()
    youtube.p.limiter.on_rate_limited(reason="429")
    assert news == [] and "YouTube is rate-limiting" in caplog.text
    coord._active = {"youtube"}
    coord._limiter_news("youtube", "rate", {"rate": 5})
    assert news == [("youtube", "rate", {"rate": 5})]


# ── A signed-in session (YOUTUBE_COOKIES, #52) ────────────────────────

def _cookie(domain, name, value, expires="4102444800"):
    return "\t".join((domain, "TRUE", "/", "TRUE", expires, name, value))


# As a Windows export: a byte-order mark, every site's cookies, and a broken line
COOKIES = b"\xef\xbb\xbf" + "\r\n".join([
    "# Netscape HTTP Cookie File", _cookie(".youtube.com", "SID", "secret-1"),
    "#HttpOnly_" + _cookie(".youtube.com", "HSID", "secret-2", "0"), "",
    _cookie(".mybank.com", "login", "bank"), _cookie(".notyoutube.com", "x", "bank"),
    ".youtube.com\tbroken secret-3"]).encode()


@pytest.fixture
def cookies_file(tmp_path, monkeypatch):
    path = tmp_path / ".cache" / "youtube-cookies.txt"
    path.parent.mkdir()
    path.write_bytes(COOKIES)
    monkeypatch.setenv("YOUTUBE_COOKIES", ".cache/youtube-cookies.txt")     # inside downloads/
    return path


@pytest.mark.slow
def test_every_yt_dlp_is_signed_in_and_none_writes_the_file(tmp_path, monkeypatch, cookies_file, capfd):
    seen = []

    def extract(self, url, download=True):
        seen.append({c.name: (c.domain, c.value) for c in self.cookiejar})
        return {"_type": "playlist", "title": "PL", "entries": []}

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", extract)
    matcher = YouTubeMatcher(tmp_path)
    matcher.find(Want("Song", ["Artist"]))
    matcher.download("https://youtu.be/x", tmp_path / "PL", "x")
    log = logging.getLogger("t")
    profile = YouTubeDownloader(tmp_path, log).profile(
        lane("youtube", "balanced"), AdaptiveRateLimiter("youtube", rate=6000, min_rate=1, max_rate=6000))
    engine = YtDlpEngine(profile, tmp_path, log, StateStore(tmp_path), DownloadProgress(enabled=False))
    engine.run(["https://www.youtube.com/playlist?list=PL1"])
    engine._ydl(engine._cookies()).extract_info("https://youtu.be/x")
    engine._close_ydl()
    assert len(seen) >= 4
    assert all(jar == {"SID": (".youtube.com", "secret-1"), "HSID": (".youtube.com", "secret-2")} for jar in seen)
    assert cookies_file.read_bytes() == COOKIES
    said = "".join(capfd.readouterr())
    assert "secret" not in said and "bank" not in said


@pytest.mark.parametrize("content, why", [
    (None, "no such file"),
    (b'[{"domain": ".youtube.com"}]', "no YouTube cookies"),
    ("x".encode("utf-16"), "can't be read"),
])
def test_a_cookies_file_that_is_no_use_is_said_and_left_out(tmp_path, cookies_file, caplog, content, why):
    if content is None:
        cookies_file.unlink()
    else:
        cookies_file.write_bytes(content)
    assert youtube_cookies(tmp_path, logging.getLogger("t")) == ""
    assert why in caplog.text and "Going on without" in caplog.text


@pytest.mark.parametrize("fails", [False, True])
def test_spotdl_gets_a_copy_that_is_gone_after_it(tmp_path, monkeypatch, cookies_file, caplog, fails):
    monkeypatch.setattr(spotify, "spotdl_command", lambda: "spotdl")
    monkeypatch.setattr(spotify, "spotdl_python", lambda: "py")
    copies = []

    def run(self, name, link, cmd, **kw):
        if "--cookie-file" not in cmd:
            return copies.append(None) or (0, None)
        copy = Path(cmd[cmd.index("--cookie-file") + 1])
        copies.append(copy)
        assert copy.read_text(encoding="utf-8") == youtube_cookies(tmp_path) and "secret" not in " ".join(cmd)
        copy.write_text("as yt-dlp may do")
        if fails:
            raise RuntimeError("boom")
        return 0, None

    monkeypatch.setattr(spotify.SpotifyDownloader, "_download", run)
    downloader = spotify.SpotifyDownloader(tmp_path, logging.getLogger("t"))
    link = "https://open.spotify.com/playlist/x"
    with pytest.raises(RuntimeError) if fails else nullcontext():
        downloader.download(link, on_songs=lambda songs: {"skip": []})
    assert not copies[0].exists() and copies[0] != cookies_file and cookies_file.read_bytes() == COOKIES
    assert "secret" not in caplog.text
    monkeypatch.delenv("YOUTUBE_COOKIES")
    spotify.SpotifyDownloader(tmp_path, logging.getLogger("t")).download(link)
    assert copies[1] is None


def test_soundcloud_never_gets_the_youtube_session(tmp_path, cookies_file):
    assert youtube_cookies(tmp_path)
    profile = SoundCloudDownloader(tmp_path, logging.getLogger("t")).profile(
        lane("soundcloud", "balanced"), AdaptiveRateLimiter("soundcloud", rate=60, min_rate=1, max_rate=60))
    assert profile.account is None


# ── SponsorBlock ──────────────────────────────────────────────────────

def _asked(monkeypatch, segments):
    """The post-processor as a download gets it, and what it was asked."""
    monkeypatch.setattr(sponsorblock, "_quiet_until", 0.0)
    asked = []

    def answer(self, video_id, service):
        asked.append(video_id)
        if isinstance(segments, Exception):
            raise segments
        return [{"segment": list(s), "category": "music_offtopic", "videoDuration": 200, "actionType": "skip",
                 "description": ""} for s in segments]

    monkeypatch.setattr(sponsorblock.SponsorBlockPP, "_get_sponsor_segments", answer)
    params = dict(yt_dlp.parse_options(youtube_args(Audio())).ydl_opts)
    with sponsorblock.open_ydl({**params, "quiet": True}) as ydl:
        [pp] = [p for p in ydl._pps["after_filter"] if isinstance(p, sponsorblock.SongOnlyPP)]
        assert not [p for p in ydl._pps["after_filter"] if type(p) is sponsorblock.SponsorBlockPP]
        assert "ModifyChapters" in [p.pp_key() for p in ydl._pps["post_process"]]       # that does the cutting

    def run():
        info = {"id": "abc", "extractor_key": "Youtube", "duration": 200}
        pp.run(info)
        return [(c["start_time"], c["end_time"]) for c in info.get("sponsorblock_chapters") or []]

    return run, asked


def test_the_skit_of_a_music_video_is_cut(monkeypatch):
    run, _ = _asked(monkeypatch, [(0, 30), (180, 200)])
    assert run() == [(0, 30), (180, 200)]


def test_most_of_a_video_is_never_cut(monkeypatch):
    run, _ = _asked(monkeypatch, [(0, 150)])
    assert run() == []


def test_a_song_is_kept_whole_when_sponsorblock_doesnt_answer(monkeypatch):
    # yt-dlp's own lets the download fail
    run, asked = _asked(monkeypatch, yt_dlp.utils.PostProcessingError("Unable to communicate"))
    assert [run(), run(), run()] == [[], [], []] and len(asked) == 1       # and isn't asked for every song


def test_sponsorblock_can_be_switched_off(monkeypatch):
    assert "music_offtopic" in youtube_args(Audio())
    monkeypatch.setenv("YOUTUBE_SPONSORBLOCK", "0")
    args = youtube_args(Audio())
    assert "music_offtopic" not in args
    with sponsorblock.open_ydl(dict(yt_dlp.parse_options(args).ydl_opts)) as ydl:
        assert not ydl._pps["after_filter"]
