"""Versions, the one-click yt-dlp update, and housekeeping for the System tab."""

from __future__ import annotations

import functools
import importlib.metadata
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from src.health import version_age_days
from src.in_use import is_in_use
from src.layout import ERRORS_DIR, PARTIAL_DIR, SET_ASIDE, WEB_DIR
from src.songfile import is_song, temp_files
from src.tools import deno_path, spotdl_command, spotdl_python, subprocess_env

# yt-dlp's extractors break whenever a site changes, and a fix usually ships
# within days — so this one package is allowed to move ahead of the lockfile.
YTDLP_SPEC = "yt-dlp[default,curl-cffi]"
OLD_YTDLP_DAYS = 30


def in_docker() -> bool:
    return Path("/.dockerenv").exists()


def _run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=subprocess_env())


def _package_version(python: str, package: str) -> str | None:
    """A package's installed version as seen by a given interpreter (fresh
    process, so it reflects an update this server hasn't reloaded yet)."""
    try:
        r = _run([python, "-c", f"import importlib.metadata as m; print(m.version({package!r}))"], 60)
        return (r.stdout.strip() or None) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def notice(message: str, action: str = "") -> dict[str, str]:
    """A sentence for the page to show, and what it puts behind it: "system" is a link to
    the System tab. Written here, so that no wording is taken apart in the browser (#213)."""
    return {"message": message, "action": action}


def missing_tools(spotdl: bool, deno: bool) -> list[dict[str, str]]:
    """What a run would trip over, before it is started."""
    found = []
    if not spotdl:
        found.append(notice("spotdl isn't installed, so Spotify links will fail. It has its own environment, "
                            ".venv-spotdl: do that step of the set-up again, or set SPOTDL_BIN in .env."))
    if not deno:
        found.append(notice("Deno wasn't found, so YouTube downloads will fail with HTTP 403. It comes with the app: "
                            "run `uv sync --extra web` in its folder, then restart it."))
    return found


@functools.lru_cache(maxsize=8)
def _version_lately(python: str, package: str, _minute: int) -> str | None:
    """_package_version, asked once a minute: it starts a Python each time, and
    the System tab and the end of every run wait for three of them (#130)."""
    return _package_version(python, package)


@functools.lru_cache(maxsize=1)
def _deno_version() -> str | None:
    deno = deno_path()
    if not deno:
        return None
    try:
        r = _run([deno, "--version"], 30)
        first = (r.stdout or "").splitlines()[:1]
        return first[0].replace("deno ", "").split(" ")[0] if first else None
    except (OSError, subprocess.SubprocessError):
        return None


def _norm_version(v: str | None) -> str:
    """'2026.08.19' (yt-dlp's own string) and '2026.8.19' (pip's) are the same."""
    return ".".join(str(int(p)) if p.isdigit() else p for p in (v or "").split("."))


def versions() -> dict[str, Any]:
    import yt_dlp.version

    spotdl_py = spotdl_python()
    minute = int(time.monotonic() // 60)
    loaded = _norm_version(yt_dlp.version.__version__)
    installed = _norm_version(_version_lately(sys.executable, "yt-dlp", minute)) or loaded
    return {
        "python": platform.python_version(),
        "yt_dlp": installed,
        "yt_dlp_loaded": loaded,
        # Updated on disk but this server still runs the old one in memory.
        "restart_required": installed != loaded,
        "spotdl": _version_lately(spotdl_py, "spotdl", minute) if spotdl_py else None,
        "spotdl_yt_dlp": _version_lately(spotdl_py, "yt-dlp", minute) if spotdl_py else None,
        "spotdl_found": bool(spotdl_command()),
        "deno": _deno_version(),
        "ffmpeg": bool(shutil.which("ffmpeg")),
    }


_newest = ""          # what the last update said is the latest there is


def ytdlp_days_old() -> int | None:
    """Days since the installed yt-dlp came out, once that is long enough to say so before a run (#37).

    Asked with every status, so it reads the package's own files and starts nothing.
    None when an update just found nothing newer: the advice would never go away.
    """
    try:
        version = _norm_version(importlib.metadata.version("yt-dlp"))
    except importlib.metadata.PackageNotFoundError:
        return None
    age = version_age_days(version)
    return age if age is not None and age > OLD_YTDLP_DAYS and version != _newest else None


def latest_ytdlp() -> str | None:
    try:
        with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=10) as r:
            return str(json.load(r)["info"]["version"])
    except Exception:
        return None


def _install(python: str, spec: str, *flags: str) -> tuple[bool, str]:
    """pip install -U into the environment that owns `python`.

    uv-built environments have no pip, so fall back to `uv pip`."""
    try:
        r = _run([python, "-m", "pip", "install", "--upgrade", *flags, spec])
        if r.returncode == 0:
            return True, ""
        if "No module named pip" in (r.stderr + r.stdout):
            beside = Path(sys.executable).parent / ("uv.exe" if sys.platform == "win32" else "uv")
            uv = shutil.which("uv") or (str(beside) if beside.is_file() else None)
            if uv:
                r = _run([uv, "pip", "install", "--python", python, "--upgrade", *flags, spec])
                if r.returncode == 0:
                    return True, ""
    except subprocess.TimeoutExpired as e:
        return False, f"It took longer than {e.timeout / 60:.0f} minutes. Is the internet slow? Try again later."
    except OSError as e:
        return False, str(e)
    return False, (r.stderr or r.stdout).strip()[-500:]


