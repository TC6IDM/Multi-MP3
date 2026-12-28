"""Names and disks that are out of the ordinary, tried on purpose (#303)."""

import errno
import logging
import os
import shutil
import unicodedata
from pathlib import Path

import pytest
import yt_dlp
from yt_dlp.utils import DownloadError

from src import finisher, folders
from src.chosen import what_went_wrong
from src.downloaders import spotify, spotify_lane, ytdlp_engine
from src.downloaders.ytdlp_engine import classify
from src.folders import usable_folder
from src.models import CODE_FAILED, CODE_OK, CODE_PARTIAL
from src.naming import clean_title
from src.state import PENDING, StateStore
from src.try_again import note_failure
from src.utils import disk_is_full
from tests.test_engine import LINK, FakeYdl, make_engine, playlist_info
from tests.test_spotify_state import LINK as SPOTIFY
from tests.test_spotify_state import FakeSpotdl, _mkdir_raw, make_coord, old_file, run_spotify, songs
from tests.test_tidy import _mp3

CAFE = "Caf" + chr(0xE9) + " del Mar"
NFC, NFD = unicodedata.normalize("NFC", CAFE), unicodedata.normalize("NFD", CAFE)
TITLES = ["🔥🔥🔥", "💀", "...", "???", "!!!", "—", "CON", "nul", "COM1.mp3", "Song.", "Song ", "AUX.txt",
          'a/b\\c:d*e?f"g<h>i|j', NFC, NFD, "L" * 300, "🎧" * 120, "tab\there\nnewline", "%(title)s 100%",
          "(0007) Seven", "ends with dots...", "."]
FULL = OSError(errno.ENOSPC, "No space left on device")


# ── Songs ────────────────────────────────────────────────────────────

class BytesOfTheirOwn(FakeYdl):
    """Every song's file says whose it is, so a mix-up shows."""

    def process_ie_result(self, entry, download=True, extra_info=None):
        self.calls.append(entry["id"])
        path = self.root / f"{extra_info['playlist_index']:04d} x.mp3"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry["id"].encode())
        return {"title": entry["title"], "requested_downloads": [{"filepath": str(path)}]}


def _run(root, titles):
    """A run of a playlist with these (id, title) pairs. What was downloaded, and the files by song."""
    fake = BytesOfTheirOwn(root, {})
    engine, store = make_engine(root, fake, workers=1)
    info = {**playlist_info(0), "entries": [{"_type": "url", "url": f"https://api-v2.soundcloud.com/tracks/{i}",
                                             "id": i, "title": t} for i, t in titles]}
    engine._resolve = lambda pl: (info, "Set")          # type: ignore[method-assign]
    [result] = engine.run([LINK])
    assert result.code == CODE_OK
    st = store.open("soundcloud", LINK)
    return fake.calls, {t["key"]: st.file_path(t) for t in st.ordered()}


def test_every_odd_title_keeps_its_own_file(tmp_path):
    titles = [(str(100 + i), t) for i, t in enumerate(TITLES)]
    for order, fetched in ((titles, 22), (titles, 0), (titles[::-1], 0), (titles[::2], 0), (titles, 0)):
        calls, files = _run(tmp_path, order)
        assert len(calls) == fetched and len(files) == len(order)
        assert all(path.read_bytes().endswith(key.encode()) for key, path in files.items())
        assert len(set(files.values())) == len(order)
    names = {key: path.name for key, path in files.items()}
    assert names["100"] == "(0001) 🔥🔥🔥.mp3" and names["105"] == "(0006) —.mp3" and names["106"] == "(0007) CON.mp3"
    # One title in two spellings: the same letters in both names
    assert names["113"] == f"(0014) {NFC}.mp3" and names["114"] == f"(0015) {NFC}.mp3"


@pytest.mark.parametrize("title", ["—", " - ", "|"])
def test_a_title_that_is_only_a_dash_is_still_a_title(title):
    assert clean_title(title) == (title.strip(), None)


# ── Playlists ────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["PL", "Con#", "Mix..#", ".hack", "removed", "🔥🔥", "a⧸b", NFD, "Nullify", "x" * 255])
def test_a_folder_that_worked_keeps_its_name(tmp_path, name):
    assert usable_folder(name, tmp_path) == name


@pytest.mark.parametrize("name, folder", [
    ("", "Playlist"), (".", "Playlist"), ("..", "Playlist"), ("...", "Playlist"), (" ", "Playlist"),
    ("_removed", "_removed (playlist)"), ("_Removed", "_Removed (playlist)"), (".state", ".state (playlist)")])
def test_a_playlist_never_gets_a_folder_that_isnt_its_own(tmp_path, name, folder):
    assert usable_folder(name, tmp_path) == folder


