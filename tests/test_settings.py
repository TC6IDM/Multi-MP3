import logging
import sys
from pathlib import Path

import pytest

import main
from src import finisher, loudness, settings
from src.coordinator import ENGINE_DOWNLOADERS, Coordinator
from src.downloaders.soundcloud import SoundCloudDownloader
from src.downloaders.spotify import SpotifyDownloader
from src.downloaders.youtube import YouTubeDownloader, YouTubeMatcher
from src.downloaders.ytdlp_engine import YtDlpEngine
from src.links import read_links
from src.models import ENGINE_PROVIDERS, PROVIDER_LABELS, PROVIDERS
from src.ratelimit import AdaptiveRateLimiter
from src.settings import QUALITIES, Audio, audio, lane
from src.state import StateStore
from src.tui import DownloadProgress

LOG = logging.getLogger("test")


@pytest.fixture(autouse=True)
def _no_audio_env(monkeypatch):
    monkeypatch.delenv("AUDIO_QUALITY", raising=False)
    monkeypatch.delenv("AUDIO_FORMAT", raising=False)


def test_balanced_defaults():
    sc = lane("soundcloud", "balanced")
    assert (sc.workers, sc.rate, sc.max_rate) == (3, 20, 40)


def test_env_overrides_tune_balanced(monkeypatch):
    monkeypatch.setenv("SOUNDCLOUD_WORKERS", "5")
    monkeypatch.setenv("SOUNDCLOUD_RATE", "25")
    sc = lane("soundcloud", "balanced")
    assert (sc.workers, sc.rate) == (5, 25)


def test_fast_is_derived_from_balanced(monkeypatch):
    monkeypatch.setenv("YOUTUBE_WORKERS", "4")
    yt = lane("youtube", "fast")
    assert yt.workers == 6
    assert yt.rate == 45 and yt.max_rate == 90


def test_careful_ignores_env_overrides(monkeypatch):
    # Careful is the fallback for when tuned settings are getting you blocked.
    monkeypatch.setenv("SOUNDCLOUD_WORKERS", "8")
    monkeypatch.setenv("SOUNDCLOUD_RATE", "50")
    sc = lane("soundcloud", "careful")
    assert (sc.workers, sc.rate) == (1, 8)


def test_max_workers_override_and_unknown_speed():
    assert lane("spotify", "balanced", max_workers=7).workers == 7
    assert lane("soundcloud", "warp-speed") == lane("soundcloud", "balanced")


def test_starting_rate_is_clamped_into_range(monkeypatch):
    monkeypatch.setenv("SOUNDCLOUD_RATE", "100")
    assert lane("soundcloud", "balanced").rate == 40


def test_a_setting_that_makes_no_sense_is_the_default_and_is_said(monkeypatch):
    usual = {p: lane(p) for p in PROVIDERS}
    assert settings.problems() == []
    for name, value, why in (
            ("YOUTUBE_WORKERS", "lots", "isn't a number. Using 3"),
            ("SOUNDCLOUD_WORKERS", "30", "has to be from 1 to 16. Using 3"),       # was the way to a block
            ("SPOTIFY_WORKERS", "inf", "has to be from 1 to 16. Using 2"),         # ended the run
            ("SPOTIFY_THREADS", "2.5", "has to be a whole number. Using 6"),
            ("SOUNDCLOUD_RATE", "0", "has to be from 0.1 to 120. Using 20"),
            ("YOUTUBE_RATE", "-5", "has to be from 0.1 to 120. Using 30"),
            ("YOUTUBE_MAX_ATTEMPTS", "0", "has to be from 1 to 10. Using 3"),
            ("LEVEL_TARGET_LUFS", "nan", "has to be from -30 to -5. Using -14"),   # failed every song
            ("LEVEL_TARGET_LUFS", "14", "has to be from -30 to -5. Using -14"),
            ("LEVEL_TARGET_LUFS", "-14dB", "isn't a number. Using -14"),
            ("LEVEL_VOLUME", "maybe", "isn't 1 (on) or 0 (off). Using on"),
            ("LEVEL_WORKERS", "all", "isn't a number"),
            ("AUDIO_FORMAT", "opus", "isn't one of mp3, m4a. Using m4a")):         # Apple Music can't play it
        with monkeypatch.context() as m:
            m.setenv(name, value)
            [said] = settings.problems()
            assert said.startswith(f"{name}={value} {why}")
            assert {p: lane(p) for p in PROVIDERS} == usual and audio() == Audio()
            assert settings.env_rate_override("youtube") is None and settings.env_rate_override("soundcloud") is None
            assert loudness.target_lufs() == loudness.DEFAULT_TARGET_LUFS and loudness.enabled()
            assert 1 <= finisher.default_workers() <= 4


