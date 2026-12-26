"""Songs YouTube had something close for (#42)."""

import pytest

import web_app
from src import to_check
from src.match import Candidate, Want, best, difference
from src.state import DONE, FAILED, IGNORED, PENDING, UNAVAILABLE, StateStore
from tests.test_playlist_page import SET, library
from tests.test_web import client  # noqa: F401

WANT = Want("Glass Satellites (Live)", ["Kito Vance"], 222)
STUDIO = Candidate("https://www.youtube.com/watch?v=studio00001", "Kito Vance - Glass Satellites", "Kito Vance - Topic",
                   221, id="studio00001")
COVER = Candidate("https://www.youtube.com/watch?v=cover000001", "Other Guy - Glass Satellites live", "Basement Takes",
                  224, id="cover000001")
LONG = Candidate("https://www.youtube.com/watch?v=long0000001", "Kito Vance - Glass Satellites (Live)", "Kito Vance",
                 500, id="long0000001")
WRONG = Candidate("https://www.youtube.com/watch?v=wrong000001", "How to build a satellite", "DIY", 222,
                  id="wrong000001")


def test_the_closest_few_are_kept_and_nothing_else():
    found, closest = best(WANT, [WRONG, COVER, STUDIO, LONG])
    kept = to_check.worth_asking(closest)
    assert found is None and {c["id"] for c in kept} == {"studio00001", "cover000001", "long0000001"}
    assert kept[0]["score"] == max(c["score"] for c in kept) and kept[0]["duration"]


@pytest.mark.parametrize("candidates", [[], [WRONG], [LONG, WRONG],
                                        [Candidate("u", "Kito Vance - Glass Satellites (Live)", "Kito Vance", 222)]])
def test_nothing_is_asked_when_it_is_far_off_or_sure(candidates):
    assert to_check.worth_asking(best(WANT, candidates)[1]) == []


@pytest.mark.parametrize("cand, says", [
    (STUDIO, "Not live"), (COVER, "Another artist"), (LONG, "5 min longer"),
    (Candidate("u", "Kito Vance - Glass Satellites (slowed + reverb)", "x", 268), "46 s longer, reverb, slowed"),
    (Candidate("u", "Glass Satellites (Live)", "some channel", 222), "Doesn’t name the artist"),
    (Candidate("u", "Kito Vance - Glass Satellites (Live)", "Kito Vance", 221), "")])
def test_how_one_differs(cand, says):
    assert difference(WANT, cand) == says


CLOSE = [{"id": "studio00001", "url": STUDIO.url, "title": STUDIO.title, "channel": STUDIO.channel, "duration": 221,
          "score": 0.6}]


def test_the_list_and_none_of_these(client):  # noqa: F811
    root = web_app.DEFAULT_OUTPUT
    for link in (SET, SET + "-2"):          # one playlist under two links is one row
        st = library(root, ("One", "", UNAVAILABLE), ("Two", "", FAILED), ("Three", "", IGNORED), ("Four", "", PENDING),
                     ("Five", "(0005) Five.m4a", DONE), link=link)
        for t in st.ordered():
            if t["title"] != "Two":
                st.note(t["key"], close=CLOSE, duration_ms=222_000)
        st.save()
    [song] = client.get("/api/matches").json()
    assert (song["title"], song["playlist"], song["length"]) == ("One", "Mix", 222)
    assert song["candidates"][0]["url"] == STUDIO.url and song["candidates"][0]["length"] == 221
    body = {k: song[k] for k in ("folder", "provider", "key")} | {"do": "none"}
    assert client.post("/api/state/song", json=body).status_code == 200
    assert client.get("/api/matches").json() == []
    for st in StateStore(root).all():
        t = st.track("1")
        assert t["status"] == UNAVAILABLE and to_check.refused(t) == {"studio00001"}


def test_a_song_that_came_after_all_leaves_the_list(tmp_path):
    st = library(tmp_path, ("One", "", FAILED))
    st.note("1", close=CLOSE)
    st.mark("1", DONE, file=tmp_path / "Mix" / "(0001) One.m4a")
    assert "close" not in st.track("1") and to_check.songs(StateStore(tmp_path)) == []
