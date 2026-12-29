"""Songs YouTube had something close for, but not close enough to take without asking (#42).

A search that finds nothing it is sure of keeps the best of what it saw on the song's
record (`close`). The Library's "Check matches" lists those songs. "Use this" downloads
one the way a pasted link is (src/chosen.py), "None of these" makes sure the same videos
are never offered, or taken, for that song again (`not_these`).

The Live tab shows them too, under a song that failed (#356): more of them, and with a search
when there are none on record (src/try_again.py, `look_around`).
"""

from __future__ import annotations

from typing import Any

from src.match import ACCEPT, Candidate, Scored, Want, difference, wanted
from src.state import FAILED, UNAVAILABLE, PlaylistState, StateStore

# The best one has to be at least this good, or there is nothing to ask about: the same
# title by somebody else is at 0.5 to 0.65, and so is another recording of the right song.
CLOSE = 0.5
# Then these come with it: the right title with another length is at 0.3.
WORTH_SHOWING = 0.3
KEPT = 5            # and as many as Live shows (the owner, 2026-12-28)
SHOWN = 3           # in the Library, where many songs are under each other


def worth_asking(closest: Scored | None) -> list[dict[str, Any]]:
    """What the record keeps of a search that found nothing it could take."""
    if closest is None or not CLOSE <= closest.score < ACCEPT:
        return []
    return kept(closest)


def kept(closest: Scored) -> list[dict[str, Any]]:
    """The best of what a search saw, as a record has it."""
    return [{**s.record(), "id": s.candidate.id, "duration": s.candidate.duration}
            for s in [closest, *closest.others][:KEPT] if s.score >= WORTH_SHOWING]


def to_pick_from(provider: str, t: dict[str, Any], close: list[dict[str, Any]]) -> dict[str, Any]:
    """A missing song and these videos, for a person who picks one."""
    want = song_wanted(provider, t)
    return {"title": want.title or t.get("title") or "", "artist": ", ".join(want.artists[:2]),
            "length": want.duration,
            "candidates": [{"url": c["url"], "title": c["title"], "channel": c.get("channel") or "",
                            "length": c.get("duration"), "score": c.get("score"),
                            "differs": difference(want, Candidate(c["url"], c["title"], c.get("channel") or "",
                                                                  c.get("duration")))}
                           for c in close]}


def song_wanted(provider: str, t: dict[str, Any]) -> Want:
    ms = t.get("duration_ms")
    return wanted(provider, t, ms / 1000 if ms else None)


def refused(t: dict[str, Any]) -> set[str]:
    """The videos somebody said aren't this song."""
    return set(t.get("not_these") or [])


def none_of_these(st: PlaylistState, t: dict[str, Any]) -> None:
    """The caller saves."""
    st.note(t["key"], close=[], not_these=sorted(refused(t) | {c["id"] for c in t.get("close") or [] if c.get("id")}))


def songs(store: StateStore) -> list[dict[str, Any]]:
    """Every song still missing that has something to choose from, for the page."""
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for s in store.summaries():
        st = store.load(s["provider"], s["key"]) if s["failed"] or s["unavailable"] else None
        for t in st.ordered() if st is not None and st.folder else []:
            if t.get("status") not in (FAILED, UNAVAILABLE) or not t.get("close"):
                continue
            # (A playlist saved under two links has two records, and one row here.)
            found.setdefault((s["folder"].casefold(), s["provider"], t["key"]), {
                "folder": s["folder"], "provider": s["provider"], "key": t["key"], "playlist": s["name"],
                **to_pick_from(s["provider"], t, t["close"][:SHOWN])})
    return sorted(found.values(), key=lambda r: (r["playlist"].lower(), r["title"].lower()))
