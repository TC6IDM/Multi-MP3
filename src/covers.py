"""The picture each playlist has in the Library."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from urllib.request import Request, urlopen

from src.layout import icon_for
from src.utils import BROWSER_UA


def save_cover(output_dir: Path, folder: str, url: str | None, logger: logging.Logger,
               cancel: threading.Event | None = None) -> None:
    """Fetch a playlist's cover once. One CDN request, not an API call.

    It can take the whole 15 s on a slow network, so call it when nothing is
    waiting for it. Never raises: a run is worth more than its picture.
    """
    if not url or not folder or (cancel is not None and cancel.is_set()):
        return
    target = icon_for(output_dir, folder)
    if target.exists():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(Request(url, headers={"User-Agent": BROWSER_UA}), timeout=15) as resp:
            data = resp.read()
        # In one step: half a picture from a cut write would be kept for good.
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
    except Exception as e:
        logger.debug(f"Cover fetch failed: {e}")
