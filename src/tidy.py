"""What a finished track looks like on the iPhone: "(0001) Title.mp3", clean tags, even volume.

The files are copied to an iPhone with CopyTrans and played in Apple Music,
where two names matter:
  - the title (TIT2), shown while a song plays — just the song's name: no
    uploader in front, no "(Official Video)" or "[FREE DL]";
  - the sort title (TSOT), which Apple Music sorts by — "(0001) Title", so a
    playlist sorted by title plays in playlist order.
Before this app the owner named files "(0001) Song Name.mp3" by hand, and the
number ended up in the visible title as well. The file name keeps that scheme;
the number now lives in the sort title, so what's shown stays clean.

Three pieces:
  - naming: the clean title, file name and tags a track should have (`plan_for`);
  - tidy_playlist: renames files to match, moves songs that left the source
    playlist into _removed/, and puts back any that return;
  - Finisher: a background pool that writes tags and levels the volume
    (loudness.py), one atomic rewrite per file, without holding up downloads.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from src import aac, loudness
from src.layout import REMOVED_DIR
from src.settings import read_env
from src.songfile import (
    COPYING,
    FINISHING,
    NUMBER_PREFIX,
    PARKED_PREFIX,
    fit_name,
    is_song,
    read_tag,
    replace_file,
    song_suffix,
    tags_differ,
    temp_path,
    too_long,
    write_tags,
)
from src.state import DONE, PENDING, PlaylistState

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
_SEPARATOR = re.compile(r"\s+[-–—]\s+")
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


def clean_title(title: str, uploader: str = "") -> tuple[str, str | None]:
    """(song name, artist) from an upload's title.

    The artist comes from an "Artist - Song" title, and is None when the title
    doesn't name one (the uploader is then the best guess, and is left alone).
    """
    raw = _tidy_spaces(_composed(title or ""))
    text = _CHANNEL_AFTER.sub(lambda m: m[0] if _is_version(m["tail"]) else "", _FILE_EXTENSION.sub("", raw))
    text = _JUNK_PREFIX.sub("", _JUNK_BRACKET.sub("", text))
    rest = _JUNK_SUFFIX.sub(lambda m: "".join(f" {b}" for b in _BRACKETED.findall(m[0]) if _CREDIT.search(b)), text)
    text = _unquoted(_tidy_spaces(rest) or _tidy_spaces(text))
    artist: str | None = None
    parts = _SEPARATOR.split(text, maxsplit=1)
    if len(parts) == 2 and _same_name(parts[1], uploader) and not _same_name(parts[0], uploader):
        # "Song ft. B - Artist", on the artist's own page. Anywhere else it reads
        # like "A ft. B - Song", which is far more common.
        artist, text = _tidy_spaces(parts[1]), _unquoted(_tidy_spaces(parts[0]))
    elif len(parts) == 2 and parts[0] and parts[1] and _names_artist(parts[0], parts[1], uploader):
        artist, text = _tidy_spaces(parts[0]), _unquoted(_tidy_spaces(parts[1]))
    return (text or raw), artist


def uploader_name(name: str) -> str:
    """YouTube's auto-generated "Artist - Topic" channels are just the artist."""
    return re.sub(r"\s+-\s+Topic$", "", _composed(name or "")).strip()


# ── Names and tags ──────────────────────────────────────────────────────

def _plain(text: str) -> str:
    # Accents dropped: a title's "é" and a filename's "e" + combining accent
    # (or a plain "e" from an older sanitiser) are the same letter.
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def plain_name(text: str) -> str:
    return re.sub(r"[\W_]+", "", _plain(text))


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


def _not_a_device(name: str) -> str:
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


def song_for(provider: str, t: dict[str, Any]) -> tuple[str, str | None]:
    """(title, artist-or-None) for a record's track."""
    if provider == "spotify":
        # spotdl's tags are already right: the song's own name and artists.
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
    return Counter(plain_name(str(t.get("title") or "")) for t in st.ordered())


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
    title, artist = song_for(provider, t)
    title = _composed(known(title) or known(fallback_title))
    artist = _composed(known(artist or "")) or None
    tags: dict[str, str] = {}
    if title:
        tags["TIT2"] = title
    if artist:
        tags["TPE1"] = artist
    if provider != "spotify":
        # The playlist is the album (one album per playlist in Apple Music,
        # with a single album artist so it doesn't split by uploader).
        album = _composed(str(st.data.get("name") or ""))
        if album:
            tags["TALB"] = album
        if st.data.get("album_artist"):
            tags["TPE2"] = _composed(str(st.data["album_artist"]))
        if number:
            tags["TRCK"] = str(number)
    name = None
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
        name = _not_a_device(safe_filename(label)) or "Track"
    return Plan(f"{fit_name(name, st.root / st.folder)}{suffix}" if name else None, tags)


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


