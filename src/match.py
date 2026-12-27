"""Is this YouTube upload the song we're after?

Recovery used to search with `ytsearch1:` and keep whatever came first. That
fails in both directions: the top result is often a music video with a skit
or a slowed + reverb edit (wrong song, kept anyway), and when it doesn't
download the track is simply left out even though result #3 was the official
audio.

Now the search returns up to ten candidates, each scored against what the
playlist says the song is, and the best one is used only if it's close enough:

  - title    — the song's words appear in the upload's title, with few extra
               ones. "Artist - Song" uploads are split with naming.clean_title, and
               either side may be the song ("Darko - Freddie Dredd" happens).
  - duration — the strongest signal there is. A SoundCloud uploader is often the
               producer or a label ("Darko" by Ryan C. is "Freddie Dredd - Darko"
               on YouTube), so a title with a one-word name like that can only
               be trusted when the length agrees too.
  - artist   — a bonus when any of the artists shows up in the title or channel.
  - versions — "remix", "slowed", "live", "1 hour" and the like in the upload
               but not in the song mean a different recording, and so does a
               "live" in the song that the upload lacks. So do "clean" and
               "radio edit" for a song Spotify marks as explicit.

Pure functions only: the searching and downloading live in
src/downloaders/youtube.py, and tests/test_match.py runs on real results.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from typing import Any

from src.naming import NAMES_ITS_SONGS, clean_title, known, song_for, uploader_name, without_chatter

# Good enough to download. Tuned on real searches: right songs land at 0.8+,
# a same-titled song by someone else at 0.5–0.65 (its length gives it away).
ACCEPT = 0.70

# Off for a title that names some other artist: "Other Guy - Love" has the right
# words, and among songs of three or four minutes often the right length (#97).
_OTHER_ARTIST = 0.25

# Words that say nothing about which song it is.
_STOP = {"the", "a", "an", "and", "of", "x", "feat", "ft", "featuring", "with", "prod",
         "produced", "by", "vs"}
# Upload chatter naming.clean_title doesn't strip when it isn't in brackets.
_NOISE = {"official", "video", "audio", "music", "lyric", "lyrics", "visualizer", "visualiser",
          "hd", "hq", "4k", "mv", "clip", "explicit", "topic", "free", "dl", "download", "premiere",
          "exclusive", "out", "now", "new", "full", "song", "track"}
# A song's title can carry these without them changing which song it is
# ("Song - Remastered 2011", "Song - Radio Edit"). This is about the song's own
# words and _NOISE about the upload's, which is why "explicit" is in both.
_OPTIONAL = {"remaster", "remastered", "version", "single", "album", "mono", "stereo", "original",
             "radio", "edit", "mix", "deluxe", "explicit", "clean"}
# In the upload but not the song: a different recording.
_VERSIONS = {"remix", "rmx", "live", "cover", "sped", "speed", "slowed", "reverb", "nightcore",
             "8d", "instrumental", "karaoke", "acapella", "acoustic", "extended", "loop", "hour",
             "hours", "boosted", "mashup", "reaction", "tutorial", "type", "bootleg", "flip", "vip",
             "rework", "chopped", "screwed", "daycore", "piano", "orchestral", "lofi", "concert",
             "remake", "dub", "demo", "unplugged", "reprise", "session", "stripped", "medley"}
# One word for each: the rest of the world plays live too.
_SAME_VERSION = [(re.compile(rf"\b(?:{words})\b"), word) for words, word in (
    (r"(?:ao|al|en|dal|in)\s+vivo|en\s+(?:directo|concierto|concert)|in\s+concert", "live"),
    ("sessions", "session"), ("hours", "hour"), ("rmx", "remix"))]
# What a title says after its name: "(Live at Wembley)", " - Live at Wembley"
_AFTER_NAME = re.compile(r"[(\[][^)\]]*[)\]]|\s[-–—|]\s.*$")
_BRACKETS = re.compile(r"[(\[][^)\]]*[)\]]")
_DASH = re.compile(r"\s[-–—|]\s")
# "(feat. Someone)", "(prod. Someone)", "ft. Someone" — credits, not title words.
_CREDIT = re.compile(r"[(\[]\s*(?:feat\.?|ft\.?|featuring|with|prod\.?|produced\s+by)\s+([^)\]]*)[)\]]"
                     r"|\s(?:feat\.?|ft\.?|featuring)\s+(.*)$", re.I)
_YEAR = re.compile(r"^(?:19|20)\d\d$")
# "Re-Mastered" is "remastered". Only this word: a "Re-Edit" or "Re-Rub" is
# another version of the song, and its "re" has to keep counting.
_REMASTER = re.compile(r"\bre[\s-]+(?=master(?:ed)?\b)")
# An upload with the swear words cut or muted (#99).
_CENSORED = re.compile(r"\b(?:clean|censored|radio\s+(?:edit|version|mix)"
                       r"|no\s+(?:swearing|cussing|cursing|profanity)|swear[\s-]*free)\b")
# Whole words, or Herbie Hancock, Bruce Dickinson and the Pussycat Dolls lose their names (#102).
_SWEARING = re.compile(r"(?<!\w)(?:\w*f[u*]ck\w*|(?:bull|dip|horse)?sh[i*]t(?:s|ty|ting|ted|head|heads|show|faced)?"
                       r"|c[u*]nts?|\w*b[i*]tch\w*|n[i*]gg(?:a|er|uh)[sz]?|puss(?:y|ies)|d[i*]ck(?:s|head|heads)?"
                       r"|c[o*]ck(?:s|suck\w*)?|whores?|sluts?|slutty)(?!\w)", re.I)


def fold(text: str) -> str:
    """Lowercase, accents off, "&" as "and": the form two titles are compared in.

    naming.plain_name also folds titles, for file names: it drops everything but the
    letters and digits. Here the words have to survive, and "&" is one.
    """
    kept: list[str] = []
    keep_marks = False
    for c in unicodedata.normalize("NFKD", text or ""):
        kind = unicodedata.category(c)
        if kind[0] == "M":
            # On a Hindi or Thai letter the mark is its vowel, not an accent: without
            # them unrelated titles were the same few consonants (#100). Those
            # scripts come after the ones from Latin to Arabic, which read without.
            if keep_marks and "VARIATION SELECTOR" not in unicodedata.name(c, ""):
                kept.append(c)
        elif kind != "Cf":              # invisible joiners
            keep_marks = c.isalnum() and ord(c) >= 0x0780
            kept.append(c)
    return "".join(kept).lower().replace("&", " and ").replace("’", "'")


def tokens(text: str) -> list[str]:
    text = _REMASTER.sub("re", fold(text))
    # Not \w: it leaves out the vowel signs that fold kept
    text = "".join(c if c.isalnum() or c == "'" or unicodedata.category(c)[0] == "M" else " " for c in text)
    return [word for w in text.split() if (word := w.replace("'", ""))]


def _one_way(title: str) -> str:
    """fold, with "en vivo" and the like as the one word for that kind of recording."""
    title = fold(title)
    for words, word in _SAME_VERSION:
        title = words.sub(word, title)
    return title


def _versions(title: str) -> Counter[str]:
    """The words in a title that say which recording it is, and how often each is there."""
    return Counter(w for w in tokens(_one_way(title)) if w in _VERSIONS)


def _name_of(want: Want) -> str:
    """The song's own title. An "Artist - " that an uploader put before it is gone already
    (naming.song_for), and Spotify's titles never have one: what is before a dash here is
    the song. It was taken for an artist once more, so "Song - Live at Wembley" was no song
    at all (#98), and "Artist - Song - Theme" was looked for as "Theme" (#311)."""
    return without_chatter(want.title)


def _other_version(want: Want, song: str, cand: Candidate, artist_words: set[str]) -> str:
    """What makes this upload another recording of the song, or "" (#98)."""
    asked, has = _versions(want.title), _versions(cand.title)
    # "Live Forever" has a "live" of its own, so a second one in the upload is
    # the version. Once the song itself is a live one, more of them say nothing new.
    named = _versions(_AFTER_NAME.sub(" ", song))
    # The band Live has a "live" of its own too, but only where a title says whose song it
    # is: "Lightning Crashes (Live)" is a concert, also by them (#311).
    title, featured = _credits(cand.title)
    first, *after = [tokens(part) for part in _DASH.split(_BRACKETS.sub(" ", title))]
    credit = [part for part in after if artist_words.issuperset(part) and not _VERSIONS.issuperset(part)]
    whose = artist_words & {w for part in [first, *credit, *map(tokens, featured)] for w in part}
    extra = sorted(w for w, n in has.items()
                   if asked[w] <= named[w] and n > named[w] + (w in whose))
    if extra:
        return ", ".join(extra)
    wanted = _versions(song)
    return "" if not wanted or wanted.keys() & has.keys() else "not " + ", ".join(sorted(wanted))


def _credits(title: str) -> tuple[str, list[str]]:
    """(title without "(feat. X)"-style credits, the credited names)."""
    names: list[str] = []

    def take(m: re.Match[str]) -> str:
        names.append(m.group(1) or m.group(2) or "")
        return " "
    return _CREDIT.sub(take, title or "").strip(), [n for n in names if n.strip()]


def bare_title(title: str) -> str:
    """The song's name without its credits, and what follows it: "- Remastered 2011", "(Live)"."""
    return _AFTER_NAME.sub("", _credits(title)[0]).strip() or title


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    # "colour"/"color", "tonite"/"tonight": a near miss on a longer word.
    return min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.85


def _hits(want: list[str], have: list[str]) -> int:
    return sum(1 for w in want if any(_same(w, h) for h in have))


def named_in(title: str, text: str) -> bool:
    """Is every word of this title in the text? An uploader writes a lot around a song's name."""
    words = [w for w in tokens(title) if w not in _STOP]
    return bool(words) and _hits(words, tokens(text)) == len(words)


@dataclass(frozen=True)
class Candidate:
    url: str
    title: str
    channel: str = ""
    duration: float | None = None      # seconds
    views: int | None = None
    id: str = ""

    @classmethod
    def from_entry(cls, e: dict[str, Any]) -> Candidate | None:
        """A flat yt-dlp search result (one search request, no per-video ones)."""
        url = e.get("webpage_url") or e.get("url")
        if not url or not e.get("title"):
            return None
        if e.get("live_status") in ("is_live", "is_upcoming"):
            return None
        dur = e.get("duration")
        return cls(url=str(url), title=str(e["title"]),
                   channel=str(e.get("channel") or e.get("uploader") or ""),
                   duration=float(dur) if isinstance(dur, (int, float)) and dur > 0 else None,
                   views=int(e["view_count"]) if isinstance(e.get("view_count"), int) else None,
                   id=str(e.get("id") or ""))


@dataclass
class Scored:
    candidate: Candidate
    score: float
    why: str = ""
    differs: str = ""       # what makes it another song: title, artist or version
    others: list[Scored] = field(default_factory=list)      # the next best, when even this one isn't sure

    def describe(self) -> str:
        return f"“{self.candidate.title}” ({round(self.score * 100)}%)"

    def record(self) -> dict[str, Any]:
        """What the track's record (and the Live tab) keep about where it came from."""
        c = self.candidate
        return {"url": c.url, "title": c.title, "channel": c.channel, "score": round(self.score, 2)}


@dataclass
class Want:
    """The song as the playlist knows it."""
    title: str
    artists: list[str] = field(default_factory=list)
    duration: float | None = None      # seconds
    # All we know is who uploaded it, on SoundCloud often the producer or a
    # label: someone else being named as the artist is no surprise then.
    by_uploader: bool = False
    explicit: bool = False             # Spotify's flag: a cut without the swearing isn't it

    @property
    def query(self) -> str:
        artist = next((a for a in self.artists if a), "")
        return f"{artist} {self.title}".strip()

    @property
    def queries(self) -> list[str]:
        """What to search for, in order. YouTube answers a query with a swear
        word in it with nothing at all ("Faceless 1-7 Phonk Fucker": 0 results,
        "Faceless 1-7 Phonk": the song first), so a second try leaves them out.
        "Milky Just The Way You Are" gives only his own from 2002; the one with
        Mall Grab comes first when both are named (#286)."""
        def clean(text: str) -> str:
            return " ".join(_SWEARING.sub(" ", text).split())
        first, title = self.query, clean(self.title)
        artist = first[:len(first) - len(self.title)].strip()
        others = [a for a in self.artists if a and a != artist and not named_in(a, self.title)][:3]
        everyone = " ".join([artist, *others, title]) if others else ""
        # The artist's name is left alone until there is nothing else to try
        return [q for q in dict.fromkeys([first, f"{artist} {title}".strip(), everyone, clean(first)]) if q]


def wanted(provider: str, t: dict[str, Any], duration: float | None = None) -> Want:
    """The song a track on record is meant to be."""
    title, artist = song_for(provider, t)
    names = dict.fromkeys(str(a) for a in [artist, *(t.get("artists") or [])] if a and known(str(a)))
    return Want(known(title), list(names), duration, explicit=bool(t.get("explicit")),
                by_uploader=artist is None and provider not in NAMES_ITS_SONGS)


def _title_score(want: list[str], side: str, explained: set[str]) -> tuple[float, list[str]]:
    """How well one side of an upload's title names the song: recall of the
    song's words, discounted for words the song doesn't have."""
    have = tokens(side)
    if want and _STOP.issuperset(want):
        # A song called "X" or "The" (#101). That word is in half of all titles, as in
        # "Nicky Jam x J. Balvin", so here it has to be the whole name.
        name = [w for w in tokens(_AFTER_NAME.sub(" ", side)) if w not in _NOISE]
        return float(name == want), []
    have = [w for w in have if w not in _STOP]
    if not want or not have:
        return 0.0, []
    hit = _hits(want, have)
    extra = [w for w in have if w not in _NOISE and w not in explained and not _YEAR.match(w)
             and not any(_same(w, x) for x in want)]
    recall = hit / len(want)
    precision = hit / (hit + 0.5 * len(extra)) if hit else 0.0
    return recall * precision, extra


def score(want: Want, cand: Candidate) -> Scored:
    """0–1: how sure we are that `cand` is `want`."""
    song, featured = _credits(_one_way(_name_of(want)))
    required = [w for w in tokens(song) if w not in _STOP and w not in _OPTIONAL and not _YEAR.match(w)]
    if not required:
        required = [w for w in tokens(song) if w not in _STOP] or tokens(want.title)
    artist_words = {w for a in [*want.artists, *featured] for w in tokens(a)} - _STOP
    channel = uploader_name(cand.channel)
    explained = artist_words | set(tokens(channel))

    # The upload's title, as "Artist - Song" or the other way round.
    c_song, c_artist = clean_title(cand.title, channel)
    c_song, c_featured = _credits(_one_way(c_song))
    explained |= {w for n in c_featured for w in tokens(n)}
    title, _ = _title_score(required, c_song, explained)
    by = c_artist or ""
    if c_artist:
        swapped, _ = _title_score(required, c_artist, explained | set(tokens(c_song)))
        if swapped * 0.9 > title:
            title, by = swapped * 0.9, c_song
        if (c_song.split() or [""])[0] in _VERSIONS:            # "Song - Live at Wembley"
            whole, _ = _title_score(required, f"{fold(c_artist)} {c_song}", explained)
            if whole > title:
                title, by = whole, ""
    if title < 0.5:
        return Scored(cand, title * 0.5, "title differs", "title")

    parts: list[tuple[float, float]] = [(title, 0.55)]
    why = [f"title {title:.2f}"]
    too_far = ""

    if want.duration and cand.duration:
        diff = abs(want.duration - cand.duration)
        # Spotify and YouTube disagree by a second or two; a music video's
        # intro, a sped-up cut or an extended mix is off by far more.
        if diff > max(12.0, want.duration * 0.10):
            too_far = f"length off by {diff:.0f}s"
        dur = 0.0 if too_far else 1.0 if diff <= 3 else 0.8 if diff <= 8 else 0.5 if diff <= 15 else 0.2
        parts.append((dur, 0.30))
        why.append(f"length ±{diff:.0f}s")

    everything = set(tokens(cand.title)) | set(tokens(channel))
    named = [set(tokens(a)) - _STOP for a in want.artists if a]
    artist_hit = any(words and words <= everything for words in named)
    if named:
        parts.append((1.0 if artist_hit else 0.0, 0.15))
        why.append("artist" if artist_hit else "artist not named")

    total = sum(s * w for s, w in parts) / sum(w for _, w in parts)
    differs = ""

    # The same title by someone else.
    others = {w for w in tokens(by) if w not in _STOP and w not in _NOISE and w not in _VERSIONS}
    known_as = artist_words | (set(tokens(channel)) if want.by_uploader else set())
    # (A name in another alphabet can't be compared: "宇多田ヒカル" is Utada Hikaru.)
    comparable = all(w.isascii() for w in others) == all(w.isascii() for w in artist_words)
    if named and not artist_hit and others and comparable and not any(_same(w, k) for w in others for k in known_as):
        total -= _OTHER_ARTIST
        why.append(f"by {by}")
        differs = "artist"

    # A different recording of the same song.
    song_words = set(tokens(want.title))
    version = _other_version(want, song, cand, artist_words)
    if version:
        total -= 0.4        # more than everything else together can make up for
        why.append(f"version: {version}")
        differs = "version"

    if want.explicit:
        censored = _CENSORED.search(fold(cand.title))
        if censored and not set(tokens(censored.group())) <= song_words | artist_words:
            total -= 0.3
            why.append(f"censored: {censored.group()}")

    if too_far:
        # Its other faults count as well: this was 0.3 whatever else was wrong, so a slowed
        # cut of another length came before one of the right length (#311).
        return Scored(cand, max(0.0, min(0.3, total)), too_far)

    # Tie-breaks: official audio over a video with a skit, a popular upload over a reupload.
    low = fold(cand.title + " " + cand.channel)
    if cand.channel.endswith(" - Topic") or "official audio" in low:
        total += 0.03
    if cand.views:
        total += 0.03 * min(1.0, math.log10(max(cand.views, 1)) / 7)

    # Without a length to go on, a short title alone is too easy to share.
    if not (want.duration and cand.duration) and not artist_hit and len(required) < 3:
        total = min(total, ACCEPT - 0.01)
        why.append("unconfirmed")
    return Scored(cand, max(0.0, min(1.0, total)), ", ".join(why), differs)


def best(want: Want, candidates: list[Candidate]) -> tuple[Scored | None, Scored | None]:
    """(the match to use or None, the closest candidate whatever its score)."""
    ranked = sorted((score(want, c) for c in candidates), key=lambda s: s.score, reverse=True)
    top = ranked[0] if ranked else None
    if top is not None and top.score >= ACCEPT:
        return top, top
    if top is not None:
        top.others = ranked[1:]
    return None, top


def difference(want: Want, cand: Candidate) -> str:
    """How this upload isn't quite the song, for a person who has to choose (src/to_check.py)."""
    said = []
    off = round(cand.duration - want.duration) if want.duration and cand.duration else 0
    if abs(off) > 3:            # the same song is a second or two off everywhere
        size = f"{abs(off)} s" if abs(off) < 100 else f"{round(abs(off) / 60)} min"
        said.append(f"{size} {'longer' if off > 0 else 'shorter'}")
    # Without the length: that ends the scoring before the rest is looked at
    scored = score(replace(want, duration=None), cand)
    song, featured = _credits(_one_way(_name_of(want)))
    version = _other_version(want, song, cand, {w for a in [*want.artists, *featured] for w in tokens(a)} - _STOP)
    if version:
        said.append(version)
    if scored.differs == "artist":
        said.append("another artist")
    elif not said and "artist not named" in scored.why:
        said.append("doesn’t name the artist")
    text = ", ".join(said)
    return text[:1].upper() + text[1:]
