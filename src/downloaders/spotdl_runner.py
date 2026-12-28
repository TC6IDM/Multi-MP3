"""Run spotdl, pausing once to tell Multi-MP3 what the playlist contains.

This file is executed by the *spotdl* virtualenv's Python, not the app's, so it
must not import anything from `src`. It is spotdl's own console entry point
with one hook: right after spotdl has read the playlist from Spotify, the full
song list is printed as a single marker line, and the app answers on stdin
with the ones it already has. spotdl then downloads only the rest.

That gives the app an exact per-track record for Spotify playlists without
Spotify's developer API (which now refuses apps whose owner lacks Premium),
and without a second, slow `spotdl save` pass to learn the track list.

Protocol:
    stdout  @@MULTIMP3_SONGS@@ [{"url": ..., "name": ..., ...}, ...]
    stdin   {"skip": [0, 1, 4, ...], "folder": "Music (2)"}
or, when Spotify says there is no such playlist, only
    stdout  @@MULTIMP3_GONE@@

"skip" counts from 0 through the list as printed. It used to be URLs, but a song
that is in a playlist twice has one URL for both: when only one of them was on
disk, the other was skipped with it, on every run (#103).

The first song also has a "folder": the one spotdl would write to. The answer has
one only when the files are to go somewhere else (another playlist already has
that name, or an earlier run spelled it differently).

{"abort": true}, or anything else that isn't such an answer, ends the run before
the first download. It used to mean "skip nothing", and the app runs spotdl with
--overwrite force: a whole playlist was fetched again, straight over the files
that were there.
"""

import json
import os
import sys

# This file sits next to the app's soundcloud.py, youtube.py, … — and spotdl
# imports a library called `soundcloud`. Never let this folder shadow it, even
# if someone runs the script without -I.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.getcwd()) != _HERE]

# Copies: this file can't import the app. MARKER is SONGS_MARKER in spotdl_output.py,
# GONE_MARKER has its own name there, and
# FIELDS has to cover what spotify.py (tracks_from_songs, folder_for, list_name)
# and spotify_lane.py (cover_url) read from a song; one missing here reaches them
# as None, with no error. tests/test_spotdl_runner.py checks both.
MARKER = "@@MULTIMP3_SONGS@@"
GONE_MARKER = "@@MULTIMP3_GONE@@"
ABORTED = 3     # the exit code when there was no answer to go on
FIELDS = ("url", "song_id", "name", "artists", "duration", "album_name", "track_number",
          "disc_number", "list_name", "list_url", "list_position", "list_length", "cover_url", "explicit",
          "isrc", "year")


def in_folder(template: str, folder: str) -> str:
    """The --output template with its first part, the folder, replaced."""
    return folder + "/" + template.split("/", 1)[1]


def own_folder(song) -> str:
    """The folder spotdl gives this link, worked out by spotdl itself."""
    try:
        from spotdl.utils.formatter import create_file_name
        template = sys.argv[sys.argv.index("--output") + 1]
        parts = create_file_name(song, template, "mp3").parts
        return parts[0] if len(parts) > 1 else ""
    except Exception:       # another version of spotdl: the app works it out
        return ""


def read_answer(line: str) -> "dict | None":
    """The app's answer with "skip" as a set, or None when there isn't one."""
    try:
        reply = json.loads(line)
        if reply.get("abort"):
            return None
        return {**reply, "skip": set(reply["skip"])}
    except (ValueError, AttributeError, KeyError, TypeError):
        return None


def tell_when_gone() -> None:
    """Print GONE_MARKER when Spotify answers that there is no such playlist. spotdl
    says "not available or not accessible" for that and for every other odd answer."""
    try:
        from SpotipyFree.Formatter import SpotifyFormatter
        original = SpotifyFormatter.formatPlaylist
    except Exception:       # another version of spotdl: it stays an ordinary failure
        return

    def format_playlist(playlist):
        if isinstance(playlist, dict) and playlist.get("__typename") == "NotFound":
            sys.stdout.write(GONE_MARKER + "\n")
            sys.stdout.flush()
        return original(playlist)

    SpotifyFormatter.formatPlaylist = staticmethod(format_playlist)


def main() -> None:
    import spotdl.console.download as download_module
    from spotdl.console.entry_point import console_entry_point

    original = download_module.get_simple_songs
    download_songs = download_module.Downloader.download_multiple_songs
    answer = {}

    def get_simple_songs_and_ask(*args, **kwargs):
        songs = original(*args, **kwargs)
        listing = [{f: getattr(s, f, None) for f in FIELDS} for s in songs]
        if songs:
            listing[0]["folder"] = own_folder(songs[0])
        # ASCII-escaped, so the line survives whatever encoding stdout has.
        sys.stdout.write(MARKER + " " + json.dumps(listing) + "\n")
        sys.stdout.flush()
        reply = read_answer(sys.stdin.readline())
        if reply is None:
            print("Stopped before downloading anything: no list of songs to skip")
            sys.stdout.flush()
            sys.exit(ABORTED)
        answer.update(reply)
        return [s for i, s in enumerate(songs) if i not in reply["skip"]]

    def download_into_folder(self, songs):
        if answer.get("folder"):
            self.settings["output"] = in_folder(self.settings["output"], answer["folder"])
        return download_songs(self, songs)

    # Out of the environment again, before spotdl starts any other program
    own_app = [os.environ.pop(name, "") for name in ("MULTIMP3_CLIENT_ID", "MULTIMP3_CLIENT_SECRET")]
    download_module.get_simple_songs = get_simple_songs_and_ask
    download_module.Downloader.download_multiple_songs = download_into_folder
    tell_when_gone()
    # This list is spotdl's to read. The command line other programs see doesn't change.
    sys.argv = ["spotdl", *(["--client-id", own_app[0], "--client-secret", own_app[1]] if all(own_app) else []),
                *sys.argv[1:]]
    console_entry_point()


if __name__ == "__main__":
    main()
