"""Cutting the parts that aren't the song out of a music video: the skit, the credits.

SponsorBlock is a public list of what viewers marked in YouTube videos. yt-dlp
can ask it and cut (`--sponsorblock-remove`), but it lets a song fail when the
list can't be reached (#53). A song with its skit is better than none.
"""

from __future__ import annotations

import time
from typing import Any

import yt_dlp
from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

# The parts of a music video that aren't music, and nothing else
ARGS = ["--sponsorblock-remove", "music_offtopic"]
# Not asked again for this long after it didn't answer: each try can take 20 s, and there is one per song.
_PAUSE = 600.0
# More than this share of a video marked as "not the song" is a mistake, or a joke.
_MOST = 0.5

_quiet_until = 0.0


class SongOnlyPP(SponsorBlockPP):
    """yt-dlp's own, but never the reason that a song fails."""

    PP_NAME = "SponsorBlock"

    def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        global _quiet_until
        if time.monotonic() < _quiet_until:
            return [], info
        try:
            super().run(info)
        except Exception as e:
            _quiet_until = time.monotonic() + _PAUSE
            self.to_screen(f"No answer, so songs are kept whole for now: {e}")
            return [], info
        parts = info.get("sponsorblock_chapters") or []
        marked = sum(p["end_time"] - p["start_time"] for p in parts)
        if parts and marked > _MOST * (info.get("duration") or 0):
            info["sponsorblock_chapters"] = []
        return [], info


def open_ydl(params: dict[str, Any]) -> yt_dlp.YoutubeDL:
    """A YoutubeDL with these options, and the forgiving SponsorBlock where they ask for one."""
    steps = params.get("postprocessors") or []
    ydl = yt_dlp.YoutubeDL({**params, "postprocessors": [s for s in steps if s["key"] != "SponsorBlock"]})
    for step in steps:
        if step["key"] == "SponsorBlock":
            ydl.add_post_processor(SongOnlyPP(ydl, step["categories"]), when="after_filter")
    return ydl
