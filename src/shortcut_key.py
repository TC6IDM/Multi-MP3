"""The key that lets a Shortcut on the iPhone start a run, and ask how it goes (#309).

It works on one address of the web server and nowhere else, also where that asks for a
login. It is shown once: only its fingerprint is kept, so nobody who reads the file, or a
backup of it, can start anything with it. There is one key, and a new one ends the old.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from src.layout import web_file
from src.utils import write_safely

ADDRESS = "/api/shortcut"
_FILE = "shortcut-key.json"


def _read(output_dir: Path) -> dict[str, Any]:
    with suppress(OSError, ValueError):
        kept = json.loads(web_file(output_dir, _FILE).read_text(encoding="utf-8"))
        if isinstance(kept, dict) and isinstance(kept.get("sha256"), str):
            return kept
    return {}


def _write(output_dir: Path, kept: dict[str, Any]) -> None:
    write_safely(web_file(output_dir, _FILE), json.dumps(kept).encode("utf-8"))


def _fingerprint(key: str) -> str:
    # No slow hash: that is for passwords people make up, and nobody guesses 32 random bytes
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def make(output_dir: Path) -> str:
    """A new key, in place of the one there was."""
    key = f"mm3_{secrets.token_urlsafe(32)}"
    _write(output_dir, {"sha256": _fingerprint(key), "made": time.time()})
    return key


def forget(output_dir: Path) -> None:
    web_file(output_dir, _FILE).unlink(missing_ok=True)


def about(output_dir: Path) -> dict[str, float | None]:
    """When the key was made and last used; None when there is none."""
    kept = _read(output_dir)
    return {"made": kept.get("made"), "used": kept.get("used")}


def fits(output_dir: Path, header: str) -> bool:
    """Is this Authorization header the key? With "Bearer" before it or not: that word is
    the easiest thing to forget in a Shortcut."""
    word, _, rest = header.strip().partition(" ")
    given = rest.strip() if word.lower() == "bearer" else header.strip()
    kept = _read(output_dir)
    if not kept or not secrets.compare_digest(_fingerprint(given), kept["sha256"]):
        return False
    with suppress(OSError):
        _write(output_dir, {**kept, "used": time.time()})
    return True
