"""Tell you when a run finishes, wherever you are.

The web UI shows a browser notification by itself. For a phone ping, set
NOTIFY_URL to:

  * an ntfy topic — https://ntfy.sh/<your-topic> (or your own ntfy server);
    install the ntfy app and subscribe to the same topic, or
  * a Discord webhook — https://discord.com/api/webhooks/…

Anything else is sent the same way as ntfy: a plain-text POST with a Title
header, which most webhook receivers accept. NOTIFY_TOKEN is an access token
for a server that asks for one.

A topic on the public ntfy.sh has no password: whoever guesses its name can read
it, and write to it. So pick a name nobody guesses. What is sent is the counts
of a run and the advice, never song names or links.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from typing import NamedTuple

from src.job_manager import CANCELLED, COMPLETED, PARTIAL

RETRY_SECONDS = 5
DISCORD_LIMIT = 2000        # characters; a longer message is refused whole


def _address() -> str:
    return os.getenv("NOTIFY_URL", "").strip()


def configured() -> bool:
    """Is there anywhere to send a ping?"""
    return bool(_address())


def notify(title: str, message: str, logger: logging.Logger | None = None,
           url: str | None = None, tries: int = 2) -> bool:
    """Send one notification. Never raises — a failed ping mustn't fail a run."""
    target = url.strip() if url is not None else _address()
    if not target:
        return False
    if not target.lower().startswith(("https://", "http://")):
        # urllib opens file:// and ftp:// addresses just as happily
        if logger:
            logger.warning("⚠️ NOTIFY_URL has to start with https:// or http://, so nothing was sent")
        return False
    try:
        if "discord.com/api/webhooks" in target or "discordapp.com/api/webhooks" in target:
            body = json.dumps({"content": f"**{title}**\n{message}"[:DISCORD_LIMIT],
                               "allowed_mentions": {"parse": []}}).encode("utf-8")
            headers = {"Content-Type": "application/json"}
        else:
            body = message.encode("utf-8")
            # HTTP headers are latin-1; ntfy reads an RFC 2047-free title fine
            # as long as it has no emoji, so keep the header plain.
            headers = {"Title": title.encode("ascii", "ignore").decode() or "Multi-MP3",
                       "Content-Type": "text/plain; charset=utf-8"}
        req = urllib.request.Request(target, data=body, headers=headers, method="POST")
        token = os.getenv("NOTIFY_TOKEN", "").strip()
        if token and "Title" in headers:        # not Discord: its address is the secret
            # "Unredirected": never handed on to wherever a redirect leads
            req.add_unredirected_header("Authorization", f"Bearer {token}")
        for left in reversed(range(tries)):
            try:
                with urllib.request.urlopen(req, timeout=10):
                    return True
            except OSError as e:
                # A refusal stays one; a server or network having a moment may not.
                refused = isinstance(e, urllib.error.HTTPError) and e.code < 500 and e.code != 429
                if refused or not left:
                    raise
            time.sleep(RETRY_SECONDS)
        return False
    except Exception as e:
        if logger:
            logger.warning(f"Notification to NOTIFY_URL failed: {e}")
        return False


def run_summary(status: str, counts: dict[str, int]) -> tuple[str, str]:
    """Title and body for a finished run."""
    done, total = counts.get("done", 0), counts.get("total", 0)
    failed, pending = counts.get("failed", 0), counts.get("pending", 0)
    title = {
        COMPLETED: "Multi-MP3: all done",
        PARTIAL: "Multi-MP3: finished, with tracks to do",
        CANCELLED: "Multi-MP3: stopped",
    }.get(status, "Multi-MP3: run failed")
    if not total:
        return title, f"Run {status}."
    parts = [f"{done}/{total} tracks downloaded"]
    if failed:
        parts.append(f"{failed} failed")
    if pending:
        parts.append(f"{pending} still to do")
    # Part of the total: without a word about them, "all done" came with
    # "130/137 tracks downloaded" and nothing to say what the 7 were.
    if unavailable := counts.get("unavailable", 0):
        parts.append(f"{unavailable} unavailable")
    return title, " · ".join(parts)


class RunEnd(NamedTuple):
    """What there is to say about a finished run."""
    status: str             # one of job_manager.FINISHED
    title: str
    summary: str
    advice: list[str]       # "Update yt-dlp"-type suggestions


def run_end(status: str, counts: dict[str, int], advice: list[str]) -> RunEnd:
    return RunEnd(status, *run_summary(status, counts), advice)


def ping(end: RunEnd, logger: logging.Logger | None = None) -> bool:
    """Send a finished run to NOTIFY_URL. It can take 10 s or more, so do it last."""
    # The page has its own link to the button; a phone has to be told where it is.
    where = ["The button is on the web page's System tab."] if end.advice else []
    return notify(end.title, "\n".join([end.summary, *end.advice, *where]), logger)
