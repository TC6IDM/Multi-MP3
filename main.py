"""Multi-MP3: Download playlists from Spotify, YouTube, and SoundCloud."""

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from src import links
from src.coordinator import Coordinator
from src.job_manager import job_status
from src.models import PROVIDERS
from src.notify import ping, run_end
from src.settings import DEFAULT_SPEED, QUALITIES, SPEEDS
from src.utils import get_spotify_creds, setup_logging


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Multi-MP3 — Download playlists from Spotify, YouTube, and SoundCloud"
    )
    parser.add_argument(
        "input", nargs="?", type=Path, default=Path("links.txt"),
        help="Input file with links (default: links.txt)"
    )
    parser.add_argument(
        "output", nargs="?", type=Path, default=Path("downloads"),
        help="Output directory for downloads (default: downloads/)"
    )
    parser.add_argument(
        "-i", "--input-file", dest="input_file_override", type=Path,
        help="Override input file (alternative to positional arg)"
    )
    parser.add_argument(
        "-o", "--output-dir", dest="output_dir_override", type=Path,
        help="Override output directory (alternative to positional arg)"
    )
    parser.add_argument(
        "-s", "--speed", choices=SPEEDS, default=DEFAULT_SPEED,
        help="careful: one track at a time per provider, slow and safe. "
             "balanced (default): several workers per provider under an adaptive "
             "rate limit that backs off the moment SoundCloud/YouTube push back. "
             "fast: more workers and a higher starting rate"
    )
    parser.add_argument(
        "-q", "--quality", choices=QUALITIES, default=None,
        help="For AUDIO_FORMAT=mp3 only: an .m4a keeps the source's own quality. "
             "small: smaller files, some detail lost. standard (default, or "
             "AUDIO_QUALITY): what earlier versions made. best: the highest quality, "
             "larger files. Only new downloads change"
    )
    # Parsed so an old script doesn't fail, and never read (see Job.parallel).
    parser.add_argument(
        "-p", "--parallel", action="store_true",
        help="Kept for old scripts — same as --speed balanced"
    )
    parser.add_argument(
        "--max-workers", type=int, default=None,
        help="Override how many tracks (SoundCloud/YouTube) or playlists (Spotify) "
             "each provider works on at once"
    )
    parser.add_argument(
        "--providers",
        nargs="+", choices=[*PROVIDERS, "all"],
        default=["all"],
        help="Which providers to run (default: all)"
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="Enable rich-based progress display"
    )
    parsed = parser.parse_args()

    # Allow -i/-o to override positional args
    if parsed.input_file_override:
        parsed.input = parsed.input_file_override
    if parsed.output_dir_override:
        parsed.output = parsed.output_dir_override

    return parsed


def main() -> None:
    args = parse_args()

    load_dotenv()

    logger = setup_logging(args.output)

    if args.input == Path("links.txt") and links.create_missing(args.input):
        logger.error("📝 There was no links.txt, so here is an empty one. "
                     "Put your playlist links in it, then run this again.")
        sys.exit(1)
    if not args.input.is_file():
        logger.error(f"❌ Input file not found: {args.input}")
        sys.exit(1)

    providers = list(PROVIDERS) if "all" in args.providers else args.providers

    # Optional: spotdl reads Spotify without them. Passed through when set.
    client_id, client_secret = get_spotify_creds(logger)

    coord = Coordinator(
        args.output, logger, client_id, client_secret,
        speed=args.speed, max_workers=args.max_workers, quality=args.quality,
        use_tui=args.tui,
    )
    exit_code = coord.process_all(args.input, providers)
    # Every run pings, like the web page's (#248).
    ping(run_end(job_status(exit_code), coord.totals(), coord.advice), logger)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