def test_rates_the_wrong_way_round_are_the_usual_ones(monkeypatch):
    monkeypatch.setenv("YOUTUBE_MIN_RATE", "50")
    monkeypatch.setenv("YOUTUBE_MAX_RATE", "10")
    assert (lane("youtube").min_rate, lane("youtube").max_rate) == (6, 60)
    assert settings.problems() == ["YOUTUBE_MIN_RATE is higher than YOUTUBE_MAX_RATE. Using 6 and 60."]


def test_your_own_yt_dlp_options(tmp_path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_YTDLP_OPTS", '{"socket_timeout": 60, "extractor_args": {"youtube": {"player_client": '
                                             '["web"]}}, "proxy": "http://me:hunter2@proxy", "outtmpl": "x"}')
    assert settings.problems() == ["YOUTUBE_YTDLP_OPTS can't change outtmpl: the app needs its own."]
    limiter = AdaptiveRateLimiter("youtube", rate=60, min_rate=1, max_rate=60)
    engine = YtDlpEngine(YouTubeDownloader(tmp_path, LOG).profile(lane("youtube"), limiter), tmp_path, LOG,
                         StateStore(tmp_path), DownloadProgress(enabled=False))
    for params in (engine._download_params(), engine._resolve_params(), YouTubeMatcher(tmp_path)._params):
        assert params["socket_timeout"] == 60 and params["extractor_args"]["youtube"]["player_client"] == ["web"]
        assert "x" not in params["outtmpl"].values()
    assert engine._params["ignoreerrors"] is False
    assert lane_text("YouTube").endswith("with your own extractor_args, proxy, socket_timeout")
    assert "hunter2" not in lane_text("YouTube")                # shown on System, and in every run's log
    assert "own" not in lane_text("SoundCloud")


@pytest.mark.parametrize("text", ["--proxy http://me:hunter2@proxy", '["hunter2"]', '{"proxy": hunter2}'])
def test_options_that_arent_json_are_left_out_and_never_shown(monkeypatch, text):
    monkeypatch.setenv("SOUNDCLOUD_YTDLP_OPTS", text)
    assert settings.read_env("SOUNDCLOUD_YTDLP_OPTS") == {}
    [said] = settings.problems()
    assert said.startswith("SOUNDCLOUD_YTDLP_OPTS isn't JSON like") and "hunter2" not in said


def lane_text(name):
    return settings.effective()[name]


def test_every_usual_way_to_say_yes_and_no(monkeypatch):
    for text, on in (("0", False), ("No", False), ("disabled", False), ("n", False), ("off", False), ("FALSE", False),
                     ("1", True), ("yes", True), ("Enabled", True), ("", True), (" 0 ", False)):
        monkeypatch.setenv("LEVEL_VOLUME", text)
        assert loudness.enabled() is on and settings.problems() == []


