"""Scoring YouTube search results against the song a playlist wants.

The candidates are real: a flat `ytsearch` for one of the SoundCloud tracks
that failed with "This video is DRM protected" (Ryan C. produced it; on
YouTube it's Freddie Dredd's).
"""

import pytest

from src.match import ACCEPT, Candidate, Want, best, score, tokens

DARKO = [
    Candidate("u1", "Freddie Dredd - Darko (Official Video)", "Freddie Dredd", 110, 10947475),
    Candidate("u2", "Freddie Dredd - Darko (PROD. RYAN C)", "Underground Zone", 110, 307),
    Candidate("u4", "Freddie Dredd - Darko (Official Audio)", "Freddie Dredd", 109, 1134375),
    Candidate("u5", "FREDDIE DREDD - Darko (PROD. RYAN C)", "sᴋɪʟʟ火", 91, 569),
    Candidate("u6", "DARKO -  ROMANCE", "R y a n C e l s i u s ° S o u n d s", 172, 148173),
]


def test_finds_the_song_when_the_uploader_was_only_its_producer():
    found, _ = best(Want("Darko", ["Ryan C."], 110, by_uploader=True), DARKO)
    assert found is not None and "Darko" in found.candidate.title
    assert found.candidate.url in ("u1", "u2", "u4")


def test_length_rules_out_a_cut_and_a_same_named_song():
    want = Want("Darko", ["Ryan C."], 110, by_uploader=True)
    assert score(want, DARKO[3]).score < ACCEPT     # 19 s short
    assert score(want, DARKO[4]).score < ACCEPT     # another song called Darko


def test_without_a_length_a_short_title_needs_the_artist_too():
    want = Want("Darko", ["Ryan C."], None, by_uploader=True)
    assert score(want, DARKO[0]).score < ACCEPT     # right song, but nothing confirms it
    assert score(want, DARKO[4]).score < ACCEPT
    assert score(want, DARKO[1]).score >= ACCEPT    # credits the producer


def test_a_different_version_is_not_the_song():
    want = Want("Blinding Lights", ["The Weeknd"], 200)
    assert score(want, Candidate("x", "The Weeknd - Blinding Lights (Slowed + Reverb)", "edits", 205)).score < ACCEPT
    assert score(want, Candidate("x", "The Weeknd - Blinding Lights (Live at the Grammys)", "TW", 201)).score < ACCEPT
    assert score(want, Candidate("x", "Blinding Lights", "The Weeknd - Topic", 201)).score >= ACCEPT


def test_a_remix_is_fine_when_the_song_is_the_remix():
    want = Want("Turn On The Lights again.. (Fred again.. Remix)", ["Swedish House Mafia"], 245)
    c = Candidate("x", "Swedish House Mafia - Turn On The Lights again.. (Fred again.. Remix)", "SHM", 244)
    assert score(want, c).score >= ACCEPT


def test_credits_and_remaster_tags_dont_count_against_a_match():
    want = Want("Bohemian Rhapsody - Remastered 2011", ["Queen"], 355)
    video = Candidate("x", "Queen – Bohemian Rhapsody (Official Video Remastered)", "Queen Official", 359)
    assert score(want, video).score >= ACCEPT
    feat = Want("Stay (with Justin Bieber)", ["The Kid LAROI", "Justin Bieber"], 141)
    audio = Candidate("x", "The Kid LAROI, Justin Bieber - STAY (Official Audio)", "TKL", 142)
    assert score(feat, audio).score >= ACCEPT


def test_the_same_title_by_someone_else_is_not_the_song():
    want = Want("Love", ["Artist"], 200)
    for title in ("Other Guy - Love", "Other Guy - Love (Official Video)", "Love - Other Guy"):
        assert score(want, Candidate("x", title, "Other Guy", 200, 50_000_000)).score < ACCEPT, title
    # Named in any way at all, or not named: nothing against it.
    for title, channel in (("Artist & Other Guy - Love", "x"), ("Other Guy - Love (feat. Artist)", "x"),
                           ("Other Guy - Love", "Artist"), ("Artists - Love", "x"), ("Love", "x"),
                           ("Love - Official Audio", "x")):
        assert score(want, Candidate("x", title, channel, 200)).score >= ACCEPT, title


def test_a_name_in_another_alphabet_isnt_someone_else():
    want = Want("First Love", ["宇多田ヒカル"], 257)
    assert score(want, Candidate("x", "Utada Hikaru - First Love", "x", 257)).score >= ACCEPT


