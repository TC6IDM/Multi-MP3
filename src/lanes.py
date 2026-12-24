"""What every lane does the same way: the page's track list, and the lines a
playlist starts and ends with in the log. (Copying a song another playlist has
is dedupe.copy_duplicate; counting failures is health.record.)"""

from __future__ import annotations

import logging
from typing import Any

from src.models import CODE_CANCELLED, CODE_OK, CODE_PARTIAL
from src.state import DONE, FAILED, PENDING, UNAVAILABLE, PlaylistState


def ui_tracks(st: PlaylistState, failed: str = "pending") -> list[dict[str, Any]]:
    """The track list the page shows. `failed` is what a song that failed counts
    as: "pending" at the start of a run that will try it again."""
    shown = {DONE: "downloaded", UNAVAILABLE: "unavailable", FAILED: failed}
    rows = []
    for t in st.ordered():
        status = t.get("status", PENDING)
        rows.append({
            "num": t.get("index"), "title": t.get("title") or f"Track {t.get('index')}",
            "placeholder": not t.get("title"),  # the page replaces the made-up title when it learns the real one
            "artists": t.get("artists") or [], "id": t.get("id") or "",
            "status": shown.get(status, "pending"),
            "error": t.get("error") or "", "archived": status == DONE,
            **({"recovered": True, "match": t["match"]} if status == DONE and t.get("match") else {}),
        })
    return rows


def log_start(logger: logging.Logger, label: str, name: str, st: PlaylistState, to_fetch: int, note: str) -> None:
    s = st.summary()
    logger.info(f"📋 {label}: {name} — {s['total']} tracks, {s['done']} done, {to_fetch} to fetch{note}")


def log_end(logger: logging.Logger, label: str, name: str, st: PlaylistState, cancelled: bool) -> int:
    """Say how a playlist ended. Returns its code."""
    s = st.summary()
    extra = f" · {s['unavailable']} unavailable" if s["unavailable"] else ""
    if s["left"] == 0:
        logger.info(f"✅ {label}: {name} — all {s['done']} tracks downloaded{extra}")
        return CODE_OK
    if cancelled:
        logger.info(f"⏹️ {label}: {name} — stopped at {s['done']}/{s['total']}, {s['left']} still to do")
        return CODE_CANCELLED
    logger.warning(f"⚠️ {label}: {name} — {s['done']}/{s['total']} done · {s['failed']} failed · "
                   f"{s['pending']} still to do{extra}. Re-run to continue from here.")
    return CODE_PARTIAL
