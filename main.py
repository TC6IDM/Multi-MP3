"""Multi-MP3: Download playlists from Spotify, Apple Music, YouTube, and SoundCloud."""

import argparse
import io
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from src import links
from src.coordinator import Coordinator
from src.in_use import is_in_use
from src.job_manager import job_status
from src.maintenance import cant_write
from src.models import PROVIDER_LABELS, PROVIDERS
from src.notify import ping, run_end
from src.preview import Preview, as_text
from src.settings import DEFAULT_SPEED, QUALITIES, SPEEDS
from src.state import StateStore, playlist_key
from src.tools import use_own_tools
from src.utils import clean_url, get_spotify_creds, provider_for, setup_logging


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Multi-MP3 — Download playlists from Spotify, Apple Music, YouTube, and SoundCloud"
    )
    parser.add_argument(
        "input", nargs="?", type=Path, default=None,
        help="Input file with links (default: LINKS_FILE, or links.txt)"
    )
    parser.add_argument(
        "output", nargs="?", type=Path, default=None,
        help="Output directory for downloads (default: OUTPUT_DIR, or downloads/)"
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
    # Parsed so an old script doesn't fail, and never read.
    parser.add_argument(
        "-p", "--parallel", action="store_true",
        help="Does nothing; kept so that old scripts still start"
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
    parser.add_argument(
        "--skip-if-busy", action="store_true",
        help="Do nothing if a run is already going on in the output folder, whatever "
             "started it. For a run on a schedule"
    )
    records = parser.add_mutually_exclusive_group()
    records.add_argument(
        "--dry-run", action="store_true",
        help="Say what a run would download, copy, rename and move to _removed/, and stop. "
             "Reads the playlists online, downloads nothing and changes nothing"
    )
    records.add_argument(
        "--status", action="store_true",
        help="Show what every playlist has and still needs, and stop. Asks nobody online"
    )
    records.add_argument(
        "--reset", metavar="KEY|URL", action="append",
        help="Have the next run download this playlist again, and stop. A link, or the key "
             "that --status shows. Can be given more than once"
    )
    parsed = parser.parse_args()

    # Allow -i/-o to override positional args
    if parsed.input_file_override:
        parsed.input = parsed.input_file_override
    if parsed.output_dir_override:
        parsed.output = parsed.output_dir_override

    return parsed


def show_status(output: Path) -> int:
    """Every playlist on record: what it has, and what is still to do."""
    found = sorted(StateStore(output).summaries(), key=lambda s: (s["provider"], str(s["name"]).lower()))
    if not found:
        print(f"No playlists on record in {output} yet.")
    for s in found:
        parts = [f"{s['done']}/{s['total']} done"]
        parts += [f"{s[k]} {word}" for k, word in (
            ("failed", "failed"), ("pending", "still to do"), ("unavailable", "unavailable"),
            ("ignored", "ignored")) if s[k]]
        if s["doubted"]:
            parts.append(f"{s['doubted']} may be the wrong song")
        if s["gone_at"]:
            parts.append("gone at the source")
        print(f"{PROVIDER_LABELS[s['provider']]}: {s['name'] or s['url']} — {' · '.join(parts)}  [{s['key']}]")
    return 0


def dry_run(args: argparse.Namespace) -> int:
    """What this run would do (src/preview.py)."""
    if is_in_use(args.output):
        print("A run is going on in this folder. Wait for it to finish first.", file=sys.stderr)
        return 1
    if not args.input.is_file():
        print(f"Input file not found: {args.input}", file=sys.stderr)
        return 1
    providers = PROVIDERS if "all" in args.providers else args.providers
    found = links.read_links(args.input, logging.getLogger("dry-run"))
    preview = Preview(args.output, {p: urls for p, urls in found.items() if p in providers}, args.speed, args.quality)
    if not preview.links:
        print("No links to look at.")
        return 0
    print("Reading the playlists. Nothing is downloaded or changed.", flush=True)
    try:
        preview.run()
    except KeyboardInterrupt:
        print("Stopped.")
        return 130
    plans = preview.plans()
    if plans:
        print(as_text(plans, PROVIDER_LABELS))
    if preview.error:
        print(f"The preview stopped: {preview.error}", file=sys.stderr)
    return 1 if preview.error or any(p.state == "unread" for p in plans) else 0


def reset_playlists(output: Path, wanted: list[str]) -> int:
    """Forget the progress of these playlists. Nothing changes if one isn't known."""
    if is_in_use(output):
        # It has its own copy of the records, and would write that over this
        print("A run is going on in this folder. Wait for it to finish first.", file=sys.stderr)
        return 1
    store = StateStore(output)
    known = {(s["provider"], s["key"]): s for s in store.summaries()}
    targets: dict[tuple[str, str], None] = {}       # a dict for its order: each one once
    for text in wanted:
        url = clean_url(text)
        provider = provider_for(url)
        hits = [k for k in known if (k == (provider, playlist_key(provider, url)) if url and provider
                                     else k[1] == text)]
        if not hits:
            print(f"There is no playlist on record for {text}. --status lists them.", file=sys.stderr)
            return 1
        targets.update(dict.fromkeys(hits))
    store.reset(list(targets))
    for target in targets:
        s = known[target]
        print(f"{PROVIDER_LABELS[s['provider']]}: {s['name'] or s['url']} — the next run downloads all "
              f"{s['total']} songs again. The files stay until each new one is there.")
    return 0


def main() -> None:
    args = parse_args()

    load_dotenv()
    use_own_tools()
    # Where the web page works: the daily sync went on in another folder (#269)
    default_links = Path(os.getenv("LINKS_FILE") or "links.txt")
    args.input = args.input or default_links
    args.output = args.output or Path(os.getenv("OUTPUT_DIR") or "downloads")

    if args.status or args.reset or args.dry_run:
        # Song names on a Windows pipe: see setup_logging
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, io.TextIOWrapper):
                stream.reconfigure(encoding="utf-8", errors="replace")
        sys.exit(show_status(args.output) if args.status else dry_run(args) if args.dry_run
                 else reset_playlists(args.output, args.reset))

    if problem := cant_write(args.output):
        print(problem, file=sys.stderr)
        sys.exit(1)
    logger = setup_logging(args.output)
    if args.skip_if_busy and is_in_use(args.output):
        logger.info("⏭️ A run is already going on in this folder, so this one is skipped")
        return

    if args.input == default_links and links.create_missing(args.input):
        logger.error(f"📝 There was no {args.input.name}, so here is an empty one. "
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
