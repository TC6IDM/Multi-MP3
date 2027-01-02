"""The web server without a window of its own, for tray.ps1 and mac/main.swift: python -m src.desktop

It runs until its standard input closes. That is how the tray icon asks it to quit
(Windows has no way to send Ctrl-C to a program without a window), and it also
closes by itself when the icon is gone, whatever ended it. Either way it stops as
it does on Ctrl-C: a running download gets its Stop and is waited for.

With --notices it prints a line for each message that belongs by the clock (#390), and who started it shows it.

With --updates it can also end by itself, with updater.EXIT_CODE: a newer version is there, and
who started it puts it in place (#336).
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import uvicorn

from src.updater import EXIT_CODE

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


class LastUse:
    """When somebody last did something on the page. One that is only open asks for the status all day,
    and a song that is playing can be one request for an hour."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.at = time.monotonic()
        self.now = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("path") == "/api/status":
            await self.app(scope, receive, send)
            return
        self.now += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.now -= 1
            self.at = time.monotonic()

    def quiet_for(self) -> float:
        return 0.0 if self.now else time.monotonic() - self.at


_log: logging.Handler | None = None


def log_to(path: Path) -> None:
    """What would be in the window: uvicorn's messages, and a run's. Again with another path when the songs are
    somewhere else (#348): Windows wouldn't let anybody delete the old folder while this file is open."""
    global _log
    if _log is not None:
        logging.getLogger().removeHandler(_log)
        _log.close()
        _log = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    except OSError:
        return          # songs on a drive that isn't connected: the page opens all the same, and says so (#307)
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
    logging.getLogger().addHandler(handler)
    _log = handler
    logging.getLogger("uvicorn").propagate = True


def notice(title: str, text: str) -> None:
    """One line of JSON, in ASCII: Windows reads a program's output in a code page of its own."""
    with suppress(OSError, ValueError):     # nobody reads it any more
        print(json.dumps({"title": title, "text": text}), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="The web page, for the tray icon")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--open-songs", action="store_true", help="Only open the songs' folder, and stop")
    parser.add_argument("--updates", action="store_true", help="Who starts this can put a newer version in place")
    parser.add_argument("--notices", action="store_true", help="Who starts this shows the lines it prints")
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

    used = LastUse(web_app.app)
    config = uvicorn.Config(used, host=args.host, port=args.port, timeout_graceful_shutdown=5,
                            access_log=False)
    log_to(web_file(web_app.DEFAULT_OUTPUT, LOG))
    web_app.on_move = lambda: log_to(web_file(web_app.DEFAULT_OUTPUT, LOG))
    if args.notices:
        web_app.by_itself.tell = notice
    server = uvicorn.Server(config)
    threading.Thread(target=_quit_with_input, args=(server, _own_input()), name="quit", daemon=True).start()
    leaving = threading.Event()
    if args.updates:
        def leave() -> None:
            leaving.set()
            server.should_exit = True

        web_app.updater.tidy()
        web_app.updater.leave = leave
        web_app.updater.watch(lambda: web_app.DEFAULT_OUTPUT, used.quiet_for, web_app.refuse_while_busy,
                              web_app.hold_for_update)
    server.run()
    if leaving.is_set():
        sys.exit(EXIT_CODE)


if __name__ == "__main__":
    main()
