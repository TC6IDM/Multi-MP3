"""Speed and quality presets, and the environment overrides that tune them.

Every provider runs in its own lane, concurrently with the others, with its own
worker count and (for the yt-dlp engine) its own rate limit. The old single
"parallel" switch couldn't express that: turning it off to keep SoundCloud
under its rate limit also slowed Spotify and YouTube to one track at a time.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, replace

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
}
_CAREFUL = {
    "soundcloud": Lane(workers=1, rate=8, min_rate=2, max_rate=12),
    "youtube": Lane(workers=1, rate=15, min_rate=4, max_rate=20),
    "spotify": Lane(workers=1, rate=0, min_rate=0, max_rate=0, threads=3),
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


def _env_choice(name: str, choices: tuple[str, ...], default: str,
                logger: logging.Logger | None) -> str:
    raw = os.getenv(name, "").strip().lower()
    if raw and raw not in choices:
        if logger is not None:
            logger.warning(f"⚠️ {name}={raw} isn't one of {', '.join(choices)}. Using {default}.")
        return default
    return raw or default


def audio(quality: str | None = None, logger: logging.Logger | None = None) -> Audio:
    """The run's audio settings: the quality asked for (CLI flag, web job),
    else AUDIO_QUALITY, else standard. The format is AUDIO_FORMAT's."""
    return Audio(
        quality=quality if quality in QUALITIES
        else _env_choice("AUDIO_QUALITY", QUALITIES, DEFAULT_QUALITY, logger),
        format=_env_choice("AUDIO_FORMAT", FORMATS, DEFAULT_FORMAT, logger),
    )


def _env_num(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default


def env_rate_override(provider: str) -> float | None:
    """The explicitly configured starting rate, if any (beats the learned one)."""
    raw = os.getenv(f"{provider.upper()}_RATE", "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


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
        result = replace(
            base,
            workers=int(_env_num(f"{p}_WORKERS", base.workers)) or base.workers,
            rate=_env_num(f"{p}_RATE", base.rate),
            min_rate=_env_num(f"{p}_MIN_RATE", base.min_rate),
            max_rate=_env_num(f"{p}_MAX_RATE", base.max_rate),
            threads=int(_env_num(f"{p}_THREADS", base.threads)) or base.threads,
        )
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


def env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, "").strip() or default))
    except ValueError:
        return default
