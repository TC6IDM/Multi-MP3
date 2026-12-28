from dataclasses import dataclass

# Every service a link can come from, and its name as people write it. Adding one
# starts here; tests/test_settings.py says which other lists it has to be in.
PROVIDER_LABELS = {"spotify": "Spotify", "applemusic": "Apple Music", "youtube": "YouTube", "soundcloud": "SoundCloud"}
PROVIDERS = tuple(PROVIDER_LABELS)
# The ones our own yt-dlp engine downloads. Spotify goes through spotdl. Apple Music
# has only the list: the engine searches YouTube for its songs.
ENGINE_PROVIDERS = ("youtube", "soundcloud", "applemusic")

# Per-playlist outcome codes, shared by the lanes and the UI.
CODE_OK = 0          # every track done (or unavailable at the source)
CODE_FAILED = 1      # nothing usable: the playlist couldn't even be resolved
CODE_PARTIAL = 2     # some tracks failed or are still to do — re-run to continue
CODE_CANCELLED = 3   # stopped by Cancel / Ctrl-C; the rest stays pending
CODE_GONE = 4        # deleted or private at the source: nothing to do, and no failure of the run

# What a song that failed says when nothing said why
NO_REASON = "It failed without giving a reason"


@dataclass
class LinkResult:
    """Outcome of one playlist link."""
    provider: str
    link: str
    playlist_name: str
    code: int
    index: int = 0
    total: int = 0
