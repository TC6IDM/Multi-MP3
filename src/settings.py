"""Speed and quality presets, and the environment overrides that tune them.

Every provider runs in its own lane, concurrently with the others, with its own
worker count and (for the yt-dlp engine) its own rate limit. The old single
"parallel" switch couldn't express that: turning it off to keep SoundCloud
under its rate limit also slowed Spotify and YouTube to one track at a time.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, replace
from typing import Any

from src.models import PROVIDER_LABELS

SPEEDS = ("careful", "balanced", "fast")
DEFAULT_SPEED = "balanced"


@dataclass(frozen=True)
class Lane:
    workers: int        # tracks (engine) or playlists (Spotify) in flight at once
    rate: float         # starting tracks/minute — the limiter adapts from here
    min_rate: float
    max_rate: float
    threads: int = 0    # spotdl --threads (Spotify only)


# The SoundCloud numbers come from yt-dlp's own estimate of its limit (~600 API
# requests per 10 minutes) and a track costing ~2–3 of those, so ~20–30 tracks
# a minute is the real ceiling. The limiter finds the actual edge and remembers
# it, so these only matter for the very first run.
_BALANCED = {
    "soundcloud": Lane(workers=3, rate=20, min_rate=4, max_rate=40),
    "youtube": Lane(workers=3, rate=30, min_rate=6, max_rate=60),
    "spotify": Lane(workers=2, rate=0, min_rate=0, max_rate=0, threads=6),
    # No rate of its own: its songs come from YouTube, at YouTube's pace.
    "applemusic": Lane(workers=3, rate=0, min_rate=0, max_rate=0),
}
_CAREFUL = {
    "soundcloud": Lane(workers=1, rate=8, min_rate=2, max_rate=12),
    "youtube": Lane(workers=1, rate=15, min_rate=4, max_rate=20),
    "spotify": Lane(workers=1, rate=0, min_rate=0, max_rate=0, threads=3),
    "applemusic": Lane(workers=1, rate=0, min_rate=0, max_rate=0),
}


# ── Audio quality ────────────────────────────────────────────────────
#
# preset → (yt-dlp --audio-quality, spotdl --bitrate). The one place both are
# written: the recovery search had its own copy of yt-dlp's, and spotdl's was
# never set at all. "standard" is what every version before the presets
# produced: LAME V1 (~225 kbps) from yt-dlp, spotdl's own default of 128 kbps.
# A SoundCloud track that arrives as an MP3 is kept as it is in every preset.
_QUALITY = {
    "small": ("5", "96k"),        # V5 is ~130 kbps
    "standard": ("1", "128k"),
    "best": ("0", "0"),           # V0 (~245 kbps) from both
}
QUALITIES = tuple(_QUALITY)
DEFAULT_QUALITY = "standard"
# "m4a" keeps the AAC that YouTube and SoundCloud serve, so nothing is encoded
# a second time and files are about a third smaller. The default since it can be
# levelled too (#219); it plays from CopyTrans in Apple Music (#16).
FORMATS = ("mp3", "m4a")
DEFAULT_FORMAT = "m4a"


@dataclass(frozen=True)
class Audio:
    """The format and quality a run's files come out in."""

    quality: str = DEFAULT_QUALITY
    format: str = DEFAULT_FORMAT

    @property
    def suffix(self) -> str:
        return f".{self.format}"

    @property
    def mb_a_minute(self) -> float:
        """About how big a song gets. An .m4a is as big as its source: 128 kbps on YouTube, 160 on SoundCloud."""
        return 1.0 if self.format == "m4a" else {"small": 1.0, "standard": 1.7, "best": 1.8}[self.quality]

    @property
    def ytdlp_args(self) -> list[str]:
        quality = ["--audio-quality", _QUALITY[self.quality][0]]
        if self.format == "m4a":
            # AAC as the source has it: yt-dlp only copies it into the .m4a, and
            # the quality plays no part. A source with no AAC is encoded to it
            # (never kept as Opus, which Apple Music can't play), except an
            # MP3-only SoundCloud track: that stays the MP3 it is.
            return ["-f", "ba[acodec^=mp4a]/ba/b", "-x", "--audio-format", "mp3>mp3/m4a", *quality]
        return ["-x", "--audio-format", self.format, *quality]

    @property
    def spotdl_args(self) -> list[str]:
        if self.format == "m4a":
            # "disable" is what makes spotdl copy the AAC across: with any
            # bitrate set, its ffmpeg encodes it again.
            return ["--format", "m4a", "--bitrate", "disable"]
        return ["--format", self.format, "--bitrate", _QUALITY[self.quality][1]]