def test_an_uploader_who_isnt_the_artist_is_no_surprise_on_soundcloud():
    want = Want("Darko", ["Ryan C."], 110, by_uploader=True)
    assert score(want, DARKO[0]).score >= ACCEPT                    # on the artist's own channel
    reupload = Candidate("x", "Freddie Dredd - Darko", "some channel", 110)
    assert score(want, reupload).score < ACCEPT                     # nobody vouches for this one


@pytest.mark.parametrize("title, fine", [
    ("Artist - Song", True), ("Artist - Song (Explicit)", True), ("Artist - Song (Uncensored)", True),
    ("Artist - Song (Clean)", False), ("Artist - Song [Radio Edit]", False), ("Artist - Song (Radio Version)", False),
    ("Artist - Song (No Swearing)", False), ("Artist - Song CLEAN", False), ("Artist - Song (Censored)", False),
])
def test_an_explicit_song_isnt_replaced_by_its_clean_cut(title, fine):
    upload = Candidate("x", title, "Artist", 200, 1_000_000)
    assert (score(Want("Song", ["Artist"], 200, explicit=True), upload).score >= ACCEPT) is fine
    if "Censored" not in title and "Swearing" not in title:
        assert score(Want("Song", ["Artist"], 200), upload).score >= ACCEPT        # no swearing to lose


def test_clean_in_the_songs_own_name_is_just_its_name():
    clean = Want("Clean", ["Someone"], 200, explicit=True)
    assert score(clean, Candidate("x", "Someone - Clean", "Someone", 200)).score >= ACCEPT
    bandit = Want("Rather Be", ["Clean Bandit"], 227, explicit=True)
    assert score(bandit, Candidate("x", "Clean Bandit - Rather Be", "Clean Bandit", 228)).score >= ACCEPT
    edit = Want("Song - Radio Edit", ["Artist"], 200, explicit=True)
    assert score(edit, Candidate("x", "Artist - Song (Radio Edit)", "Artist", 200)).score >= ACCEPT


def test_song_and_artist_the_other_way_round():
    want = Want("Darko", ["Freddie Dredd"], 110)
    assert score(want, Candidate("x", "Darko - Freddie Dredd", "someone", 110)).score >= ACCEPT


def test_accents_and_case_dont_matter():
    want = Want("Inéz", ["Someone"], 180)
    assert score(want, Candidate("x", "SOMEONE - INEZ", "Someone", 181)).score >= ACCEPT


def test_nothing_to_choose_from():
    assert best(Want("Song", ["A"], 100), []) == (None, None)


def test_a_second_query_leaves_out_what_youtube_wont_search_for():
    assert Want("Phonk Fucker", ["Faceless 1-7"], 93).queries == ["Faceless 1-7 Phonk Fucker", "Faceless 1-7 Phonk"]
    assert Want("Darko", ["Ryan C."], 110).queries == ["Ryan C. Darko"]


def test_a_later_query_names_all_the_artists():
    want = Want("Just The Way You Are", ["Milky", "Mall Grab"], 160)
    assert want.queries == ["Milky Just The Way You Are", "Milky Mall Grab Just The Way You Are"]
    # Not when the title names them already, and never a whole festival
    assert Want("Song (feat. Juno)", ["Mara Ellis", "Juno"]).queries == ["Mara Ellis Song (feat. Juno)"]
    assert Want("Song", list("ABCDEF")).queries == ["A Song", "A B C D Song"]
    assert Want("Fucking Song", ["Mara", "Juno"]).queries == ["Mara Fucking Song", "Mara Song", "Mara Juno Song"]


def test_re_mastered_is_remastered_but_a_re_edit_is_not_the_song():
    # SoundCloud has "World On Fire (Re-Mastered)"; "re" and "mastered" each
    # counted as a missing word, and the right upload 10 s apart was refused.
    upload = Candidate("u", "The Royal Concept - World On Fire", "The Royal Concept", 210)

    def got(title):
        return score(Want(title, ["The Royal Concept"], 200), upload).score

    plain = got("World On Fire (Remastered)")
    assert plain >= ACCEPT
    assert got("World On Fire (Re-Mastered)") == got("World On Fire (Re Mastered)") == got(
        "World On Fire (Re-Master)") == plain
    assert got("World On Fire (Re-Edit)") < plain and got("World On Fire (Re-Rub)") < ACCEPT


@pytest.mark.parametrize("version", ["Demo", "Unplugged", "Reprise", "Live Session", "Acoustic Sessions", "Stripped",
                                     "Medley", "Ao Vivo", "En Vivo", "En Directo", "RMX", "1 Hours"])
