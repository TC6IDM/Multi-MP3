"""Is a song found on YouTube the right one? AcoustID's answers, made up (#46)."""

import gzip
import io
import json
import logging
import os
import subprocess
from email.message import Message
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs

import pytest

from src import acoustid
from src.acoustid import Recogniser, verdict
from src.coordinator import Coordinator
from src.finisher import Finisher
from src.lanes import ui_tracks
from src.match import Want
from src.state import DONE, StateStore
from src.tools import subprocess_env

LOG = logging.getLogger("t")
MATCH = {"url": "https://youtu.be/x", "title": "Mara Ellis - Paper Hearts", "channel": "Mara", "score": 0.9}


def _result(*names, score=0.95):
    return {"id": "x", "score": score, "recordings": [
        {"id": "r", "title": title, "artists": [{"name": artist}] if artist else []} for artist, title in names]}


SPOTIFY = Want("Paper Hearts", ["Mara Ellis"])
UPLOAD = Want("Darko", ["Ryan C."], by_uploader=True)


@pytest.mark.parametrize("want, results, said", [
    (SPOTIFY, [_result(("Mara Ellis", "Paper Hearts"))], "same"),
    (SPOTIFY, [_result(("Mara Ellis", "Paper Hearts (Remastered 2011)"))], "same"),
    (SPOTIFY, [_result(("Mara Ellis feat. Juno", "Paper Hearts"))], "same"),
    # Under several names, and one of them fits
    (SPOTIFY, [_result(("Hits of 2011", "Track 7"), ("Mara Ellis", "Paper Hearts"))], "same"),
    (SPOTIFY, [_result(("X", "Y"), score=0.4), _result(("Mara Ellis", "Paper Hearts"))], "same"),
    (SPOTIFY, [_result(("Mara Ellis", "Paper Planes"))], "other"),
    (SPOTIFY, [_result(("Mara Ellis", "Paper Hearts (Live)"))], "other"),
    (SPOTIFY, [_result(("Somebody Else", "Paper Hearts"))], "other"),           # a cover
    (SPOTIFY, [_result(("", "Paper Planes"))], "other"),
    # Its producer uploaded it, so the artist being someone else says nothing
    (UPLOAD, [_result(("Freddie Dredd", "Darko"))], "same"),
    (UPLOAD, [_result(("Freddie Dredd", "Cha Cha"))], "other"),
    (Want("Darko out now on all platforms go stream", ["Ryan C."], by_uploader=True),
     [_result(("Freddie Dredd", "Darko"))], "same"),
    # Nobody can tell
    (SPOTIFY, [], "unknown"),
    (SPOTIFY, [_result(score=0.99)], "unknown"),
    (SPOTIFY, [_result(("Mara Ellis", "Paper Planes"), score=0.5)], "unknown"),
    (Want("First Love", ["Utada Hikaru"]), [_result(("宇多田ヒカル", "初恋"))], "unknown"),
    (SPOTIFY, ["junk", {"score": None}], "unknown"),
])
def test_what_an_answer_means(want, results, said):
    heard = verdict(want, results)
    assert heard["verdict"] == said and bool(heard.get("as")) == (said == "other")


@pytest.mark.parametrize("channel, heard_as, said", [
    ("Mara Ellis", ("Grinderman", "Paper Planes"), "unknown"),
    ("Mara Ellis - Topic", ("Grinderman", "Paper Planes"), "unknown"),
    ("MaraEllisVEVO", ("Grinderman", "Paper Planes"), "unknown"),
    # Their own channel has their other songs and versions too
    ("Mara Ellis", ("Mara Ellis", "Paper Planes"), "other"),
    ("Mara Ellis", ("Mara Ellis", "Paper Hearts (Live)"), "other"),
    ("Mara Ellis Fans", ("Grinderman", "Paper Planes"), "other"),
    ("", ("Grinderman", "Paper Planes"), "other"),
])
def test_the_artists_own_channel_knows_better(channel, heard_as, said):
    assert verdict(SPOTIFY, [_result(heard_as)], channel)["verdict"] == said


