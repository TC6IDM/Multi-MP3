"""Turning AAC up and down without re-encoding — ffmpeg makes the files and is the judge."""

import array
import os
import shutil
import subprocess

import pytest

from src import aac, loudness
from src.tidy import finish_file

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None and not os.environ.get("REQUIRE_FFMPEG"),
                                  reason="ffmpeg not installed")
TONES = "aevalsrc='0.2*sin(2*PI*440*t)+0.1*sin(2*PI*3000*t)|0.15*sin(2*PI*660*t)':s={rate}:d=4"
NOISE = "anoisesrc=r={rate}:a=0.2:d=4"
CLICKS = "aevalsrc='0.6*sin(2*PI*900*t)*exp(-60*mod(t,0.25))|0.4*sin(2*PI*2500*t)*exp(-90*mod(t,0.2))':s={rate}:d=4"


def _ffmpeg(*args):
    return subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", *map(str, args)], check=True, capture_output=True)


def _m4a(path, source=TONES, rate=44100, args=("-b:a", "128k")):
    _ffmpeg("-f", "lavfi", "-i", source.format(rate=rate), "-c:a", "aac", *args, path)
    return path


def _samples(path):
    done = _ffmpeg("-i", path, "-map", "0:a:0", "-f", "f32le", "-")
    assert done.stderr == b""                     # decoded without a complaint
    return array.array("f", done.stdout)


@needs_ffmpeg
@pytest.mark.parametrize("source, rate, args", [
    (TONES, 44100, ("-b:a", "128k")),
    (NOISE, 48000, ("-b:a", "160k", "-ac", "2")),
    (CLICKS, 44100, ("-b:a", "192k")),                            # short windows
    (NOISE, 44100, ("-b:a", "256k", "-ac", "2")),                 # large values: codebook 11's escapes
    (CLICKS, 32000, ("-b:a", "64k", "-ac", "1")),
])
def test_every_sample_moves_by_exactly_the_steps(tmp_path, source, rate, args):
    src, out = _m4a(tmp_path / "in.m4a", source, rate, args), tmp_path / "out.m4a"
    original = src.read_bytes()
    track = aac._track(original)
    for offset, size in track.frames:             # every frame reads to its very last bit
        assert len(aac._frame(original[offset:offset + size], track.rate, track.channels, whole=True)) == track.channels

    buf = bytearray(original)
    assert loudness.shift_gain(buf, -4) == -4
    out.write_bytes(buf)
    before, after = _samples(src), _samples(out)
    assert len(before) == len(after) and max(map(abs, before)) > 0.05
    assert max(abs(a - b / 2) for a, b in zip(after, before)) < 1e-4        # 4 steps down is half

    assert loudness.shift_gain(buf, 4) == 4
    assert bytes(buf) == original                 # and nothing was lost on the way


@needs_ffmpeg
def test_an_empty_channel_is_left_alone(tmp_path):
    # Two equal channels leave the second with nothing in it. ffmpeg's newest versions can give
    # that one a gain of 0: it can't go down, but it went up, and the song never came back exactly.
    buf = bytearray(_m4a(tmp_path / "x.m4a", NOISE, 44100, ("-ac", "2")).read_bytes())
    offset, size = aac._track(buf).frames[-1]
    empty = aac._frame(bytes(buf[offset:offset + size]), 44100, 2)[1]
    assert empty.high == -1
    byte, shift = offset + (empty.bit >> 3), 8 - (empty.bit & 7)
    pair = int.from_bytes(buf[byte:byte + 2], "big") & ~(0xFF << shift)
    buf[byte:byte + 2] = pair.to_bytes(2, "big")
    was = bytes(buf)
    assert aac.shift_gain(buf, -4) == -4 and bytes(buf) != was
    assert aac.shift_gain(buf, 4) == 4 and bytes(buf) == was


@needs_ffmpeg
def test_silence_and_the_ends_of_the_range(tmp_path):
    quiet = bytearray(_m4a(tmp_path / "quiet.m4a", "anullsrc=r={rate}:d=2").read_bytes())
    was = bytes(quiet)
    assert aac.shift_gain(quiet, -5) == 0 and bytes(quiet) == was
    # More than there is room for: as far as it goes, for the whole song alike.
    loud = bytearray(_m4a(tmp_path / "loud.m4a").read_bytes())
    up = aac.shift_gain(loud, 200)
    assert 0 < up < 200
    assert aac.shift_gain(loud, 1) == 0


