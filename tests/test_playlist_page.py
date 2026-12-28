"""A playlist's page: its songs by name and in order (#206), what is missing (#207), and their tags (#43)."""

import pytest

import web_app
from src.in_use import in_use
from src.playlist_page import records_of, rows, tags
from src.songfile import write_tags
from src.state import DONE, StateStore
from tests.test_web import client  # noqa: F401

SET = "https://soundcloud.com/a/sets/b"


def library(root, *songs, folder="Mix", link=SET):
    """A playlist on record, with files for the songs that have one: (title, file or "", status)."""
    st = StateStore(root).open("soundcloud", link)
    st.update_meta(name=folder, folder=folder, url=link)
    st.sync_tracks([{"key": str(i), "id": str(i), "index": i, "title": song[0]} for i, song in enumerate(songs, 1)])
    (root / folder).mkdir(parents=True, exist_ok=True)
    for i, (_, name, status) in enumerate(songs, 1):
        if name:
            (root / folder / name).write_bytes(b"x" * 1000)
        st.mark(str(i), status, file=root / folder / name if name else None, save=False)
    st.save()
    return st


def shown(root, folder="Mix"):
    return rows(root, (root / folder).iterdir(), records_of(StateStore(root), folder))


def test_songs_by_their_name_and_place(tmp_path):
    library(tmp_path, ("Static: Weather? [FREE DL]", "(0001) Static Weather.m4a", DONE), ("Not here", "", "failed"),
            ("Third", "(0003) Third.m4a", DONE))
    (tmp_path / "Mix" / "Found it somewhere.mp3").write_bytes(b"x")
    (tmp_path / "Mix" / "(0002) A stray.mp3").write_bytes(b"x")
    (tmp_path / "Mix" / "cover.jpg").write_bytes(b"x")
    assert [(r.number, r.title) for r in shown(tmp_path) if r.path] == [
        (1, "Static: Weather?"),        # as the song is called, not as a file may be
        (2, "A stray"), (3, "Third"), (None, "Found it somewhere")]


def test_a_title_the_record_got_mangled_comes_from_the_file(tmp_path):
    library(tmp_path, ("In\N{REPLACEMENT CHARACTER}z", "(0001) Inéz.m4a", DONE))
    assert [r.title for r in shown(tmp_path)] == ["Inéz"]


def test_a_folder_without_a_record_still_has_a_page(tmp_path):
    (tmp_path / "Old").mkdir()
    (tmp_path / "Old" / "0002 Up - Two.mp3").write_bytes(b"x")
    (tmp_path / "Old" / "0001 Up - One.mp3").write_bytes(b"x")
    assert [(r.number, r.title) for r in shown(tmp_path, "Old")] == [(1, "Up - One"), (2, "Up - Two")]


def test_a_playlist_under_two_links_shows_each_song_once(tmp_path):
    for link in (SET, SET + "-2"):
        library(tmp_path, ("One", "(0001) One.m4a", DONE), link=link)
    assert len(records_of(StateStore(tmp_path), "mix")) == 2
    assert [r.title for r in shown(tmp_path)] == ["One"]


def test_the_missing_ones_in_their_places_with_the_reason(tmp_path):
    st = library(tmp_path, ("One", "(0001) One.m4a", DONE), ("Two", "", "failed"), ("Three", "", "unavailable"),
                 ("Four", "", "pending"), ("Five", "(0005) Five.m4a", DONE), ("Six", "", "failed"))
    st.mark("6", "failed", error="Download failed")
    st.mark("3", "unavailable", error="")
    st.note("2", artists=["North Arcade", "Kito"])
    st.mark("2", "failed", error="This video is DRM protected")
    (tmp_path / "Mix" / "(0005) Five.m4a").unlink()             # deleted by hand
    assert [(r.number, r.title, r.status, r.artist, r.why) for r in shown(tmp_path)[1:]] == [
        (2, "Two", "failed", "North Arcade, Kito", "SoundCloud only streams it encrypted"),
        (3, "Three", "unavailable", "", "Gone at the source"),
        (4, "Four", "pending", "", "Still to do"),
        (5, "Five", "pending", "", "Its file is gone, so the next run downloads it again"),
        (6, "Six", "failed", "", "It failed without giving a reason")]


