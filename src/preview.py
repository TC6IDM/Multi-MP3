"""What a run would do, without doing it (#34): the page's Preview and `--dry-run`.

It is no second opinion. The lanes themselves read each playlist, choose its folder
and bring its record and its files' names in line, as in a run, and stop before the
first download. They do that in a copy of the downloads folder: the records, and
every song as an empty file with the same name and date. A run renames songs and
moves some to _removed/, so a "don't really do it" switch in each of those places
would be one forgotten line away from doing it. Here there is nothing to forget:
the real folder is only read.

What it can't know: whether a song really downloads, and what the YouTube search
finds for the ones their service can't deliver.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from src.coordinator import Coordinator
from src.dedupe import find_copy
from src.lanes import Planned
from src.layout import ARCHIVE_DIR, CACHE_DIR, DOUBLES_DIR, STATE_DIR, liked_file, standing_for, web_file
from src.links import once_each
from src.naming import song_for
from src.settings import DEFAULT_SPEED, audio
from src.songfile import NUMBER_PREFIX, is_song
from src.utils import get_spotify_creds

NAMED = 10              # songs named per playlist; the rest are a number
_USUAL_MINUTES = 3.5    # for a song whose length nobody told us
_PREFIX = "multi-mp3-preview-"

# Said nowhere: what matters of it is in each playlist's line
_quiet = logging.getLogger("multi-mp3.preview")
_quiet.addHandler(logging.NullHandler())
_quiet.propagate = False


@dataclass
class Plan:
    """What a run would do for one playlist."""
    provider: str
    link: str
    name: str
    state: str = "ok"           # ok, gone (at the source: skipped) or unread
    error: str = ""             # why it couldn't be read
    download: int = 0
    copy: int = 0               # songs another playlist has, or gets in this run
    again: int = 0              # unavailable for a while: asked for once more
    renamed: int = 0
    restored: int = 0           # back in the playlist, so back from _removed/
    megabytes: float = 0
    songs: list[str] = field(default_factory=list)      # the first few to download
    removed: list[str] = field(default_factory=list)    # to _removed/: all of them

    @property
    def nothing(self) -> bool:
        return self.state == "ok" and not (self.download or self.copy or self.renamed or self.restored or self.removed)


# ── The copy ─────────────────────────────────────────────────────────


def _exact(path: Path) -> str:
    """The path as it is, for Windows: it drops the space that a folder's name ends
    in, and stops at 260 characters. A network drive's has its own form: without it the copy
    was empty, and the preview said that every song would be downloaded (#307)."""
    exact = str(path)
    if os.name != "nt":
        return exact
    return "\\\\?\\UNC" + exact[1:] if exact.startswith("\\\\") else "\\\\?\\" + exact


def _copy_names(real: str, copy: str, depth: int = 0) -> None:
    """Every song below `real` as an empty file. A folder that can't be read is left out."""
    with contextlib.suppress(OSError), os.scandir(real) as found:
        for entry in found:
            target = os.path.join(copy, entry.name)
            with contextlib.suppress(OSError):
                if entry.is_dir():
                    if depth < 5 and (depth or not entry.name.startswith(".") or entry.name == DOUBLES_DIR):
                        os.mkdir(target)
                        _copy_names(entry.path, target, depth + 1)
                elif is_song(Path(entry.name)):
                    when = entry.stat().st_mtime
                    os.close(os.open(target, os.O_CREAT | os.O_WRONLY))
                    os.utime(target, (when, when))


def _leads_out(file: str) -> bool:
    path = PureWindowsPath(file)            # knows both kinds of slash
    return bool(path.anchor) or ".." in path.parts


def _copy_record(source: Path, target: Path) -> None:
    """A record, without the paths that lead out of the downloads folder: the copy's
    would be the real file."""
    text = source.read_text(encoding="utf-8")
    with contextlib.suppress(ValueError, AttributeError, TypeError):    # damaged: a run says what is wrong
        data = json.loads(text)
        if _leads_out(str(data.get("folder") or "")):
            data["folder"] = ""
        for t in [*data["tracks"].values(), *(data.get("removed") or {}).values()]:
            if _leads_out(str(t.get("file") or "")):
                t["file"] = ""
        text = json.dumps(data)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@contextlib.contextmanager
def copy_of(output_dir: Path) -> Iterator[Path]:
    """A folder that looks like `output_dir` to a run, and is gone afterwards."""
    real = output_dir.resolve()
    for left in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"):        # by an app that was closed meanwhile
        with contextlib.suppress(OSError):
            if time.time() - left.stat().st_mtime > 86400:
                shutil.rmtree(_exact(left.resolve()), ignore_errors=True)
    copy = Path(tempfile.mkdtemp(prefix=_PREFIX)).resolve()
    try:
        _copy_names(_exact(real), _exact(copy))
        for record in (real / STATE_DIR).glob("*/*.json"):
            _copy_record(record, copy / STATE_DIR / record.parent.name / record.name)
        if web_file(real, "combined.json").is_file():           # whose folder is whose
            web_file(copy, "combined.json").parent.mkdir()
            shutil.copy2(web_file(real, "combined.json"), web_file(copy, "combined.json"))
        if liked_file(real).is_file():
            liked_file(copy).parent.mkdir(exist_ok=True)        # there isn't one before the first run
            shutil.copy2(liked_file(real), liked_file(copy))
        # Old SoundCloud archives; and what the services told us before, so they aren't asked again
        for folder in (ARCHIVE_DIR, CACHE_DIR):
            (copy / folder).mkdir()
            for f in (real / folder).glob("*"):
                if f.is_file() and f.suffix in (".txt", ".json"):
                    shutil.copy2(f, copy / folder / f.name)
        with standing_for(copy, real):
            yield copy
    finally:
        shutil.rmtree(_exact(copy), ignore_errors=True)


# ── One preview ──────────────────────────────────────────────────────


class Preview:
    """One look at what a run would do. `run` it, or `start` it beside the page."""

    def __init__(self, output_dir: Path, links: dict[str, list[str]], speed: str = DEFAULT_SPEED,
                 quality: str | None = None, format: str | None = None) -> None:
        self.output_dir = output_dir
        self.links = {p: once_each(p, urls, _quiet) for p, urls in links.items() if urls}
        self.speed = speed
        self.audio = audio(quality, format)
        self.cancel = threading.Event()
        self.id = f"{time.time_ns():x}"
        self.error = ""
        self.running = True
        self._found: dict[str, Plan] = {}
        self._seen: set[tuple[str, str]] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        threading.Thread(target=self.run, name="preview", daemon=True).start()

    def run(self) -> None:
        try:
            with copy_of(self.output_dir) as copy:
                coord = Coordinator(copy, _quiet, *get_spotify_creds(_quiet), speed=self.speed,
                                    quality=self.audio.quality, format=self.audio.format,
                                    cancel_event=self.cancel)
                coord.plan(self.links, lambda planned: self._add(coord, planned))
        except Exception as e:
            self.error = str(e) or type(e).__name__
        finally:
            self.running = False

    def _add(self, coord: Coordinator, planned: Planned) -> None:
        plan = Plan(planned.provider, planned.link, planned.name or planned.link, again=planned.again)
        if planned.error or planned.gone:
            plan.state, plan.error = "gone" if planned.gone else "unread", planned.error[:300]
        if planned.tidied is not None:
            plan.renamed, plan.restored = planned.tidied.renamed, planned.tidied.restored
            plan.removed = [NUMBER_PREFIX.sub("", Path(name).stem) for name in planned.tidied.out]
        with self._lock:
            for t in planned.todo:
                song = planned.provider, str(t.get("id") or f"{planned.link} {t['key']}")
                # New in two playlists: the second gets a copy of what the first downloads
                if planned.st is not None and (
                        song in self._seen and not t.get("refresh")
                        or find_copy(coord.done_index, planned.st, t, planned.folder) is not None):
                    plan.copy += 1
                    continue
                self._seen.add(song)
                plan.download += 1
                plan.megabytes += ((t.get("duration_ms") or 0) / 60000 or _USUAL_MINUTES) * self.audio.mb_a_minute
                if len(plan.songs) < NAMED:
                    plan.songs.append(song_for(planned.provider, t)[0] or f"Track {t.get('index')}")
            self._found[plan.link] = plan

    def plans(self) -> list[Plan]:
        """In the order of the links, whichever was read first."""
        with self._lock:
            return [self._found[link] for urls in self.links.values() for link in urls if link in self._found]

    def as_dict(self) -> dict[str, Any]:
        plans = self.plans()
        return {
            "id": self.id, "running": self.running, "error": self.error, "stopped": self.cancel.is_set(),
            "asked": sum(len(urls) for urls in self.links.values()),
            "playlists": [{**asdict(p), "megabytes": round(p.megabytes), "nothing": p.nothing,
                           "details": details(p)} for p in plans],
            "summary": summary(plans),
        }


def _songs(n: int) -> str:
    return f"{n} song{'' if n == 1 else 's'}"


def summary(plans: list[Plan]) -> str:
    """What it adds up to, in a few sentences."""
    n = {k: sum(getattr(p, k) for p in plans) for k in ("download", "copy", "renamed", "restored", "megabytes")}
    left = sum(len(p.removed) for p in plans)
    unread = sum(p.state == "unread" for p in plans)
    said = []
    if n["download"]:
        size = f"{n['megabytes'] / 1000:.1f} GB" if n["megabytes"] >= 1000 else f"{max(1, round(n['megabytes']))} MB"
        said.append(f"Download {_songs(n['download'])}, about {size}.")
    if n["copy"]:
        said.append(f"Copy {n['copy']} from another playlist.")
    if n["renamed"]:
        said.append(f"Rename {_songs(n['renamed'])}.")
    if left:
        said.append(f"Move {_songs(left)} that left {'its' if left == 1 else 'their'} playlist to _removed.")
    if n["restored"]:
        said.append(f"Put {_songs(n['restored'])} back from _removed.")
    if plans and not said:
        said.append("Nothing to download." if unread else "Everything is up to date.")
    if unread:
        said.append(f"{unread} playlist{'' if unread == 1 else 's'} couldn't be read.")
    return " ".join(said)


def details(p: Plan) -> str:
    """One playlist's line: "9 to download · 2 copied from another playlist"."""
    if p.state != "ok":
        return p.error or "Gone at the source, so it is skipped. Its songs stay"
    parts = [(p.download, "to download"), (p.copy, "copied from another playlist"), (p.renamed, "renamed"),
             (len(p.removed), "to _removed"), (p.restored, "back from _removed"),
             (p.again, "unavailable, asked for once more")]
    return " · ".join(f"{n} {what}" for n, what in parts if n) or "up to date"


def as_text(plans: list[Plan], labels: dict[str, str]) -> str:
    """For the command line."""
    lines = []
    for p in (p for p in plans if not p.nothing):
        lines.append(f"{labels[p.provider]}: {p.name} — {details(p)}")
        lines += [f"    + {song}" for song in p.songs]
        if p.download > len(p.songs):
            lines.append(f"      and {p.download - len(p.songs)} more")
        lines += [f"    - {song}" for song in p.removed[:NAMED]]
        if len(p.removed) > NAMED:
            lines.append(f"      and {len(p.removed) - NAMED} more")
    same = sum(p.nothing for p in plans)
    if same:
        lines.append(f"{same} playlist{' is' if same == 1 else 's are'} up to date")
    return "\n".join([*lines, "", summary(plans)] if lines else [summary(plans)])
