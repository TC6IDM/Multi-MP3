import logging
import logging.handlers
import os
import re
import sys
import time
from contextlib import suppress
from pathlib import Path

# The command line's log, under downloads/: this many bytes, and this many older ones
LOG_NAME = "multi-mp3.log"
LOG_BYTES = 2_000_000
LOG_FILES = 3
# What our own web requests say they are: SoundCloud's page and API, and the
# cover art servers, answer a browser.
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def setup_logging(output_dir: Path) -> logging.Logger:
    """Setup logging to console + file."""
    output_dir.mkdir(parents=True, exist_ok=True)
    log_file = output_dir / LOG_NAME
    old = output_dir / "spotdl.log"         # its name until #139, though every provider writes in it
    if old.is_file() and not log_file.exists():
        with suppress(OSError):
            old.rename(log_file)

    # Piped or redirected on Windows, stdout falls back to cp1252, and every
    # emoji in the log ("✅", "⏳") became a logging error instead of a line.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace")

    handlers: list[logging.Handler] = [
        logging.StreamHandler(sys.stdout),
        # It only ever grew, in the folder that gets copied and backed up
        logging.handlers.RotatingFileHandler(log_file, maxBytes=LOG_BYTES, backupCount=LOG_FILES, encoding="utf-8"),
    ]
    # Not basicConfig: that does nothing once anything else has set up logging,
    # and then there was no file and no word about it.
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in handlers:
        handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(threadName)s | %(message)s"))
        root.addHandler(handler)
    logger = logging.getLogger(__name__)
    logger.info(f"🚀 Started - Logs: {log_file}")
    return logger


def write_safely(path: Path, data: bytes) -> None:
    """Write via a temp file and a rename, so a crash or a full disk never leaves half a file.

    Windows refuses the rename while something else (the web page reading the
    Library, say) has the target open, so that is retried briefly.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())    # or a power cut can leave the new name on an empty file
        for attempt in range(10):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except OSError:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


# The hosts of each provider, and the one that a phone's address becomes. The apps'
# Share buttons give the m. and music. ones, which were ignored without a word (#119).
_LINK_HOSTS = (
    (r"(?:www\.|m\.|music\.)?youtube\.com|(?:www\.)?youtu\.be", "www.youtube.com"),
    (r"(?:www\.|m\.)?soundcloud\.com", "soundcloud.com"),
    (r"(?:open\.)?spotify\.com", "open.spotify.com"),
    (r"(?:geo\.|embed\.)?music\.apple\.com", "music.apple.com"),
)


def clean_url(line: str) -> str:
    """Extract a Spotify, Apple Music, SoundCloud, or YouTube URL from a plain or markdown line."""
    # Stripped first: an indented "#", or one behind the mark an older Notepad puts
    # at the start of a file, still switches a link off (#115).
    line = line.strip().lstrip("\ufeff").strip()
    if not line or line.startswith("#"):
        return ""

    for hosts, canonical in _LINK_HOSTS:
        address = rf"https?://(?:{hosts})/[^\s\)\]]+"
        # The address of a markdown [text](address) before one in its text.
        m = re.search(rf"\(({address})\)", line) or re.search(rf"({address})", line)
        if m:
            url = m.group(1).rstrip(".,;")          # "…, and https://….": the sentence's, not the link's
            return re.sub(r"(?<=://)(?:m|music|geo|embed)\.[^/]+", canonical, url, count=1)
    return ""


def provider_for(url: str) -> str | None:
    """Which provider owns a URL, or None if it belongs to none of them.

    The single source of truth for this mapping — the web API needs the same
    answer as the CLI when it decides which links a job should even include.
    """
    if "spotify.com" in url:
        return "spotify"
    if "music.apple.com" in url:
        return "applemusic"
    if "soundcloud.com" in url:
        return "soundcloud"
    if "youtube.com" in url or "youtu.be" in url:
        return "youtube"
    return None


def get_spotify_creds(logger: logging.Logger) -> tuple[str, str]:
    """Spotify CLIENTID/CLIENTSECRET from .env or env vars — optional.

    spotdl is the primary Spotify source and reads Spotify without the
    developer API by default, so credentials are only passed through when
    present. (Spotify now refuses developer apps whose owner lacks Premium.)
    """
    client_id = os.getenv("CLIENTID", "").strip()
    client_secret = os.getenv("CLIENTSECRET", "").strip()
    if client_id and client_secret:
        logger.info("🔑 Spotify creds loaded (passed to spotdl)")
        return client_id, client_secret
    return "", ""
