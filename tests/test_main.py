"""The command line, with everything that downloads left out — offline."""

import sys

import pytest

import main
from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL


@pytest.mark.parametrize("code, title", [
    (CODE_OK, "Multi-MP3: all done"),
    (CODE_PARTIAL, "Multi-MP3: finished with tracks left"),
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
