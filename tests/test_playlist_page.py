"""A playlist's page: its songs by name, in the playlist's order (#206), and what is missing (#207)."""

import web_app
from src.playlist_page import records_of, rows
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
    said = page[page.index('<p class="meta">'):page.index("</p>")]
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
    assert "</svg>Check for new</button>" in page and 'id="filters"' not in page
