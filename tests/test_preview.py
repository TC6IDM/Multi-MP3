"""What a run would do, without doing it (#34)."""

import json
import os
import time
from pathlib import PureWindowsPath

import pytest

import main
import web_app
from src import preview as preview_module
from src.downloaders.spotify import SpotifyDownloader
from src.downloaders.ytdlp_engine import YtDlpEngine
from src.preview import Plan, Preview, as_text, copy_of, summary
from src.state import StateStore
from tests.test_engine import LINK as SET
from tests.test_engine import FakeYdl, make_engine, playlist_info
from tests.test_spotify_state import LINK as SPOTIFY
from tests.test_spotify_state import FakeSpotdl, run_spotify, songs
from tests.test_web import client  # noqa: F401


def snapshot(root):
    """Everything in a folder: names, contents and dates."""
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
            for p in root.rglob("*") if p.is_file() or not any(p.iterdir())}


@pytest.fixture
def sources(monkeypatch):
    """What Spotify and SoundCloud answer now: {link: songs}. Downloading isn't in it."""
    answers, asked = {}, []

    def spotdl(self, link, on_progress=None, on_songs=None):
        asked.append(link)
        reply = on_songs(answers[link])
        assert reply == {"abort": True}
        return 1, self.output_dir / "none.txt"

    def resolve(self, pl):
        asked.append(pl.link)
        info = answers[pl.link]
        if isinstance(info, Exception):
            pl.error = str(info)
            return None
        return info, info["title"]

    monkeypatch.setattr(SpotifyDownloader, "download", spotdl)
    monkeypatch.setattr(SpotifyDownloader, "keeps_a_record", staticmethod(lambda: True))
    monkeypatch.setattr(YtDlpEngine, "_resolve", resolve)
    monkeypatch.setattr(YtDlpEngine, "_get_ready", lambda self: setattr(self, "run_started", time.time()))
    monkeypatch.setattr(YtDlpEngine, "_work", lambda *a: pytest.fail("a dry run started downloading"))
    answers["asked"] = asked
    return answers


@pytest.fixture
def two_songs(tmp_path):
    """T1 and T2 of the SoundCloud set, downloaded. Before `sources`, which forbids that."""
    engine, store = make_engine(tmp_path, FakeYdl(tmp_path, {}), n=2)
    engine.run([SET])
    return store


def look(root, **links):
    found = Preview(root, links)
    found.run()
    assert not found.error and not found.running
    return found


def test_it_says_what_the_next_run_then_does(tmp_path, monkeypatch):
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs(4)))
    for p in (tmp_path / "PL").glob("*.mp3"):           # not from this very minute
        os.utime(p, (time.time() - 3600,) * 2)
    # Song 2 left, 5 and 6 are new, so 3 and 4 move up
    now = [{**s, "list_position": i} for i, s in enumerate([s for s in songs(6) if s["name"] != "Song 2"], 1)]
    before = snapshot(tmp_path)

    with monkeypatch.context() as m:
        m.setattr(SpotifyDownloader, "download", lambda self, link, on_progress, on_songs: (on_songs(now) and 1, None))
        m.setattr(SpotifyDownloader, "keeps_a_record", staticmethod(lambda: True))
        [plan] = look(tmp_path, spotify=[SPOTIFY]).plans()
    assert snapshot(tmp_path) == before
    assert (plan.name, plan.download, plan.copy, plan.renamed) == ("PL", 2, 0, 2)
    assert plan.songs == ["Song 5", "Song 6"] and plan.removed == ["Song 2"]
    assert plan.megabytes == pytest.approx(6)           # two of three minutes

    fake = FakeSpotdl(tmp_path / "PL", now)
    run_spotify(tmp_path, fake)
    assert fake.downloaded == ["id5", "id6"]
    assert [p.name for p in (tmp_path / "_removed" / "PL").iterdir()] == ["(0002) Song 2.mp3"]
    assert sorted(p.name for p in (tmp_path / "PL").glob("*.mp3"))[1:3] == ["(0002) Song 3.mp3", "(0003) Song 4.mp3"]


