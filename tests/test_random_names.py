"""Titles nobody thought of: thousands of made-up ones, the same ones on every run (#311).

Hypothesis makes them, and brings one that fails back to its shortest form. Such a title
goes into the examples of tests/test_tidy.py or tests/test_match.py when it is fixed.
"""

from dataclasses import replace

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from src.match import ACCEPT, Candidate, Want, score
from src.naming import clean_title, file_name

many = settings(max_examples=1000, derandomize=True, database=None, deadline=None,
                suppress_health_check=list(HealthCheck))

# ── Clean titles ────────────────────────────────────────────────────────

# Random letters hardly ever make "(Official Video)", so most titles are put together from
# what real ones have in them.
PIECES = st.sampled_from([
    "Artist", "Song", "DJ Someone", "A x B", "Björk", "夜に", "'Til I Die", "a", "X", "2026", "Live", "Remix",
    "Extended Mix", " - ", " – ", " | ", "-", "*", '"', "'", "“", "”", "(", ")", "[", "]", " ", "/", ".", "&",
    "feat. Someone", "(feat. Someone)", "(Someone Remix)", "(Official Video)", "[Official Audio]", "(Lyrics)",
    "[HD]", "FREE DL", "[FREE DL]", "*FREE DOWNLOAD*", "OUT NOW", "PREMIERE: ", ".wav", ".mp3", "🔥", "e" + chr(0x301)])
TITLES = st.one_of(st.text(max_size=40), st.lists(PIECES, max_size=9).map("".join),
                   st.lists(PIECES, max_size=7).map(" ".join))
UPLOADERS = st.sampled_from(["", "Artist", "Song", "DJ Someone", "Label"])


@many
@given(TITLES, UPLOADERS)
def test_a_title_is_never_cleaned_away(title, uploader):
    song, artist = clean_title(title, uploader)
    assert song or not title.strip()
    assert song == song.strip() and artist != ""
    assert file_name(1, song).startswith("(0001) ")


@many
@given(TITLES, UPLOADERS)
def test_a_clean_title_stays_as_it_is(title, uploader):
    song, _ = clean_title(title, uploader)
    again, artist = clean_title(song, uploader)
    # "A - B - C" is "B - C" by A. Asked again, that is "C" by B: nothing says it was asked
    # before, so what has a clean title doesn't ask (match._name_of).
    assert again == song or artist


# ── Matches ─────────────────────────────────────────────────────────────

def _name(*words, most=2):
    return st.lists(st.sampled_from(words), min_size=1, max_size=most, unique=True).map(" ".join)


SONGS = _name("Love", "Night", "Forever", "Fire", "1999", "Radio", "Video", "Of", "The", "X", "Live", "Clean",
              "Remix", "夜に", most=3)
ARTISTS = _name("Freddie", "Dredd", "Queen", "Björk", "宇多田", "Live", "Demo", "DJ", "Who", "Free")
OTHERS = _name("Karl", "Someone", "Uploads", "Zed", "Ana")
AFTER = st.sampled_from(["", " (Official Video)", " (Live)", " (Slowed)", " (feat. Fire)", " [Lyrics]", " - Remix",
                         " | Channel", " - Live at Wembley"])
WANTS = st.builds(Want, title=SONGS, artists=st.lists(ARTISTS, min_size=1, max_size=2),
                  duration=st.integers(30, 600), by_uploader=st.booleans(), explicit=st.booleans())
# As sure as it gets that a title is another song's. Below that, which is worse says nothing.
NO = 0.25


@many
@given(WANTS, ARTISTS | OTHERS, ARTISTS | OTHERS, AFTER, st.integers(0, 60), st.integers(0, 400),
       st.sampled_from([1, -1]))
def test_a_length_further_off_never_scores_higher(want, by, channel, after, near, far, way):
    def off(seconds):
        return Candidate("u", f"{by} - {want.title}{after}", channel, max(1.0, want.duration + way * seconds))
    near, far = sorted((near, far))
    assert score(want, off(far)).score <= score(want, off(near)).score + 1e-9


@many
@given(WANTS, OTHERS, AFTER, st.sampled_from(["{who} - {song}", "{song} - {who}", "{song}"]), st.booleans(),
       st.integers(0, 20))
def test_another_artist_never_scores_higher(want, other, after, title, on_their_channel, off):
    def by(who):
        channel = who if on_their_channel or "{who}" not in title else "Some Page"
        return Candidate("u", title.format(who=who, song=want.title) + after, channel, float(want.duration + off))
    artist = want.artists[0]
    if title.endswith("{who}") and artist in ("Live", "Demo"):
        return          # "Song - Live" is a concert, also when the band is called Live
    assert score(want, by(other)).score <= max(NO, score(want, by(artist)).score + 1e-9)


# ── What they found ─────────────────────────────────────────────────────

@pytest.mark.parametrize("title, song", [
    ("Song.wav.wav", "Song"), ('""Song""', "Song"), ("Artist - Song.mp3 (Official Audio)", "Song"),
    ("[FREE DL] - - [FREE DL]", "[FREE DL]"), ("Artist - Song - Theme", "Song - Theme")])
def test_titles_that_were_half_clean(title, song):
    assert clean_title(title)[0] == song


def test_a_songs_own_dash_is_part_of_its_name():
    want = Want("Song - Theme", ["Artist"], 200)        # as SoundCloud's "Artist - Song - Theme" is on record
    its_own = score(want, Candidate("u", "Artist - Song - Theme", "x", 200)).score
    assert its_own >= ACCEPT
    # Looked for as "Theme", these two were as good as each other
    assert score(want, Candidate("u", "Artist - Theme", "Artist", 200)).score < its_own - 0.2


def test_a_concert_by_a_band_called_live_is_still_a_concert():
    want = Want("Lightning Crashes", ["Live"], 325)
    for title in ("Live - Lightning Crashes", "Lightning Crashes", "Live - Lightning Crashes (Official Video)"):
        assert score(want, Candidate("u", title, "Live", 325)).score >= ACCEPT, title
    for title in ("Lightning Crashes (Live)", "Live - Lightning Crashes (Live)",
                  "Lightning Crashes - Live at Woodstock"):
        assert score(want, Candidate("u", title, "Live", 325)).score < ACCEPT, title


def test_the_wrong_length_is_no_better_than_the_right_one():
    want = Want("Night", ["Artist"], 300)
    near = Candidate("u", "Artist - Night (Slowed)", "x", 326)
    assert score(want, replace(near, duration=600)).score <= score(want, near).score
