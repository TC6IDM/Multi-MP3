"""Signing in to YouTube in a browser window of its own (#367).

The window is an ordinary Chrome or Edge with an empty profile, so the person's own browser is never touched.
Nothing is connected to it while they sign in: a page can tell when a program is (`navigator.webdriver`),
and Google can refuse a sign-in there. Once it is closed, the same browser opens that profile again without a
window and hands over its cookies, which are encrypted for that browser alone. Then the profile is deleted.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src import youtube_account
from src.tools import subprocess_env

START = ("https://accounts.google.com/ServiceLogin?service=youtube&continue="
         "https%3A%2F%2Fwww.youtube.com%2Fsignin%3Faction_handle_signin%3Dtrue%26next%3D%252F")
_PROFILE = "multi-mp3-youtube-"
_READ_SECONDS = 30

_WINDOWS = ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe",
            "BraveSoftware/Brave-Browser/Application/brave.exe")
_MAC = ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium")
_LINUX = ("google-chrome", "google-chrome-stable", "microsoft-edge", "chromium", "chromium-browser", "brave-browser")


def browser() -> Path | None:
    """One that can do this. Firefox and Safari can't."""
    if sys.platform == "win32":
        homes = [Path(home) for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if (home := os.getenv(v))]
        found = [home / exe for exe in _WINDOWS for home in homes]
    elif sys.platform == "darwin":
        found = [folder / f"{name}.app/Contents/MacOS/{name}" for name in _MAC
                 for folder in (Path("/Applications"), Path.home() / "Applications")]
    else:
        found = [Path(path) for name in _LINUX if (path := shutil.which(name))]
    return next((p for p in found if p.is_file()), None)


def as_cookies_txt(cookies: list[dict[str, Any]]) -> str:
    """What the browser hands over, in the format yt-dlp reads."""
    def line(c: dict[str, Any]) -> str:
        domain = str(c["domain"])
        return "\t".join((("#HttpOnly_" if c.get("httpOnly") else "") + domain,
                          "TRUE" if domain.startswith(".") else "FALSE", str(c["path"]),
                          "TRUE" if c.get("secure") else "FALSE", str(int(max(c.get("expires") or 0, 0))),
                          str(c["name"]), str(c["value"])))
    return "\n".join(line(c) for c in cookies)


def _start(*args: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env=subprocess_env())


def _cookies_of(exe: Path, profile: Path) -> list[dict[str, Any]]:
    from websockets.sync.client import connect  # comes with uvicorn[standard]

    port_file = profile / "DevToolsActivePort"
    port_file.unlink(missing_ok=True)
    reader = _start(str(exe), f"--user-data-dir={profile}", "--headless=new", "--remote-debugging-port=0",
                    "--no-first-run", "about:blank")
    try:
        until = time.monotonic() + _READ_SECONDS
        while len(where := port_file.read_text().split() if port_file.exists() else []) != 2:
            if reader.poll() is not None or time.monotonic() > until:
                raise RuntimeError("the browser didn't answer")
            time.sleep(0.1)
        # No proxy: with one set for this computer, the cookies would go through it
        with connect(f"ws://127.0.0.1:{where[0]}{where[1]}", max_size=None, proxy=None) as ws:
            ws.send(json.dumps({"id": 1, "method": "Storage.getCookies"}))
            answer: dict[str, Any] = {}
            while answer.get("id") != 1:
                answer = json.loads(ws.recv(timeout=_READ_SECONDS))
            ws.send(json.dumps({"id": 2, "method": "Browser.close"}))
        reader.wait(10)
        found: list[dict[str, Any]] = answer["result"]["cookies"]
        return found
    finally:
        if reader.poll() is None:
            reader.kill()
            reader.wait(10)


def _delete(profile: Path) -> None:
    for _ in range(20):                     # the browser's last helpers hold its files a moment longer
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            return
        time.sleep(0.25)


class SignInWindow:
    """One at a time. `state`: "" (none), "open" (waiting for the person) or "reading"."""

    def __init__(self, linked: Callable[[], None] | None = None) -> None:
        self.state, self.error = "", ""
        self._linked = linked
        self._lock = threading.Lock()
        self._window: subprocess.Popen[bytes] | None = None
        self._cancelled = False
        self._thread: threading.Thread | None = None

    def open(self) -> bool:
        """False: there is one already. Raises AccountError when it can't."""
        with self._lock:
            if self.state:
                return False
            exe = browser()
            if exe is None:
                raise youtube_account.AccountError("This needs Chrome or Edge on this computer. "
                                                   "A cookies.txt works with any browser.")
            # Of a computer that was switched off in the middle: somebody's sign-in is in there
            for old in Path(tempfile.gettempdir()).glob(f"{_PROFILE}*"):
                shutil.rmtree(old, ignore_errors=True)
            profile = Path(tempfile.mkdtemp(prefix=_PROFILE))       # this user's only
            try:
                self._window = _start(str(exe), f"--user-data-dir={profile}", "--no-first-run",
                                      "--no-default-browser-check", "--disable-background-mode", START)
            except OSError as e:
                _delete(profile)
                raise youtube_account.AccountError(f"The browser didn't open: {e.strerror or e}") from e
            self.state, self.error, self._cancelled = "open", "", False
            self._thread = threading.Thread(target=self._wait, args=(self._window, exe, profile),
                                            name="youtube-sign-in", daemon=True)
            self._thread.start()
            return True

    def _wait(self, window: subprocess.Popen[bytes], exe: Path, profile: Path) -> None:
        error = ""
        try:
            window.wait()
            if not self._cancelled:
                self.state = "reading"
                cookies = [c for c in _cookies_of(exe, profile) if str(c["domain"]).endswith("youtube.com")]
                if not cookies:             # closed at Google's sign-in page
                    raise youtube_account.AccountError(youtube_account.NOBODY)
                youtube_account.link(as_cookies_txt(cookies))
                if self._linked is not None:
                    self._linked()
        except youtube_account.AccountError as e:
            error = str(e)
        except Exception as e:              # never its text: it could have a cookie in it
            error = (f"The sign-in couldn't be read from that window ({type(e).__name__}). "
                     "Try again, or use a cookies.txt.")
        finally:
            _delete(profile)
            self.error, self.state = "" if self._cancelled else error, ""

    def cancel(self) -> None:
        """Close the window and keep nothing."""
        with self._lock:
            if self.state == "open" and self._window is not None:
                self._cancelled = True
                self._window.terminate()
        if self._thread is not None:
            self._thread.join(10)