@pytest.fixture
def service(monkeypatch):
    class Service:
        asked: list = []
        results: list = []
        error: Exception | None = None

        def open(self, request, timeout):
            self.asked.append((request, parse_qs(gzip.decompress(request.data).decode())))
            if self.error:
                raise self.error
            return io.BytesIO(json.dumps({"status": "ok", "results": self.results}).encode())
    s = Service()
    s.asked, s.results = [], [_result(("Mara Ellis", "Paper Planes"))]
    monkeypatch.setattr(acoustid, "urlopen", s.open)
    monkeypatch.setattr(acoustid, "fingerprint", lambda path: (201, "AQAB"))
    monkeypatch.setattr(acoustid, "_PAUSE", 0)
    monkeypatch.setenv("ACOUSTID_KEY", "the-app")
    monkeypatch.setenv("ACOUSTID_USER_KEY", "the-person")
    return s


def _track(**more):
    return {"key": "1", "title": "Paper Hearts", "artists": ["Mara Ellis"], **more}


def test_the_question_has_both_keys_and_not_in_the_address(service, tmp_path):
    heard = Recogniser(LOG).for_track("spotify", _track(), tmp_path / "x.m4a")
    assert heard == {"verdict": "other", "as": "Mara Ellis - Paper Planes"}
    [(request, asked)] = service.asked
    assert asked == {"meta": ["recordings"], "duration": ["201"], "fingerprint": ["AQAB"]}
    assert request.headers["Acoustid-app-key"] == "the-app" and request.headers["Acoustid-user-key"] == "the-person"
    assert "the-" not in request.full_url and request.get_method() == "POST"


def test_whose_upload_it_is_comes_from_the_record(service, tmp_path):
    service.results = [_result(("Grinderman", "Paper Planes"))]
    track = _track(match={**MATCH, "channel": "Mara Ellis"})
    assert Recogniser(LOG).for_track("spotify", track, tmp_path / "x.m4a") == {"verdict": "unknown"}


def _refusal(code, message):
    body = json.dumps({"status": "error", "error": {"code": 4, "message": message}}).encode()
    return HTTPError("https://api.acoustid.org", code, "no", Message(), io.BytesIO(body))


@pytest.mark.parametrize("error, asked", [
    (_refusal(400, "invalid API key"), 1),          # it stays wrong
    (_refusal(429, "too many requests"), 1),        # asking on makes it worse
    (_refusal(503, "busy"), 3),
    (URLError("no internet"), 3),
])
def test_it_stops_asking_and_says_why_once(service, tmp_path, caplog, error, asked):
    service.error = error
    listener = Recogniser(LOG)
    assert [listener.for_track("spotify", _track(), tmp_path / "x.m4a") for _ in range(5)] == [None] * 5
    assert len(service.asked) == asked
    [line] = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert "next run tries again" in line and "the-app" not in line


def test_a_file_that_gives_no_fingerprint_isnt_asked_about_again(service, tmp_path, monkeypatch):
    def broken(path):
        raise ValueError("no audio")

    def missing(path):
        raise FileNotFoundError("fpcalc")
    monkeypatch.setattr(acoustid, "fingerprint", broken)
    assert Recogniser(LOG).for_track("spotify", _track(), tmp_path / "x") == {"verdict": "unknown"}
    monkeypatch.setattr(acoustid, "fingerprint", missing)
    assert Recogniser(LOG).for_track("spotify", _track(), tmp_path / "x") is None and not service.asked


@pytest.mark.parametrize("app, user, there, on, says", [
    ("", "", False, False, ""),
    ("a", "", True, False, "ACOUSTID_USER_KEY"),
    ("", "b", True, False, "ACOUSTID_KEY"),
    ("a", "b", False, False, "fpcalc"),
    ("a", "b", True, True, ""),
])
def test_it_is_off_until_everything_is_there(monkeypatch, tmp_path, app, user, there, on, says):
    monkeypatch.setenv("ACOUSTID_KEY", app)
    monkeypatch.setenv("ACOUSTID_USER_KEY", user)
    monkeypatch.setattr(acoustid.shutil, "which", lambda name: "found" if there else None)
    assert acoustid.enabled() is on and (acoustid.trouble().startswith(says) if says else not acoustid.trouble())
    assert (Coordinator(tmp_path, LOG).finisher.listen is not None) is on
    assert not {"ACOUSTID_KEY", "ACOUSTID_USER_KEY"} & subprocess_env().keys()


