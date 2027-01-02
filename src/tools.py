"""The programs the app runs: where they are, and what they get to see of our settings."""

import functools
import os
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_PHONE_HOME = Path.home() / "AppData/Local/Multi-MP3/iphone"        # on Windows, for rustunes_env


def use_own_tools() -> None:
    """Find the ffmpeg and uv that setup.ps1 or setup.sh put in the app's own folder (#269).
    Last on PATH: somebody who has their own chose it."""
    own = PROJECT_ROOT / ".tools"
    if own.is_dir():
        os.environ["PATH"] += os.pathsep + str(own)


@functools.lru_cache(maxsize=1)
def deno_path() -> str | None:
    """The deno binary yt-dlp needs for YouTube's JS challenge.

    Prefers the copy the `deno` wheel installs into this venv, so a native run
    works without a separate install; falls back to whatever is on PATH.
    """
    try:
        import deno
        path = deno.find_deno_bin()
        if path and Path(path).is_file():
            return str(path)
    except Exception:
        pass
    return shutil.which("deno")


# Ours alone. The programs we start read things from the internet, and one that
# prints its environment when it fails would print these (#140). spotdl's runner gets
# its Spotify pair under other names, and takes them out first thing (#111).
_SECRETS = {"WEB_USERNAME", "WEB_PASSWORD", "NOTIFY_URL", "NOTIFY_TOKEN", "SOUNDCLOUD_AUTH_TOKEN",
            "YOUTUBE_YTDLP_OPTS", "SOUNDCLOUD_YTDLP_OPTS", "CLIENTID", "CLIENTSECRET",
            "ACOUSTID_KEY", "ACOUSTID_USER_KEY"}


def subprocess_env() -> dict[str, str]:
    """Environment for child tools: no secrets, and deno's directory on PATH.

    spotdl drives its own yt-dlp with `--js-runtimes deno`, which looks deno up
    on PATH — and a venv's Scripts directory is only on PATH when activated.
    """
    env = {name: value for name, value in os.environ.items() if name.upper() not in _SECRETS}
    deno = deno_path()
    if deno:
        env["PATH"] = str(Path(deno).parent) + os.pathsep + env.get("PATH", "")
    return env


def rustunes_command() -> list[str] | None:
    """The program that talks to an iPhone (src/iphone.py): RUSTUNES_BIN, else the one in the app's own folder."""
    env_bin = os.getenv("RUSTUNES_BIN", "").strip()
    if env_bin:
        return [env_bin]
    for name in ("usr/bin/rustunes.exe", "rustunes"):
        candidate = PROJECT_ROOT / ".tools" / "rustunes" / name
        if candidate.is_file():
            return [str(candidate)]
    return None


def rustunes_path(path: str | Path) -> str:
    """A path as rustunes reads it. On Windows it runs on Cygwin's Unix layer, where C:\\Songs is /c/Songs."""
    text = str(path)
    if sys.platform == "win32":
        text = text.replace("\\", "/")
        if text[1:2] == ":":
            text = f"/{text[0].lower()}{text[2:]}"
    return text


def rustunes_env() -> dict[str, str]:
    """What rustunes gets to see. On Windows it is told where its folders are: its record of what it put on a
    phone goes beside the YouTube sign-in, in the user's own folder, so an update of the app leaves it alone."""
    env = subprocess_env()
    if sys.platform == "win32":
        for name, part in (("HOME", ""), ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                           ("XDG_CONFIG_HOME", "config"), ("TMPDIR", "tmp")):
            (_PHONE_HOME / part).mkdir(parents=True, exist_ok=True)
            env[name] = rustunes_path(_PHONE_HOME / part)
    return env


def spotdl_command() -> str | None:
    """Path to the spotdl executable, which lives in its own virtualenv.

    Every spotdl release pins uvicorn<0.24 and rich<14, so it can't share the
    app's environment without freezing the web stack. Order: SPOTDL_BIN, then the project's .venv-spotdl, then PATH.
    """
    env_bin = os.getenv("SPOTDL_BIN", "").strip()
    if env_bin:
        return env_bin
    for candidate in (PROJECT_ROOT / ".venv-spotdl" / "Scripts" / "spotdl.exe",
                      PROJECT_ROOT / ".venv-spotdl" / "bin" / "spotdl"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("spotdl")


def spotdl_python() -> str | None:
    """The Python interpreter of spotdl's virtualenv, for spotdl_runner.py.

    Found next to the spotdl executable (Scripts\\python.exe / bin/python).
    SPOTDL_PYTHON overrides. None when spotdl wasn't installed into a venv of
    its own (pipx, a system package) — then spotdl runs plain, without the
    track-list handshake.
    """
    env_py = os.getenv("SPOTDL_PYTHON", "").strip()
    if env_py:
        return env_py
    spotdl = spotdl_command()
    if not spotdl:
        return None
    folder = Path(spotdl).parent
    for name in ("python.exe", "python3", "python"):
        candidate = folder / name
        if candidate.is_file():
            return str(candidate)
    return None
