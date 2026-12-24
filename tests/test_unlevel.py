"""Undoing the volume levelling, and changing its target (#131)."""

import logging
import os
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

import web_app
from src import loudness, tidy
from src.job_manager import JobManager
from src.state import DONE, StateStore
from src.tidy import Finisher, finish_file, unlevel_file
from src.unlevel import Unleveller, levelled

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None and not os.environ.get("REQUIRE_FFMPEG"),
                                  reason="ffmpeg not installed")
LINK = "https://soundcloud.com/a/sets/b"
LOG = logging.getLogger("t")


def _song(path, volume="0.9"):
    """Three seconds of a loud tone, then a whisper."""
    codec = ["-c:a", "aac"] if path.suffix == ".m4a" else ["-c:a", "libmp3lame", "-q:a", "2"]
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc='{volume}*sin(2*PI*440*t)*lt(t,3)+0.0005*sin(2*PI*900*t)*gte(t,3)':d=4", *codec,
                    str(path)], check=True)
    return path


def _sound(path):
    r = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-f", "md5", "-"], capture_output=True, check=True)
    return r.stdout


@needs_ffmpeg
@pytest.mark.parametrize("suffix", [".mp3", ".m4a"])
@pytest.mark.parametrize("volume", ["0.9", "0.02"])         # turned down, turned up
def test_a_song_gets_exactly_its_own_sound_back(tmp_path, suffix, volume):
    f = _song(tmp_path / f"x{suffix}", volume)
    own = _sound(f)
    os.utime(f, (1_700_000_000, 1_700_000_000))
    gain = finish_file(f, {"TIT2": "Tone"}, level=True).gain
    assert gain and _sound(f) != own
    assert unlevel_file(f) and _sound(f) == own
    assert loudness.read_gain(f) is None and f.stat().st_mtime == 1_700_000_000
    assert not tidy.tags_differ(f, {"TIT2": "Tone"}) and not unlevel_file(f)


@needs_ffmpeg
def test_another_target_levels_the_song_again_and_can_still_be_undone(tmp_path):
    f = _song(tmp_path / "x.m4a")
    own = _sound(f)
    first = finish_file(f, {}, level=True, target=-14)
    second = finish_file(f, {}, level=True, target=-20)
    assert (first.target, second.target) == (-14, -20) and second.gain == first.gain - 4
    assert loudness.read_gain(f) == second.gain and loudness.read_target(f) == -20
    assert abs(loudness.measure(f).lufs + 20) < 1
    assert not finish_file(f, {}, level=True, target=-20).changed
    assert not finish_file(f, {}, level=False, target=-14).changed          # off: left as it is
    assert unlevel_file(f) and _sound(f) == own


def test_a_failed_second_measurement_keeps_the_first(tmp_path, monkeypatch):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"audio")
    tidy.write_tags(f, {f"TXXX:{loudness.GAIN_TAG}": "-3 (-4.5 dB; was -9.5 LUFS, peak 0.0 dBFS)"})
    assert loudness.read_target(f) == -14           # from before the target was written down

    def locked(path, **kwargs):
        raise loudness.MeasureError("locked")

    monkeypatch.setattr(loudness, "measure", locked)
    for tags in ({}, {"TIT2": "Song"}):
        result = finish_file(f, tags, level=True, target=-20)
        assert (result.gain, result.target, result.problem) == (-3, -14, "locked")
    assert loudness.read_gain(f) == -3 and loudness.read_target(f) == -14


