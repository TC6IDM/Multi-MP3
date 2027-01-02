"""What a finished track is called on the iPhone: "(0001) Title.m4a", and clean tags.

The files are copied to an iPhone with CopyTrans and played in Apple Music,
where two names matter:
  - the title (TIT2), shown while a song plays — just the song's name: no
    uploader in front, no "(Official Video)" or "[FREE DL]";
  - the sort title (TSOT), which Apple Music sorts by — "(0001) Title", so a
    playlist sorted by title plays in playlist order.
Before this app the owner named files "(0001) Song Name.mp3" by hand, and the
number ended up in the visible title as well. The file name keeps that scheme;
the number now lives in the sort title, so what's shown stays clean.

plan_for gives both for a track. src/tidy.py renames the files to match, and
src/finisher.py writes the tags.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from src.songfile import fit_name, read_tag, song_suffix
from src.state import PlaylistState

WIDTH = 4

# ── Clean titles ────────────────────────────────────────────────────────

# Bracketed bits that are about the upload rather than the song. Remix, edit,
# VIP, "feat.", "prod." and the like are part of the song and stay.
_JUNK_WORDS = (
    r"free\s*(?:dl|d/l|download)\b[^)\]}]*",
    r"(?:official\s+)?(?:hd\s+|hq\s+|4k\s+)?(?:music\s+|lyrics?\s+)?(?:video|audio|visuali[sz]er)"
    r"(?:\s+(?:clip|version))?",
    r"official", r"lyrics?", r"with\s+lyrics", r"hd", r"hq", r"4k", r"explicit",
    r"out\s+now\b[^)\]}]*", r"premiere", r"exclusive",
    r"clip\s+officiel", r"video\s+oficial", r"videoclip(?:\s+oficial)?",
)
_JUNK_BRACKET = re.compile(r"\s*[(\[{]\s*(?:" + "|".join(_JUNK_WORDS) + r")\s*[)\]}]", re.I)
_JUNK_PREFIX = re.compile(r"^\s*(?:premiere|exclusive|free\s*(?:dl|download)|out\s+now)\s*[:|\-–—]\s*", re.I)
# "| Free Download", "*FREE DL*", "- OUT NOW on …" at the end. "Out now" needs
# the separator: "Get Out Now" is a song.
_JUNK_SUFFIX = re.compile(r"(?:\s*[|*\-–—]+\s*\*?\s*(?:free\s*(?:dl|download)|out\s+now)|"
                          r"\s+\*?free\s*(?:dl|download))\b.*$", re.I)
# What a bracket after that says about the song: "Song - Free Download (feat. X)"
_CREDIT = re.compile(r"\b(?:feat|ft|featuring|prod|remix|edit|mix|version|vip|flip|bootleg|rework|cover|live)\b", re.I)
# "Song (Official Video) | Channel"
_CHANNEL_AFTER = re.compile(_JUNK_BRACKET.pattern + r"(?P<tail>(?:\s*\|[^|()\[\]{}]+)+)$", re.I)
# "'Til I Die'": the first one is an apostrophe, not a quotation mark
_ELIDED = re.compile(r"'(?:til|till|cause|cuz|round|bout|em|n|tis|twas|neath|nuff)\b", re.I)
# SoundCloud uploads often keep the producer's file name: "BE YOUR GIRL DUB.wav".
_FILE_EXTENSION = re.compile(r"\.(?:wav|mp3|flac|aiff?|m4a|aac|ogg)\s*$", re.I)
SEPARATOR = re.compile(r"\s+[-–—]\s+")
_BRACKETED = re.compile(r"[(\[{][^)\]}]*[)\]}]")
# "Song - Extended Mix" / "Live Set - 2026": what follows the dash is a version
# or a date, not the song — so the part before it isn't an artist.
_VERSION_WORDS = {
    "extended", "radio", "club", "original", "vip", "dub", "instrumental", "acapella", "acoustic",
    "live", "demo", "remaster", "remastered", "bootleg", "flip", "rework", "edit", "mix", "remix",
    "version", "cover", "sped", "up", "slowed", "reverb", "intro", "outro", "clean", "mashup",
    "short", "long", "full", "unreleased", "pt", "part", "set", "and", "&", "+",
}
# "Song - Someone Remix": a remix credit after the dash, so again no artist
# before it. ("Dub" isn't one: in garage "RIKO DUB" is the track's name.)
_CREDIT_ENDINGS = {"remix", "edit", "mix", "bootleg", "flip", "vip", "rework", "version", "cover"}
# "A x B - Song", "A & B - Song", "A ft. B - Song": the left side lists artists.
_ARTIST_JOINERS = re.compile(r"\s(?:x|&|vs\.?|ft\.?|feat\.?|and)\s|,\s", re.I)


def _composed(text: str) -> str:
    """One spelling for each letter. A title typed on a Mac or an iPhone can have
    "é" as an "e" and an accent after it: it looks the same, but Apple Music and
    Explorer take it for another name (#126)."""
    return unicodedata.normalize("NFC", text)


def _tidy_spaces(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 2 and text[0] == text[-1] == "*":
        text = text[1:-1]
    # A star in front stays when it is part of the name: *NSYNC
    return re.sub(r"^(?:[ \-–—|]|\*(?= ))+|[ \-–—|*]+$", "", text)


def _unquoted(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'“”" and not _ELIDED.match(text):
        return text[1:-1].strip()
    return text


def _words(text: str) -> list[str]:
    return re.findall(r"[\w&+]+", _BRACKETED.sub(" ", text).lower())


def _is_version(text: str) -> bool:
    words = _words(text)
    return bool(words) and all(w in _VERSION_WORDS or w.isdigit() for w in words)


def _same_name(a: str, b: str) -> bool:
    norm = lambda s: re.sub(r"[^0-9a-z]+", "", s.lower())   # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


def _names_artist(left: str, right: str, uploader: str) -> bool:
    """Is "left - right" an "Artist - Song" title?"""
    if _is_version(right):
        return False
    if _same_name(left, uploader) or _ARTIST_JOINERS.search(f" {left} "):
        return True
    words = _words(right)
    return not (words and words[-1] in _CREDIT_ENDINGS)


def _less_chatter(title: str) -> str:
    text = _CHANNEL_AFTER.sub(lambda m: m[0] if _is_version(m["tail"]) else "", _FILE_EXTENSION.sub("", title))
    text = _JUNK_PREFIX.sub("", _JUNK_BRACKET.sub("", text))
    rest = _JUNK_SUFFIX.sub(lambda m: "".join(f" {b}" for b in _BRACKETED.findall(m[0]) if _CREDIT.search(b)), text)
    return _unquoted(_tidy_spaces(rest) or _tidy_spaces(text))


def without_chatter(title: str) -> str:
    """The title without what it says about the upload, an "Artist - " still in front.

    Until there is nothing left to take away: one round made "Song.wav" of "Song.wav.wav",
    and left a quotation mark on each side of ""Song"" (#311)."""
    text = _tidy_spaces(title)
    while (less := _less_chatter(text)) != text and less:
        text = less
    return text


def clean_title(title: str, uploader: str = "") -> tuple[str, str | None]:
    """(song name, artist) from an upload's title.

    The artist comes from an "Artist - Song" title, and is None when the title
    doesn't name one (the uploader is then the best guess, and is left alone).
    """
    raw = _tidy_spaces(_composed(title or ""))
    text = without_chatter(raw)
    artist: str | None = None
    parts = SEPARATOR.split(text, maxsplit=1)
    if len(parts) == 2 and _same_name(parts[1], uploader) and not _same_name(parts[0], uploader):
        # "Song ft. B - Artist", on the artist's own page. Anywhere else it reads
        # like "A ft. B - Song", which is far more common.
        artist, text = _tidy_spaces(parts[1]), without_chatter(parts[0])
    elif len(parts) == 2 and parts[0] and parts[1] and _names_artist(parts[0], parts[1], uploader):
        artist, text = _tidy_spaces(parts[0]), without_chatter(parts[1])
    # A title that is only a dash is still a title: it was tidied away to nothing, so
    # that song had none in its tags and kept the name yt-dlp gave its file (#303).
    return (text or raw or _composed(title or "").strip()), artist


def uploader_name(name: str) -> str:
    """YouTube's auto-generated "Artist - Topic" channels are just the artist."""
    return re.sub(r"\s+-\s+Topic$", "", _composed(name or "")).strip()


# ── Names and tags ──────────────────────────────────────────────────────

def plain_text(text: str) -> str:
    # Accents dropped: a title's "é" and a filename's "e" + combining accent
    # (or a plain "e" from an older sanitiser) are the same letter.
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def plain_name(text: str) -> str:
    return re.sub(r"[\W_]+", "", plain_text(text))


# Linux takes 255 bytes for a name, and a Japanese letter is three of them. This
# leaves room for the number, the ending and what a temporary file adds.
_NAME_BYTES = 200


def safe_filename(text: str, limit: int = 120) -> str:
    """Text usable as a Windows file name (and on a phone, and in a zip)."""
    text = _composed(text).replace('"', "'")
    text = re.sub(r"[:/\\|]", "-", text)
    # Cc and Cf: control characters, and invisible ones like the mark that makes
    # the rest of a name read from right to left.
    text = "".join(c for c in text if c not in "<>?*" and (c.isspace() or unicodedata.category(c) not in ("Cc", "Cf")))
    text = re.sub(r"\s+", " ", text).strip()
    text = text[:limit].encode("utf-8", "surrogatepass")[:_NAME_BYTES].decode("utf-8", "ignore")
    return text.rstrip(" .")


_DEVICES = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])\s*(?:\..*)?", re.I)


def not_a_device(name: str) -> str:
    """Windows takes "Con.mp3" for the console. "(0001) Con.mp3" is an ordinary name."""
    return f"_{name}" if _DEVICES.fullmatch(name) else name


def sort_title(number: int, title: str) -> str:
    return f"({number:0{WIDTH}d}) {title}"


def file_name(number: int, title: str, suffix: str = ".mp3") -> str:
    return f"({number:0{WIDTH}d}) {safe_filename(title) or 'Track'}{suffix}"


@dataclass
class Plan:
    """The name and tags one track's file should have."""
    name: str | None                  # file name, or None to keep the one it has
    tags: dict[str, str] = field(default_factory=dict)   # ID3 frame → text (songfile.py maps it to .m4a)

    @property
    def sig(self) -> str:
        """Changes whenever the plan does — the record keeps the last one
        applied, so an unchanged track costs nothing on the next run."""
        blob = json.dumps([self.name, sorted(self.tags.items())], ensure_ascii=False)
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def known(text: str) -> str:
    """The text, or "" if it was mangled on the way in (U+FFFD): a title the
    record got wrong must never be written into the file."""
    return "" if "\ufffd" in (text or "") else (text or "")


# These say what a song is called and whose it is. The others have uploads, named by whoever put them there.
NAMES_ITS_SONGS = ("spotify", "applemusic")


def song_for(provider: str, t: dict[str, Any]) -> tuple[str, str | None]:
    """(title, artist-or-None) for a record's track: what somebody typed on its row
    (`my_title`, `my_artist`, #295), or else what the source says."""
    title, artist = source_song(provider, t)
    return str(t.get("my_title") or "") or title, str(t.get("my_artist") or "") or artist


def source_song(provider: str, t: dict[str, Any]) -> tuple[str, str | None]:
    """The same, whatever anybody typed."""
    if provider in NAMES_ITS_SONGS:
        # The title is right as it is, and the artists are the record's.
        return str(t.get("title") or ""), None
    if t.get("track_title"):
        # YouTube Music uploads say exactly which song they are.
        return str(t["track_title"]), t.get("track_artist") or None
    artists = t.get("artists") or []
    uploader = str(artists[0]) if artists else ""
    title, artist = clean_title(str(t.get("title") or ""), uploader_name(uploader))
    if artist is None:
        # The artist a label filled in on SoundCloud, or the artist behind an
        # auto-generated "Artist - Topic" YouTube channel.
        artist = t.get("track_artist") or (uploader_name(uploader) if uploader_name(uploader) != uploader
                                           else None)
    return title, artist


def title_counts(st: PlaylistState) -> Counter[str]:
    """How many of a record's songs have each title. Only Spotify's names need it."""
    if st.provider != "spotify":
        return Counter()
    return Counter(plain_name(song_for(st.provider, t)[0]) for t in st.ordered())


def plan_for(st: PlaylistState, t: dict[str, Any], fallback_title: str = "",
             suffix: str | None = None, titles: Counter[str] | None = None) -> Plan:
    """The name and tags for a track. The name keeps the format of the file the
    record has; `suffix` says it for a file that isn't on record yet, which
    after a reset can differ from the old copy the record still points at.
    `titles` is title_counts(st), for a caller with many tracks: counting again
    for each took 8 seconds for an artist page of 1,000 songs (#135)."""
    provider = st.provider
    suffix = song_suffix(f"x{suffix}" if suffix else t.get("file"))
    # Spotify albums are numbered by track number; artist pages and single
    # tracks have no number at all (file_index None): their order means
    # nothing, so they are named after the song alone (see below).
    number = t.get("file_index") if provider == "spotify" else t.get("index")
    track_number = number
    # Combined with others (src/combining.py), and not one that is in there from another playlist
    together = st.combined if t.get("place") else {}
    if together:
        number = t["place"]
    title, artist = song_for(provider, t)
    title = _composed(known(title) or known(fallback_title))
    artist = _composed(known(artist or "")) or None
    tags: dict[str, str] = {}
    if title:
        tags["TIT2"] = title
    if provider == "applemusic" or (provider == "spotify" and t.get("match")):
        # spotdl tags its own files. These our YouTube search found, and they have the
        # tags of that upload: "Mr. Brightside" came out as by "Lost Panda", who posted it.
        artist = _composed(known(", ".join(a for a in (t.get("artists") or []) if a))) or None
        if provider == "spotify" and "/album/" in str(st.data.get("url") or "") and st.data.get("name"):
            tags["TALB"] = _composed(str(st.data["name"]))
            if track_number:
                tags["TRCK"] = str(track_number)
    if t.get("my_artist") is not None:      # "" is one that was taken back: the file still has it
        artist = _composed(known(str(t["my_artist"]))) or artist or _composed(
            known(", ".join(str(a) for a in t.get("artists") or [] if a))) or None
    if artist:
        tags["TPE1"] = artist
    if provider != "spotify":
        # The playlist is the album (one album per playlist in Apple Music,
        # with a single album artist so it doesn't split by uploader).
        its = together or st.data
        album = _composed(str(its.get("name") or ""))
        if album:
            tags["TALB"] = album
        if its.get("album_artist"):
            tags["TPE2"] = _composed(str(its["album_artist"]))
        if number:
            tags["TRCK"] = str(number)
    name = None
    if "place" in t and not number:
        tags["TSOT"] = ""           # an artist page has no numbers: that was its place in a combination
    if number and title:
        tags["TSOT"] = sort_title(int(number), title)
        name = file_name(int(number), title, "")
    elif provider == "spotify" and title:
        # They used to keep spotdl's "Song - Artist.mp3". "Song.mp3" now, like
        # every other file, unless another song in the record has the same
        # title (an artist page's two "Intro"s): those keep the artist, or
        # tidying would rename them over each other on every run.
        same = (title_counts(st) if titles is None else titles)[plain_name(title)]
        artists = ", ".join(a for a in (t.get("artists") or []) if a)
        label = f"{title} - {artists}" if same > 1 and artists else title
        name = not_a_device(safe_filename(label)) or "Track"
    return Plan(f"{fit_name(name, st.root / (together.get('folder') or st.folder))}{suffix}" if name else None, tags)


def plan_for_file(st: PlaylistState, t: dict[str, Any], titles: Counter[str] | None = None) -> Plan:
    """The plan for a track whose file is already there: a title the record got
    mangled is read back from the file itself.

    Whatever asks "is this file up to date?" and whatever brings it up to date
    must both use this. Only the Finisher looked in the file at first, so the
    plan it recorded never matched the one `needs` and tidy worked out: such a
    track was finished again on every run, and its file never got its name.
    """
    title = song_for(st.provider, t)[0]
    if known(title):
        return plan_for(st, t, titles=titles)       # nearly every track: no file read
    path = st.file_path(t)
    own = read_tag(path, "TIT2") if path is not None else ""
    return plan_for(st, t, fallback_title=own if _could_be(title, own) else "", titles=titles)


def _could_be(mangled: str, title: str) -> bool:
    """Does `title` fit what is still readable of a title that lost letters to
    U+FFFD? If not, the record pairs the track with some other song's file, and
    naming the file after its tag would only make the mix-up permanent."""
    pieces = [re.escape(plain_name(piece)) for piece in mangled.split("\ufffd")]
    return re.fullmatch(".*".join(pieces), plain_name(title)) is not None
