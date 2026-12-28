"""Songs kept as AAC .m4a, beside MP3s — offline (ffmpeg makes the files)."""

import os
import shutil
import subprocess
import time
import unicodedata

import pytest
from mutagen.mp4 import MP4, MP4Cover

from src import loudness
from src.dedupe import copy_track
from src.downloaders.soundcloud import SoundCloudDownloader
from src.downloaders.spotify import SpotifyDownloader
from src.finisher import Finisher, finish_file
from src.maintenance import folder_stats
from src.naming import plan_for
from src.settings import Audio
from src.songfile import read_tag, tags_differ, write_tags
from src.state import DONE, StateStore
from src.tidy import match_files, numbered_files, replace_superseded, tidy_playlist

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.ffmpeg
TAGS = {"TIT2": "Song", "TPE1": "Artist", "TALB": "My Set", "TPE2": "me", "TRCK": "7", "TSOT": "(0007) Song"}


def _tone(path, seconds=3):
    path.parent.mkdir(parents=True, exist_ok=True)
    codec = "aac" if path.suffix == ".m4a" else "libmp3lame"
    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={seconds}", "-c:a", codec, "-b:a", "128k", str(path)], check=True)
    old = time.time() - 3600
    os.utime(path, (old, old))
    return path


def _audio_md5(path):
    return subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a", "-c", "copy",
                           "-f", "md5", "-"], capture_output=True, text=True, check=True).stdout


def _record(tmp_path, n=3):
    st = StateStore(tmp_path).open("soundcloud", "https://soundcloud.com/someone/sets/test-set")
    st.update_meta(name="My Set", folder="Set", album_artist="me")
    st.sync_tracks([{"key": str(i), "index": i, "id": str(i), "title": f"Artist - Song {i}",
                     "artists": ["Label"]} for i in range(1, n + 1)])
    return st


@needs_ffmpeg
def test_m4a_tags_go_into_the_atoms_apple_music_reads(tmp_path):
    f = _tone(tmp_path / "x.m4a")
    mp4 = MP4(f)
    mp4["covr"] = [MP4Cover(b"\xff\xd8picture", imageformat=MP4Cover.FORMAT_JPEG)]
    mp4.save()
    before = _audio_md5(f)
    write_tags(f, {**TAGS, "TXXX:MULTIMP3_GAIN": "-3 (test)"})
    tags = MP4(f).tags
    assert tags["\xa9nam"] == ["Song"] and tags["sonm"] == ["(0007) Song"]
    assert tags["\xa9ART"] == ["Artist"] and tags["\xa9alb"] == ["My Set"] and tags["aART"] == ["me"]
    assert tags["trkn"] == [(7, 0)]
    assert bytes(tags["----:com.apple.iTunes:MULTIMP3_GAIN"][0]) == b"-3 (test)"
    assert bytes(tags["covr"][0]) == b"\xff\xd8picture"          # artwork left alone
    assert all(read_tag(f, k) == v for k, v in TAGS.items())
    assert not tags_differ(f, TAGS) and tags_differ(f, {"TIT2": "Other"})
    assert loudness.read_gain(f) == -3
    assert _audio_md5(f) == before


@needs_ffmpeg
def test_finishing_an_m4a_without_levelling_changes_only_its_tags(tmp_path):
    f = _tone(tmp_path / "x.m4a")
    audio, mtime = _audio_md5(f), f.stat().st_mtime_ns
    first = finish_file(f, TAGS, level=False)
    # No gain on record, so turning levelling on later still finds it to do.
    assert first.changed and first.gain is None and loudness.read_gain(f) is None
    assert not finish_file(f, TAGS, level=False).changed
    assert _audio_md5(f) == audio and f.stat().st_mtime_ns == mtime
    assert not list(tmp_path.glob(".*"))


@needs_ffmpeg
def test_a_finished_m4a_isnt_queued_again(tmp_path):
    import logging

    st = _record(tmp_path, 1)
    st.mark("1", DONE, file=_tone(tmp_path / "Set" / "(0001) Song 1.m4a"))
    for expected in (1, 0):
        finisher = Finisher(logging.getLogger("test"), level=True, workers=1)
        assert finisher.submit_playlist(st) == expected
        finisher.close()
        assert finisher.failed == 0


def test_names_keep_the_format_of_the_file(tmp_path):
    st = _record(tmp_path, 1)
    mp3 = plan_for(st, st.track("1"))
    assert mp3.name == "(0001) Song 1.mp3"                     # nothing on record yet
    st.note("1", file=tmp_path / "Set" / "0001 Label - Artist - Song 1.m4a")
    assert plan_for(st, st.track("1")).name == "(0001) Song 1.m4a"
    # A reset track still points at its old copy; the new file says its own format.
    assert plan_for(st, st.track("1"), suffix=".mp3").sig == mp3.sig


