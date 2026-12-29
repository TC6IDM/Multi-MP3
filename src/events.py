"""Every type of event a run sends to the page.

The bus keeps the state types in full and sheds the log types under load; the
page's handleLiveEvent (static/js/live.js) has to know each state type.
tests/test_event_bus.py holds both to this list. What each event carries is in
CLAUDE.md, "Event protocol".
"""

from __future__ import annotations

from src.job_manager import FINISHED

JOB_STARTED = "job.started"
JOB_ENDED = {status: f"job.{status}" for status in FINISHED}
LINK_STARTED = "link.started"
LINK_METADATA = "link.metadata"
LINK_COMPLETE = "link.complete"
TRACK_PROGRESS = "track.progress"
# The rate limiter's news, by its own names for it
PROVIDER = {"cooldown": "provider.cooldown", "rate": "provider.rate"}
# YouTube refuses a guest (#367). linked: there is an account, and YouTube no longer accepts it
YOUTUBE_REFUSED = "youtube.refused"

LOG = "log"
TRACK_LOG = "track.log"     # one playlist's raw output

# The last message of a stream. The server writes it itself: it isn't on the bus.
DONE = "done"

# Losing one of these leaves the page showing a stale state, such as a card
# stuck on "Downloading" forever.
STATE_EVENTS = frozenset({JOB_STARTED, *JOB_ENDED.values(), LINK_STARTED, LINK_METADATA, LINK_COMPLETE,
                          TRACK_PROGRESS, *PROVIDER.values(), YOUTUBE_REFUSED})
LOG_EVENTS = frozenset({LOG, TRACK_LOG})