@dataclass
class Finished:
    gain: int | None        # 1.5 dB steps applied (None: volume not looked at)
    changed: bool
    problem: str = ""       # why the volume couldn't be measured (tried again next run)
    target: float | None = None     # the loudness it was levelled to


@contextmanager
def _rewritten(path: Path, before: os.stat_result) -> Iterator[Path]:
    """A file to write the new version of this song in. Swapped in when the
    block ends well and the song is still as it was `before`."""
    tmp = temp_path(path, FINISHING)
    try:
        yield tmp
        now = path.stat()
        if (now.st_mtime_ns, now.st_size) != (before.st_mtime_ns, before.st_size):
            raise OSError("the file changed while it was being finished")
        replace_file(tmp, path)
        # Keep the download date: it's what Explorer and the phone sort by.
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    finally:
        tmp.unlink(missing_ok=True)


def _in_memory(path: Path) -> bytearray:
    """The whole file, once. bytearray(read_bytes()) holds it twice while it
    copies, which for four long mixes at a time was gigabytes (#134)."""
    buf = bytearray(path.stat().st_size)
    with path.open("rb") as f:
        size = f.readinto(buf)
    del buf[size:]
    return buf


def finish_file(path: Path, tags: dict[str, str], *, level: bool,
                target: float = loudness.DEFAULT_TARGET_LUFS, stopped: Callable[[], bool] | None = None) -> Finished:
    """Bring one song's tags and volume up to date in a single atomic rewrite.

    The new version is built next to the file and swapped in only when it is
    complete — and, if the volume changed, only once ffmpeg confirms it
    decodes exactly as much louder or quieter as intended. A song levelled to
    another target starts from the volume it has now. Raises StoppedError, with
    the file as it was, once `stopped` says so while the volume is being measured.
    """
    gain = loudness.read_gain(path)
    was = None if gain is None else loudness.read_target(path)
    need_level = level and was != target
    if not need_level and not tags_differ(path, tags):
        return Finished(gain, False, target=was)

    before = path.stat()
    measured, problem = None, ""
    if need_level:
        try:
            measured = loudness.measure(path, stopped=stopped)
        except loudness.MeasureError as e:
            # The tags still go in, but no new gain: unmarked, it is tried again.
            need_level, problem = False, str(e)
            if not tags_differ(path, tags):
                return Finished(gain, False, problem, was)
    applied, all_tags, buf = 0, dict(tags), bytearray()
    if need_level:
        try:
            if measured:
                buf = _in_memory(path)
                applied = loudness.shift_gain(buf, loudness.plan_steps(measured, target))
            mark = loudness.gain_text((gain or 0) + applied, measured, target=target)
        except aac.UnsupportedError as e:
            # A kind of AAC nobody serves today. Marked, or it would be
            # measured again on every run to no effect.
            mark = loudness.gain_text(gain or 0, None, f"left as is: {e}", target)
        all_tags[f"TXXX:{loudness.GAIN_TAG}"] = mark
    with _rewritten(path, before) as tmp:
        if applied:
            tmp.write_bytes(buf)
        else:
            shutil.copyfile(path, tmp)          # only the tags change: the audio needn't be in memory
        del buf
        if applied and measured is not None:
            after = loudness.measure(tmp, stopped=stopped)        # a MeasureError leaves the file as it was
            expected = measured.lufs + applied * loudness.STEP_DB
            if after is None or abs(after.lufs - expected) > 1.0:
                # Never seen, but if it happens the file keeps its volume —
                # and is marked, so it isn't tried again every run.
                shutil.copyfile(path, tmp)
                applied = 0
                all_tags[f"TXXX:{loudness.GAIN_TAG}"] = \
                    loudness.gain_text(gain or 0, None, "left as is: level check failed", target)
        write_tags(tmp, all_tags)
    if need_level:
        gain, was = (gain or 0) + applied, target
    return Finished(gain, True, problem, was)