def test_every_service_and_a_song_that_is_new_twice(tmp_path, two_songs, sources):
    before = snapshot(tmp_path)
    other = "https://soundcloud.com/a/sets/other"
    third = "https://soundcloud.com/a/sets/third"
    broken = "https://soundcloud.com/a/sets/broken"
    sources |= {SET: playlist_info(2), other: {**playlist_info(3), "title": "Other"},
                third: {**playlist_info(3), "title": "Third"}, broken: OSError("no internet"),
                SPOTIFY: songs(1)}
    found = look(tmp_path, spotify=[SPOTIFY], soundcloud=[SET, other, third, broken])
    assert snapshot(tmp_path) == before
    pl, same, one, two, bad = found.plans()             # in the order of the links
    assert pl.download == 1 and same.nothing
    assert (one.copy, one.download) == (2, 1)           # T1 and T2 are there, T3 is new
    assert (two.copy, two.download) == (3, 0)           # and T3 comes from Other by then
    assert (bad.state, bad.error) == ("unread", "no internet")
    said = found.as_dict()
    assert said["summary"] == ("Download 2 songs, about 6 MB. Copy 5 from another playlist. "
                               "1 playlist couldn't be read.")
    assert said["asked"] == len(said["playlists"]) == 5
    text = as_text(found.plans(), {"spotify": "Spotify", "soundcloud": "SoundCloud"})
    assert "SoundCloud: Other — 1 to download · 2 copied from another playlist\n    + T3" in text
    assert "1 playlist is up to date" in text


def test_a_gone_playlist_is_not_asked_for(tmp_path, two_songs, sources):
    st = two_songs.open("soundcloud", SET)
    st.update_meta(gone_at=time.time())
    st.save()
    sources |= {SPOTIFY: songs(1)}
    gone = look(tmp_path, soundcloud=[SET], spotify=[SPOTIFY]).plans()[0]
    assert gone.state == "gone" and gone.name == "Test Set" and sources["asked"] == [SPOTIFY]


def test_a_spotify_title_is_not_cleaned_like_an_uploads(tmp_path, sources):
    sources |= {SPOTIFY: [{**songs(1)[0], "name": 'Back in Time - featured in "Men In Black 3"'}]}
    assert look(tmp_path, spotify=[SPOTIFY]).plans()[0].songs == ['Back in Time - featured in "Men In Black 3"']


def test_a_spotdl_that_would_just_download_is_never_started(tmp_path, monkeypatch):
    monkeypatch.setattr(SpotifyDownloader, "keeps_a_record", staticmethod(lambda: False))
    monkeypatch.setattr(SpotifyDownloader, "download", lambda *a, **k: pytest.fail("started"))
    [plan] = look(tmp_path, spotify=[SPOTIFY]).plans()
    assert plan.state == "unread" and "environment of its own" in plan.error


def test_the_copy_has_names_and_dates_and_no_way_out(tmp_path):
    real, elsewhere = tmp_path / "downloads", tmp_path / "elsewhere.mp3"
    song = real / "PL" / "(0001) Song.m4a"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"music")
    os.utime(song, (1_700_000_000, 1_700_000_000))
    (real / "PL" / "cover.jpg").write_bytes(b"x")
    (real / ".partial" / "youtube").mkdir(parents=True)
    (real / ".partial" / "youtube" / "half.m4a").write_bytes(b"x")
    elsewhere.write_bytes(b"mine")
    record = real / ".state" / "youtube" / "a-1.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"folder": "../x",
                                  "tracks": {"1": {"file": str(elsewhere)}, "2": {"file": "PL/a.mp3"}},
                                  "removed": {"3": {"file": "../elsewhere.mp3"}}}), encoding="utf-8")
    with copy_of(real) as copy:
        assert [str(p.relative_to(copy)) for p in copy.rglob("*.m4a")] == [os.path.join("PL", song.name)]
        there = copy / "PL" / song.name
        assert (there.stat().st_size, there.stat().st_mtime) == (0, 1_700_000_000)
        assert not list(copy.rglob("*.jpg"))
        data = json.loads((copy / ".state" / "youtube" / "a-1.json").read_text(encoding="utf-8"))
        assert (data["folder"], data["tracks"]["1"]["file"], data["removed"]["3"]["file"]) == ("", "", "")
        assert data["tracks"]["2"]["file"] == "PL/a.mp3"
    assert not copy.exists() and song.read_bytes() == b"music"


