"""The web server without a window of its own, for tray.ps1 and mac/main.swift: python -m src.desktop

It runs until its standard input closes. That is how the tray icon asks it to quit
(Windows has no way to send Ctrl-C to a program without a window), and it also
closes by itself when the icon is gone, whatever ended it. Either way it stops as
it does on Ctrl-C: a running download gets its Stop and is waited for.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path

import uvicorn

LOG = "server.log"


def _own_input() -> int:
    """Our standard input for us alone; the programs we start get an empty one. On
    Windows a program that inherits it hangs at its start while we wait to read."""
    mine = os.dup(0)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    return mine


def _quit_with_input(server: uvicorn.Server, source: int) -> None:
    with suppress(OSError):
        while os.read(source, 1024):
            pass
    server.should_exit = True


def log_to(path: Path) -> None:
    """What would be in the window: uvicorn's messages, and a run's."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    except OSError:
        return          # songs on a drive that isn't connected: the page opens all the same, and says so (#307)
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger("uvicorn").propagate = True


def main() -> None:
    parser = argparse.ArgumentParser(description="The web page, for the tray icon")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--open-songs", action="store_true", help="Only open the songs' folder, and stop")
    args = parser.parse_args()

    import web_app
    from src.layout import web_file

    if args.open_songs:
        web_app.DEFAULT_OUTPUT.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(web_app.DEFAULT_OUTPUT.resolve())
        elif sys.platform == "darwin":
            subprocess.run(["open", str(web_app.DEFAULT_OUTPUT.resolve())], check=False)
        return

    config = uvicorn.Config(web_app.app, host=args.host, port=args.port, timeout_graceful_shutdown=5,
                            access_log=False)
    log_to(web_file(web_app.DEFAULT_OUTPUT, LOG))
    server = uvicorn.Server(config)
    threading.Thread(target=_quit_with_input, args=(server, _own_input()), name="quit", daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