def _starts(python: str) -> bool:
    """Whether the installed yt-dlp loads, in a fresh process: this one still has the old one."""
    try:
        return _run([python, "-c", "import yt_dlp; print(yt_dlp.version.__version__)"], 120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _update(python: str, spec: str) -> dict[str, Any]:
    """Upgrade yt-dlp in one environment, and put the old version back if the new one doesn't start.

    This button is pressed when everything fails already, so it must never leave
    less than there was. An install that failed is checked too: stopped half way,
    it can have taken the old version out (#129).
    """
    before = _package_version(python, "yt-dlp")
    ok, error = _install(python, spec)
    if not _starts(python):
        ok = False
        problem = error or f"yt-dlp {_package_version(python, 'yt-dlp')} doesn't start."
        if before:
            # Itself first, whatever pip thinks is there, then what it needs
            _install(python, f"yt-dlp=={before}", "--force-reinstall", "--no-deps")
            _install(python, f"{spec}=={before}")
        error = (f"{problem} The version from before ({before}) is back." if before and _starts(python)
                 else f"{problem} The version from before couldn't be put back, so downloads fail until "
                      "yt-dlp is installed again.")
    return {"before": before, "after": _package_version(python, "yt-dlp"), "ok": ok, "error": error}


def cant_write(folder: Path) -> str | None:
    """Why nothing can be saved in the downloads folder, if that is so. In Docker on
    Linux it can belong to root: from an older image, or because Docker made it (#168)."""
    probe = folder / f".write-test-{uuid.uuid4().hex[:12]}"     # two requests can ask at once
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe.touch()
        probe.unlink()
    except OSError as e:
        hint = (". On Linux, with Docker: run `sudo chown -R 1000 downloads .spotdl` in the app's folder "
                "(or your APP_UID)" if isinstance(e, PermissionError) and os.name != "nt" else "")
        return f"The app can't write in {folder}: {e.strerror or e}{hint}"
    return None


def update_ytdlp(logger: logging.Logger | None = None) -> dict[str, Any]:
    """Upgrade yt-dlp for the app and for spotdl's own environment."""
    global _newest
    result = _update(sys.executable, YTDLP_SPEC)
    if result["ok"]:
        _newest = result["after"]
    spotdl_py = spotdl_python()
    if spotdl_py:
        result["spotdl"] = _update(spotdl_py, "yt-dlp")
    _version_lately.cache_clear()       # the System tab shows the new ones at once
    if logger:
        for name, r in (("yt-dlp", result), ("spotdl's yt-dlp", result.get("spotdl"))):
            if r and r["ok"]:
                logger.info(f"⬆️ {name} {r['before']} → {r['after']}")
            elif r:
                logger.warning(f"⚠️ {name} wasn't updated: {r['error']}")
    result["restart_required"] = result["after"] != result["before"]
    result["restart"] = ("Run `docker compose restart web`" if in_docker()
                         else "Close the app and start it again") + " to use it."
    return result


# Interrupted downloads and half-written copies are left alone for this long. A run
# of an older version, or one whose computer slept, doesn't say that it is running.
_LEFTOVER_HOURS = 6


def _touched(path: Path) -> float:
    """When this file was last written, or came to be here: a copy, and a download
    that yt-dlp dates by its upload, have an old date from their first second."""
    st = path.stat()
    return max(st.st_mtime, st.st_ctime)


def cleanup(output_dir: Path, busy: bool = False, error_age_days: int = 30) -> dict[str, Any]:
    """Delete leftovers nobody needs: finished jobs' input files, old spotdl
    error lists, and (when nothing is running, here or in another process)
    interrupted downloads."""
    removed, freed = 0, 0
    busy = busy or is_in_use(output_dir)

    def rm_older(files: Iterable[Path], hours: float) -> None:
        cutoff = time.time() - hours * 3600
        for p in files:
            try:
                if p.is_file() and _touched(p) < cutoff:
                    rm(p)
            except OSError:
                pass

    def rm(p: Path) -> None:
        nonlocal removed, freed
        try:
            size = p.stat().st_size
            p.unlink()
            removed += 1
            freed += size
        except OSError:
            pass

    cutoff = time.time() - error_age_days * 86400
    if not busy:
        for p in (output_dir / WEB_DIR).glob("input_*.txt"):
            rm(p)
    for p in (output_dir / ERRORS_DIR).glob("*"):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                rm(p)
        except OSError:
            pass
    if not busy:
        # Half-written temp copies a crash left beside the real file (tagging,
        # levelling, copies, a recovery download). The real file was never touched.
        rm_older(temp_files(output_dir), _LEFTOVER_HOURS)
        # spotdl killed mid-song leaves its download (.webm) and cover art
        # (.webp) beside the MP3s, and never comes back for them. A day old,
        # so a spotdl run still going in another process keeps its files.
        # Only those two extensions, only in playlist folders: never a song.
        for pattern in ("*/*.webm", "*/*.webp"):
            rm_older((p for p in output_dir.glob(pattern) if not p.parent.name.startswith(".")), 24)
    partial = output_dir / PARTIAL_DIR
    if not busy and partial.is_dir():
        # Set-aside Spotify copies are the only copy of a file until their
        # playlist next runs — never deleted here.
        rm_older([p for p in partial.rglob("*") if SET_ASIDE not in p.parts], _LEFTOVER_HOURS)
    return {"removed": removed, "freed_bytes": freed, "busy": busy}


def folder_stats(folder: Path) -> tuple[int, int]:
    """(song count, total bytes) for one playlist folder."""
    count = size = 0
    try:
        # Not iterdir: Windows lists a folder with every size in it, and asking
        # for each one again took the Library 2 seconds for 12,000 songs (#161).
        with os.scandir(folder) as entries:
            for entry in entries:
                if is_song(Path(entry.name)) and not entry.name.startswith("."):
                    try:
                        size += entry.stat().st_size
                        count += 1
                    except OSError:
                        pass
    except OSError:
        pass
    return count, size