def unlevel_file(path: Path) -> bool:
    """Give a song the volume it was downloaded with, and take the mark off.
    False if levelling never changed it. Raises if it can't be done exactly."""
    gain = loudness.read_gain(path)
    if not gain:
        return False
    before = path.stat()
    buf = _in_memory(path)
    if loudness.shift_gain(buf, -gain) != -gain:
        raise OSError("its volume can't be turned back by as much as it was changed")
    with _rewritten(path, before) as tmp:
        tmp.write_bytes(buf)
        write_tags(tmp, {f"TXXX:{loudness.GAIN_TAG}": ""})
    return True


# ── Tidying a playlist folder ───────────────────────────────────────────

@dataclass
class TidyReport:
    renamed: int = 0
    removed: int = 0       # songs that left the playlist, moved into _removed/
    restored: int = 0      # songs back in the playlist, moved out of _removed/
    swept: int = 0         # stray numbered files no track owns, into _removed/
    separated: int = 0     # files another playlist owns too, copied out of its folder

    def note(self) -> str:
        parts = []
        if self.renamed:
            parts.append(f"renamed {self.renamed}")
        if self.separated:
            parts.append(f"copied {self.separated} shared with another playlist")
        if self.removed or self.swept:
            parts.append(f"moved {self.removed + self.swept} no longer in the playlist to {REMOVED_DIR}/")
        if self.restored:
            parts.append(f"put back {self.restored} that returned")
        return ", ".join(parts)