def test_the_finisher_asks_again_only_for_another_target(tmp_path, monkeypatch):
    st = StateStore(tmp_path).open("soundcloud", LINK)
    st.sync_tracks([{"key": "1", "index": 1, "title": "A"}])
    monkeypatch.setattr(shutil, "which", lambda name: name)
    st.mark("1", DONE, file=tmp_path / "Set" / "(0001) A.mp3", gain=-3)
    st.note("1", tagged=tidy.plan_for(st, st.track("1")).sig)
    for target, recorded, again in ((-14, None, False), (-14, -14.0, False), (-20, None, True), (-20, -14.0, True),
                                    (-20, -20.0, False)):
        st.note("1", target=recorded)
        monkeypatch.setenv("LEVEL_TARGET_LUFS", str(target))
        assert Finisher(LOG, level=True).needs(st, st.track("1")) is again
        assert not Finisher(LOG, level=False).needs(st, st.track("1"))


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Four levelled songs: in a playlist, in two, one that left; and one nobody levelled. The
    audio is made up: turning back is the tag coming off."""
    def shift(buf, steps):
        return steps

    monkeypatch.setattr(loudness, "shift_gain", shift)
    store = StateStore(tmp_path)

    def song(folder, name, gain):
        f = tmp_path / folder / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"audio")
        if gain is not None:
            tidy.write_tags(f, {f"TXXX:{loudness.GAIN_TAG}": loudness.gain_text(gain, None)})
        return f

    files = [song("Set", "(0001) A.mp3", -3), song("Set", "(0002) B.mp3", 2), song("Set", "(0003) C.mp3", 0),
             song("Set", "(0004) D.mp3", -1), song("_removed/Set", "(0005) E.mp3", -5)]
    backup = song("Set - backup", "(0001) A.mp3", -3)
    for link, keys in ((LINK, "12345"), (LINK + "2", "1")):
        st = store.open("soundcloud", link)
        st.update_meta(name="Set", folder="Set")
        st.sync_tracks([{"key": k, "index": int(k), "title": "ABCDE"[int(k) - 1]} for k in keys])
        for k in keys:
            gain = {"3": 0, "4": None}.get(k, -3)           # D is a copy that was never finished
            st.mark(k, DONE, file=files[int(k) - 1], gain=gain, target=-14.0)
        if link == LINK:
            st.sync_tracks([dict(t) for t in st.ordered()][:4])     # E left the playlist
        st.save()
    return tmp_path, files, backup


def _wait(pass_):
    until = time.monotonic() + 20
    while pass_.running and time.monotonic() < until:
        time.sleep(0.02)
    assert not pass_.running


def test_the_whole_library_is_turned_back(library, monkeypatch):
    root, files, backup = library
    assert levelled(StateStore(root)) == 3
    held, real = files[1], tidy.replace_file

    def replace(tmp, path):
        if path == held:
            raise PermissionError("open in a player")
        real(tmp, path)

    monkeypatch.setattr(tidy, "replace_file", replace)
    pass_ = Unleveller()
    pass_.start(StateStore(root), LOG)
    _wait(pass_)
    assert pass_.status() == {"running": False, "total": 4, "done": 4, "failed": 1, "restored": 3}
    assert [loudness.read_gain(f) for f in files] == [None, 2, 0, None, None]
    assert loudness.read_gain(backup) == -3                     # not a song on record: not ours to change
    one, two = (StateStore(root).open("soundcloud", link) for link in (LINK, LINK + "2"))
    assert [one.track(k)["gain"] for k in "1234"] == [None, -3, 0, None] and two.track("1")["gain"] is None
    assert one.removed()["5"]["gain"] is None
    assert not list(root.rglob("*.finishing"))

    monkeypatch.setattr(tidy, "replace_file", real)             # closed again: the second try does the rest
    pass_.start(StateStore(root), LOG)
    _wait(pass_)
    assert pass_.restored == 1 and levelled(StateStore(root)) == 0


def test_stopping_leaves_the_rest_on_record(library, monkeypatch):
    root, files, _ = library
    pass_, real = Unleveller(), tidy.unlevel_file
    monkeypatch.setattr("src.unlevel.default_workers", lambda: 1)
    monkeypatch.setattr("src.unlevel.unlevel_file", lambda path: (pass_._stop.set(), real(path))[1])
    pass_.start(StateStore(root), LOG)
    _wait(pass_)
    pass_.stop(1)
    assert pass_.done == 1
    gains = [StateStore(root).open("soundcloud", LINK).track(k)["gain"] is None for k in "12"]
    assert gains == [loudness.read_gain(f) is None for f in files[:2]] == [True, False]


def test_the_button(library, monkeypatch):
    root, files, _ = library
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT", root)
    monkeypatch.setattr(web_app, "_unleveller", Unleveller())
    client = TestClient(web_app.app, base_url="http://localhost:8080")
    url = "/api/system/remove-levelling"
    r = client.post(url)
    assert r.status_code == 400 and "LEVEL_VOLUME=0" in r.json()["detail"]      # the next run would undo it
    assert client.get("/api/system/levelling").json()["enabled"] is True

    monkeypatch.setenv("LEVEL_VOLUME", "0")
    mgr = JobManager()
    job = mgr.create_job([LINK], ["soundcloud"])
    assert client.post(url).status_code == 409
    mgr.complete_job(job.job_id, 0)

    gate = web_app.threading.Event()
    real = tidy.unlevel_file
    monkeypatch.setattr("src.unlevel.unlevel_file", lambda path: gate.wait(20) and real(path))
    assert client.post(url).json()["running"] is True
    assert client.post(url).status_code == 409
    for busy, body in (("/api/jobs", {"links": LINK}), ("/api/state/reset", {}), ("/api/system/update-ytdlp", {})):
        r = client.post(busy, json=body)
        assert r.status_code == 409 and "own volume" in r.json()["detail"], busy
    gate.set()
    _wait(web_app._unleveller)
    now = client.get("/api/system/levelling").json()
    assert now == {"enabled": False, "songs": 0, "running": False, "total": 4, "done": 4, "failed": 0, "restored": 4}
    assert loudness.read_gain(files[0]) is None
