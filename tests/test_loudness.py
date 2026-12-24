"""Lossless volume levelling: MP3 frame editing and the loudness plan."""

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import tracemalloc

import pytest

from src import loudness
from src.loudness import Loudness, plan_steps, shift_gain

FFMPEG = shutil.which("ffmpeg")
# CI sets REQUIRE_FFMPEG, so a runner that lost ffmpeg fails these instead of
# quietly skipping them (they were skipped in CI for months without anyone seeing).
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None and not os.environ.get("REQUIRE_FFMPEG"),
                                  reason="ffmpeg not installed")


def test_crc16_is_mpegs():
    # CRC-16 with polynomial 0x8005, initial 0xFFFF, no reflection: the
    # standard check value for "123456789" is 0xAEE7.
    assert loudness._crc16(b"123456789") == 0xAEE7


def test_every_gain_text_starts_with_the_number_read_gain_needs(tmp_path):
    from src.tidy import write_tags

    f = tmp_path / "x.mp3"
    f.write_bytes(b"")
    for text, gain in ((loudness.gain_text(-4, Loudness(-8, 0)), -4), (loudness.gain_text(0, None), 0),
                       (loudness.gain_text(0, None, "left as is: why"), 0)):
        write_tags(f, {f"TXXX:{loudness.GAIN_TAG}": text})
        assert loudness.read_gain(f) == gain


def test_plan_turns_loud_tracks_down_and_quiet_ones_up_within_headroom():
    assert plan_steps(Loudness(-6.8, 3.8), -14) == -5            # loud EDM master
    assert plan_steps(Loudness(-14.2, -1.0), -14) == 0             # already there
    assert plan_steps(Loudness(-20.0, -10.0), -14) == 4            # room to grow
    assert plan_steps(Loudness(-20.0, -2.0), -14) == 0             # would clip


def test_bounds_skip_id3v2_and_id3v1():
    tag = b"ID3\x03\x00\x00\x00\x00\x00\x05" + b"\x00" * 5
    audio = b"\xff\xfb" + b"\x00" * 30
    v1 = b"TAG" + b"\x00" * 125
    assert loudness._audio_bounds(tag + audio + v1) == (15, 15 + len(audio))


def _make_mp3(path, args):
    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=3", *args, str(path)], check=True)


@needs_ffmpeg
@pytest.mark.parametrize("args", [
    ["-c:a", "libmp3lame", "-b:a", "128k"],                       # CBR, Info frame
    ["-c:a", "libmp3lame", "-q:a", "2"],                          # VBR, Xing frame
    ["-c:a", "libmp3lame", "-b:a", "64k", "-ar", "22050"],        # MPEG-2
    ["-c:a", "libmp3lame", "-b:a", "96k", "-ac", "1"],            # mono
])
def test_shift_gain_changes_loudness_by_exactly_the_steps(tmp_path, args):
    src = tmp_path / "in.mp3"
    _make_mp3(src, args)
    before = loudness.measure(src)
    buf = bytearray(src.read_bytes())
    assert shift_gain(buf, -4) == -4
    out = tmp_path / "out.mp3"
    out.write_bytes(buf)
    after = loudness.measure(out)
    assert before is not None and after is not None
    assert after.lufs - before.lufs == pytest.approx(-4 * loudness.STEP_DB, abs=0.2)
    errors = subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-i", str(out), "-f", "null", "-"],
                            capture_output=True, text=True).stderr
    assert errors == ""


@needs_ffmpeg
def test_a_failed_measurement_leaves_the_file_to_try_again(tmp_path, monkeypatch):
    from mutagen.id3 import ID3

    from src.tidy import finish_file

    # Not audio at all: tagged, but not marked as levelled (it used to be "+0").
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(os.urandom(4000))
    first = finish_file(junk, {"TIT2": "Junk"}, level=True)
    assert first.gain is None and first.changed and first.problem
    assert loudness.read_gain(junk) is None and str(ID3(junk)["TIT2"]) == "Junk"
    assert not finish_file(junk, {"TIT2": "Junk"}, level=True).changed

    # A hiccup: the next run levels it as if nothing had happened.
    f = tmp_path / "x.mp3"
    _make_mp3(f, ["-c:a", "libmp3lame", "-b:a", "128k", "-af", "volume=15dB"])
    real = loudness.measure

    def busy(path, **kwargs):
        raise loudness.MeasureError("locked")

    monkeypatch.setattr(loudness, "measure", busy)
    assert finish_file(f, {"TIT2": "Tone"}, level=True).problem == "locked"
    monkeypatch.setattr(loudness, "measure", real)
    again = finish_file(f, {"TIT2": "Tone"}, level=True)
    assert again.gain is not None and again.gain < 0 and not again.problem