def test_a_run_says_what_it_uses(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("SOUNDCLOUD_WORKERS", "300")
    monkeypatch.setenv("YOUTUBE_RATE", "12.5")
    assert settings.effective() == {
        "SoundCloud": "3 songs at once, 4 to 40 a minute",
        "YouTube": "3 songs at once, 6 to 60 a minute, starting at 12.5", "Spotify": "2 playlists at once",
        "Apple Music": "3 songs at once"}
    assert settings.effective("careful")["YouTube"] == "1 song at once, 4 to 20 a minute"
    links = tmp_path / "some-links.txt"
    links.write_text("https://soundcloud.com/a/sets/b", encoding="utf-8")
    coord = Coordinator(tmp_path / "out", LOG, progress=DownloadProgress(enabled=False))
    monkeypatch.setattr(coord, "_run_lane", lambda provider, links: [])
    caplog.set_level(logging.INFO)
    coord.process_all(links)
    assert caplog.text.count("SOUNDCLOUD_WORKERS=300 has to be from 1 to 16. Using 3.") == 1
    assert "SoundCloud: 3 songs at once, 4 to 40 a minute · YouTube: " in caplog.text
    assert "New songs: .m4a, volume" in caplog.text


# ── Audio quality ─────────────────────────────────────────────────────

def _after(args, flag):
    return args[args.index(flag) + 1]


def test_the_default_keeps_the_sources_aac():
    assert audio() == Audio("standard", "m4a")


def test_mp3_is_what_earlier_versions_made(monkeypatch):
    monkeypatch.setenv("AUDIO_FORMAT", "mp3")
    assert audio().ytdlp_args == ["-x", "--audio-format", "mp3", "--audio-quality", "1"]
    assert audio().spotdl_args == ["--format", "mp3", "--bitrate", "128k"]


def test_a_chosen_quality_beats_the_environment(monkeypatch):
    monkeypatch.setenv("AUDIO_QUALITY", "Small")
    assert audio().quality == "small"
    assert audio("best").quality == "best"
    assert audio("nonsense").quality == "small"
    assert audio(format="mp3").format == "mp3" and audio(format="flac").format == audio().format


@pytest.mark.parametrize("quality,ytdlp,spotdl", [("small", "5", "96k"), ("standard", "1", "128k"), ("best", "0", "0")])
def test_every_download_path_uses_the_same_quality(tmp_path, monkeypatch, quality, ytdlp, spotdl):
    monkeypatch.setenv("AUDIO_FORMAT", "mp3")      # an .m4a keeps the source's own quality
    chosen = audio(quality)
    for cls in (SoundCloudDownloader, YouTubeDownloader):
        args = cls(tmp_path, LOG, chosen).profile(lane("youtube"), None).ydl_args
        assert _after(args, "--audio-quality") == ytdlp

    # The search fallback inside the engine.
    [extract] = [p for p in YouTubeMatcher(tmp_path, audio=chosen)._params["postprocessors"]
                 if p["key"] == "FFmpegExtractAudio"]
    assert (extract["preferredcodec"], extract["preferredquality"]) == ("mp3", ytdlp)

    d = SpotifyDownloader(tmp_path, LOG)
    d.audio = chosen
    seen = {}
    monkeypatch.setattr("src.downloaders.spotify.spotdl_command", lambda: "spotdl")
    monkeypatch.setattr(d, "_download", lambda label, link, cmd, **kw: seen.update(cmd=cmd) or (0, tmp_path))
    d.download("https://open.spotify.com/playlist/x")
    assert _after(seen["cmd"], "--bitrate") == spotdl

    # Recovery of a song spotdl couldn't download uses the same search fallback.
    lane_downloader = Coordinator(tmp_path, LOG, quality=quality, progress=DownloadProgress(enabled=False)
                                  )._spotify_lane().downloader
    [extract] = [p for p in lane_downloader.matcher._params["postprocessors"] if p["key"] == "FFmpegExtractAudio"]
    assert (extract["preferredcodec"], extract["preferredquality"]) == ("mp3", ytdlp)


def test_spotdl_copies_the_aac_whatever_the_quality():
    for quality in QUALITIES:      # any bitrate here would make spotdl encode it again
        assert Audio(quality, "m4a").spotdl_args == ["--format", "m4a", "--bitrate", "disable"]


def test_the_coordinator_hands_its_quality_to_spotify(tmp_path):
    coord = Coordinator(tmp_path, LOG, quality="best", progress=DownloadProgress(enabled=False))
    assert coord._spotify_lane().downloader.audio == Audio("best")


def test_the_cli_flag(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py"])
    assert main.parse_args().quality is None      # AUDIO_QUALITY decides
    monkeypatch.setattr(sys, "argv", ["main.py", "--quality", "small"])
    assert main.parse_args().quality in QUALITIES


def test_the_command_lines_paths_and_choices(monkeypatch):
    def parsed(*args):
        monkeypatch.setattr(sys, "argv", ["main.py", *args])
        return main.parse_args()

    a = parsed()
    assert (a.input, a.output, a.speed, a.providers, a.max_workers) == (
        None, None, "balanced", ["all"], None)      # .env decides: tests/test_main.py
    a = parsed("mine.txt", "music", "-s", "careful", "--providers", "youtube", "spotify", "--max-workers", "2")
    assert (a.input, a.output, a.speed, a.providers, a.max_workers) == (
        Path("mine.txt"), Path("music"), "careful", ["youtube", "spotify"], 2)
    a = parsed("mine.txt", "music", "-i", "other.txt", "-o", "elsewhere", "--parallel")
    assert (a.input, a.output) == (Path("other.txt"), Path("elsewhere"))
    for wrong in (["--speed", "warp"], ["--providers", "napster"], ["--quality", "huge"]):
        with pytest.raises(SystemExit):
            parsed(*wrong)


def test_every_provider_is_in_every_list(tmp_path):
    # A provider missing from one of these fails quietly: a lane that never
    # starts, a record load() refuses, advice with no name.
    limiter = AdaptiveRateLimiter("x", rate=1, min_rate=1, max_rate=1)
    profiles = {p: cls(tmp_path, LOG).profile(lane(p), limiter) for p, cls in ENGINE_DOWNLOADERS.items()}
    assert set(profiles) == set(ENGINE_PROVIDERS)
    assert all(profile.provider == p and profile.label == PROVIDER_LABELS[p] for p, profile in profiles.items())
    assert set(settings._BALANCED) == set(settings._CAREFUL) == set(PROVIDERS) == {*ENGINE_PROVIDERS, "spotify"}
    assert set(read_links(tmp_path / "none.txt", LOG)) == set(PROVIDERS)


def test_a_careful_run_keeps_its_slow_rate_to_itself(tmp_path):
    def limiter(speed):
        coord = Coordinator(tmp_path, LOG, speed=speed, progress=DownloadProgress(enabled=False))
        return coord._limiter("soundcloud")

    careful = limiter("careful")
    for _ in range(10):
        careful.on_success()
    assert careful.rate == 9
    assert limiter("balanced").rate == 20
    assert limiter("careful").rate == pytest.approx(8.1)