# ── The environment ──────────────────────────────────────────────────
#
# Every value is read through read_env, which knows what each may be. A wrong one
# means the default, and problems() says so once, at the start of a run and on
# the System tab. A typo used to be ignored in silence, or to show an hour into a
# run: LEVEL_TARGET_LUFS=nan failed every song, SOUNDCLOUD_WORKERS=30 got the
# whole address blocked (#132).

DEFAULT_TARGET_LUFS = -14.0                   # what Spotify and YouTube aim for


@dataclass(frozen=True)
class _Number:
    default: float
    low: float
    high: float
    whole: bool = True


_NUMBERS = {
    "LEVEL_TARGET_LUFS": _Number(DEFAULT_TARGET_LUFS, -30, -5, whole=False),
    "LEVEL_WORKERS": _Number(max(1, min(4, (os.cpu_count() or 2) // 2)), 1, 16),
    "SOUNDCLOUD_CLIENT_ID_TIMEOUT": _Number(90, 1, 600),
}
for _name, _lane in _BALANCED.items():
    _p = _name.upper()
    _NUMBERS[f"{_p}_WORKERS"] = _Number(_lane.workers, 1, 16)
    if _lane.threads:
        _NUMBERS[f"{_p}_THREADS"] = _Number(_lane.threads, 1, 16)
    if _lane.rate:                              # tracks a minute
        _NUMBERS[f"{_p}_RATE"] = _Number(_lane.rate, 0.1, 120, whole=False)
        _NUMBERS[f"{_p}_MIN_RATE"] = _Number(_lane.min_rate, 0.1, 120, whole=False)
        _NUMBERS[f"{_p}_MAX_RATE"] = _Number(_lane.max_rate, 0.1, 120, whole=False)
        _NUMBERS[f"{_p}_MAX_ATTEMPTS"] = _Number(3, 1, 10)
_CHOICES = {"AUDIO_QUALITY": (QUALITIES, DEFAULT_QUALITY), "AUDIO_FORMAT": (FORMATS, DEFAULT_FORMAT)}
_SWITCHES = {"LEVEL_VOLUME": True, "LYRICS": True, "YOUTUBE_SPONSORBLOCK": True, "UPDATE_CHECK": True,
             "AUTO_UPDATE": True}
# yt-dlp's own options, as JSON. The way out when a site changes and the fix is a
# setting of yt-dlp's, not ours (#54). These would break how the engine works:
_OPTIONS = ("YOUTUBE_YTDLP_OPTS", "SOUNDCLOUD_YTDLP_OPTS")
_OURS = {"outtmpl", "paths", "logger", "progress_hooks", "postprocessors", "postprocessor_hooks", "noprogress",
         "ignoreerrors", "extract_flat", "overwrites", "outtmpl_na_placeholder", "skip_download", "simulate",
         "download_archive", "cookiefile", "cachedir"}
_ON = ("1", "true", "yes", "y", "on", "enable", "enabled")
_OFF = ("0", "false", "no", "n", "off", "disable", "disabled")


def _read(name: str) -> tuple[Any, str]:
    """(the value to use, what is wrong with the one that is set)."""
    raw = os.getenv(name, "").strip()
    if name in _OPTIONS:
        try:
            options = json.loads(raw or "{}")
        except ValueError:
            options = None
        if not isinstance(options, dict):
            return {}, "isn't JSON like {\"socket_timeout\": 60}, so it is left out"
        ours = sorted(_OURS & options.keys())
        return ({k: v for k, v in options.items() if k not in _OURS},
                f"can't change {', '.join(ours)}: the app needs its own" if ours else "")
    if name in _CHOICES:
        choices, default = _CHOICES[name]
        return (raw.lower(), "") if raw.lower() in choices else (
            default, f"isn't one of {', '.join(choices)}" if raw else "")
    if name in _SWITCHES:
        if raw.lower() in _ON + _OFF:
            return raw.lower() in _ON, ""
        return _SWITCHES[name], "isn't 1 (on) or 0 (off)" if raw else ""
    number = _NUMBERS[name]
    usual = int(number.default) if number.whole else number.default
    if not raw:
        return usual, ""
    try:
        value = float(raw)
    except ValueError:
        return usual, "isn't a number"
    if not math.isfinite(value) or not number.low <= value <= number.high:
        return usual, f"has to be from {number.low:g} to {number.high:g}"
    if number.whole and value != int(value):
        return usual, "has to be a whole number"
    return (int(value) if number.whole else value), ""


def known() -> tuple[str, ...]:
    """Every variable read_env knows."""
    return (*_NUMBERS, *_CHOICES, *_SWITCHES, *_OPTIONS)


def read_env(name: str) -> Any:
    """A setting's value: what .env says if that makes sense, else the default."""
    return _read(name)[0]


def _rates(provider: str) -> tuple[float, float]:
    """(slowest, fastest) tracks a minute. The usual ones if they were set the wrong way round."""
    low, high = (read_env(f"{provider.upper()}_{end}_RATE") for end in ("MIN", "MAX"))
    base = _BALANCED[provider]
    return (low, high) if low <= high else (base.min_rate, base.max_rate)


def problems() -> list[str]:
    """What is wrong with the settings in the environment, a sentence for each."""
    # Never the value of these: a proxy's address can have a password in it
    found = [f"{name} {wrong}." for name in _OPTIONS if (wrong := _read(name)[1])]
    for name in (*_NUMBERS, *_CHOICES, *_SWITCHES):
        value, wrong = _read(name)
        if wrong:
            shown = "on" if value is True else f"{value:g}" if isinstance(value, float) else value
            found.append(f"{name}={os.getenv(name, '').strip()} {wrong}. Using {shown}.")
    for provider, base in _BALANCED.items():
        p = provider.upper()
        if base.rate and read_env(f"{p}_MIN_RATE") > read_env(f"{p}_MAX_RATE"):
            found.append(f"{p}_MIN_RATE is higher than {p}_MAX_RATE. Using {base.min_rate:g} and {base.max_rate:g}.")
    return found


def effective(speed: str = DEFAULT_SPEED, max_workers: int | None = None) -> dict[str, str]:
    """What a run uses, in words, for its log and the System tab."""
    said = {}
    for provider in ("soundcloud", "youtube", "spotify", "applemusic"):
        cfg = lane(provider, speed, max_workers)
        what = "playlist" if provider == "spotify" else "song"
        text = f"{cfg.workers} {what}{'' if cfg.workers == 1 else 's'} at once"
        if cfg.max_rate:
            text += f", {cfg.min_rate:g} to {cfg.max_rate:g} a minute"
            if env_rate_override(provider) is not None and speed != "careful":
                text += f", starting at {cfg.rate:g}"
        options = f"{provider.upper()}_YTDLP_OPTS"
        own = read_env(options) if options in _OPTIONS else {}
        if own:
            text += f", with your own {', '.join(sorted(own))}"
        said[PROVIDER_LABELS[provider]] = text
    return said


def audio(quality: str | None = None, format: str | None = None) -> Audio:
    """The run's audio settings: what was asked for (CLI flag, web job), else
    AUDIO_QUALITY and AUDIO_FORMAT, else standard and m4a."""
    return Audio(quality=quality if quality in QUALITIES else read_env("AUDIO_QUALITY"),
                 format=format if format in FORMATS else read_env("AUDIO_FORMAT"))


def env_rate_override(provider: str) -> float | None:
    """The explicitly configured starting rate, if any (beats the learned one)."""
    name = f"{provider.upper()}_RATE"
    value, wrong = _read(name)
    return float(value) if os.getenv(name, "").strip() and not wrong else None


def lane(provider: str, speed: str = DEFAULT_SPEED, max_workers: int | None = None) -> Lane:
    """Resolve one provider's lane for a speed preset.

    Environment overrides (SOUNDCLOUD_WORKERS, SOUNDCLOUD_RATE, …) tune the
    balanced preset, and fast is derived from it. Careful ignores them — it is
    the fallback for when the tuned settings are getting you rate-limited.
    """
    speed = speed if speed in SPEEDS else DEFAULT_SPEED
    if speed == "careful":
        result = _CAREFUL[provider]
    else:
        p = provider.upper()
        base = _BALANCED[provider]
        result = replace(base, workers=read_env(f"{p}_WORKERS"))
        if base.threads:
            result = replace(result, threads=read_env(f"{p}_THREADS"))
        if base.rate:
            low, high = _rates(provider)
            result = replace(result, rate=read_env(f"{p}_RATE"), min_rate=low, max_rate=high)
        if speed == "fast":
            result = replace(
                result,
                workers=result.workers + max(1, result.workers // 2),
                rate=result.rate * 1.5,
                max_rate=result.max_rate * 1.5,
                threads=result.threads + 2 if result.threads else 0,
            )
    if max_workers:
        result = replace(result, workers=max(1, int(max_workers)))
    if result.max_rate:
        result = replace(result, rate=min(max(result.rate, result.min_rate), result.max_rate))
    return result
