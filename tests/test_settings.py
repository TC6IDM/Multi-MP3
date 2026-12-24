import logging
import sys
from pathlib import Path

import pytest

import main
from src import loudness, settings, tidy
from src.coordinator import ENGINE_DOWNLOADERS, Coordinator
from src.downloaders.soundcloud import SoundCloudDownloader
from src.downloaders.spotify import SpotifyDownloader
from src.downloaders.youtube import YouTubeDownloader, YouTubeMatcher
from src.links import read_links
from src.models import ENGINE_PROVIDERS, PROVIDER_LABELS, PROVIDERS
from src.ratelimit import AdaptiveRateLimiter
from src.settings import QUALITIES, Audio, audio, lane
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
    monkeypatch.setenv("SOUNDCLOUD_RATE", "500")
    assert lane("soundcloud", "balanced").rate == 40


def test_a_setting_that_isnt_a_number_is_the_default(monkeypatch):
    usual = lane("youtube")
    for name in ("WORKERS", "RATE", "MIN_RATE", "MAX_RATE"):
        monkeypatch.setenv(f"YOUTUBE_{name}", "lots")
    monkeypatch.setenv("SPOTIFY_THREADS", "0")
    monkeypatch.setenv("LEVEL_TARGET_LUFS", "loud")
    monkeypatch.setenv("LEVEL_WORKERS", "all")
    assert lane("youtube") == usual and settings.env_rate_override("youtube") is None
    assert lane("spotify").threads == 6
    assert loudness.target_lufs() == loudness.DEFAULT_TARGET_LUFS and tidy._default_workers() >= 1
    for text, tries in (("many", 3), ("", 3), ("0", 1), ("-2", 1), (" 5 ", 5)):
        monkeypatch.setenv("YOUTUBE_MAX_ATTEMPTS", text)
        assert settings.env_int("YOUTUBE_MAX_ATTEMPTS", 3) == tries
    monkeypatch.setenv("YOUTUBE_RATE", "-5")
    assert lane("youtube").rate == usual.min_rate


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


def test_a_typo_in_the_environment_falls_back_and_says_so(monkeypatch, caplog):
    monkeypatch.setenv("AUDIO_QUALITY", "huge")
    monkeypatch.setenv("AUDIO_FORMAT", "opus")      # Apple Music can't play it
    assert audio(logger=LOG) == Audio("standard", "m4a")
    assert "AUDIO_QUALITY=huge" in caplog.text and "AUDIO_FORMAT=opus" in caplog.text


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
        Path("links.txt"), Path("downloads"), "balanced", ["all"], None)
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