def test_the_page_says_how_much_is_there(client):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE), ("Two", "", "failed"),
            ("Three", "", "unavailable"))
    page = client.get("/playlist/Mix").text
    said = page[page.index('<p class="meta"'):page.index("</p>")]
    for word in ("1</span> of", "3</span> downloaded", "1</span> failed</a>", "1</span> gone at the source</a>"):
        assert word in said
    assert 'data-url="' + SET + '"' in page and "</svg>Resume</button>" in page
    assert page.count('class="song missing"') == 2 and "Missing" in page


def test_a_playlist_with_no_folder_yet_has_a_page_too(client):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "", "pending"))
    (web_app.DEFAULT_OUTPUT / "Mix").rmdir()
    page = client.get("/playlist/Mix")
    assert page.status_code == 200
    assert "</svg>Resume</button>" in page.text and 'id="play-all"' not in page.text


def test_a_complete_one_only_offers_to_look_for_more(client):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE))
    page = client.get("/playlist/Mix").text
    assert "</svg>Check for new</button>" in page and 'aria-label="Show" hidden>' in page


def _song(path, tags, suffix=".mp3"):
    """A file with real tags and no sound: only its tags are read here."""
    from mutagen.id3 import ID3
    ID3().save(path)
    write_tags(path, tags)
    return path


@pytest.mark.parametrize("gain, said", [
    ("", "Not levelled"), ("-3 (-4.5 dB; was -9.5 LUFS, peak -0.1 dBFS; target -14)", "Turned down 4.5 dB"),
    ("+2 (+3.0 dB; was -17.1 LUFS, peak -6.0 dBFS; target -14)", "Turned up 3.0 dB"),
    ("+0 (+0.0 dB; was -14.1 LUFS, peak -1.0 dBFS; target -14)", "Already right"),
    ("+0 (left as is: HE-AAC; target -14)", "Left as it is: HE-AAC")])
def test_a_song_says_what_the_phone_will_read(tmp_path, gain, said):
    song = _song(tmp_path / "(0005) One.mp3", {
        "TIT2": "One", "TSOT": "(0005) One", "TALB": "Mix", "TRCK": "5", "TXXX:MULTIMP3_GAIN": gain})
    assert tags(song) == [("Title", "One"), ("Sorts as", "(0005) One"), ("Album", "Mix"), ("Track", "5"),
                          ("Volume", said)]


def test_a_song_without_tags_says_so(tmp_path):
    song = _song(tmp_path / "x.mp3", {"TRCK": "5/12"})
    assert tags(song) == [("Title", "Not set"), ("Sorts as", "Not set, so by its title"), ("Album", "Not set"),
                          ("Track", "5 of 12"), ("Volume", "Not levelled")]


def test_only_songs_have_tags_to_ask_for(client):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE))
    (web_app.DEFAULT_OUTPUT / "Mix" / "cover.jpg").write_bytes(b"x")
    assert client.get("/api/files/Mix/%280001%29%20One.m4a/tags").json()["tags"][0] == ["Title", "Not set"]
    for path in ("Mix/cover.jpg", "Mix/gone.m4a", ".state/x.mp3", "../x.mp3"):
        assert client.get(f"/api/files/{path.replace('/', '%2F')}/tags").status_code == 404, path


MATCH = {"url": "https://www.youtube.com/watch?v=abc", "title": "One (Official Audio)", "channel": "Up", "score": 0.94}


def test_a_song_from_the_youtube_search_is_marked_with_its_video(client):  # noqa: F811
    st = library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE), ("Two", "(0002) Two.m4a", DONE))
    st.note("1", match=MATCH)
    st.save()
    page = client.get("/playlist/Mix").text
    assert page.count(" data-youtube data-provider=") == page.count('class="song-tag"') == 1
    assert 'From YouTube <span class="num">1</span>' in page and "Missing" not in page
    assert f'href="{MATCH["url"]}" target="_blank" rel="noopener noreferrer">One (Official Audio)</a>' in page
    assert "94% match" in page and "wrong song" not in page

    st.note("1", match={**MATCH, "url": "javascript:alert(1)", "heard": {"as": "Another <One>"}})
    st.save()
    page = client.get("/playlist/Mix").text
    assert "javascript:" not in page and "sounds like “Another &lt;One&gt;”" in page