def test_fpcalcs_answer_is_read(monkeypatch, tmp_path):
    done = subprocess.CompletedProcess([], 0, b'{"duration": 200.6, "fingerprint": "AQAB"}', b"")
    monkeypatch.setattr(acoustid.subprocess, "run", lambda *a, **kw: done)
    assert acoustid.fingerprint(tmp_path / "x") == (201, "AQAB")
    done.returncode, done.stderr = 2, b"ERROR: could not open"
    with pytest.raises(ValueError, match="could not open"):
        acoustid.fingerprint(tmp_path / "x")


@pytest.fixture
def playlist(tmp_path):
    """Two songs: one that our own search found, and one from the source itself."""
    st = StateStore(tmp_path).open("spotify", "https://open.spotify.com/playlist/abc")
    st.update_meta(folder="PL")
    st.sync_tracks([{"key": k, "index": i, "title": "Paper Hearts", "artists": ["Mara Ellis"]}
                    for i, k in enumerate(("1", "2"), 1)])
    (tmp_path / "PL").mkdir()
    for k in ("1", "2"):
        path = tmp_path / "PL" / f"{k}.mp3"
        path.write_bytes(b"\xff\xfb\x90\x00" + b"\0" * 413)
        st.mark(k, DONE, file=path, **({"match": dict(MATCH)} if k == "1" else {}))
    st.save()
    return st


def _finish(st, listen):
    fin = Finisher(LOG, level=False, workers=1, listen=listen)
    asked = fin.submit_playlist(st)
    fin.close()
    return asked


def test_only_songs_we_searched_for_are_listened_to_and_once(playlist, caplog):
    caplog.set_level(logging.INFO)
    heard = []
    _finish(playlist, lambda provider, t, path: heard.append(t["key"]))             # nobody could say
    assert heard == ["1"] and "heard" not in playlist.track("1")["match"]
    file = playlist.file_path(playlist.track("1"))
    assert _finish(playlist, lambda *a: {"verdict": "other", "as": "A - B"}) == 1
    assert playlist.track("1")["match"] == {**MATCH, "heard": {"verdict": "other", "as": "A - B"}}
    assert file.exists() and "may be the wrong song: it sounds like “A - B”" in caplog.text
    assert "1 may be the wrong song" in caplog.text and playlist.summary()["doubted"] == 1
    assert ui_tracks(playlist)[0]["match"]["heard"]["as"] == "A - B"
    assert _finish(playlist, lambda *a: 1 / 0) == 0


def test_a_new_file_is_a_new_question(playlist):
    _finish(playlist, lambda *a: {"verdict": "other", "as": "A - B"})
    playlist.mark("1", DONE, file=playlist.file_path(playlist.track("1")))
    assert "match" not in playlist.track("1") and playlist.summary()["doubted"] == 0


def test_a_crash_while_listening_doesnt_spoil_the_song(playlist):
    fin = Finisher(LOG, level=False, workers=1, listen=lambda *a: 1 / 0)
    fin.submit_playlist(playlist)
    fin.close()
    assert fin.done == 2 and not fin.failed and playlist.track("1")["tagged"]


@pytest.mark.ffmpeg
@pytest.mark.skipif(acoustid.shutil.which("fpcalc") is None, reason="needs fpcalc")
def test_the_real_fpcalc_reads_a_song(tmp_path):
    song = tmp_path / "Zoë 東京 100%.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=20:seed=1", str(song)], check=True)
    length, print_ = acoustid.fingerprint(song)
    assert length == 20 and len(print_) > 50 and os.path.exists(song)