def test_every_word_for_another_recording_counts(version):
    want = Want("Some Song", ["Artist"], 200)
    assert score(want, Candidate("u", f"Artist - Some Song ({version})", "Artist", 200)).score < ACCEPT
    # ...unless it is the one that was asked for, and then only that one is
    want = Want(f"Some Song ({version})", ["Artist"], 200)
    assert score(want, Candidate("u", f"Artist - Some Song ({version})", "Artist", 200)).score >= ACCEPT
    assert score(want, Candidate("u", "Artist - Some Song", "Artist", 200)).score < ACCEPT


def test_live_in_the_songs_own_name_is_not_a_live_version():
    want = Want("Live Forever", ["Oasis"], 276)
    assert score(want, Candidate("u", "Oasis - Live Forever (Official Video)", "Oasis", 276)).score >= ACCEPT
    assert score(want, Candidate("u", "Oasis - Live Forever (Live at Knebworth)", "Oasis", 276)).score < ACCEPT
    for title in ("Live Forever - Live at Knebworth", "Live Forever (Live)"):
        want = Want(title, ["Oasis"], 276)
        assert score(want, Candidate("u", "Oasis - Live Forever (Live at Knebworth) [Live Video]", "Oasis",
                                     276)).score >= ACCEPT
    # Nor is it in the band's
    want = Want("Lightning Crashes", ["Live"], 325)
    assert score(want, Candidate("u", "Live - Lightning Crashes", "LIVE", 325)).score >= ACCEPT
    assert score(want, Candidate("u", "Live - Lightning Crashes (Live)", "LIVE", 325)).score < ACCEPT


def test_the_same_version_in_other_words_is_the_song():
    want = Want("Llorarás - En Vivo", ["Oscar"], 240)
    assert score(want, Candidate("u", "Oscar - Llorarás (Live in Caracas)", "Oscar", 240)).score >= ACCEPT
    assert score(want, Candidate("u", "Llorarás - En Vivo", "Oscar - Topic", 240)).score >= ACCEPT
    want = Want("Song (Slowed + Reverb)", ["Artist"], 240)
    assert score(want, Candidate("u", "Artist - Song (slowed)", "Artist", 240)).score >= ACCEPT


def test_hindi_and_thai_words_keep_their_vowels():
    # As consonants alone the second was all but the same, and scored 0.88
    want = Want("तुम ही हो", ["Arijit Singh"], 260)
    assert score(want, Candidate("u", "Arijit Singh - तुम ही हो (Official Video)", "T-Series", 260)).score >= ACCEPT
    assert score(want, Candidate("u", "Arijit Singh - तुम से हो", "T-Series", 266)).score < ACCEPT
    assert tokens("किसी से") == ["किसी", "से"] and tokens("สบายดี") == ["สบายดี"]
    # Accents, emoji and apostrophes are as they were
    assert tokens("Beyoncé’s ❤️ Señor_X 'n' Ёлка 1️⃣") == ["beyonces", "senor", "x", "n", "елка", "1"]
    assert tokens("أحبك") == tokens("احبك")


def test_a_song_called_x_can_be_found():
    want = Want("X", ["Nicky Jam", "J Balvin"], 174)
    for title in ("Nicky Jam x J. Balvin - X (EQUIS) | Video Oficial", "X - Nicky Jam & J Balvin", "X"):
        assert score(want, Candidate("u", title, "NickyJamTV", 174)).score >= ACCEPT, title
    for title in ("Nicky Jam x J. Balvin - Otra Vez", "Nicky Jam x J Balvin", "Nicky Jam x J Balvin Otra Vez"):
        assert score(want, Candidate("u", title, "NickyJamTV", 174)).score < ACCEPT, title
    assert score(Want("A", ["Someone"], 100), Candidate("u", "Someone - A", "Someone", 100)).score >= ACCEPT


def test_only_swear_words_are_left_out_of_the_second_query():
    for artist, title in (("Herbie Hancock", "Watermelon Man"), ("Bruce Dickinson", "Tears of the Dragon"),
                          ("The Pussycat Dolls", "Buttons"), ("Takeshita", "Peacock in Scunthorpe")):
        assert Want(title, [artist]).queries == [f"{artist} {title}"]
    for word in ("Fucking", "Motherfucker", "F*ck", "Bullshit", "Bitches", "Niggas", "Pussy", "Dick", "Whore"):
        assert Want(f"One {word} Song", ["Artist"]).queries == [f"Artist One {word} Song", "Artist One Song"]
    # An artist whose name is one keeps it for as long as it may help
    assert Want("Bitch Song", ["Pussy Riot"]).queries == ["Pussy Riot Bitch Song", "Pussy Riot Song", "Riot Song"]
