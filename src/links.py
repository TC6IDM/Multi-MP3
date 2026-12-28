"""links.txt as a list of entries the Dashboard can edit — without losing the file's shape.

The file stays plain text you can still edit by hand: one link per line, an
optional label after it (or a Markdown `[label](url)`), and a leading `#` to
switch a link off. Every line the Dashboard didn't change is written back exactly
as it was, links included: a note before a link used to be moved behind it by
any save (#117).

Everything that reads links.txt goes through parse(): the Links tab, a run from
the page and one from the command line. Each used to have its own reader, and a
playlist the tab showed as switched off was downloaded all the same (#115).
"""

from __future__ import annotations

import difflib
import errno
import logging
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from src.models import PROVIDER_LABELS, PROVIDERS
from src.state import playlist_key
from src.utils import clean_url, provider_for, write_safely

_MD_LINK = re.compile(r"^\[(?P<label>[^\]]*)\]\((?P<url>[^)\s]+)\)\s*(?P<rest>.*)$")

BACKUPS = 3
EXAMPLE = Path(__file__).parent.parent / "links.example.txt"
_ICONS = {"spotify": "📀", "applemusic": "🍎", "youtube": "📺", "soundcloud": "🔊"}


@dataclass
class LinkEntry:
    line: int            # position in the file (entries and raw lines together)
    url: str
    provider: str
    label: str
    enabled: bool
    markdown: bool       # written back as [label](url)
    key: str             # the playlist's record key
    raw: str = ""        # the line as it is in the file

    def to_dict(self) -> dict[str, object]:
        d = asdict(self)
        del d["raw"]
        return d

    def same_as(self, other: LinkEntry) -> bool:
        return ((self.url, self.label.split(), self.enabled, self.markdown)
                == (other.url, other.label.split(), other.enabled, other.markdown))


def parse(text: str) -> list[LinkEntry | str]:
    """Each line → a LinkEntry, or the raw line itself (comments, blanks)."""
    out: list[LinkEntry | str] = []
    for i, raw in enumerate(text.split("\n")):
        stripped = raw.strip().lstrip("\ufeff").strip()     # the mark an older Notepad starts a file with
        enabled = not stripped.startswith("#")
        body = stripped.lstrip("#").strip()
        url = clean_url(body) if body else ""
        provider = provider_for(url) if url else None
        if not url or provider is None:
            out.append(raw)
            continue
        m = _MD_LINK.match(body)
        if m and m.group("url") == url:
            label, markdown = (m.group("label") + " " + m.group("rest")).strip(), True
        else:
            label = body.replace(url, "", 1).strip()
            markdown = False
        out.append(LinkEntry(line=i, url=url, provider=provider, label=label, enabled=enabled,
                             markdown=markdown, key=playlist_key(provider, url), raw=raw))
    return out


def entries(text: str) -> list[LinkEntry]:
    return [e for e in parse(text) if isinstance(e, LinkEntry)]


_SITES = ("spotify.com", "music.apple.com", "youtube.com", "youtu.be", "soundcloud.com")
_SHORT = ("on.soundcloud.com", "spotify.link", "spoti.fi", "apple.co")


def pasted(text: str) -> tuple[list[LinkEntry], list[dict[str, str]]]:
    """What was put in the Links tab's field: its links, and each line that is none, with the reason.

    A line is read as in links.txt, so its label comes along. Links copied one per
    line became one long address, and a rejected one was wiped (#198).
    """
    lines: list[str] = []
    for line in text.splitlines():
        words = line.split()
        lines += words if sum("://" in w for w in words) > 1 else [" ".join(words)]
    found: list[LinkEntry] = []
    rejected: list[dict[str, str]] = []
    for line in lines:
        # Typed over from somewhere, or copied from a browser that leaves the https:// off
        links = entries(line) or ([] if "://" in line else entries(f"https://{line}"))
        for e in links:
            e.label = e.label.strip(" ,;")
        found += links
        if not links and line and not (line.startswith("#") and "://" not in line):
            rejected.append({"text": line, "why": _why_not(line)})
    return found, rejected