@pytest.mark.skipif(os.name != "nt", reason="only Windows drops the space")
def test_a_folder_whose_name_ends_in_a_space_is_copied_as_it_is(tmp_path):
    mine = preview_module._exact(tmp_path) + "\\Mine "
    os.mkdir(mine)
    with open(f"{mine}\\(0001) A.mp3", "wb"):
        pass
    with copy_of(tmp_path) as copy:
        assert (copy / "Mine " / "(0001) A.mp3").is_file()
    assert not copy.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows has two forms for it")
def test_songs_on_a_network_drive_are_found():
    """Its copy came out empty, so every song was going to be downloaded (#307)."""
    assert preview_module._exact(PureWindowsPath(r"C:\Songs")) == r"\\?\C:\Songs"
    assert preview_module._exact(PureWindowsPath(r"\\nas\music\Songs")) == r"\\?\UNC\nas\music\Songs"


def test_names_are_cut_for_the_real_folder(tmp_path, monkeypatch):
    from src import songfile
    monkeypatch.setattr(songfile, "PATH_LIMIT", 259)
    real = tmp_path / ("x" * 90)
    real.mkdir()
    with copy_of(real) as copy:
        assert songfile.fit_name("a" * 300, copy / "PL") == songfile.fit_name("a" * 300, real.resolve() / "PL")


def test_stop_leaves_nothing_behind(tmp_path, sources, monkeypatch):
    made = []
    real = preview_module.tempfile.mkdtemp
    monkeypatch.setattr(preview_module.tempfile, "mkdtemp", lambda **k: made.append(real(**k)) or made[-1])
    found = Preview(tmp_path, {"soundcloud": [SET]})
    found.cancel.set()
    found.run()
    assert found.plans() == [] and sources["asked"] == [] and made and not os.path.exists(made[0])


def test_the_sentences():
    assert summary([Plan("spotify", "a", "A")]) == "Everything is up to date."
    assert summary([Plan("spotify", "a", "A", state="unread")]) == "Nothing to download. 1 playlist couldn't be read."
    big = Plan("spotify", "a", "A", download=400, megabytes=1400, restored=1, removed=["x", "y"])
    assert summary([big]) == ("Download 400 songs, about 1.4 GB. Move 2 songs that left their playlist to _removed. "
                              "Put 1 song back from _removed.")


def test_the_command_line(tmp_path, sources, monkeypatch, capsys):
    sources |= {SPOTIFY: songs(12)}
    (tmp_path / "few.txt").write_text(SPOTIFY, encoding="utf-8")
    out = tmp_path / "out"

    def run(*args):
        monkeypatch.setattr("sys.argv", ["main.py", str(tmp_path / "few.txt"), str(out), "--dry-run", *args])
        with pytest.raises(SystemExit) as e:
            main.main()
        return e.value.code, capsys.readouterr().out

    code, said = run()
    assert code == 0 and "Spotify: PL — 12 to download" in said and "+ Song 10\n      and 2 more" in said
    assert not out.exists() or not list(out.rglob("*"))
    assert run("--providers", "youtube") == (0, "No links to look at.\n")


def test_the_page_asks_and_follows(client, sources, monkeypatch):  # noqa: F811
    sources |= {SPOTIFY: songs(2)}
    body = {"links": SPOTIFY, "providers": ["spotify"]}
    assert client.post("/api/preview", json={**body, "providers": ["youtube"]}).status_code == 400
    p = client.post("/api/preview", json=body).json()
    until = time.time() + 20
    while p["running"] and time.time() < until:
        time.sleep(0.05)
        p = client.get(f"/api/preview/{p['id']}").json()
    assert p["summary"] == "Download 2 songs, about 6 MB."
    assert p["playlists"][0]["details"] == "2 to download" and p["playlists"][0]["songs"] == ["Song 1", "Song 2"]
    assert not StateStore(web_app.DEFAULT_OUTPUT).all()

    assert client.delete(f"/api/preview/{p['id']}").json() == {"ok": True}
    assert client.get(f"/api/preview/{p['id']}").json()["stopped"]
    assert client.get("/api/preview/other").status_code == 404
    client.post("/api/jobs", json=body)
    r = client.post("/api/preview", json=body)
    assert r.status_code == 409 and "when it is done" in r.json()["detail"]