@needs_ffmpeg
@pytest.mark.parametrize("source, rate, args, why", [
    (TONES, 44100, ("-c:a", "alac"), "not AAC"),
    (TONES, 22050, ("-b:a", "64k"), "22050 Hz"),
    (TONES, 44100, ("-ac", "6"), "6 channels"),
    (TONES, 44100, ("-movflags", "frag_keyframe+empty_moov"), "MP4 index"),
])
def test_what_it_cant_read_is_refused_untouched(tmp_path, source, rate, args, why):
    buf = bytearray(_m4a(tmp_path / "x.m4a", source, rate, args).read_bytes())
    was = bytes(buf)
    with pytest.raises(aac.UnsupportedError, match=why):
        aac.shift_gain(buf, -3)
    assert bytes(buf) == was


@needs_ffmpeg
def test_one_damaged_frame_stops_it_before_anything_changes(tmp_path):
    buf = bytearray(_m4a(tmp_path / "x.m4a", NOISE, 44100, ("-ac", "2")).read_bytes())
    offset, size = aac._track(buf).frames[-3]
    buf[offset:offset + size] = b"\xff" * size
    was = bytes(buf)
    with pytest.raises(aac.UnsupportedError):
        aac.shift_gain(buf, -3)
    assert bytes(buf) == was
    with pytest.raises(aac.UnsupportedError):
        aac.shift_gain(bytearray(was[:200]), -3)


@needs_ffmpeg
def test_finishing_levels_an_m4a_once_and_keeps_its_date(tmp_path):
    f = _m4a(tmp_path / "x.m4a", args=("-b:a", "128k", "-af", "volume=9dB"))
    os.utime(f, (1_700_000_000, 1_700_000_000))
    was = loudness.measure(f)
    first = finish_file(f, {"TIT2": "Tone", "TSOT": "(0001) Tone"}, level=True)
    assert first.changed and first.gain is not None and first.gain < 0
    now = loudness.measure(f)
    assert now.lufs == pytest.approx(was.lufs + first.gain * loudness.STEP_DB, abs=0.2)
    assert abs(now.lufs - loudness.DEFAULT_TARGET_LUFS) < 1
    assert loudness.read_gain(f) == first.gain and f.stat().st_mtime == 1_700_000_000
    assert not finish_file(f, {"TIT2": "Tone", "TSOT": "(0001) Tone"}, level=True).changed
    assert not list(tmp_path.glob(".*"))


@needs_ffmpeg
def test_finishing_marks_what_cant_be_levelled(tmp_path):
    from src.songfile import read_tag

    f = _m4a(tmp_path / "x.m4a", args=("-c:a", "alac"))
    assert finish_file(f, {"TIT2": "Tone"}, level=True).gain == 0
    assert "not AAC" in read_tag(f, "TXXX:MULTIMP3_GAIN") and read_tag(f, "TIT2") == "Tone"


@pytest.fixture
def helpers():
    aac.close_helpers()
    yield aac._idle
    aac.close_helpers()


def test_a_helper_gives_the_same_song_and_the_same_refusal(tmp_path, monkeypatch, helpers):
    song = _m4a(tmp_path / "a.m4a").read_bytes()
    here, apart, fallback = bytearray(song), bytearray(song), bytearray(song)
    assert aac.shift_gain(here, -3) == aac.shift_gain_apart(apart, -3) == -3
    assert here == apart != song

    with pytest.raises(aac.UnsupportedError, match="MP4"):
        aac.shift_gain_apart(bytearray(b"not a song at all"), -3)
    assert len(helpers) == 1                    # the one helper did both, and waits for the next

    real = aac._fill

    def half(pipe, buf):
        real(pipe, bytearray(len(buf) // 2))
        raise EOFError

    monkeypatch.setattr(aac, "_fill", half)
    with pytest.raises(aac._TornError):         # gone while it hands a song back: half of it is the new one
        aac.shift_gain_apart(bytearray(song), -3)
    assert not helpers
    monkeypatch.setattr(aac, "_fill", real)
    aac.shift_gain_apart(bytearray(song), -3)

    helpers[0].kill()                           # gone between two songs
    assert aac.shift_gain_apart(bytearray(song), -3) == -3 and not helpers
    monkeypatch.setattr(aac.sys, "executable", str(tmp_path / "no-python-here"))
    assert aac.shift_gain_apart(fallback, -3) == -3 and fallback == here