def _why_not(line: str) -> str:
    m = re.match(r"(?:https?://)?(?:www\.|m\.)?([^/\s]+)", line, re.IGNORECASE)
    host = m.group(1).lower() if m else ""
    if host in _SHORT:
        return "That’s a short link. Open it in your browser, and paste the address it leads to."
    why = "That isn’t a Spotify, Apple Music, YouTube or SoundCloud link."
    near = difflib.get_close_matches(host, _SITES, 1, 0.8)
    return f"{why} Did you mean {near[0]}?" if near and near[0] != host else why


def to_run(text: str) -> list[LinkEntry]:
    """The links a run downloads: those switched on, each playlist once."""
    first: dict[tuple[str, str], LinkEntry] = {}
    for e in entries(text):
        if e.enabled:
            first.setdefault((e.provider, e.key), e)
    return list(first.values())


def once_each(provider: str, urls: list[str], logger: logging.Logger) -> list[str]:
    """Without the links to a playlist that is already in the list.

    One playlist in a run twice, by a line pasted twice or with and without its
    "?si=…", downloaded most songs twice, sometimes into one file at once (#64).
    """
    first: dict[str, str] = {}
    for url in urls:
        key = playlist_key(provider, url)
        if key in first:
            logger.warning(f"📎 {url} is a playlist this run already has — skipped")
        else:
            first[key] = url
    return list(first.values())


def read_links(path: Path, logger: logging.Logger) -> dict[str, list[str]]:
    """The links of a file that are switched on, by provider."""
    links: dict[str, list[str]] = {p: [] for p in PROVIDERS}
    try:
        found = [e for e in entries(path.read_text(encoding="utf-8")) if e.enabled]
    except (OSError, ValueError) as e:
        logger.error(f"❌ Failed to read links: {e}")
        return links
    for entry in found:
        links[entry.provider].append(entry.url)
    links = {p: once_each(p, urls, logger) for p, urls in links.items()}
    logger.info(f"✅ Parsed {sum(map(len, links.values()))} total links:")
    for provider, urls in links.items():
        logger.info(f"   {_ICONS[provider]} {PROVIDER_LABELS[provider]}: {len(urls)}")
    everything = [(p, url) for p, urls in links.items() for url in urls]
    for i, (provider, url) in enumerate(everything, 1):
        logger.info(f"   {i}. {_ICONS[provider]} {PROVIDER_LABELS[provider]} {url.split('?')[0]}")
    return links


def render_entry(e: LinkEntry) -> str:
    prefix = "" if e.enabled else "#"
    if e.markdown:
        return f"{prefix}[{e.label}]({e.url})"
    return f"{prefix}{e.url}" + (f" {e.label}" if e.label else "")


def apply_edits(text: str, edited: list[dict[str, object]]) -> str:
    """Rewrite the file from the Dashboard's list, keeping raw lines in place.

    `edited` is the complete list of links, in order. Entries that still exist
    keep their line, or go where they were `moved` to (_moved); removed ones
    disappear; new ones go at the end.
    """
    parsed = parse(text)
    by_line = {e.line: e for e in parsed if isinstance(e, LinkEntry)}
    wanted: dict[int, LinkEntry] = {}
    added: list[LinkEntry] = []
    dragged: set[int] = set()
    for item in edited:
        url = clean_url(str(item.get("url", "")).strip())
        provider = provider_for(url) if url else None
        if not url or provider is None:
            continue
        entry = LinkEntry(
            line=-1, url=url, provider=provider,
            label=" ".join(str(item.get("label", "")).split()),   # one line, no stray breaks
            enabled=bool(item.get("enabled", True)),
            markdown=bool(item.get("markdown", False)),
            key=playlist_key(provider, url),
        )
        line = item.get("line")
        if isinstance(line, int) and line in by_line:
            entry.line = line
            wanted[line] = entry
            if item.get("moved"):
                dragged.add(line)
        else:
            added.append(entry)

    kept: list[tuple[int, str]] = []
    for i, e in enumerate(parsed):
        if not isinstance(e, LinkEntry):
            kept.append((i, e))
        elif i in wanted:
            kept.append((i, e.raw if e.same_as(wanted[i]) else render_entry(wanted[i])))
    lines = _moved(kept, list(wanted), dragged) if dragged else [text for _, text in kept]
    if added:
        if lines and not lines[-1]:
            lines.pop()             # what follows the file's last line break
        lines += [*map(render_entry, added), ""]
    return "\n".join(lines)