@needs_ffmpeg
def test_real_silence_is_marked_and_not_measured_again(tmp_path):
    from src.tidy import finish_file

    f = tmp_path / "quiet.mp3"
    _make_mp3(f, ["-c:a", "libmp3lame", "-b:a", "128k", "-af", "volume=0"])
    assert finish_file(f, {}, level=True).gain == 0 and loudness.read_gain(f) == 0


def test_a_timeout_or_a_missing_ffmpeg_is_not_silence(tmp_path, monkeypatch):
    monkeypatch.setattr(loudness.shutil, "which", lambda name: None)
    with pytest.raises(loudness.MeasureError):
        loudness.measure(tmp_path / "x.mp3")
    monkeypatch.setattr(loudness.shutil, "which", lambda name: "ffmpeg")

    started = _never_ends(monkeypatch)
    with pytest.raises(loudness.MeasureError, match="longer than 0.1 s"):
        loudness.measure(tmp_path / "x.mp3", timeout=0.1)
    assert started[0].returncode is not None                    # and it isn't left running


def _never_ends(monkeypatch):
    """ffmpeg, on a mix that takes a minute. Returns the processes started."""
    real, started = subprocess.Popen, []

    def popen(cmd, **kwargs):
        started.append(real([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs))
        return started[-1]

    monkeypatch.setattr(loudness.shutil, "which", lambda name: "ffmpeg")
    monkeypatch.setattr(loudness.subprocess, "Popen", popen)
    return started


def test_stop_doesnt_wait_for_a_long_mix(tmp_path, monkeypatch, caplog):
    from src.state import DONE, StateStore
    from src.tidy import Finisher

    st = StateStore(tmp_path).open("soundcloud", "https://soundcloud.com/u/sets/s")
    st.sync_tracks([{"key": "1", "id": "1", "title": "Mix", "num": 1}])
    (tmp_path / "Set").mkdir()
    mix = tmp_path / "Set" / "(0001) Mix.mp3"
    mix.write_bytes(b"three hours")
    st.mark("1", DONE, file=mix)
    started, stop = _never_ends(monkeypatch), threading.Event()
    fin = Finisher(logging.getLogger("t"), stop, level=True, workers=1)
    fin.submit(st, "1")
    while not started:
        time.sleep(0.01)
    stop.set()
    begun = time.monotonic()
    fin.close()
    assert time.monotonic() - begun < 10 and started[0].returncode is not None
    assert mix.read_bytes() == b"three hours" and os.listdir(mix.parent) == [mix.name]
    assert not caplog.records and "stuck" not in st.track("1")  # nothing went wrong
    assert Finisher(fin.logger, level=True).needs(st, st.track("1"))


def test_a_song_is_in_memory_once_and_only_to_change_its_volume(tmp_path, monkeypatch):
    from src.tidy import finish_file

    size = 20_000_000
    mix = tmp_path / "mix.mp3"
    mix.write_bytes(b"x" * size)
    levels = iter([Loudness(-8.0, 0.0), Loudness(-8.0 - 4 * loudness.STEP_DB, 0.0)])
    monkeypatch.setattr(loudness, "measure", lambda path, **kwargs: next(levels))
    monkeypatch.setattr(loudness, "shift_gain", lambda buf, steps: steps)

    def peak(**kwargs):
        tracemalloc.start()
        try:
            assert finish_file(mix, **kwargs).changed
            return tracemalloc.get_traced_memory()[1] / size
        finally:
            tracemalloc.stop()

    assert peak(tags={"TIT2": "Mix"}, level=False) < 0.5
    assert peak(tags={"TIT2": "Mix"}, level=True) < 1.5
    assert mix.read_bytes().endswith(b"x" * 1000) and mix.stat().st_size > size


@needs_ffmpeg
def test_finish_file_levels_once_and_records_it(tmp_path):
    from src.tidy import finish_file

    f = tmp_path / "x.mp3"
    _make_mp3(f, ["-c:a", "libmp3lame", "-b:a", "128k", "-af", "volume=15dB"])
    first = finish_file(f, {"TIT2": "Tone"}, level=True)
    assert first.changed and first.gain is not None and first.gain < 0
    assert loudness.read_gain(f) == first.gain
    m = loudness.measure(f)
    assert m is not None and abs(m.lufs - loudness.DEFAULT_TARGET_LUFS) <= 1.0
    second = finish_file(f, {"TIT2": "Tone"}, level=True)
    assert not second.changed and second.gain == first.gain
