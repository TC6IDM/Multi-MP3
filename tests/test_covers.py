"""A song keeps the cover of its playlist's own service, wherever its audio came from (#396) — offline."""

import io
import logging
import os
import shutil
import subprocess

import pytest
from mutagen.id3 import APIC, ID3, TIT2, TSOT

from src import covers, finisher
from src.coordinator import Coordinator
from src.covers import song_cover
from src.finisher import Finisher, finish_file
from src.songfile import audio_hash, read_cover, read_tag, write_cover, write_tags
from src.state import DONE, StateStore

LOG = logging.getLogger("t")
FRAME, OURS, NEWER = b"\xff\xd8\xffa frame of the video", b"\xff\xd8\xffthe cover", b"\x89PNG\r\n\x1a\nanother"
URL = "https://i.scdn.co/image/abc"
MATCH = {"url": "https://youtu.be/x", "title": "Song", "channel": "A", "score": 0.9}


def _mp3(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfb\x90\x00" + b"\0" * 413)
    tags = ID3()
    for frame in (TIT2(encoding=3, text="Song"), TSOT(encoding=3, text="(0001) Song"),
                  APIC(encoding=3, mime="image/jpeg", type=0, desc="é", data=FRAME),
                  APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=FRAME)):
        tags.add(frame)
    tags.save(path, v2_version=3)
    return path