def test_a_folder_can_hold_both_formats(tmp_path):
    st, folder = _record(tmp_path), tmp_path / "Set"
    folder.mkdir()
    names = ["0001 Label - Artist - Song 1.mp3", "0002 Label - Artist - Song 2.m4a", "0003 Label - Artist - Song 3.m4a"]
    for n in names:
        (folder / n).write_bytes(n.encode())
        os.utime(folder / n, (1, 1))
    assert {p.name for p in match_files(folder, st.ordered()).values()} == set(names)
    assert folder_stats(folder)[0] == 3
    for i, n in enumerate(names, 1):
        st.mark(str(i), DONE, file=folder / n)
    # 2 and 3 swap places, which parks one of them on the way.
    tidy_playlist(st, since=time.time())
    st.sync_tracks([{"key": k, "index": i, "id": k, "title": f"Artist - Song {k}", "artists": ["Label"]}
                    for i, k in ((1, "1"), (2, "3"), (3, "2"))])
    (folder / "(0009) Gone.m4a").write_bytes(b"left the playlist")
    os.utime(folder / "(0009) Gone.m4a", (1, 1))
    st = StateStore(tmp_path).open("soundcloud", st.data["url"]) if st.is_new else st
    tidy_playlist(st, since=time.time())
    assert sorted(p.name for p in folder.glob("(000[123])*")) == [
        "(0001) Song 1.mp3", "(0002) Song 3.m4a", "(0003) Song 2.m4a"]
    assert (folder / "(0002) Song 3.m4a").read_bytes() == names[2].encode()


@needs_ffmpeg
def test_copying_keeps_the_format_and_retags_it(tmp_path):
    src = _tone(tmp_path / "A" / "(0001) Song.m4a")
    write_tags(src, TAGS)
    dst = copy_track(src, tmp_path / "B" / "(0002) Song.m4a", {"TALB": "Other", "TRCK": "2"})
    assert read_tag(dst, "TALB") == "Other" and read_tag(dst, "TRCK") == "2" and read_tag(dst, "TIT2") == "Song"
    assert read_tag(src, "TALB") == "My Set"


def test_a_damaged_m4a_is_never_copied_over_a_good_file(tmp_path):
    src, dst = tmp_path / "bad.m4a", tmp_path / "good.m4a"
    src.write_bytes(b"\0\0\0\x18ftypM4A cut off")
    dst.write_bytes(b"good")
    with pytest.raises(OSError):
        copy_track(src, dst, {"TIT2": "Song"})
    assert dst.read_bytes() == b"good" and not list(tmp_path.glob(".*"))


def test_an_mp3_is_replaced_by_its_m4a_only_once_that_is_there(tmp_path):
    st, folder = _record(tmp_path, 1), tmp_path / "Set"
    folder.mkdir()
    old, new = folder / "(0001) Song 1.mp3", folder / "(0001) Song 1.m4a"
    old.write_bytes(b"old")
    st.mark("1", DONE, file=old)
    st.reset()
    assert old.is_file() and st.file_path(st.track("1")) == old
    new.write_bytes(b"new")
    replace_superseded(st, "1", new)
    assert not old.exists() and new.is_file()


@pytest.mark.parametrize("before, after", [
    ("(0001) song 1.m4a", "(0001) Song 1.m4a"),
    (unicodedata.normalize("NFD", "(0001) Été.m4a"), unicodedata.normalize("NFC", "(0001) Été.m4a"))])
def test_a_new_copy_is_never_taken_for_the_old_one(tmp_path, before, after):
    # On a Mac's disk (and with capitals, Windows') these are one file. By their paths they were two,
    # and on a Mac the song that had just been downloaded was deleted as its own old copy
    st, folder = _record(tmp_path, 1), tmp_path / "Set"
    folder.mkdir()
    old, new = folder / before, folder / after
    old.write_bytes(b"old")
    st.mark("1", DONE, file=old)
    new.write_bytes(b"new")
    replace_superseded(st, "1", new)
    assert [p.read_bytes() for p in folder.iterdir()] == [b"new"]


@needs_ffmpeg
def test_a_cut_off_m4a_is_seen_as_cut_off(tmp_path):
    f = _tone(tmp_path / "x.m4a", seconds=10)
    assert not SpotifyDownloader._looks_truncated(f, 10_000)
    assert SpotifyDownloader._looks_truncated(f, 60_000)
    f.write_bytes(f.read_bytes()[:200])
    assert SpotifyDownloader._looks_truncated(f, 10_000)


def test_m4a_asks_for_the_sources_own_aac(tmp_path):
    import logging

    from yt_dlp import parse_options

    from src.ratelimit import AdaptiveRateLimiter
    from src.settings import lane

    args = Audio(format="m4a").ytdlp_args
    opts = parse_options(args).ydl_opts
    assert opts["format"] == "ba[acodec^=mp4a]/ba/b"
    extract = next(p for p in opts["postprocessors"] if p["key"] == "FFmpegExtractAudio")
    assert extract["preferredcodec"] == "mp3>mp3/m4a"          # an MP3-only track isn't encoded again
    limiter = AdaptiveRateLimiter.__new__(AdaptiveRateLimiter)
    for fmt, wanted in (("mp3", "ba[format_id*=mp3]/ba"), ("m4a", "ba[acodec^=mp4a]/ba/b")):
        profile = SoundCloudDownloader(tmp_path, logging.getLogger("test"), Audio(format=fmt)).profile(
            lane("soundcloud"), limiter)
        assert profile.ydl_args.count("-f") == 1
        assert profile.ydl_args[profile.ydl_args.index("-f") + 1] == wanted


def test_a_title_that_starts_with_a_number_has_no_position(tmp_path):
    for name in ("24K Magic.mp3", "(0002) 24K Magic.m4a", "0003 Bruno Mars - 24K Magic.mp3"):
        (tmp_path / name).write_bytes(b"x")
    assert sorted(p.name[:6] for p in numbered_files(tmp_path)) == ["(0002)", "0003 B"]