def _moved(kept: list[tuple[int, str]], order: list[int], dragged: set[int]) -> list[str]:
    """The lines with the dragged links in their new places (#301).

    `order` is every link by its line number, as the list shows them. Comments and blank
    lines stay, a heading above a block too, and so does every link that wasn't dragged. One
    dragged up goes straight above the link it was put before, one dragged down straight
    below the one it was put after: into that link's block, whichever way it came.
    """
    texts = dict(kept)
    first = kept[0][0]
    mark = chr(0xFEFF) if texts[first].startswith(chr(0xFEFF)) else ""      # the file's, not its first line's
    texts[first] = texts[first].removeprefix(mark)
    at = [i for i, _ in kept]
    for n, line in enumerate(order):
        if line not in dragged:
            continue
        before = order[n - 1] if n else None
        after = next((o for o in order[n + 1:] if o not in dragged), None)
        now = at.index(line)
        if (before is None or at.index(before) < now) and (after is None or now < at.index(after)):
            continue                                        # dragged there and back
        up = after is not None and at.index(after) < now
        at.remove(line)
        if up or before is None:
            at.insert(at.index(after) if after is not None else now, line)
        else:
            at.insert(at.index(before) + 1, line)
    return [mark + texts[i] if n == 0 else texts[i] for n, i in enumerate(at)]


def removed_by(text: str, edited: list[dict[str, object]]) -> list[dict[str, object]]:
    """The links a save of `edited` takes out of this file, with what put_back needs of each."""
    kept = {item.get("line") for item in edited}
    lines = [e.raw if isinstance(e, LinkEntry) else e for e in parse(text)]
    links = entries(text)
    return [{"url": e.url, "raw": e.raw, "line": e.line,
             "before": lines[e.line - 1] if e.line else None,
             "after": lines[e.line + 1] if e.line + 1 < len(lines) else None,
             "others": sum(o.key == e.key and o.line in kept for o in links)}
            for e in links if e.line not in kept]


def put_back(text: str, raw: str, line: int, before: str | None, after: str | None, others: int = 0) -> str:
    """The file with a removed link's line in it again (#299): the very same line, at the place
    it had. The file can have changed since, so its neighbours say where that is, and the line
    number only when both are gone. Nothing changes if the playlist is back in it already."""
    link = entries(raw)[0]
    if sum(e.key == link.key for e in entries(text)) > others:
        return text
    if not text:
        return raw if after is None else f"{raw}\n"
    lines = text.split("\n")
    line = min(line, len(lines) - (not lines[-1]))      # before what follows the last line break
    gaps = range(len(lines) + 1)
    follows = {i for i in gaps if (lines[i - 1] if i else None) == before}
    precedes = {i for i in gaps if (lines[i] if i < len(lines) else None) == after}
    places = follows & precedes or follows or precedes or {line}
    lines.insert(min(places, key=lambda i: abs(i - line)), raw)
    return "\n".join(lines)


def create_missing(path: Path) -> bool:
    """A first links.txt, from the example beside the app. True if it was made.

    links.txt isn't in the repo any more: a fresh copy came with the owner's own
    playlists and downloaded those (#165). One that is there is never touched.
    """
    try:
        example = EXAMPLE.read_bytes()
        with path.open("xb") as f:
            f.write(example)
    except OSError:         # there already, no example (Docker), or nowhere to write it
        return False
    return True


def save(path: Path, text: str, backups: Path) -> None:
    """Write links.txt with the line breaks it already has, Windows' or not.

    What it was goes to `backups` first (links.txt.bak1 is the newest): this is
    the one file here that nobody but the owner can make again.
    """
    try:
        old = path.read_bytes()
    except FileNotFoundError:
        old = b""
    newline = ("\r\n" if b"\r\n" in old else "\n") if b"\n" in old else os.linesep
    new = text.replace("\r\n", "\n").replace("\n", newline).encode("utf-8")
    if new == old:
        return
    if old:
        names = [backups / f"{path.name}.bak{i}" for i in range(1, BACKUPS + 1)]
        for older, newer in reversed(list(zip(names[1:], names, strict=False))):
            if newer.exists():
                newer.replace(older)
        write_safely(names[0], old)
    try:
        write_safely(path, new)
    except OSError as e:
        # Under docker compose links.txt is a mount of its own, and nothing can
        # take a mount's place. Written directly then: the backup is there.
        if e.errno not in (errno.EBUSY, errno.EXDEV):
            raise
        path.write_bytes(new)