def free_name(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(2, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"no free name for {path.name}")


def _beside(path: Path, wanted: Path) -> bool:
    """Does this file have the name free_name gives when `wanted` is taken?"""
    return (path.parent == wanted.parent and path.suffix == wanted.suffix
            and re.fullmatch(re.escape(wanted.stem) + r" \(\d+\)", path.stem) is not None)


def _respelled(path: Path, target: Path) -> bool:
    """Is `target` this same file, only with other capitals? Windows says it exists then,
    and so does a Windows folder in Docker, where resolve() can't tell."""
    if path.parent != target.parent or path.name.casefold() != target.name.casefold():
        return False
    try:
        return target.exists() and target.name not in os.listdir(target.parent)
    except OSError:
        return False


def _move(src: Path, dst: Path) -> Path:
    """Rename without ever replacing an existing file."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst = free_name(dst)
    os.rename(src, dst)        # unlike os.replace, refuses to overwrite on Windows
    return dst


def numbered_files(folder: Path) -> list[Path]:
    """Every "(0001) …" / "0001 …" song in a folder (not just one per number)."""
    try:
        return sorted(p for p in folder.iterdir()
                      if is_song(p) and not p.name.startswith(".")
                      and NUMBER_PREFIX.match(p.name))
    except OSError:
        return []


class _Name(NamedTuple):
    """A title or a file's name, ready to compare with many others."""
    norm: str                   # letters and digits only
    words: str                  # the same, with a space between words
    parts: frozenset[str]       # what is between the dashes: "Go - Artist" → go, artist


def _name(text: str) -> _Name:
    plain = _plain(text)
    words = re.sub(r"[\W_]+", " ", plain).strip()
    return _Name(words.replace(" ", ""), words,
                 frozenset(re.sub(r"[\W_]+", "", part) for part in _SEPARATOR.split(plain)))


# A name with fewer letters than this is inside half of all others: "Go" is in "Gold"
_SHORT = 5


def _within(name: _Name, other: _Name) -> bool:
    """Is this name in the other one? A short one only as words of its own."""
    if len(name.norm) >= _SHORT:
        return name.norm in other.norm
    return bool(name.norm) and (name.norm in other.parts or f" {name.words} " in f" {other.words} ")


def _stem_key(path: Path) -> _Name:
    return _name(NUMBER_PREFIX.sub("", path.stem + " ", count=1))


def _title_keys(title: str) -> tuple[_Name, _Name]:
    title = known(title)
    return _name(title), _name(clean_title(title)[0] if title else "")


def _fits(stem: _Name, keys: tuple[_Name, _Name]) -> bool:
    # One song called "Go" used to fit nearly every file, so nothing that had
    # left the playlist was ever moved to _removed/ (#123).
    want, clean = keys
    if not want.norm:
        return True
    return _within(want, stem) or (len(stem.norm) >= 4 and _within(stem, want)) or _within(clean, stem)


def name_matches(path: Path, title: str) -> bool:
    """Could this file be this song, going by its name? An unknown title can't
    rule anything out. Works for every naming this app has used: "(0005) Clean
    Title", "005 Title - Artist" (spotdl), "0005 Uploader - Raw Title"."""
    return _fits(_stem_key(path), _title_keys(title))


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def match_files(folder: Path, tracks: list[dict[str, Any]], number_key: str = "index",
                exclude: set[Path] | None = None) -> dict[str, Path]:
    """Which numbered file in `folder` belongs to which track.

    By number when the file's name also fits the track's title; then, for
    tracks still without one, by title alone where exactly one unclaimed file
    fits. Earlier versions matched on the number only, which hands a file to
    whatever song has since moved into its position — harmless while names
    were left alone, but tidying would now retitle that file as the wrong song.
    """
    files = [p for p in numbered_files(folder) if not exclude or p not in exclude]
    # Once per file and per title, not once per pair: 500 songs in a new order
    # took 5 seconds, several times per run, while spotdl waited (#106).
    stems = {p: _stem_key(p) for p in files}
    titles = {str(t["key"]): _title_keys(str(t.get("title") or "")) for t in tracks}
    by_number: dict[int, list[Path]] = {}
    for p in files:
        m = NUMBER_PREFIX.match(p.name)
        if m:
            by_number.setdefault(int(m.group(1)), []).append(p)
    claimed: set[Path] = set()
    found: dict[str, Path] = {}
    for t in tracks:
        n = t.get(number_key)
        if n is None:
            continue
        fits = [p for p in by_number.get(int(n), []) if p not in claimed
                and _fits(stems[p], titles[str(t["key"])])]
        if fits:
            best = max(fits, key=_mtime)
            found[str(t["key"])] = best
            claimed.add(best)
    for t in tracks:
        key = str(t["key"])
        if key in found or t.get(number_key) is None or not plain_name(str(t.get("title") or "")):
            continue
        fits = [p for p in files if p not in claimed and _fits(stems[p], titles[key])]
        if len(fits) == 1:
            found[key] = fits[0]
            claimed.add(fits[0])
    return found


def _in_removed(path: Path, root: Path) -> bool:
    try:
        return path.resolve().relative_to(root.resolve()).parts[:1] == (REMOVED_DIR,)
    except ValueError:
        return False


def _copy(src: Path, dst: Path) -> Path:
    """Copy without ever replacing an existing file, or leaving half of one."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = temp_path(dst, COPYING)
    try:
        shutil.copy2(src, tmp)
        return _move(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _parked_stem(key: str) -> str:
    return PARKED_PREFIX + hashlib.sha1(key.encode()).hexdigest()[:10]


def _reclaim_parked(st: PlaylistState, folder: Path, foreign: set[Path], warn: Any) -> None:
    """Give files a run left behind in the middle of a swap back to their tracks.

    They sit under a hidden name that nothing else looks at: not the web page,
    not match_files, not the cleanup. The name says which track it is, and the
    usual renaming does the rest.
    """
    try:
        strays = [p for p in folder.iterdir() if p.name.startswith(PARKED_PREFIX) and is_song(p)]
    except OSError:
        return
    if not strays:
        return
    left = {_parked_stem(key): (key, r) for key, r in st.removed().items()}
    by_stem = left | {_parked_stem(t["key"]): (t["key"], t) for t in st.ordered()}
    for path in strays:
        key, t = by_stem.get(path.stem, ("", {}))
        if not key or path in foreign or st.file_path(t) == path:
            continue            # not ours, or on record already
        own = st.file_path(t)
        if own is not None and own.is_file():
            continue            # it has a file: the one fetched again since
        if st.track(key) is None:
            st.note_removed(key, file=path)
        else:
            if not t.get("file"):       # heal() took it for deleted (a reset keeps the name)
                st.mark(key, DONE, save=False)
            st.note(key, file=path)
        warn(f"⚠️ {t.get('title') or path.name} was left under a temporary name by a run that was cut off. "
             f"It gets its own name back")


def tidy_playlist(st: PlaylistState, *, since: float, shared_folder: bool = False,
                  on_move: Any = None, logger: logging.Logger | None = None,
                  foreign: set[Path] | None = None, came_from: str = "") -> TidyReport:
    """Make a playlist's folder match its record. Fast: renames only.

      - done tracks get their "(0001) Title.mp3" name (and follow the playlist
        when tracks move position);
      - songs that left the source playlist move to _removed/<folder>/, and
        come back if they're added again;
      - numbered songs no track owns — songs removed before this existed — join
        them, so the folder holds exactly the playlist. Skipped for a folder
        another playlist shares, and never touches a file written since
        `since` (this run's own downloads).

    In a shared folder no file this record doesn't own is ever moved: where one
    has the name a song of ours should get, ours gets a free name beside it.

    `foreign` are files other playlists own (src/folders.py): left alone, and
    copied rather than moved where this record points at one too. `came_from`
    is the folder this playlist shared until now; its files there move out.

    `on_move(old, new)` hears about every move (the duplicate index follows).
    """
    foreign = foreign or set()
    report = TidyReport()
    if not st.folder:
        return report
    root = st.root
    folder = root / st.folder
    removed_dir = root / REMOVED_DIR / Path(st.folder).name

    def moved(old: Path, new: Path) -> None:
        if on_move is not None:
            on_move(old, new)

    def warn(msg: str) -> None:
        if logger:
            logger.warning(msg)

    if too_long(folder):
        warn(f"⚠️ {st.folder}: this playlist's name is so long that Windows may refuse its songs' files. "
             f"A shorter path to the downloads folder (OUTPUT_DIR) makes room")
    _reclaim_parked(st, folder, foreign, warn)

    # Songs that left the playlist.
    for key, r in st.removed().items():
        path = st.file_path(r)
        if path is None or not path.is_file() or _in_removed(path, root) or path in foreign:
            continue
        try:
            name = path.name
            if name.startswith(PARKED_PREFIX):
                name = plan_for(st, r).name or f"Track{path.suffix}"
            new = _move(path, removed_dir / name)
        except OSError as e:
            warn(f"⚠️ Couldn't move {path.name} to {REMOVED_DIR}/: {e}")
            continue
        st.note_removed(key, file=new)
        moved(path, new)
        report.removed += 1

    number_key = "file_index" if st.provider == "spotify" else "index"
    tracks = st.ordered()

    # Done tracks whose file went missing from the record: a rename recorded
    # just before a crash, or a SoundCloud track an old archive vouched for
    # without saying which file it was. Claimed back by number and title.
    owned = {p for t in tracks if (p := st.file_path(t)) is not None}
    orphans = [t for t in tracks if t.get("status") == DONE
               and not ((p := st.file_path(t)) is not None and p.is_file())]
    for place in (folder, root / came_from if came_from else None):
        if not orphans or place is None:
            break
        for key, path in match_files(place, orphans, number_key, exclude=owned | foreign).items():
            st.note(key, file=path)
        tracks = st.ordered()
        orphans = [t for t in tracks if t["key"] in {o["key"] for o in orphans}
                   and not ((p := st.file_path(t)) is not None and p.is_file())]

    # Tracks this record pairs with another playlist's file, from when the two
    # shared a folder. A done one gets its own copy below. One that is to be
    # downloaded, or is really some other song, lets go of it: replacing "its"
    # old copy would delete the other playlist's.
    for t in tracks:
        path = st.file_path(t)
        if path is None or path not in foreign:
            continue
        done = t.get("status") == DONE
        if done and name_matches(path, str(t.get("title") or "")):
            continue
        st.note(t["key"], file="")
        if done:
            st.mark(t["key"], PENDING, save=False)
    tracks = st.ordered()

    # Done tracks: the right name, in the right folder.
    moves: list[tuple[str, Path, Path]] = []
    titles = title_counts(st)
    for t in tracks:
        if t.get("status") != DONE:
            continue
        path = st.file_path(t)
        if path is None or not path.is_file():
            continue
        plan = plan_for_file(st, t, titles)
        returning = _in_removed(path, root)
        if plan.name:
            target = folder / plan.name
        elif returning or (came_from and path.parent == root / came_from):
            target = folder / path.name
        else:
            continue
        if path.resolve() == target.resolve() and (
                path.resolve().name == target.name or path in foreign or path.is_symlink()):
            continue            # resolve() has the name as it is on the disk, capitals and all
        parked_before = path.name.startswith(PARKED_PREFIX)     # by a run that ended mid-swap
        if not returning and not parked_before and not name_matches(path, str(t.get("title") or "")):
            # The record pairs this track with a file named after some other
            # song. Retitling it would only make the mix-up permanent.
            if logger:
                logger.debug(f"Not renaming {path.name}: it doesn't look like {t.get('title')!r}")
            continue
        moves.append((t["key"], path, target))

    # A move into a name that another move is about to vacate (tracks that
    # swapped places) parks first under a name nothing else uses, and lands
    # after the others have moved out of its way. So does a song that only gets
    # other capitals: its new name is taken, by itself (#124).
    sources = {src.resolve() for _, src, _ in moves if src not in foreign}
    direct: list[tuple[str, Path, Path]] = []
    parked: list[tuple[str, Path, Path]] = []
    homes: dict[str, Path] = {}         # what a parked file was called
    for key, src, dst in moves:
        if src not in foreign and dst.exists() and (dst.resolve() in sources or _respelled(src, dst)):
            try:
                spot = _move(src, src.with_name(f"{_parked_stem(key)}{src.suffix}"))
            except OSError as e:
                warn(f"⚠️ Couldn't rename {src.name}: {e}")
                continue
            st.note(key, file=spot)
            homes[key] = src
            parked.append((key, spot, dst))
        else:
            direct.append((key, src, dst))
    if parked:
        st.save()       # or a crash right here leaves the record naming files that aren't there

    def go_home(key: str, spot: Path) -> None:
        """The name it should get can't be had: never leave it under a hidden one (#121)."""
        if key not in homes:
            return
        try:
            st.note(key, file=_move(spot, homes[key]))
        except OSError as e:
            warn(f"⚠️ Couldn't rename {spot.name} back to {homes[key].name}: {e}. The next run tries again")

    for key, src, dst in direct + parked:
        if dst.exists() and dst.resolve() != src.resolve():
            if st.owner_of(dst) is not None:
                go_home(key, src)
                continue           # another track's file: leave both alone
            if shared_folder or dst in foreign:
                # It can be the other playlist's song. Moving it to _removed/
                # made that one download it again, every run (#122). Ours goes
                # beside it, as "(0003) Song (2)", and stays there.
                if src not in foreign and _beside(src, dst):
                    continue
            else:
                try:               # a stray copy: out of the way, not deleted
                    stray = _move(dst, removed_dir / dst.name)
                    moved(dst, stray)
                    report.swept += 1
                except OSError as e:
                    warn(f"⚠️ Couldn't move {dst.name} out of the way: {e}")
                    go_home(key, src)
                    continue
        try:
            new = _copy(src, dst) if src in foreign else _move(src, dst)
        except OSError as e:
            warn(f"⚠️ Couldn't rename {homes.get(key, src).name}: {e}")
            go_home(key, src)
            continue
        if src in foreign:
            st.note(key, file=new, tagged=None)     # it carries the other playlist's tags
            report.separated += 1
            continue
        st.note(key, file=new)
        moved(src, new)
        if _in_removed(src, root):
            report.restored += 1
        else:
            report.renamed += 1

    # Numbered files that aren't any track's, and don't even look like one:
    # songs that left the playlist before _removed/ existed.
    if not shared_folder and not st.is_new:
        owned = {p for t in st.ordered() if (p := st.file_path(t)) is not None}
        keys = [_title_keys(str(t.get("title") or "")) for t in tracks if plain_name(str(t.get("title") or ""))]
        for path in numbered_files(folder):
            if path in owned or path in foreign or _mtime(path) >= since or _mtime(path) == 0.0:
                continue
            stem = _stem_key(path)
            if any(_fits(stem, k) for k in keys):
                continue
            try:
                new = _move(path, removed_dir / path.name)
            except OSError as e:
                warn(f"⚠️ Couldn't move {path.name} to {REMOVED_DIR}/: {e}")
                continue
            moved(path, new)
            report.swept += 1
    if parked or report.renamed or report.removed or report.restored or report.swept or report.separated:
        st.save()
    return report


def replace_superseded(st: PlaylistState, key: str, new: Path) -> None:
    """After a re-download landed under a new name, delete the old copy it
    replaces — unless some other track has since claimed that file."""
    t = st.track(key)
    old = st.file_path(t) if t else None
    if old is None or not old.is_file():
        return
    try:
        if old.resolve() == new.resolve():
            return
    except OSError:
        return
    owner = st.owner_of(old)
    if owner is not None and owner != key:
        return
    try:
        old.unlink()
    except OSError:
        pass


# ── Finishing in the background ─────────────────────────────────────────

def default_workers() -> int:
    return int(read_env("LEVEL_WORKERS"))


# A song that couldn't be finished gets this many runs, and then waits until its
# file or what it should get changes: a broken one cost a full measurement every run.
MAX_TRIES = 3
# Asks for a song's lyrics (src/lyrics.py, which needs this module): provider, track, file
Lyrics = Callable[[str, dict[str, Any], Path], str | None]
_LYRICS_WAIT = 60.0
_WARNINGS = 5                   # failures told one by one; a full disk would tell thousands


def _passes(e: Exception) -> bool:
    """Is it the moment's fault, not the file's? Open in a player, a full disk."""
    return isinstance(e, OSError) or any(isinstance(a, OSError) for a in (e.__cause__, *e.args))


class Finisher:
    """Writes tags and levels volume for finished tracks, off the download path.

    Downloads don't wait for it, and a run only waits at the very end. The
    first run after this was added has the whole existing library to get
    through once (well under a second a song); Stop leaves the rest for the
    next run, since each track records what was last applied to it.
    """

    def __init__(self, logger: logging.Logger, cancel: threading.Event | None = None,
                 level: bool | None = None, workers: int | None = None, lyrics: Lyrics | None = None) -> None:
        self.logger = logger
        self.lyrics = lyrics
        self._closing: float | None = None      # since when the run waits for nothing but this
        self.cancel = cancel or threading.Event()
        wanted = loudness.enabled() if level is None else level
        self.level = wanted and bool(shutil.which("ffmpeg"))
        if wanted and not self.level:
            logger.warning("⚠️ ffmpeg isn't on PATH, so songs are tagged but their volume isn't evened out. "
                           "Once it's there, the next run catches up.")
        self.target = loudness.target_lufs()
        self._pool = ThreadPoolExecutor(max_workers=workers or default_workers(),
                                        thread_name_prefix="finish")
        self._lock = threading.Lock()
        self._queued: set[tuple[str, str, str]] = set()
        self._futures: list[Future[None]] = []
        self.done = 0
        self.levelled = 0
        self.sung = 0           # got their lyrics
        self.failed = 0
        self.unmeasured = 0
        self._skipped = 0       # queued, but gone or no longer done when its turn came
        self._told = 0
        self._announced = False
        self._last_report = time.monotonic()

    def needs(self, st: PlaylistState, t: dict[str, Any], titles: Counter[str] | None = None) -> bool:
        if t.get("status") != DONE or not t.get("file"):
            return False
        unlevelled = self.level and (t.get("gain") is None or self.target != (
            loudness.DEFAULT_TARGET_LUFS if t.get("target") is None else t["target"]))
        wordless = self.lyrics is not None and t.get("lyrics") is None
        if not unlevelled and not wordless and t.get("tagged") == plan_for_file(st, t, titles).sig:
            return False
        stuck = t.get("stuck")
        return not (stuck and stuck["tries"] >= MAX_TRIES and stuck["on"] == self._attempt(st, t, titles))

    def _attempt(self, st: PlaylistState, t: dict[str, Any], titles: Counter[str] | None) -> str:
        """What a try was about: this file, as it is now, with these tags and this volume."""
        path = st.file_path(t)
        level = self.target if self.level else ""
        return f"{path.stat().st_mtime_ns if path and path.is_file() else 0} {plan_for_file(st, t, titles).sig} {level}"

    def _trouble(self, st: PlaylistState, t: dict[str, Any], titles: Counter[str] | None,
                 what: str, why: str, *, count: bool = True) -> None:
        """Say what went wrong with a song, and keep count of its tries."""
        end = "The next run tries again"
        if count:
            on, stuck = self._attempt(st, t, titles), t.get("stuck") or {}
            tries = stuck.get("tries", 0) + 1 if stuck.get("on") == on else 1
            st.note(t["key"], stuck={"tries": tries, "on": on})
            if tries >= MAX_TRIES:
                end = f"That was try {tries}, so it is left as it is until the file changes"
        with self._lock:
            self._told += 1
            told = self._told
        if told <= _WARNINGS:
            self.logger.warning(f"⚠️ {what}: {why.rstrip('.')}. {end}")
        else:
            self.logger.debug(f"{what}: {why}")

    def submit(self, st: PlaylistState, key: str, titles: Counter[str] | None = None) -> None:
        if self.cancel.is_set():
            return
        ident = (st.provider, st.key, key)
        with self._lock:
            if ident in self._queued:
                return
            self._queued.add(ident)
            self._futures.append(self._pool.submit(self._run, st, key, titles))

    def submit_playlist(self, st: PlaylistState) -> int:
        titles = title_counts(st)
        todo = [t for t in st.ordered() if self.needs(st, t, titles)]
        if len(todo) > 20 and not self._announced:
            self._announced = True
            what = "tagging and levelling the volume of" if self.level else "tagging"
            self.logger.info(f"🎚️ {what.capitalize()} existing files in the background — "
                             f"a one-off for the library, new downloads after that")
        for t in todo:
            self.submit(st, t["key"], titles)
        return len(todo)

    def _run(self, st: PlaylistState, key: str, titles: Counter[str] | None = None) -> None:
        if self.cancel.is_set():
            return
        t = st.track(key)
        path = st.file_path(t) if t and t.get("status") == DONE else None
        if t is None or path is None or not path.is_file():
            with self._lock:
                self._skipped += 1
            return
        try:
            plan = plan_for_file(st, t, titles)
            words, tags = self._lyrics_for(st, t, path), dict(plan.tags)
            if words:
                tags["USLT"] = words
            result = finish_file(path, tags, level=self.level, target=self.target,
                                 stopped=self.cancel.is_set)
        except loudness.StoppedError:
            return                      # as if its turn had never come
        except Exception as e:
            with self._lock:
                self.failed += 1
            # Never out of here: nobody looks at what a thread of the pool raises
            with suppress(Exception):
                self._trouble(st, t, titles, f"Couldn't bring {path.name} up to date", str(e) or type(e).__name__,
                              count=not _passes(e))
            return
        st.note(key, tagged=plan.sig, gain=result.gain, target=result.target)
        if words is not None:
            st.note(key, lyrics=bool(words))
        if result.problem:
            self._trouble(st, t, titles, f"Couldn't measure the volume of {path.name}", result.problem)
        elif t.get("stuck"):
            st.note(key, stuck=None)
        with self._lock:
            self.done += 1
            if result.gain:
                self.levelled += 1
            if words:
                self.sung += 1
            if result.problem:
                self.unmeasured += 1
            report = time.monotonic() - self._last_report > 30
            if report:
                self._last_report = time.monotonic()
            left = len(self._queued) - self.done - self.failed - self._skipped
        if report and left > 0:
            self.logger.info(f"🎚️ {self.done} files tagged/levelled, {left} to go")

    def _lyrics_for(self, st: PlaylistState, t: dict[str, Any], path: Path) -> str | None:
        """Lyrics to write; "" when the song has none, or has them; None to ask again next run.

        A library from before this has thousands of songs to ask about. The run doesn't
        wait for those: once it has nothing else to do, they get another minute.
        """
        if self.lyrics is None or t.get("lyrics") is not None:
            return None
        own = read_tag(path, "USLT")
        if own:
            return own                  # a copy of a song that has them, or spotdl's from before
        if self._closing is not None and time.monotonic() - self._closing > _LYRICS_WAIT:
            return None
        return self.lyrics(st.provider, t, path)

    def close(self) -> None:
        """Wait for everything queued (or, after Stop, only what's running)."""
        self._closing = self._closing or time.monotonic()
        if self.cancel.is_set():
            self._pool.shutdown(wait=True, cancel_futures=True)
        else:
            while True:
                with self._lock:
                    pending = [f for f in self._futures if not f.done()]
                if not pending or self.cancel.is_set():
                    break
                time.sleep(0.25)
            self._pool.shutdown(wait=True, cancel_futures=self.cancel.is_set())
        left = len(self._queued) - self.done - self.failed - self._skipped
        if self.done or self.failed:
            msg = f"🎚️ Tags and volume brought up to date on {self.done} file(s)"
            if self.level:
                msg += f" ({self.levelled} turned up or down)"
            if self.sung:
                msg += f" · {self.sung} with lyrics"
            if self.unmeasured:
                msg += f" · {self.unmeasured} couldn't be measured"
            if self.failed:
                msg += f" · {self.failed} couldn't be finished"
            if left > 0:
                msg += f" · {left} left for next run"
            self.logger.info(msg)
