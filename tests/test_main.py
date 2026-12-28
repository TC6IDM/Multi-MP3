"""The command line, with everything that downloads left out — offline."""

import sys

import pytest
from rich.text import Text

import main
from src.in_use import in_use
from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL
from src.state import DONE, FAILED, StateStore, playlist_key
from src.tui import DownloadProgress

SET = "https://soundcloud.com/a/sets/b"


@pytest.mark.parametrize("code, title", [
    (CODE_OK, "Multi-MP3: all done"),
    (CODE_PARTIAL, "Multi-MP3: finished, with tracks to do"),
    (CODE_CANCELLED, "Multi-MP3: stopped"),
])
def test_a_run_from_the_command_line_pings_too(tmp_path, monkeypatch, code, title):
    class Run:
        advice = ["Update yt-dlp."]

        def __init__(self, *args, **kwargs):
            pass

        def process_all(self, links, providers):
            return code

        def totals(self):
            return {"done": 3, "total": 4, "pending": 1}

    pinged = []
    monkeypatch.setattr(main, "Coordinator", Run)
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main, "ping", lambda end, logger: pinged.append(end))
    (tmp_path / "in.txt").write_text("https://soundcloud.com/a/sets/b", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["main.py", str(tmp_path / "in.txt"), str(tmp_path / "out")])
    with pytest.raises(SystemExit) as end:
        main.main()
    assert end.value.code == code       # what the ping says doesn't change how the run ends
    assert [(p.title, p.summary) for p in pinged] == [(title, "3/4 tracks downloaded · 1 still to do")]
    assert pinged[0].advice == ["Update yt-dlp."]


@pytest.fixture
def library(tmp_path):
    store = StateStore(tmp_path)
    for link, name in ((SET, "Góa [2024]"), ("https://open.spotify.com/playlist/AbC", "Chill")):
        st = store.open("soundcloud" if link == SET else "spotify", link)
        st.update_meta(name=name)
        st.sync_tracks([{"key": k, "index": i, "id": k, "title": k} for i, k in enumerate("abc", 1)])
        st.mark("a", DONE)
        st.mark("b", FAILED)
    return tmp_path


def _main(monkeypatch, *args):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main, "Coordinator", None)          # nothing may be downloaded
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    with pytest.raises(SystemExit) as end:
        main.main()
    return end.value.code


def test_status_lists_the_playlists(library, monkeypatch, capsys, tmp_path):
    key = playlist_key("soundcloud", SET)
    assert _main(monkeypatch, "--status", "-o", str(library)) == 0
    first, second = capsys.readouterr().out.splitlines()
    assert first == f"SoundCloud: Góa [2024] — 1/3 done · 1 failed · 1 still to do  [{key}]"
    assert second.startswith("Spotify: Chill")
    assert _main(monkeypatch, "--status", "-o", str(tmp_path / "none")) == 0
    assert "No playlists on record" in capsys.readouterr().out and not (tmp_path / "none").exists()


@pytest.mark.parametrize("what", [f"{SET}?si=abc", playlist_key("soundcloud", SET)])
def test_reset_takes_a_link_or_a_key(library, monkeypatch, capsys, what):
    assert _main(monkeypatch, "--reset", what, "-o", str(library)) == 0
    assert "downloads all 3 songs again" in capsys.readouterr().out
    left = {s["provider"]: s["left"] for s in StateStore(library).summaries()}
    assert left == {"soundcloud": 3, "spotify": 2}


def test_status_counts_songs_that_may_be_the_wrong_one(library, monkeypatch, capsys):
    st = StateStore(library).open("soundcloud", SET)
    st.note("a", match={"title": "x", "heard": {"verdict": "other", "as": "A - B"}})
    st.save()
    _main(monkeypatch, "--status", "-o", str(library))
    first, second = capsys.readouterr().out.splitlines()
    assert "1 may be the wrong song" in first and "wrong" not in second


def test_reset_changes_nothing_when_it_cant(library, monkeypatch, capsys):
    assert _main(monkeypatch, "--reset", SET, "--reset", "nonsense", "-o", str(library)) == 1
    assert "no playlist on record for nonsense" in capsys.readouterr().err
    with in_use(library):
        assert _main(monkeypatch, "--reset", SET, "-o", str(library)) == 1
    assert [s["done"] for s in StateStore(library).summaries()] == [1, 1]
    assert _main(monkeypatch, "--reset", SET, "--status") == 2


def test_a_scheduled_run_steps_aside_for_another(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(main, "Coordinator", lambda *a, **kw: ran.append(1) or 1 / 0)
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    links, out = tmp_path / "in.txt", tmp_path / "out"
    links.write_text(SET, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["main.py", str(links), str(out), "--skip-if-busy"])
    with in_use(out):
        main.main()
    assert not ran and "skipped" in (out / "multi-mp3.log").read_text(encoding="utf-8")
    with pytest.raises(ZeroDivisionError):
        main.main()


def test_without_paths_it_works_where_the_page_does(library, monkeypatch, capsys, tmp_path):
    # The daily sync would have gone on in downloads/ while the page showed another folder (#269)
    monkeypatch.setenv("OUTPUT_DIR", str(library))
    assert _main(monkeypatch, "--status") == 0 and "Góa" in capsys.readouterr().out
    monkeypatch.setenv("LINKS_FILE", str(tmp_path / "mine.txt"))
    assert _main(monkeypatch) == 1 and (tmp_path / "mine.txt").exists()


def test_the_bars_say_what_each_provider_is_doing():
    p = DownloadProgress()
    p.add_task("soundcloud (2 playlists)", total=2)
    p.add_task("spotify (1 links)", total=1)

    def texts():
        return [Text.from_markup(t.description).plain for t in p._progress.tasks]

    p.provider_status("soundcloud", "rate", {"rate": 20.0, "workers": 3})
    p.link_started("soundcloud", SET, "Mix [FREE DL]", 137)
    p.track_progress("soundcloud", SET, "track", {"current": 12, "total": 137})
    p.track_progress("soundcloud", SET, "log", {"line": "noise"})
    p.track_progress("spotify", "x", "searching", {"query": "A - B"})
    assert texts() == ["soundcloud (2 playlists)\n  Mix [FREE DL] #12 of 137 · 20 tracks/min",
                       "spotify (1 links)\n  A - B"]
    DownloadProgress(enabled=False).track_progress("soundcloud", SET, "track", {"current": 1, "total": 2})