@pytest.mark.parametrize("letter", ["x", "夜", "🔥"])
def test_a_playlist_name_no_disk_can_hold_is_cut(tmp_path, letter):
    folder = usable_folder(letter * 300, tmp_path)
    (tmp_path / f"{folder} (2)").mkdir()
    (tmp_path / f"{folder} (2).m3u8").touch()
    assert folders._length(folder) > 230 and set(folder) == {letter}


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses these")
def test_a_folder_windows_cant_open(tmp_path):
    assert [usable_folder(n, tmp_path) for n in ("Mix...", "Mix ", "nul", "CON")] == ["Mix", "Mix", "_nul", "_CON"]
    _mkdir_raw(tmp_path / "Mix ")           # there already, from an older version: found again, not made anew
    assert usable_folder("Mix ", tmp_path) == "Mix "


@pytest.mark.parametrize("name, folder", [("..", "Playlist"), (".", "Playlist"), ("_removed", "_removed (playlist)"),
                                          ("Mix...", "Mix..#" if os.name == "nt" else "Mix..."), ("Music", "Music")])
def test_the_engines_folder_is_always_inside_ours(tmp_path, name, folder):
    engine, _ = make_engine(tmp_path, FakeYdl(tmp_path, {}))
    with yt_dlp.YoutubeDL(engine._resolve_params()) as ydl:
        assert engine._folder_for(ydl, {**playlist_info(1), "title": name}) == folder


@pytest.mark.parametrize("name", ["..", "???", "_removed", "Mix...", "."])
def test_a_spotify_playlist_with_an_odd_name(tmp_path, name):
    # ".." went into the folder above ours; "???" got no folder, so no song of it was ever found again
    root = tmp_path / "downloads"
    root.mkdir()
    spotdls = spotify.spotdl_folder_name(name)
    wanted = usable_folder(spotdls, root)
    # spotdl goes to its own folder unless it is told, which it has to be for these
    fake = FakeSpotdl(root / (spotdls if wanted == spotdls else "not told"), songs(list_name=name))
    result, coord = run_spotify(root, fake)
    assert result.code == CODE_OK and [p.name for p in tmp_path.iterdir()] == ["downloads"]
    st = coord.store.open("spotify", SPOTIFY)
    assert st.folder == wanted
    assert all(st.file_path(t).parent == root / st.folder and st.file_path(t).is_file() for t in st.ordered())
    again = FakeSpotdl(root / st.folder, songs(list_name=name))
    run_spotify(root, again)
    assert again.downloaded == []


# ── A full disk ──────────────────────────────────────────────────────

def test_a_full_disk_is_known_however_it_is_said():
    wrapped = DownloadError("ERROR: unable to write data", (OSError, FULL, None))
    windows = OSError(errno.ENOSPC, "Es steht nicht genug Speicherplatz auf dem Datenträger zur Verfügung")
    said = DownloadError("ERROR: unable to write data: [Errno 28] No space left on device")
    assert all(disk_is_full(e) and classify(e).kind == "full" for e in (FULL, wrapped, windows, said))
    assert not disk_is_full(None) and not disk_is_full(PermissionError("in use"))
    assert classify(DownloadError("ERROR: HTTP Error 404")).kind == "unavailable"
    assert "disk" in what_went_wrong(said, LINK) and "disk" in what_went_wrong(
        OSError(errno.ENOSPC, "No space left on device", "x.mp3"), LINK)


@pytest.mark.parametrize("error, free", [(FULL, 10**12), (DownloadError("ERROR: Conversion failed!"), 1000)])
def test_a_disk_that_fills_up_while_downloading_stops_the_lane(tmp_path, monkeypatch, caplog, error, free):
    _run(tmp_path, [("1", "Song 1")])
    StateStore(tmp_path).reset()
    [old] = (tmp_path / "Set").iterdir()
    before = old.read_bytes()
    fake = FakeYdl(tmp_path, {str(i): [error] * 9 for i in range(1, 7)})
    engine, store = make_engine(tmp_path, fake, n=6, workers=1)
    engine._resolve = lambda pl: (playlist_info(6), "Set")          # type: ignore[method-assign]
    engine.logger = logging.getLogger("test-odd-full")
    monkeypatch.setattr(ytdlp_engine.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10**12, 0, free))
    [result] = engine.run([LINK])
    assert result.code in (CODE_PARTIAL, CODE_FAILED) and fake.calls == ["1"]
    assert caplog.text.count("is full") == 1 and "Make some room" in caplog.text
    # Nothing failed: it is all still to do, and the old copy is where it was
    assert [t["status"] for t in store.open("soundcloud", LINK).ordered()] == [PENDING] * 6
    assert old.read_bytes() == before and not engine._failures