def _m4a(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([shutil.which("ffmpeg") or "", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=1", "-c:a", "aac", str(path)], check=True)
    write_tags(path, {"TIT2": "Song", "TSOT": "(0001) Song"})
    write_cover(path, FRAME)
    return path


@pytest.fixture(params=["mp3", pytest.param("m4a", marks=pytest.mark.ffmpeg)])
def song(request, tmp_path):
    path = (_mp3 if request.param == "mp3" else _m4a)(tmp_path / "PL" / f"(0001) Song.{request.param}")
    os.utime(path, (1_600_000_000, 1_600_000_000))
    return path


class Pictures:
    """What the services' picture servers answer, by address."""

    def __init__(self, answer=OURS):
        self.answer, self.asked = answer, []

    def __call__(self, url):
        self.asked.append(url)
        return self.answer


def _record(root, path, provider="spotify", url=URL, **more):
    st = StateStore(root).open(provider, "https://open.spotify.com/playlist/x")
    st.update_meta(name="PL", folder="PL")
    st.sync_tracks([{"key": "1", "id": "1", "index": 1, "title": "Song", "artists": ["A"], "cover_url": url}])
    st.mark("1", DONE, file=path, **more)
    return st


def _finish(st, pictures):
    """How many songs a run's Finisher took on."""
    fin = Finisher(LOG, level=False, workers=1, covers=pictures)
    n = fin.submit_playlist(st)
    fin.close()
    return n


def test_only_the_picture_in_the_file_changes(song):
    audio = audio_hash(song)
    for picture in (OURS, NEWER):
        write_cover(song, picture)
        assert read_cover(song) == picture and audio_hash(song) == audio
        assert (read_tag(song, "TIT2"), read_tag(song, "TSOT")) == ("Song", "(0001) Song")
    if song.suffix == ".mp3":
        tags = ID3(song, translate=False)
        assert tags.version == (2, 3, 0) and [p.mime for p in tags.getall("APIC")] == ["image/png"]
    else:
        from mutagen.mp4 import MP4, MP4Cover
        [picture] = MP4(song).tags["covr"]
        assert picture.imageformat == MP4Cover.FORMAT_PNG


def test_a_song_found_on_youtube_gets_its_own_cover_once(tmp_path, song):
    st, pictures = _record(tmp_path, song, match=MATCH), Pictures()
    audio, mtime = audio_hash(song), song.stat().st_mtime_ns
    assert _finish(st, pictures) == 1 and read_cover(song) == OURS
    assert audio_hash(song) == audio and song.stat().st_mtime_ns == mtime
    assert st.track("1")["cover"] == "/image/abc" and st.track("1")["match"] == MATCH
    assert _finish(st, pictures) == 0 and pictures.asked == [URL]

    # Signed anew it is the same picture. Under another address it is another one
    for url, answer, asked in ((f"{URL}?sig=2", OURS, 1), ("https://i.scdn.co/image/new", NEWER, 2)):
        pictures.answer = answer
        st.sync_tracks([{"key": "1", "index": 1, "cover_url": url}])
        _finish(st, pictures)
        assert len(pictures.asked) == asked and read_cover(song) == answer

    # A new download has the video's again
    write_cover(song, FRAME)
    st.mark("1", DONE, file=song, match=MATCH)
    assert _finish(st, pictures) == 1 and read_cover(song) == NEWER


@pytest.mark.parametrize("url, record, its_own", [
    (URL, {}, True),                                        # downloaded from its own service
    (None, {"match": MATCH}, True),                         # found on YouTube, but nobody knows its cover
    ("", {"match": MATCH}, True),                           # or it has none
    (URL, {"match": {**MATCH, "by_hand": True}}, False),    # from a link a person gave
    (URL, {"spotify_id": "s1"}, False),                     # a copy of Spotify's
])
def test_which_songs_get_another_cover(tmp_path, url, record, its_own):
    song = _mp3(tmp_path / "PL" / "(0001) Song.mp3")
    st, pictures = _record(tmp_path, song, "soundcloud", url, **record), Pictures()
    _finish(st, pictures)
    assert read_cover(song) == (FRAME if its_own else OURS) and len(pictures.asked) == (not its_own)
    assert _finish(st, pictures) == 0


def test_a_cover_that_cant_be_fetched_leaves_the_one_there_and_is_asked_for_again(tmp_path, song):
    st, pictures = _record(tmp_path, song, match=MATCH), Pictures(None)
    _finish(st, pictures)
    before = song.read_bytes()
    for _ in range(finisher.MAX_TRIES + 1):         # never given up on, as a broken file is
        assert _finish(st, pictures) == 1
    t = st.track("1")
    assert song.read_bytes() == before and read_cover(song) == FRAME
    assert "cover" not in t and not t.get("stuck") and t["tagged"]
    pictures.answer = OURS
    assert _finish(st, pictures) == 1 and read_cover(song) == OURS


def test_a_cover_that_fails_half_way_leaves_the_old_file(tmp_path, song, monkeypatch):
    st, before = _record(tmp_path, song, match=MATCH), song.read_bytes()

    def half(path, picture):
        path.write_bytes(path.read_bytes()[:100])
        raise OSError("No space left on device")
    with monkeypatch.context() as m:
        m.setattr(finisher, "write_cover", half)
        _finish(st, Pictures())
    assert song.read_bytes() == before and [p.name for p in song.parent.iterdir()] == [song.name]
    assert "cover" not in st.track("1") and not st.track("1").get("stuck")
    assert _finish(st, Pictures()) == 1 and read_cover(song) == OURS


def test_the_same_picture_isnt_written_again(tmp_path):
    song = _mp3(tmp_path / "a.mp3")
    assert not finish_file(song, {}, level=False, cover=FRAME).changed
    assert finish_file(song, {}, level=False, cover=OURS).changed


@pytest.mark.parametrize("url, answer, taken", [
    (URL, OURS, True), (URL, NEWER, True),
    (URL, b"RIFF....WEBP", False), (URL, b"<html>", False), (URL, OURS + b"x" * covers.MAX_BYTES, False),
    (URL, OSError("reset"), False), ("http://x/a.jpg", OURS, False), ("file:///etc/passwd", OURS, False),
    ("https://[", OURS, False)])
def test_only_a_picture_that_fits_in_a_song_is_taken(monkeypatch, caplog, url, answer, taken):
    def reply(request, timeout):
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)
    monkeypatch.setattr(covers, "urlopen", reply)
    with caplog.at_level(logging.INFO):
        assert song_cover(url, LOG) == (answer if taken else None)
    assert not caplog.records


def test_a_run_asks_for_them(tmp_path, monkeypatch):
    song = _mp3(tmp_path / "PL" / "(0001) Song.mp3")
    st = _record(tmp_path, song, match=MATCH)
    monkeypatch.setattr(covers, "urlopen", lambda request, timeout: io.BytesIO(OURS))
    coord = Coordinator(tmp_path, LOG)
    coord.finisher.submit(st, "1")
    coord.finisher.close()
    assert read_cover(song) == OURS