def test_an_apple_music_playlist_isnt_all_marks(tmp_path):
    st = StateStore(tmp_path).open("applemusic", "https://music.apple.com/us/playlist/mix/pl.1")
    st.update_meta(name="Mix", folder="Mix")
    st.sync_tracks([{"key": "1", "id": "1", "index": 1, "title": "One", "artists": ["A"]}])
    (tmp_path / "Mix").mkdir()
    (tmp_path / "Mix" / "(0001) One.m4a").write_bytes(b"x")
    st.mark("1", DONE, file=tmp_path / "Mix" / "(0001) One.m4a", match=MATCH)
    [row] = shown(tmp_path)
    assert row.video and row.video["percent"] == 94 and not row.found


def _say(http, do, key, folder="Mix", provider="soundcloud"):
    return http.post("/api/state/song", json={"folder": folder, "provider": provider, "key": key, "do": do})


def test_a_song_can_be_ignored_for_good(client):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    library(root, ("One", "(0001) One.m4a", DONE), ("Two", "", "failed"), ("Three", "", "unavailable"))
    assert _say(client, "ignore", "2").json() == {"playlists": 1}
    page = client.get("/playlist/Mix").text
    said = page[page.index('<p class="meta"'):page.index("</p>")]
    assert "2</span> downloaded" in said and "failed" not in said and "1</span> ignored" in said
    assert 'Missing <span class="num">1</span>' in page and ">Stop ignoring</button>" in page
    # Nothing counts it, retries it, or brings it back with a reset
    [s] = StateStore(root).summaries()
    assert (s["total"], s["failed"], s["ignored"], s["left"]) == (2, 0, 1, 0)
    assert [t["title"] for r in client.get("/api/report/failed").json() for t in r["tracks"]] == ["Three"]
    assert client.post("/api/state/retry").json()["tracks"] == 1
    client.post("/api/state/reset")
    st = StateStore(root).all()[0]
    assert st.track("2")["status"] == "ignored" and st.track("1")["status"] == "pending"

    assert _say(client, "again", "2").status_code == 200
    assert StateStore(root).all()[0].track("2")["status"] == "pending"


def test_only_a_missing_song_can_be_ignored(client):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE), ("Two", "(0002) Two.m4a", DONE))
    assert _say(client, "ignore", "1").status_code == 404
    assert _say(client, "ignore", "9").status_code == _say(client, "ignore", "2", folder="Nope").status_code == 404
    assert _say(client, "delete", "1").status_code == 422
    # Thrown away on purpose: the next run would have fetched it again
    (web_app.DEFAULT_OUTPUT / "Mix" / "(0002) Two.m4a").unlink()
    assert _say(client, "ignore", "2").status_code == 200


def test_no_form_in_every_row(client):  # noqa: F811
    """Edge took 87 seconds for a page with 5,000 of them, hidden or not (#306)."""
    from web_app import DEFAULT_OUTPUT
    library(DEFAULT_OUTPUT, *[(f"Song {i}", "", "failed") for i in range(30)],
            *[(f"Tune {i}", f"({i:04d}) Tune {i}.mp3", DONE) for i in range(31, 61)])
    page = client.get("/playlist/Mix").text
    assert page.count('data-key="') == 60 and page.count("<form") == page.count("<template id") == 2


def test_ignoring_counts_in_both_records_of_a_playlist(client):  # noqa: F811
    for link in (SET, SET + "-2"):
        library(web_app.DEFAULT_OUTPUT, ("One", "(0001) One.m4a", DONE), ("Two", "", "failed"), link=link)
    assert _say(client, "ignore", "2").json() == {"playlists": 2}
    assert "Missing <span" not in client.get("/playlist/Mix").text


def test_nothing_is_ignored_while_a_run_writes_the_record(client):  # noqa: F811
    library(web_app.DEFAULT_OUTPUT, ("One", "", "failed"))
    with in_use(web_app.DEFAULT_OUTPUT):
        assert _say(client, "ignore", "1").status_code == 409