def test_an_ordinary_error_on_a_roomy_disk_is_still_one(tmp_path):
    fake = FakeYdl(tmp_path, {"1": [DownloadError("ERROR: Conversion failed!")] * 9})
    engine, store = make_engine(tmp_path, fake, n=2, workers=1)
    [result] = engine.run([LINK])
    assert result.code == CODE_PARTIAL and fake.calls.count("1") == 2
    assert store.open("soundcloud", LINK).summary()["failed"] == 1


def test_no_room_for_a_song_from_the_youtube_search_stops_the_lane_too(tmp_path):
    fake = FakeYdl(tmp_path, {str(i): [DownloadError("ERROR: This video is DRM protected")] for i in range(1, 5)})
    engine, store = make_engine(tmp_path, fake, n=4, workers=1)

    class Matcher:
        def find(self, want, exclude=()):
            raise DownloadError("ERROR: unable to write data: [Errno 28] No space left on device")

    engine.matcher = Matcher()          # type: ignore[assignment]
    engine.run([LINK])
    assert fake.calls == ["1"]
    assert [t["status"] for t in store.open("soundcloud", LINK).ordered()] == [PENDING] * 4


@pytest.mark.parametrize("step", ["copy", "tags", "volume"])
def test_a_disk_that_fills_up_while_tagging_or_levelling_keeps_the_song(tmp_path, monkeypatch, step):
    song = _mp3(tmp_path / "(0001) Song.mp3", b"the whole song")
    before = song.stat().st_mtime_ns

    def half(path, *args):
        Path(path).write_bytes(b"the wh")
        raise OSError(errno.ENOSPC, "No space left on device")

    if step == "volume":
        measured = finisher.loudness.Loudness(-20.0, 0.5)
        monkeypatch.setattr(finisher.loudness, "measure", lambda path, stopped=None: measured)
        monkeypatch.setattr(finisher.loudness, "shift_gain", lambda buf, steps: steps)
        monkeypatch.setattr(finisher, "write_tags", half)
    elif step == "tags":
        monkeypatch.setattr(finisher, "write_tags", half)
    else:
        monkeypatch.setattr(finisher.shutil, "copyfile", lambda src, dst: half(dst))
    with pytest.raises(OSError) as e:
        finisher.finish_file(song, {"TIT2": "Song"}, level=step == "volume")
    assert finisher._passes(e.value)            # tried again next run, however often
    assert song.read_bytes() == b"the whole song" and song.stat().st_mtime_ns == before
    assert list(tmp_path.iterdir()) == [song]


def test_no_room_for_the_list_of_what_was_set_aside_brings_it_all_back(tmp_path, monkeypatch):
    for i in (1, 2, 3):
        old_file(tmp_path / "PL", f"({i:04d}) Song {i}.mp3", data=f"song {i}".encode())
    run_spotify(tmp_path, FakeSpotdl(tmp_path / "PL", songs()))
    StateStore(tmp_path).reset()
    before = {p.name: p.read_bytes() for p in (tmp_path / "PL").iterdir()}
    write = Path.write_text

    def full(self, *args, **kwargs):
        if self.name == "manifest.json":
            raise OSError(errno.ENOSPC, "No space left on device")
        return write(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", full)
    lane = make_coord(tmp_path)._spotify_lane()

    def answering(link, on_progress=None, on_songs=None):
        with pytest.raises(OSError):        # base.py answers spotdl with "abort"
            on_songs(songs())
        return 1, tmp_path / ".errors" / "none.txt"

    lane.downloader.download = answering            # type: ignore[method-assign]
    assert lane.run_link(SPOTIFY, 1, 1).code == CODE_FAILED
    assert {p.name: p.read_bytes() for p in (tmp_path / "PL").iterdir()} == before


def test_a_full_disk_ends_spotifys_searches(tmp_path, caplog):
    lane, asked = make_coord(tmp_path)._spotify_lane(), []

    def search(title, **kwargs):
        asked.append(title)
        raise spotify.DiskFullError("No space left on device")

    lane.downloader.search_and_download = search            # type: ignore[method-assign]
    tracks = [{"key": str(i), "id": f"id{i}", "title": str(i), "index": i} for i in range(1, 7)]
    ln = spotify_lane._Link(SPOTIFY, "playlist", "PL", folder="PL", tracks=tracks, searched=True)
    lane._search(ln, [(t["id"], t) for t in tracks])
    assert asked == ["1"] and "the other 6 track(s) wait" in caplog.text
    assert set(ln.reasons.values()) == {"The disk was full"} and len(ln.reasons) == 6


def test_a_song_tried_again_on_a_full_disk_isnt_marked(tmp_path):
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.sync_tracks([{"key": "1", "index": 1, "id": "1", "title": "Song"}])
    note_failure([st], "1", DownloadError("ERROR: unable to write data: [Errno 28] No space left on device"))
    assert st.track("1")["status"] == PENDING
