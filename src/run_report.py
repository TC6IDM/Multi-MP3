"""What a run did, playlist by playlist, for History (#36).

The Live tab forgets a run fifteen minutes after it ended, and History only had its
totals: which songs were new meant opening every playlist.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from src.naming import known, song_for
from src.state import FAILED, PlaylistState, StateStore

# Names kept of each kind for each playlist, beside the full count. The first run of a
# library is thousands of songs, and jobs.json holds 200 runs.
KEPT = 100


def _names(st: PlaylistState, tracks: Iterable[dict[str, Any]]) -> dict[str, Any]:
    names = [known(song_for(st.provider, t)[0]) or f"Track {t.get('index') or '?'}" for t in tracks]
    return {"count": len(names), "names": names[:KEPT]}


def playlists(store: StateStore) -> list[dict[str, Any]]:
    """Every playlist this run touched, with what changed in it."""
    report = []
    for st in store.opened():
        s, new = st.summary(), st.new_songs()
        # (In an Apple Music playlist every song is from YouTube.)
        found = [] if st.provider == "applemusic" else [
            t for t in new if t.get("match") and not t["match"].get("by_hand")]
        report.append({
            **{k: s[k] for k in ("provider", "key", "name", "url")},
            **{k: s[k] for k in ("done", "failed", "pending", "unavailable", "total")},
            "new": _names(st, new), "youtube": _names(st, found), "removed": _names(st, st.left),
            "missing": _names(st, (t for t in st.ordered() if t.get("status") == FAILED)),
        })
    return report
