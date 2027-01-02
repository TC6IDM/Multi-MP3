"""Multi-MP3 Web UI — FastAPI app with REST API + SSE + Jinja2 templates."""

from __future__ import annotations

import asyncio
import base64
import binascii
import functools
import hashlib
import json
import logging
import os
import secrets
import sys
import threading
import time
from collections import Counter
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, suppress
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from jinja2 import Environment, FileSystemLoader, select_autoescape

from src import (
    __version__,
    acoustid,
    combined_page,
    events,
    groups,
    health,
    iphone,
    liked,
    link_check,
    listening,
    loudness,
    maintenance,
    music_app,
    new_version,
    on_phone,
    pins,
    places,
    playlist_page,
    removed,
    shortcut_key,
    space,
    spreadsheet,
    to_check,
    try_again,
    youtube_account,
)
from src import links as links_file
from src.chosen import LinkError, song_link, what_went_wrong
from src.combined import CombinedError
from src.combining import delete as take_apart
from src.combining import save as save_combination
from src.coordinator import Coordinator
from src.downloaders.ytdlp_engine import classify
from src.event_bus import EventBus
from src.in_line import Pick
from src.in_use import in_use, is_in_use
from src.job_manager import COMPLETED, PARTIAL, QUEUE_LIMIT, Job, JobManager, job_status
from src.layout import ICONS_DIR, REMOVED_DIR, WEB_DIR, web_file
from src.match import Want
from src.models import CODE_FAILED, CODE_OK, PROVIDERS
from src.music_app import MusicApp
from src.notify import configured, notify, ping, run_end, run_summary
from src.page_files import PageFiles
from src.plugged_in import PluggedIn
from src.preview import Preview
from src.settings import DEFAULT_SPEED, QUALITIES, SPEEDS, audio, effective, problems
from src.site_guard import SafeHeaders, SiteGuard
from src.songfile import MEDIA_TYPES, is_song
from src.state import DONE, FAILED, IGNORED, PENDING, UNAVAILABLE, PlaylistState, StateStore, playlist_key
from src.tools import deno_path, spotdl_command, use_own_tools
from src.try_again import RefusedError, StillMissingError
from src.unlevel import Unleveller, levelled
from src.updater import Updater
from src.utils import get_spotify_creds, provider_for
from src.web_handler import SSELogHandler
from src.web_input import (
    BodyLimit,
    Combination,
    CookieFile,
    EmptyRemoved,
    Group,
    JobRequest,
    LinksSave,
    LinksText,
    LivePick,
    LiveSong,
    OneSong,
    PhoneLeft,
    PhoneLook,
    PhoneSend,
    PhoneSwitch,
    PickPlace,
    Pin,
    Places,
    RemovedLink,
    SongChoice,
    SongLink,
    SongName,
    Switch,
    Targets,
    Together,
    say_what_is_wrong,
)
from src.web_progress import WebProgress
from src.youtube_window import SignInWindow, browser

_told = {name for name in (places.LIBRARY, places.LINKS) if os.getenv(name)}     # outside .env, which comes after it
load_dotenv()
use_own_tools()

DEFAULT_OUTPUT = Path(os.getenv("OUTPUT_DIR", "downloads")).resolve()
DEFAULT_LINKS = Path(os.getenv("LINKS_FILE", "links.txt"))
# How long a finished job's event log stays around for a late (re)connect.
BUS_GRACE_SECONDS = 15 * 60
# How long a closing server waits for its run to stop. With uvicorn's 5 seconds for
# open pages it has to fit in docker-compose.yml's stop_grace_period.
SHUTDOWN_SECONDS = 45
# The running job's thread, for a server that is closing to wait for.
_job_thread: threading.Thread | None = None
_unleveller = Unleveller()
_in_order = combined_page.PuttingInOrder()      # never beside a run either (#387)
music = MusicApp()
phone = iphone.IPhone()
by_itself = PluggedIn(phone)        # once its switch is on (#390)
updater = Updater()                 # the Windows and the Mac app only: src/desktop.py says so
on_move: Callable[[], None] | None = None   # the songs are in another folder now: src/desktop.py's log goes along
_fetching = threading.Event()       # one song by itself, from its row (#41, #293)
_closing = threading.Event()
_run_now: Coordinator | None = None        # the running job's: its songs, counted, and what is picked for it (#356)


def _stop_for_good() -> None:
    """The server is closing: press Stop on the run, and wait for it.

    Its thread used to die with the server in the middle of whatever it was
    doing. After "docker compose up --build" during a Spotify run, the songs it
    had set aside stayed out of their folder until the next one (#167).
    """
    _closing.set()
    _sign_in.cancel()                       # its profile would stay behind, with the sign-in
    _unleveller.stop(SHUTDOWN_SECONDS)      # never beside a run, so there is only one to wait for
    _in_order.stop(SHUTDOWN_SECONDS)
    by_itself.close()
    phone.close(SHUTDOWN_SECONDS)
    mgr = JobManager()
    for job in mgr.queued():        # first, or the next one starts when this one ends
        mgr.cancel_job(job.job_id)
    mgr.cancel_job()
    if _job_thread is None or not _job_thread.is_alive():
        return
    log = logging.getLogger("uvicorn.error")
    log.info("⏳ Stopping the run before the server closes")
    _job_thread.join(SHUTDOWN_SECONDS)
    if _job_thread.is_alive():
        log.warning("⚠️ The run didn't stop in time. The next one puts right what it left half done.")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    # Load the job history once here; GET/POST /api/jobs used to re-read and
    # re-parse jobs.json on every request.
    JobManager().set_history_path(web_file(DEFAULT_OUTPUT, "jobs.json"))
    if problem := maintenance.cant_write(DEFAULT_OUTPUT):
        logging.getLogger("uvicorn.error").error(f"💥 {problem}")
    # No job of ours can be running yet, and cleanup sees to those of others.
    maintenance.cleanup(DEFAULT_OUTPUT)
    links_file.create_missing(DEFAULT_LINKS)
    if _login() is None:
        logging.getLogger("uvicorn.error").info(
            "🔓 No login: anyone who can reach this port can use the page. "
            "Set WEB_USERNAME and WEB_PASSWORD to change that.")
    by_itself.watch(lambda: DEFAULT_OUTPUT, _at_work)
    yield
    await asyncio.to_thread(_stop_for_good)


app = FastAPI(title="Multi-MP3", version=__version__, lifespan=lifespan)


# A wrong password waits this long for its answer: guessing takes for ever, and
# somebody who mistyped theirs hardly notices.
WRONG_LOGIN_SECONDS = 1.0


class BasicAuth:
    """Optional login (WEB_USERNAME + WEB_PASSWORD).

    The server listens on every interface, so anyone on the network can reach
    it. A plain ASGI middleware rather than @app.middleware, which buffers
    streaming responses and would stall the live event stream.
    """

    def __init__(self, app: Any, username: str, password: str) -> None:
        self.app = app
        self.username = username
        self.password = password

    def _ok(self, header: str) -> bool:
        if not header.lower().startswith("basic "):
            return False
        try:
            user, _, pw = base64.b64decode(header[6:]).decode("utf-8").partition(":")
        except (binascii.Error, UnicodeDecodeError):
            return False
        # As bytes: compare_digest refuses text with an accent in it, so a password
        # like "pässword" could never sign in (#144). Both every time: stopping at a
        # wrong name would tell a stranger, by the time taken, which one was wrong.
        right_user = secrets.compare_digest(user.encode(), self.username.encode())
        right_password = secrets.compare_digest(pw.encode(), self.password.encode())
        return right_user and right_password

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope.get("path") == shortcut_key.ADDRESS:
            await self.app(scope, receive, send)        # asks for its own key (#309)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        given = headers.get("authorization", "")
        if self._ok(given):
            await self.app(scope, receive, send)
            return
        if given:                       # a browser's first request has none: that one is asked at once
            await asyncio.sleep(WRONG_LOGIN_SECONDS)
        if scope["type"] == "websocket":
            # There are none yet. One added later would have been open to everybody.
            await send({"type": "websocket.close", "code": 1008})
            return
        await send({"type": "http.response.start", "status": 401, "headers": [
            (b"www-authenticate", b'Basic realm="Multi-MP3", charset="UTF-8"'),
            (b"content-type", b"text/plain; charset=utf-8")]})
        await send({"type": "http.response.body", "body": b"Login required"})


def _login() -> tuple[str, str] | None:
    """The user name and password to ask for, or None for no login."""
    user, password = os.getenv("WEB_USERNAME", ""), os.getenv("WEB_PASSWORD", "")
    if user and password:
        return user, password
    if user or password:
        # A typo in one of the two names used to mean no login at all, and not a
        # word about it (#143). SystemExit, so it ends in this line and no traceback.
        there, missing = ("WEB_USERNAME", "WEB_PASSWORD") if user else ("WEB_PASSWORD", "WEB_USERNAME")
        raise SystemExit(f"🛑 Not starting: {there} is set but {missing} isn't, so the page would be open to "
                         f"everyone. Set {missing} too, or clear both for no login.")
    return None


app.add_exception_handler(RequestValidationError, say_what_is_wrong)
app.add_middleware(BodyLimit, larger={"/api/liked": liked.MOST_BYTES})
if login := _login():
    app.add_middleware(BasicAuth, username=login[0], password=login[1])
app.add_middleware(SiteGuard)       # after the others, so it looks at a request before they do
app.add_middleware(SafeHeaders)     # last: on every answer, the refusals too

# ── Static files & templates ─────────────────────────────────────────
static_dir = Path(__file__).parent / "static"
templates_dir = Path(__file__).parent / "templates"
page_files = PageFiles(static_dir)
app.mount("/static", page_files, name="static")


# ── Helpers ──────────────────────────────────────────────────────────

# Made once: each request used to read and compile its whole template again. So a
# change to a template needs a restart, like one to the code. Its scripts do too (src/page_files.py).
_templates = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=select_autoescape(["html"]),
                         auto_reload=False)
_templates.globals["own"] = page_files.own


def render_template(template: str, **kwargs: Any) -> HTMLResponse:
    # The parameter was called `name`, which collided with the playlist page's
    # own `name=` context variable — every playlist page was a TypeError.
    tmpl = _templates.get_template(template)
    # Only the page's own scripts run, so a song title that got into the HTML as
    # markup would do nothing. And they can't make markup of a text themselves: a line
    # with innerHTML in it fails (trusted types, which older browsers don't know).
    # The style="" attributes need 'unsafe-inline'.
    nonce = secrets.token_urlsafe(16)
    return HTMLResponse(tmpl.render(**kwargs, nonce=nonce), headers={"Content-Security-Policy": (
        f"default-src 'self'; script-src 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
        "require-trusted-types-for 'script'; trusted-types 'none'; "
        "img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")})


def _safe_path(rel: str, root: Path | None = None) -> Path:
    """Resolve a user-supplied path inside the output directory, or 404.

    These paths come straight from the URL. Joining them onto the output dir
    without this check let `..` walk out of it — `/api/files/../.env/download`
    served the Spotify secret to anyone on the network, since the server binds
    0.0.0.0.
    """
    base = (root or DEFAULT_OUTPUT).resolve()
    try:
        path = (base / rel).resolve()
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="Not found")
    if path != base and not path.is_relative_to(base):
        raise HTTPException(status_code=404, detail="Not found")
    return path


def _library_path(rel: str) -> Path:
    """_safe_path, for the playlist folders only. The app's own files sit beside
    them under dot-names, and the file routes handed those out too: the run
    history and every progress record, labelled as audio (#146). The folders in
    _removed/ are open, for the links on System (#141)."""
    path = _safe_path(rel)
    parts = path.relative_to(DEFAULT_OUTPUT.resolve()).parts
    if any(p.startswith(".") for p in parts) or [p.casefold() for p in parts] == [REMOVED_DIR.casefold()]:
        raise HTTPException(status_code=404, detail="Not found")
    return path


def parse_link_text(text: str) -> list[str]:
    """The links a run of this text downloads."""
    return [e.url for e in links_file.to_run(text)]


def parse_link_counts(text: str) -> dict[str, int]:
    """How many links of each provider the text holds, plus the total.

    Shared by the saved-links response and the dashboard's live preview so the
    preview can never disagree with what starting a job would actually pick up.
    """
    counts = dict.fromkeys(PROVIDERS, 0)
    for url in parse_link_text(text):
        provider = provider_for(url)
        if provider in counts:
            counts[provider] += 1
    return {**counts, "total": sum(counts.values())}


def _group_links(links: list[str], providers: list[str]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {p: [] for p in PROVIDERS}
    for link in links:
        provider = provider_for(link)
        if provider in grouped and provider in providers:
            grouped[provider].append(link)
    return grouped


# Each run's event log, until BUS_GRACE_SECONDS after its end
_buses: dict[str, EventBus] = {}


def _cover_for(folder: str, name: str) -> str | None:
    """URL of a playlist's cover image, if one was saved."""
    icons = DEFAULT_OUTPUT / ICONS_DIR
    stems = [Path(folder).name if folder else "", name,
             # Older Spotify runs saved covers under an alphanumeric-only name.
             "".join(c for c in name if c.isalnum() or c in (" ", "-", "_")).rstrip()]
    for stem in stems:
        if not stem:
            continue
        for ext in (".jpg", ".png", ".webp"):
            if (icons / f"{stem}{ext}").is_file():
                return f"/api/covers/{quote(stem + ext)}"
    return None


# ── Running jobs ─────────────────────────────────────────────────────

def _open_bus(job: Job) -> None:
    """A fresh event log, there before the job says "running": a page that
    polled in between found no stream and took the run for finished."""
    _buses[job.job_id] = EventBus()


def _launch(job: Job) -> None:
    """Start a job's thread, on the event log _open_bus made for it."""
    global _job_thread
    _stop_preview()             # it would spend the run's requests, and be out of date
    _job_thread = threading.Thread(target=run_download_job, args=(job, DEFAULT_OUTPUT, _buses[job.job_id]),
                                   daemon=True, name=f"job-{job.job_id}")
    _job_thread.start()


def run_download_job(job: Job, output_dir: Path, bus: EventBus) -> None:
    """Background thread: run the coordinator, then hand over to the next queued job.

    Whatever breaks, the job ends. A full disk used to stop the thread before
    its first download: the job stayed "running" until a restart, with every
    later run queued behind it (#148).
    """
    global _run_now
    mgr = JobManager()
    job_id = job.job_id

    logger = logging.getLogger(f"job_{job_id}")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()  # Avoid duplicate handlers on repeat runs
    logger.propagate = False
    logger.addHandler(SSELogHandler(bus))
    logger.addHandler(logging.StreamHandler())

    exit_code = CODE_FAILED
    totals: dict[str, int] = {}
    advice: list[str] = []
    changes: list[dict[str, Any]] | None = None
    input_file = web_file(output_dir, f"input_{job_id}.txt")
    try:
        # The link list rides on the first event so a page that connects (or
        # reconnects) later can lay out every playlist before replaying progress.
        bus.push(events.JOB_STARTED, job_id=job_id, speed=job.speed,
                 links={p: pins.first(output_dir, p, links)
                        for p, links in _group_links(job.links, job.providers).items()})
        input_file.parent.mkdir(parents=True, exist_ok=True)
        input_file.write_text("\n".join(job.links), encoding="utf-8")
        client_id, client_secret = get_spotify_creds(logger)
        coord = Coordinator(output_dir, logger, client_id, client_secret, speed=job.speed,
                            quality=job.quality, format=job.format, progress=WebProgress(bus),
                            cancel_event=mgr.cancel_event)
        _run_now = coord
        try:
            exit_code = coord.process_all(input_file, job.providers)
        finally:
            _run_now = None
            totals, advice, changes = coord.totals(), coord.advice, coord.changes()
    except Exception as e:
        exit_code = CODE_FAILED
        logger.exception(f"💥 The run stopped: {e}")
    finally:
        with suppress(OSError):
            input_file.unlink(missing_ok=True)
        _end_job(job, exit_code, totals, advice, bus, logger, changes)


def _end_job(job: Job, exit_code: int, totals: dict[str, int], advice: list[str], bus: EventBus,
             logger: logging.Logger, changes: list[dict[str, Any]] | None = None) -> None:
    """Tell the page how the run ended, and start the next one."""
    mgr = JobManager()
    job_id = job.job_id
    finished = mgr.complete_job(job_id, exit_code, totals, changes)
    end = run_end(finished.status if finished else job_status(exit_code), totals, advice)
    bus.push(events.JOB_ENDED[end.status], job_id=job_id, exit_code=exit_code, status=end.status,
             summary=end.summary, title=end.title, counts=totals,
             started_at=job.started_at, finished_at=job.finished_at,
             advice=[maintenance.notice(text, "system") for text in end.advice])
    bus.close()
    timer = threading.Timer(BUS_GRACE_SECONDS, lambda: _buses.pop(job_id, None))
    timer.daemon = True
    timer.start()

    nxt = mgr.start_next(on_start=_open_bus)
    if nxt is not None:
        _launch(nxt)
    # Last: it used to come first, and a slow ntfy server kept the page and the
    # next run waiting for it (#136).
    ping(end, logger)
    if nxt is None:
        music.start(DEFAULT_OUTPUT)
    # Python keeps every logger it ever made, and through its handler each one
    # kept its run's whole event log, tens of MB, until the server restarted (#149).
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


# ── Pages ────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def index():
    return render_template("index.html", direct=iphone.available())


@app.get("/listen", response_class=HTMLResponse)
def show_listen():
    """Everything that is here, to play on a phone (#328)."""
    return render_template("listen.html", manifest="listen")       # added to a Home Screen, it opens here


@app.get("/iphone", response_class=HTMLResponse)
def show_iphone(request: Request, from_: str = Query("", alias="from")):
    """How the songs get onto the phone (#343), from the computer they are on. Docker hides which
    one that is, so there it is the one that looks."""
    looks = "mac" if "Macintosh" in request.headers.get("user-agent", "") else "windows"
    here = looks if maintenance.in_docker() else "mac" if sys.platform == "darwin" else "windows"
    return render_template("iphone.html", mac=(from_ or here) == "mac", folder=_songs_folder(),
                           direct=iphone.available())


@app.get("/playlist/{name:path}", response_class=HTMLResponse)
def show_playlist(name: str):
    try:
        playlist_dir = _library_path(name)
        if playlist_dir == DEFAULT_OUTPUT:
            raise FileNotFoundError(name)
        # Listed, not asked is_dir() first: Windows says no to a folder whose
        # name ends in a space, and lists it all the same.
        store = StateStore(DEFAULT_OUTPUT)
        folder = playlist_dir.relative_to(DEFAULT_OUTPUT).as_posix()
        if now_in := combined_page.instead_of(store, folder):
            return RedirectResponse("/playlist/" + quote(now_in))
        combination = combined_page.with_folder(store, folder)
        records = combined_page.records(store, combination) if combination else playlist_page.records_of(store, folder)
        try:
            files = sorted(playlist_dir.iterdir())
        except OSError:
            if not records:
                raise
            files = []                  # known, and nothing downloaded yet
    except (HTTPException, OSError):
        # It used to be an empty playlist by whatever name the address had (#162)
        page = render_template("playlist.html", missing=True, name="Playlist not found", songs=[])
        page.status_code = 404
        return page
    songs = playlist_page.rows(DEFAULT_OUTPUT, files, records)
    headings: dict[int, list[dict[str, str]]] = {}
    about = records[0].summary() if records else None
    if combination:
        about = _combined_item(store, combination)
        name = combination["name"]
        songs, headings = combined_page.by_playlist(songs, records)
    counts = Counter(s.status for s in songs)
    counts["found"] = sum(s.found for s in songs)
    total_mb = round(sum(s.size for s in songs) / (1024 * 1024))
    top, _, left = name.partition("/")
    if top.casefold() == REMOVED_DIR.casefold():
        name = f"{left}: removed songs"
    return render_template("playlist.html", name=name, folder=folder, songs=songs, total_mb=total_mb, counts=counts,
                           record=about, combined=combination, headings=headings,
                           # A combination goes to the phone from the page for it (#395)
                           iphone=iphone.offered() and bool(records) and bool(counts[DONE]) and not combination,
                           on_iphone=on_phone.since_last_time(DEFAULT_OUTPUT, records[0]) if records else "",
                           cover=about["cover"] if combination and about else _cover_for(name, name))


# ── Status & links ───────────────────────────────────────────────────

@functools.lru_cache(maxsize=1)
def _spotdl_found(_minute: int) -> bool:
    """Looked for once a minute, not at every poll of every open page (#159)."""
    return bool(spotdl_command())


def _songs_folder() -> str:
    """Where the songs go, in words that mean something to the person: a path inside Docker doesn't."""
    return "downloads, in the app's folder" if maintenance.in_docker() else str(DEFAULT_OUTPUT)


def _last_run() -> str | None:
    """The run that ended last, while its event log is still here: a refreshed page
    shows it again instead of an empty Live tab (#155)."""
    mgr = JobManager()
    ended = [job for job_id, bus in list(_buses.items()) if bus.closed and (job := mgr.get_job(job_id))]
    return max(ended, key=lambda job: job.finished_at or 0).job_id if ended else None


@app.get("/api/status")
def api_status():
    mgr = JobManager()
    job = mgr.get_job(mgr.current_job_id) if mgr.current_job_id else None
    last = mgr.last_ended()
    spotdl, deno = _spotdl_found(int(time.monotonic() // 60)), bool(deno_path())
    return {
        "now": time.time(),             # a phone's own clock can be minutes off (#297)
        "running": mgr.is_running(),
        "current_job_id": mgr.current_job_id,
        "current_status": job.status if job else None,
        "last_job_id": _last_run(),
        "last_run": last.to_dict() if last else None,
        "queue": [{"job_id": j.job_id, "links": len(j.links), "providers": j.providers,
                   "speed": j.speed, "created_at": j.created_at} for j in mgr.queued()],
        "queue_paused": mgr.queue_paused,
        "songs_folder": _songs_folder(),
        "ytdlp_days": maintenance.ytdlp_days_old(),
        "spotdl": spotdl,
        "deno": deno,
        "notices": maintenance.missing_tools(spotdl, deno),
        "providers": list(PROVIDERS),
        "speeds": list(SPEEDS),
        "qualities": list(QUALITIES),
        "default_quality": audio().quality,
        "default_format": audio().format,
        "mb_a_minute": {"m4a": audio(format="m4a").mb_a_minute,
                        **{q: audio(q, "mp3").mb_a_minute for q in QUALITIES}},
        "notify_configured": configured(),
    }


def _read_links() -> str:
    return DEFAULT_LINKS.read_text(encoding="utf-8") if DEFAULT_LINKS.is_file() else ""


def _links_version(text: str) -> str:
    """Changes whenever links.txt does. A save names the version it was made on."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _links_data(text: str) -> dict[str, Any]:
    return {"text": text, "version": _links_version(text), "parsed": parse_link_counts(text),
            "entries": _link_entries(text)}


def _link_entries(text: str) -> list[dict[str, Any]]:
    """The Dashboard's link list, each with its playlist's sync state."""
    store = StateStore(DEFAULT_OUTPUT)
    out = []
    for e in links_file.entries(text):
        s = store.summary(e.provider, e.key)
        out.append({**e.to_dict(), "record": None if s is None else {
            "name": s["name"], "cover": _cover_for(s["folder"], s["name"]),
            "total": s["total"], "done": s["done"], "left": s["left"],
            "failed": s["failed"], "unavailable": s["unavailable"], "gone": bool(s["gone_at"])}})
    return out


@app.get("/api/links")
def api_get_links():
    return _links_data(_read_links())


@app.post("/api/links/parse")
def api_parse_links(data: LinksText):
    """Count links in text the dashboard hasn't saved yet.

    The preview re-counts as the box is typed in, so it works on the posted
    text rather than the file on disk.
    """
    return {"parsed": parse_link_counts(data.text)}


@app.post("/api/links/check")
def api_check_links(data: LinksText):
    """What was put in the field that adds a playlist: its links, each with what is
    behind it (src/link_check.py), and the lines that are none, with the reason."""
    found, rejected = links_file.pasted(data.text)
    checks = link_check.check(found, DEFAULT_OUTPUT, logging.getLogger("multi-mp3"), JobManager().is_running())
    return {"links": [{**e.to_dict(), "check": c} for e, c in zip(found, checks)], "rejected": rejected}


@app.post("/api/liked")
async def api_liked(request: Request, save: bool = False, drop: bool = False):
    """Spotify's Liked Songs from a file, which is the body as it is (src/liked.py): what it
    would add, and with `save` it does. The page then puts their link in links.txt."""
    data = await request.body()
    try:
        return await run_in_threadpool(liked.bring_in, DEFAULT_OUTPUT, data, save=save, drop=drop)
    except liked.FileError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.put("/api/links")
def api_put_links(data: LinksSave):
    """Save links.txt — raw text, or the Dashboard's list of entries.

    Only if the file is still the one the page saw (`version`, from the GET).
    Its entries are told apart by line number: after a line was added by hand,
    a save from an older page deleted one playlist and doubled another (#116).
    """
    current = _read_links()
    if data.version != _links_version(current):
        return JSONResponse(status_code=409, content={
            "detail": "links.txt was changed somewhere else since this page read it.", **_links_data(current)})
    removed = []
    if data.entries is not None:
        edited = [e.model_dump() for e in data.entries]
        removed = links_file.removed_by(current, edited)
        text = links_file.apply_edits(current, edited)
    else:
        text = data.text or ""
    links_file.save(DEFAULT_LINKS, text, backups=DEFAULT_OUTPUT / WEB_DIR)
    return {"saved": True, "removed": removed, **_links_data(text)}


@app.post("/api/links/restore")
def api_restore_link(data: RemovedLink):
    """Undo in the Links tab (#299): one of the `removed` a save answered with, back in its
    place. In the file as it is now, so nothing that was changed since is lost."""
    text = links_file.put_back(_read_links(), **data.model_dump())
    links_file.save(DEFAULT_LINKS, text, backups=DEFAULT_OUTPUT / WEB_DIR)
    return _links_data(text)


# ── Jobs ─────────────────────────────────────────────────────────────

# Held from looking whether something may start until it has: two requests for one
# run mustn't both find that there is none, and no run may begin under an update.
_starting = threading.Lock()
_updating = threading.Event()       # pip is replacing yt-dlp


@app.post("/api/jobs")
def api_create_job(data: JobRequest):
    mgr = JobManager()
    links = parse_link_text(data.links or _read_links())
    if not links:
        raise HTTPException(status_code=400, detail="No valid links provided")

    providers = [p for p in data.providers if p in PROVIDERS]
    speed = data.speed
    if speed is None or speed not in SPEEDS:
        # Older clients sent a "parallel" flag; off meant one-at-a-time.
        speed = "careful" if data.parallel is False else DEFAULT_SPEED

    # Recorded as what the run will use, so AUDIO_QUALITY changing while it
    # waits in the queue doesn't change it.
    sound = audio(data.quality, data.format)

    # Unticking a provider drops its links here rather than only downstream:
    # the coordinator already skipped them, but they still reached the job and
    # the response, so the Live tab rendered cards that sat "Queued" forever.
    grouped = _group_links(links, providers)
    links = [link for bucket in grouped.values() for link in bucket]
    if not links:
        raise HTTPException(
            status_code=400,
            detail=f"No links for the selected provider(s): {', '.join(providers) or 'none'}",
        )

    if problem := maintenance.cant_write(DEFAULT_OUTPUT):
        raise HTTPException(status_code=503, detail=problem)
    with _starting:
        _in_order.stop(SHUTDOWN_SECONDS)        # the run puts the rest in order itself
        _refuse_while_changing()
        if not mgr.is_running():
            _refuse_beside_another()
        existing = mgr.same_job(links, providers, speed, sound.quality, sound.format)
        if existing is None and len(mgr.queued()) >= QUEUE_LIMIT:
            raise HTTPException(status_code=409, detail=f"{QUEUE_LIMIT} runs are already waiting. "
                                                        "Start this one when some of them are done.")
        if existing is None:
            job = mgr.create_job(links, providers, speed, sound.quality, sound.format, on_start=_open_bus)
            started = job if job.status == "running" else None
        else:
            job = existing
            # Start pressed on a run that waits behind a Stop: that one goes first.
            started = mgr.resume_queue(job.job_id, on_start=_open_bus) if mgr.queue_paused else None
        if started is not None:
            _launch(started)
    return {
        "job_id": job.job_id,
        "existing": existing is not None,       # it was already running or queued: nothing new was made
        "status": job.status,
        "position": mgr.queue_position(job.job_id),
        "speed": speed,
        "quality": sound.quality,
        "format": sound.format,
        "links": grouped,
        "total_links": len(links),
    }


# ── From a Shortcut on the iPhone (src/shortcut_key.py) ──────────────

async def _wrong_key(request: Request) -> PlainTextResponse | None:
    """The refusal, unless the request has the key. As slow as a wrong password."""
    given = request.headers.get("authorization", "")
    if given:
        fits: bool = await run_in_threadpool(shortcut_key.fits, DEFAULT_OUTPUT, given)
        if fits:
            return None
        await asyncio.sleep(WRONG_LOGIN_SECONDS)
    return PlainTextResponse("Multi-MP3 doesn't know this key. Make a new one on its System tab.", 401)


def _how_it_goes() -> str:
    """The run that is going, or the last one, in a sentence. Counts only, never a name."""
    mgr = JobManager()
    if mgr.is_running():
        counts = run.totals() if (run := _run_now) is not None else {}
        failed = f", {counts['failed']:,} failed" if counts.get("failed") else ""
        return (f"Downloading: {counts['done']:,} of {counts['total']:,} songs{failed}." if counts.get("total")
                else "Downloading: reading the playlists.")
    job = mgr.last_ended()
    if job is None:
        return "Nothing has run yet."
    title, text = run_summary(job.status, job.to_dict())
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(job.finished_at or job.started_at))
    said = title.removeprefix("Multi-MP3: ").capitalize()
    return f"Last run, {when}: {said}. {text}"


@app.post("/api/shortcut", response_class=PlainTextResponse)
async def api_shortcut_start(request: Request):
    """Start a run of everything that is on in Links. Answers in a sentence, for the phone to show."""
    if (refused := await _wrong_key(request)) is not None:
        return refused
    try:
        made = await run_in_threadpool(api_create_job, JobRequest.model_validate({}))
    except HTTPException as e:
        return PlainTextResponse(str(e.detail), e.status_code)
    if made["position"]:
        return "It starts when the run that is going now is done."
    if made["existing"]:
        return f"Already running. {await run_in_threadpool(_how_it_goes)}"
    n = made["total_links"]
    return f"Started: {n} playlist{'' if n == 1 else 's'}."


@app.get("/api/shortcut", response_class=PlainTextResponse)
async def api_shortcut_ask(request: Request):
    """How the run goes, or how the last one went, in a sentence."""
    return await _wrong_key(request) or await run_in_threadpool(_how_it_goes)


@app.get("/api/system/shortcut")
def api_shortcut_key():
    """When the key was made and last used. The key itself is shown once, when it is made."""
    return shortcut_key.about(DEFAULT_OUTPUT)


@app.post("/api/system/shortcut")
def api_make_shortcut_key():
    try:
        key = shortcut_key.make(DEFAULT_OUTPUT)
    except OSError as e:
        raise HTTPException(status_code=503, detail=f"The key couldn't be saved: {e.strerror or e}") from e
    return {"key": key, "address": shortcut_key.ADDRESS, **shortcut_key.about(DEFAULT_OUTPUT)}


@app.delete("/api/system/shortcut")
def api_forget_shortcut_key():
    shortcut_key.forget(DEFAULT_OUTPUT)
    return shortcut_key.about(DEFAULT_OUTPUT)


# The last look at what a run would do (src/preview.py): one at a time, and gone with the server.
_preview: Preview | None = None


def _stop_preview() -> None:
    if _preview is not None:
        _preview.cancel.set()


@app.post("/api/preview")
def api_start_preview(data: JobRequest):
    """What a run with these settings would download, copy, rename and move. Changes nothing."""
    global _preview
    links = _group_links(parse_link_text(data.links or _read_links()), data.providers)
    if not any(links.values()):
        raise HTTPException(status_code=400, detail="No links for the selected services")
    if problem := maintenance.cant_write(DEFAULT_OUTPUT):
        raise HTTPException(status_code=503, detail=problem)
    with _starting:
        _refuse_while_changing()
        if JobManager().is_running():
            raise HTTPException(status_code=409, detail="A run is going. A preview can be made when it is done.")
        _refuse_beside_another()
        _stop_preview()
        speed = data.speed if data.speed in SPEEDS else DEFAULT_SPEED
        _preview = Preview(DEFAULT_OUTPUT, links, speed, data.quality, data.format)
        _preview.start()
        return _preview.as_dict()


@app.get("/api/preview/{preview_id}")
def api_preview(preview_id: str):
    if _preview is None or _preview.id != preview_id:
        raise HTTPException(status_code=404, detail="That preview is gone. Make a new one.")
    return _preview.as_dict()


@app.delete("/api/preview/{preview_id}")
def api_stop_preview(preview_id: str):
    if _preview is not None and _preview.id == preview_id:
        _preview.cancel.set()
    return {"ok": True}


@app.get("/api/jobs")
def api_list_jobs():
    return JobManager().get_jobs()


@app.get("/api/jobs/{job_id}/changes")
def api_job_changes(job_id: str):
    """What a run did in each playlist (#36). `kept` is false for a run from before that was
    written down: then these are its playlists as they are now. `retry`: is there anything
    left to retry today, whatever failed back then (#211)."""
    job = JobManager().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="That run isn’t in the history any more.")
    now = {(s["provider"], s["key"]): s for s in StateStore(DEFAULT_OUTPUT).summaries()}
    playlists = job.changes
    if playlists is None:
        its = [(p, playlist_key(p, url)) for p, urls in _group_links(job.links, job.providers).items() for url in urls]
        playlists = [now[k] for k in dict.fromkeys(its) if k in now]
    return {"kept": job.changes is not None,
            "playlists": [{**p, "retry": bool(s and (s["failed"] or s["unavailable"]))}
                          for p in playlists for s in [now.get((p["provider"], p["key"]))]]}


@app.post("/api/queue/resume")
def api_resume_queue():
    """Go on with the runs that Stop left waiting."""
    with _starting:
        _in_order.stop(SHUTDOWN_SECONDS)
        _refuse_while_changing()
        if not JobManager().is_running():
            _refuse_beside_another()
        started = JobManager().resume_queue(on_start=_open_bus)
        if started is not None:
            _launch(started)
    return {"started": started.job_id if started else None}


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str):
    job = JobManager().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.to_dict()


@app.delete("/api/jobs/{job_id}")
def api_cancel_job(job_id: str):
    """Stop the running job and pause the queue, or take a queued one off it."""
    if not JobManager().cancel_job(job_id):
        raise HTTPException(status_code=400, detail="That job isn't running or queued")
    return {"cancelling": True}


def _done_event(job_id: str, **extra: str) -> str:
    """The last message of every stream. "unknown": this server has no such job."""
    job = JobManager().get_job(job_id)
    return f"data: {json.dumps({'type': events.DONE, 'status': job.status if job else 'unknown', **extra})}\n\n"


@app.get("/api/jobs/{job_id}/events")
async def api_job_events(job_id: str, request: Request, once: bool = False) -> StreamingResponse:
    """SSE stream of a job's events, replayable from any point.

    A fresh connection replays everything from the start, so a page that was
    refreshed mid-run rebuilds the Live tab exactly. Every event carries an
    `id:`, and EventSource's automatic reconnect sends the last one back as
    Last-Event-ID, so a dropped connection resumes without duplicates.

    `once` ends it when there is nothing new, for a tab nobody sees: a browser has six
    connections for all its tabs together, and the seventh tab never loaded (#306).
    """
    bus = _buses.get(job_id)
    if bus is None:
        async def gone() -> AsyncGenerator[str, None]:
            yield _done_event(job_id, reason="no stream")
        return StreamingResponse(gone(), media_type="text/event-stream")

    try:
        cursor = int(request.headers.get("last-event-id") or request.query_params.get("after") or 0)
    except ValueError:
        cursor = 0

    async def event_stream() -> AsyncGenerator[str, None]:
        nonlocal cursor
        idle_ticks = 0
        tick = 0.2          # seconds between reads when caught up
        ping_after = 75     # ~15s of idle ticks before a keepalive
        while True:
            batch = bus.read(cursor, 500)
            if batch:
                idle_ticks = 0
                cursor = batch[-1][0]
                # Coalesce the batch into a single network write
                yield "".join(f"id: {seq}\ndata: {payload}\n\n" for seq, payload in batch)
                await asyncio.sleep(0)       # a long replay mustn't hog the loop
                continue
            if bus.closed and cursor >= bus.last_seq:
                yield _done_event(job_id)
                break
            if once:
                break
            if await request.is_disconnected():
                break
            idle_ticks += 1
            if idle_ticks >= ping_after:
                idle_ticks = 0
                yield ": ping\n\n"
            await asyncio.sleep(tick)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ── Progress records ─────────────────────────────────────────────────

def _refuse_while_running() -> None:
    # Records are written by the running job from its own in-memory copy, so
    # an edit made here meanwhile would be silently overwritten.
    if JobManager().is_running():
        raise HTTPException(status_code=409, detail="Wait for the current download to finish first.")
    _refuse_while_changing()
    _refuse_beside_another()


def _at_work() -> bool:
    """Is anything writing songs or records?"""
    try:
        _refuse_while_running()
    except HTTPException:
        return True
    return False


def _refuse_beside_the_phone() -> None:
    """For what closes the app: a transfer that is cut off has to be settled on the phone."""
    if phone.busy:
        raise HTTPException(status_code=409, detail="The iPhone is being updated. Wait until that is done.")


def _refuse_beside_another() -> None:
    """The daily sync, a command line or another copy of the app, at work in this folder.
    Each keeps the records in its own memory, and would write them over the other's."""
    if is_in_use(DEFAULT_OUTPUT):
        raise HTTPException(status_code=409, detail="Another run is downloading into this folder: the daily sync, "
                                                    "or one in another window. Wait for it to finish first.")


def _refuse_while_changing() -> None:
    if updater.state == "installing":
        raise HTTPException(status_code=409, detail="Multi-MP3 is being updated. It opens again in a minute or two.")
    if _updating.is_set():
        # A run that starts now would load a half-written yt-dlp
        raise HTTPException(status_code=409, detail="yt-dlp is being updated. Try again in a minute.")
    if _fetching.is_set():
        raise HTTPException(status_code=409, detail="A song is being downloaded by itself. "
                                                    "Try again in a minute.")
    if _in_order.running:
        raise HTTPException(status_code=409, detail="The songs of a combined playlist are getting their new numbers. "
                                                    "Try again in a minute.")
    if _unleveller.running:
        raise HTTPException(status_code=409, detail="Songs are being turned back to their own volume. "
                                                    "Wait for that to finish first.")


@app.get("/api/state")
def api_state():
    """Every playlist's progress record, summarised."""
    items = StateStore(DEFAULT_OUTPUT).summaries()
    for s in items:
        folder = s.get("folder") or ""
        s["has_folder"] = bool(folder) and (DEFAULT_OUTPUT / folder).is_dir()
    items.sort(key=lambda s: (s.get("name") or "").lower())
    return items


@app.get("/api/state/{provider}/{key}")
def api_state_detail(provider: str, key: str):
    st = StateStore(DEFAULT_OUTPUT).load(provider, key)
    if st is None:
        raise HTTPException(status_code=404, detail="No record for that playlist")
    return {**st.summary(), "tracks": st.ordered()}


@app.post("/api/state/reset")
def api_state_reset(data: Targets | None = None):
    """Forget saved progress so the next run re-downloads (and overwrites).

    Body: {"targets": [{"provider": "...", "key": "..."}]} for specific
    playlists, or no targets for every playlist.
    """
    _refuse_while_running()
    return {"reset": StateStore(DEFAULT_OUTPUT).reset(data.pairs() if data else None)}


@app.post("/api/state/retry")
def api_state_retry(data: Targets | None = None):
    """Give failed and unavailable tracks another go on the next run.

    A normal run already retries failures; this also brings back tracks that
    were marked unavailable (removed, private, region-locked), which runs
    otherwise skip so they don't cost a request every time.
    """
    _refuse_while_running()
    store = StateStore(DEFAULT_OUTPUT)
    targets = data.pairs() if data else None
    states = store.all() if targets is None else [s for s in (store.load(p, k) for p, k in targets) if s]
    count = 0
    for st in states:
        for t in st.ordered():
            if t.get("status") in (FAILED, UNAVAILABLE):
                st.mark(t["key"], PENDING, error="", save=False)
                count += 1
        st.look_again()
        st.save()
    return {"tracks": count, "playlists": len(states)}


@app.post("/api/state/song")
def api_state_song(data: SongChoice):
    """Leave one missing song out for good, or give it another go on the next run (#40)."""
    _refuse_while_running()
    # In every record of that playlist: under two links it has two
    found = [(st, t) for st in playlist_page.records_of(StateStore(DEFAULT_OUTPUT), data.folder)
             if st.provider == data.provider and (t := st.track(data.key)) is not None
             and not (t.get("status") == DONE and (path := st.file_path(t)) and path.is_file())]
    if not found:
        raise HTTPException(status_code=404, detail="That song isn’t missing any more. Reload the page.")
    for st, t in found:
        if data.do == "ignore":
            st.mark(t["key"], IGNORED, save=False)
        elif data.do == "none":
            to_check.none_of_these(st, t)
        else:
            st.mark(t["key"], PENDING, error="", save=False)
        st.save()
    return {"playlists": len(found)}


@app.post("/api/state/song/link")
def api_state_song_link(data: SongLink):
    """Download one song from another place, over the one that is there if there is one (#41).
    Answers when it is done: a few seconds, mostly."""
    try:
        url = song_link(data.url)
    except LinkError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _download_one(data, url)


@app.post("/api/state/song/again")
def api_state_song_again(data: OneSong):
    """Look for one missing song again, at once and without a run (#293). Answers when it is
    there, or with why it still isn't."""
    return _download_one(data)


@app.post("/api/state/song/name")
def api_name_song(data: SongName):
    """Give one song another title or artist, in its file and for every later run (#295)."""
    title, artist = (" ".join("".join(c for c in text if c.isprintable() or c.isspace()).split())
                     for text in (data.title, data.artist))
    if problem := maintenance.cant_write(DEFAULT_OUTPUT):
        raise HTTPException(status_code=503, detail=problem)
    with _starting:                 # so that no run starts meanwhile
        _refuse_while_running()
        _fetching.set()
    try:
        with in_use(DEFAULT_OUTPUT):
            run = Coordinator(DEFAULT_OUTPUT, logging.getLogger("multi-mp3"), cancel_event=_closing)
            if not run.rename_song(_records_with(run.store, data), data.key, title, artist):
                raise HTTPException(status_code=502, detail=(
                    "The new name is kept, but the song’s file couldn’t be changed, so it is as it was. "
                    "Is it open in a player or CopyTrans? The next run tries again."))
    finally:
        _fetching.clear()
    return {"ok": True}


def _records_with(store: StateStore, data: OneSong) -> list[PlaylistState]:
    """The playlist's records that have this song. Under two links it has two."""
    found = [st for st in playlist_page.records_of(store, data.folder)
             if st.provider == data.provider and st.track(data.key) is not None]
    if not found:
        raise HTTPException(status_code=404, detail="That song isn’t in this playlist any more. Reload the page.")
    return found


def _download_one(data: OneSong, url: str = "") -> dict[str, bool]:
    """From this link, or without one from wherever a run would look for it."""
    if problem := maintenance.cant_write(DEFAULT_OUTPUT):
        raise HTTPException(status_code=503, detail=problem)
    log = logging.getLogger("multi-mp3")
    with _starting:                 # so that no run starts meanwhile
        _refuse_while_running()
        _fetching.set()
    try:
        with in_use(DEFAULT_OUTPUT):
            run = Coordinator(DEFAULT_OUTPUT, log, cancel_event=_closing, quality=data.quality, format=data.format)
            records = _records_with(run.store, data)
            if url:
                run.use_link(records, data.key, url)
                return {"ok": True}
            t = records[0].track(data.key) or {}
            if t.get("status") == IGNORED or (t.get("status") == DONE and (path := records[0].file_path(t))
                                              and path.is_file()):
                raise HTTPException(status_code=404, detail="That song isn’t missing any more. Reload the page.")
            run.try_again(records, data.key)
    except HTTPException:
        raise
    except (RefusedError, StillMissingError) as e:
        log.info(f"🔁 Tried one song again: {e}")
        raise HTTPException(status_code=503 if isinstance(e, RefusedError) else 502, detail=str(e))
    except Exception as e:
        log.warning(f"⚠️ Couldn't download a song{f' from {url}' if url else ''}: {e}")
        raise HTTPException(status_code=502, detail=what_went_wrong(e, url))
    finally:
        _fetching.clear()
    return {"ok": True}


# ── A missing song on the Live tab (#356) ────────────────────────────

def _missing_song(run: Coordinator, data: LiveSong) -> list[PlaylistState]:
    """The records of its playlist."""
    found = run.records_of(data.provider, data.link)
    if not found or not run.is_missing(found[0], data.key):
        raise HTTPException(status_code=404, detail="That song isn’t missing any more. Reload the page.")
    return found


@app.post("/api/live/matches")
def api_live_matches(data: LiveSong):
    """What YouTube has that is closest to it: from its record, or else from one search."""
    log = logging.getLogger("multi-mp3")
    run = _run_now or Coordinator(DEFAULT_OUTPUT, log, cancel_event=_closing)
    st = _missing_song(run, data)[0]
    close = [] if data.again else (st.track(data.key) or {}).get("close") or []
    if not close:
        try:
            close = run.look_around(st, data.key)
        except RefusedError as e:
            raise HTTPException(status_code=503, detail=f"YouTube is refusing searches for now. {e.when}")
        except Exception as e:
            log.warning(f"⚠️ Couldn't search YouTube for a song: {e}")
            f = classify(e)
            raise HTTPException(status_code=502, detail=(
                "The run is being stopped. Try again when it is over." if f.kind == "cancelled"
                else f"YouTube couldn’t be searched: {f.message[:200]}"))
    return to_check.to_pick_from(st.provider, st.track(data.key) or {}, close)


@app.post("/api/live/retry")
def api_live_retry(data: LivePick):
    """Get it from this video. While its run is going it waits its turn there (src/in_line.py), and the
    run's events say how it went. Otherwise it is downloaded now, and the answer comes when it is done."""
    try:
        url = song_link(data.url)
    except LinkError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if (run := _run_now) is not None and run.pick(
            Pick(_missing_song(run, data), data.key, url, data.title, data.link)):
        return {"waiting": True}
    st = _missing_song(Coordinator(DEFAULT_OUTPUT, logging.getLogger("multi-mp3")), data)[0]
    was = (st.track(data.key) or {}).get("status")
    _download_one(SongLink(folder=st.folder, provider=data.provider, key=data.key, url=url,
                           quality=data.quality, format=data.format), url)
    now = StateStore(DEFAULT_OUTPUT).load(st.provider, st.key) or st
    match = (now.track(data.key) or {}).get("match")
    complete = now.summary()["left"] == 0
    if bus := _buses.get(data.job):
        about: dict[str, Any] = {"ts": time.time(), "provider": data.provider, "link": data.link}
        bus.add_before_end(events.TRACK_PROGRESS, functools.partial(_one_more, str(was)),
                           **about, event="track_complete", key=data.key, match=match)
        if complete:
            bus.add_before_end(events.LINK_COMPLETE, **about, name=now.summary()["name"], code=CODE_OK)
    return {"ok": True, "match": match, "complete": complete}


def _one_more(was: str, end: dict[str, Any]) -> None:
    """How a run ended, now that one song which was `was` then is there."""
    counts = end.get("counts") or {}
    if was not in (FAILED, UNAVAILABLE, PENDING) or not counts.get(was):
        return
    counts[was] -= 1
    for more in ("done", "new"):
        counts[more] = counts.get(more, 0) + 1
    if end.get("status") == PARTIAL and not counts.get(FAILED) and not counts.get(PENDING):
        end["status"] = COMPLETED


def _report_track(t: dict[str, Any]) -> dict[str, Any]:
    artists = t.get("artists") or []
    # The words the app itself searches YouTube with.
    query = Want(title=t.get("title") or "", artists=artists).query
    return {
        "key": t["key"], "index": t.get("index"), "title": t.get("title") or f"Track {t.get('index')}",
        "artists": artists, "status": t.get("status"), "error": t.get("error") or "", "query": query,
        "youtube_url": f"https://www.youtube.com/results?search_query={quote_plus(query)}",
        "soundcloud_url": f"https://soundcloud.com/search?q={quote_plus(query)}",
    }


def _failed_report() -> list[dict[str, Any]]:
    report = []
    store = StateStore(DEFAULT_OUTPUT)
    for s in store.summaries():
        st = store.load(s["provider"], s["key"]) if s["failed"] or s["unavailable"] else None
        bad = [t for t in st.ordered() if t.get("status") in (FAILED, UNAVAILABLE)] if st is not None else []
        if not bad:
            continue
        report.append({
            "provider": s["provider"], "key": s["key"], "name": s["name"], "url": s["url"], "folder": s["folder"],
            "tracks": [_report_track(t) for t in bad],
        })
    report.sort(key=lambda r: r["name"].lower())
    return report


@app.get("/api/matches")
def api_matches():
    """The missing songs YouTube has something close for, to choose from (#42)."""
    return to_check.songs(StateStore(DEFAULT_OUTPUT))


@app.get("/api/report/failed")
def api_failed_report():
    """Every failed or unavailable track, grouped by playlist."""
    return _failed_report()


@app.get("/api/report/failed.txt", response_class=PlainTextResponse)
def api_failed_report_text():
    """The same report as text, with search links for finding each track by hand."""
    lines = ["Multi-MP3 — tracks that couldn't be downloaded", ""]
    for r in _failed_report():
        lines.append(f"{r['name']}  ({r['provider']}, {len(r['tracks'])} track(s))")
        lines.append(f"  {r['url']}")
        for t in r["tracks"]:
            lines.append(f"  #{t['index']}  {t['query']}  [{t['status']}: {t['error'][:120]}]")
            lines.append(f"      YouTube     {t['youtube_url']}")
            lines.append(f"      SoundCloud  {t['soundcloud_url']}")
        lines.append("")
    if len(lines) == 2:
        lines.append("Nothing failed.")
    return "\n".join(lines) + "\n"


# ── Library ──────────────────────────────────────────────────────────

@app.get("/api/library")
def api_library():
    """Playlists with their progress, size and cover — records merged with the
    folders on disk, so a playlist downloaded before records existed still shows."""
    folders = {d.name: d for d in DEFAULT_OUTPUT.iterdir()
               if d.is_dir() and not d.name.startswith(".") and d.name != REMOVED_DIR
               } if DEFAULT_OUTPUT.is_dir() else {}
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    at_the_top = pins.pinned(DEFAULT_OUTPUT)
    store = StateStore(DEFAULT_OUTPUT)
    parts: set[tuple[str, str]] = set()
    for c in combined_page.all_of_them(DEFAULT_OUTPUT):         # one row for all of its playlists (#387)
        item = _combined_item(store, c)
        its = {(p["provider"], p["key"]) for p in item["parts"]}
        # A playlist that was just downloaded for the first time has its own folder until the run is over
        here = {f for f in (c["folder"], *(p["folder"] for p in item["parts"])) if f in folders}
        stats = [maintenance.folder_stats(folders[f]) for f in here]
        parts |= its
        seen |= here
        items.append({**item, "files": sum(n for n, _ in stats), "size_bytes": sum(size for _, size in stats),
                      "has_folder": c["folder"] in folders, "pinned": bool(its & at_the_top)})
    for s in store.summaries():
        if (s["provider"], s["key"]) in parts:
            continue
        folder = s.get("folder") or ""
        d = folders.get(folder)
        files, size = maintenance.folder_stats(d) if d else (0, 0)
        if d:
            seen.add(folder)
        items.append({**s, "files": files, "size_bytes": size, "has_folder": d is not None,
                      "pinned": (s["provider"], s["key"]) in at_the_top,
                      "cover": _cover_for(folder, s.get("name") or "")})
    for name, d in folders.items():
        if name in seen:
            continue
        files, size = maintenance.folder_stats(d)
        items.append({"provider": None, "key": None, "name": name, "folder": name, "url": "",
                      "files": files, "size_bytes": size, "has_folder": True,
                      "cover": _cover_for(name, name)})
    items.sort(key=lambda s: (s.get("name") or "").lower())
    left = [stat.st_size for _, stat in removed.files(DEFAULT_OUTPUT)]
    return {"items": items,
            "total_bytes": sum(i["size_bytes"] for i in items),
            "total_files": sum(i["files"] for i in items),
            # Songs that left their playlist (kept, not deleted).
            "removed_files": len(left), "removed_bytes": sum(left)}


@app.put("/api/library/pin")
def api_pin(data: Pin):
    """Keep a playlist at the top of the Library, and first in its service's part of a run."""
    if not pins.pin(StateStore(DEFAULT_OUTPUT), data.provider, data.key, data.pinned):
        raise HTTPException(status_code=404, detail="There is no such playlist any more. Reload the page.")
    return {"pinned": data.pinned}


@app.get("/api/groups")
def api_groups():
    return {"groups": groups.groups(DEFAULT_OUTPUT)}


@app.put("/api/groups")
def api_save_group(data: Group):
    """Make a group of playlists, or rename and refill the one that was called `was` (#292)."""
    try:
        playlists = [(p.provider, p.key) for p in data.playlists]
        return {"groups": groups.save(DEFAULT_OUTPUT, data.name, data.was, playlists)}
    except groups.GroupError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.delete("/api/groups")
def api_delete_group(name: str):
    return {"groups": groups.delete(DEFAULT_OUTPUT, name)}


def _combined_item(store: StateStore, c: dict[str, Any]) -> dict[str, Any]:
    """A combination as the Library and its page show a playlist. Its links run together."""
    about = combined_page.about(store, c)
    for p in about["parts"]:
        p["cover"] = _cover_for(p["folder"], p["name"])
    there = [p for p in about["parts"] if p["url"] and (about["gone_at"] or not p["gone_at"])]
    covers = (_cover_for(c["folder"], c["name"]), *(p["cover"] for p in about["parts"]))
    return {**about, "combined": True, "provider": "", "key": c["name"],
            "url": "\n".join(p["url"] for p in there), "providers": sorted({p["provider"] for p in there}),
            "cover": next(filter(None, covers), None)}


def _combinations() -> dict[str, Any]:
    store = StateStore(DEFAULT_OUTPUT)
    return {"combined": [_combined_item(store, c) for c in combined_page.all_of_them(DEFAULT_OUTPUT)]}


@app.get("/api/combined")
def api_combined():
    """The combined playlists, each with what is in it (#387)."""
    return _combinations()


@app.post("/api/combined/look")
def api_look_at_combination(data: Together):
    """How many songs these playlists would be as one. Changes nothing."""
    return combined_page.look(StateStore(DEFAULT_OUTPUT), [(p.provider, p.key) for p in data.playlists])


def _combine(change: Callable[[StateStore], object]) -> dict[str, Any]:
    """Change the list, and move the files to match."""
    if problem := maintenance.cant_write(DEFAULT_OUTPUT):
        raise HTTPException(status_code=503, detail=problem)
    with _starting:             # so that no run starts meanwhile
        _in_order.stop(SHUTDOWN_SECONDS)        # an earlier change's tags: this one sees to them
        _refuse_while_running()
        _refuse_beside_the_phone()
        try:
            change(StateStore(DEFAULT_OUTPUT))
        except CombinedError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        _in_order.start(lambda cancel: Coordinator(DEFAULT_OUTPUT, logging.getLogger("multi-mp3"), cancel_event=cancel))
    return _combinations()


@app.put("/api/combined")
def api_save_combination(data: Combination):
    """Make one playlist of several, or change the one that was called `was`."""
    playlists = [(p.provider, p.key) for p in data.playlists]
    return _combine(lambda store: save_combination(store, data.name, data.was, playlists))


@app.delete("/api/combined")
def api_take_apart(name: str):
    """Each playlist gets its own folder back. Deletes no song."""
    return _combine(lambda store: take_apart(store, name))


@app.get("/api/library.csv")
def api_library_csv() -> Response:
    """Every song on record, to open in Excel or Numbers."""
    name = f"multi-mp3-library-{time.strftime('%Y-%m-%d')}.csv"
    return Response(spreadsheet.as_csv(StateStore(DEFAULT_OUTPUT)), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/listen")
def api_listen():
    """Every playlist with its songs, to play (#327)."""
    try:
        found = listening.playlists(DEFAULT_OUTPUT)
    except OSError as e:
        raise HTTPException(status_code=503, detail="The folder with your songs can’t be reached.") from e
    return {"playlists": [{**p, "cover": next(filter(None, (_cover_for(f, p["name"]) for f in p.pop("covers"))), None)}
                          for p in found]}


@app.get("/api/covers/{name}")
def api_cover(name: str):
    path = _safe_path(name, DEFAULT_OUTPUT / ICONS_DIR)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No cover")
    return FileResponse(str(path), headers={"Cache-Control": "max-age=86400"})


# ── System ───────────────────────────────────────────────────────────

@app.get("/api/system")
def api_system(check: bool = False):
    info = maintenance.versions()
    info["songs_folder"] = _songs_folder()
    if check:
        info["yt_dlp_latest"] = maintenance.latest_ytdlp()
    # Providers whose last run failed far more than usual — the sign of a
    # yt-dlp that needs updating.
    info["ytdlp_days"] = maintenance.ytdlp_days_old()
    info["health"] = health.assess(DEFAULT_OUTPUT, info.get("yt_dlp"), info.get("spotdl_yt_dlp"))
    info["level"] = {"enabled": loudness.enabled() and bool(info.get("ffmpeg")),
                     "target_lufs": loudness.target_lufs()}
    info["settings"] = {**effective(), "New songs": f".{audio().format}"}      # on Balanced
    info["notices"] = [maintenance.notice(text) for text in (
        *(h["message"] for h in info["health"]),
        *(f"In .env: {text} Restart the app after changing it." for text in problems()),
        *filter(None, [acoustid.trouble()]))]
    return info


@app.get("/api/system/app")
def api_app(check: bool = False):
    """Is a newer Multi-MP3 out? Apart from the rest of System, which doesn't wait for GitHub.
    With `check` GitHub is asked now, and not what it said earlier today."""
    return {**new_version.look(DEFAULT_OUTPUT, now=check), "update": updater.about()}


@app.get("/api/system/music-app")
def api_music_app():
    """Does Apple's Music app on this Mac get the new songs (src/music_app.py)?"""
    return music.about(DEFAULT_OUTPUT)


@app.post("/api/system/music-app")
def api_switch_music_app(body: Switch):
    if not music_app.can():
        raise HTTPException(status_code=409, detail="Only on a Mac: Multi-MP3 can't reach the Music app from here.")
    try:
        music.switch(DEFAULT_OUTPUT, body.on)
    except OSError as e:
        raise HTTPException(status_code=503, detail=f"That couldn't be saved: {e.strerror or e}") from e
    music.start(DEFAULT_OUTPUT)
    return music.about(DEFAULT_OUTPUT)


def _from_here(request: Request) -> bool:
    """Is the browser on this same computer?"""
    try:
        return request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def _places(request: Request) -> dict[str, Any]:
    why = places.why_not(_told, _from_here(request))
    return {"library": _songs_folder(), "why": why, "can_pick": not why and places.can_pick(),
            "links": "links.txt, in the app's folder" if maintenance.in_docker() else str(DEFAULT_LINKS.resolve())}


def _may_move(request: Request) -> None:
    # Whoever may change these has the app write into any folder and shows any .txt on the Links tab.
    # So nobody on the network, with or without the login
    if why := places.why_not(_told, _from_here(request)):
        raise HTTPException(status_code=403, detail=why)


# ── The iPhone ───────────────────────────────────────────────────────

@app.get("/api/iphone")
def api_iphone():
    """What is going on with the iPhone (src/iphone.py). The page asks each second while something is."""
    return phone.about()


def _phone_does(what: Callable[[], None]) -> dict[str, Any]:
    if not iphone.available():
        raise HTTPException(status_code=409, detail=iphone.IN_DOCKER if maintenance.in_docker()
                            else "This Multi-MP3 can’t talk to an iPhone.")
    try:
        what()
    except iphone.PhoneError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return phone.about()


@app.post("/api/iphone/look", status_code=202)
def api_look_at_iphone(body: PhoneLook):
    """What sending this playlist would change on the iPhone. Writes nothing there."""
    folder = _library_path(body.folder).relative_to(DEFAULT_OUTPUT.resolve()).as_posix()
    records = playlist_page.records_of(StateStore(DEFAULT_OUTPUT), folder)
    if not records:
        raise HTTPException(status_code=404, detail="Multi-MP3 didn’t download this folder, so it can’t send it.")
    return _phone_does(lambda: phone.look(DEFAULT_OUTPUT, folder, records[0]))


@app.post("/api/iphone/send", status_code=202)
def api_send_to_iphone(body: PhoneSend):
    return _phone_does(lambda: phone.send(body.look, body.delete))


@app.get("/api/iphone/auto")
def api_iphone_by_itself():
    """Which iPhones are updated when they are plugged in, how that went, and what it asks (src/plugged_in.py)."""
    return by_itself.about(DEFAULT_OUTPUT)


@app.post("/api/iphone/auto")
def api_switch_iphone_by_itself(body: PhoneSwitch):
    _phone_does(lambda: by_itself.switch(DEFAULT_OUTPUT, body.id, body.on))
    return by_itself.about(DEFAULT_OUTPUT)


@app.post("/api/iphone/left", status_code=202)
def api_songs_left_on_iphone(body: PhoneLeft):
    """Keep or delete the songs that left their playlists while it was updated by itself."""
    return _phone_does(lambda: phone.answer(DEFAULT_OUTPUT, body.id, body.delete))


@app.post("/api/iphone/stop")
def api_stop_iphone():
    """After the songs in hand."""
    phone.stop()
    return phone.about()


@app.delete("/api/iphone")
def api_forget_iphone():
    """What was found, or how it ended, was read. While it is busy this changes nothing."""
    phone.forget()
    return phone.about()


@app.get("/api/system/places")
def api_places(request: Request):
    """Where the songs and the links file are, and whether this browser may change that (src/places.py)."""
    return _places(request)


@app.post("/api/system/places")
def api_move(body: Places, request: Request):
    """Use another folder or links file from now on. Moves and deletes nothing. `ask` in the answer: nothing
    has changed yet, because that folder is no library and so many playlists would be downloaded again."""
    global DEFAULT_OUTPUT, DEFAULT_LINKS
    _may_move(request)
    try:
        library, links = places.library(body.library), places.links(body.links)
        other, others = library.resolve() != DEFAULT_OUTPUT, links.resolve() != DEFAULT_LINKS.resolve()
        if other and not body.sure and not places.playlists_in(library) and (
                here := places.playlists_in(DEFAULT_OUTPUT)):
            return {**_places(request), "ask": here}
        with _starting:             # so that no run starts meanwhile
            _refuse_while_running()
            if JobManager().queued():
                raise HTTPException(status_code=409, detail="A run is waiting on Live. Resume it or take it off first.")
            if other:
                places.make(library)
                if is_in_use(library):
                    raise HTTPException(status_code=409, detail="Another run is downloading into that folder. "
                                                                "Wait for it to finish first.")
            copied = others and places.bring_links(links, DEFAULT_LINKS)
            if others:
                places.remember(places.LINKS, links)
                DEFAULT_LINKS = links
            if other:
                places.remember(places.LIBRARY, library)
                _stop_preview()
                DEFAULT_OUTPUT = library.resolve()
                JobManager.start_over(web_file(DEFAULT_OUTPUT, "jobs.json"))
                maintenance.cleanup(DEFAULT_OUTPUT)
                if on_move is not None:
                    on_move()
    except places.PlaceError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {**_places(request), "changed": other or others, "copied": copied,
            "playlists": places.playlists_in(DEFAULT_OUTPUT)}


@app.post("/api/system/places/pick")
def api_pick_place(body: PickPlace, request: Request):
    """Open this computer's own dialog to choose one in, and wait for it. Changes nothing."""
    _may_move(request)
    try:
        return {"path": places.pick(body.what, DEFAULT_OUTPUT if body.what == "library" else DEFAULT_LINKS.resolve())}
    except places.PlaceError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


def _youtube_linked() -> None:
    try_again.may_ask("youtube")        # it refused a guest, not this account


_sign_in = SignInWindow(_youtube_linked)


def _youtube_account(request: Request) -> dict[str, Any]:
    """Never the cookies: only whether there is an account, and what this browser may do about it."""
    why = ""
    if os.getenv("YOUTUBE_COOKIES", "").strip():
        why = "YOUTUBE_COOKIES is set in .env. The account in that file is used for every song from YouTube."
    elif maintenance.in_docker():
        why = "With Docker, put a cookies.txt in the downloads folder and its name in .env, as YOUTUBE_COOKIES."
    elif not _from_here(request):
        why = "To link or unlink one, open this page on the computer Multi-MP3 runs on."
    return {**youtube_account.about(), "why": why, "window": _sign_in.state, "error": _sign_in.error,
            "can_open": not why and browser() is not None, "mac": sys.platform == "darwin"}


def _may_link(request: Request) -> None:
    # It opens a window on that computer, and somebody else's account would download from then on
    if why := _youtube_account(request)["why"]:
        raise HTTPException(status_code=403, detail=why)


@app.get("/api/system/youtube")
def api_youtube_account(request: Request):
    return _youtube_account(request)


@app.post("/api/system/youtube/window", status_code=202)
def api_open_sign_in(request: Request):
    """Open a browser window to sign in to YouTube (src/youtube_window.py)."""
    _may_link(request)
    try:
        _sign_in.open()
    except youtube_account.AccountError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return _youtube_account(request)


@app.delete("/api/system/youtube/window")
def api_close_sign_in(request: Request):
    _may_link(request)
    _sign_in.cancel()
    return _youtube_account(request)


@app.post("/api/system/youtube")
def api_link_youtube(body: CookieFile, request: Request):
    _may_link(request)
    try:
        youtube_account.link(body.text)
    except youtube_account.AccountError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    _youtube_linked()
    return _youtube_account(request)


@app.delete("/api/system/youtube")
def api_unlink_youtube(request: Request):
    _may_link(request)
    try:
        youtube_account.unlink()
    except OSError as e:
        raise HTTPException(status_code=503, detail=f"That couldn't be deleted: {e.strerror or e}") from e
    return _youtube_account(request)


def hold_for_update() -> None:
    """Nothing is going on, and from here on nothing starts. Refuses otherwise."""
    with _starting:
        _refuse_while_running()
        _refuse_beside_the_phone()
        updater.state = "installing"


def refuse_while_busy() -> None:
    _refuse_while_running()
    _refuse_beside_the_phone()


@app.post("/api/system/update-app", status_code=202)
def api_update_app():
    """Get the newer version now (src/updater.py). The app closes and opens again."""
    if not updater.can():
        raise HTTPException(status_code=409, detail="This copy of Multi-MP3 doesn't update itself.")
    refuse_while_busy()
    threading.Thread(target=updater.run, args=(DEFAULT_OUTPUT, hold_for_update), name="update", daemon=True).start()
    return updater.about()


@app.post("/api/system/update-ytdlp")
def api_update_ytdlp():
    with _starting:
        _refuse_while_running()
        _updating.set()
    try:
        return maintenance.update_ytdlp(logging.getLogger("multi-mp3"))
    finally:
        _updating.clear()


@app.post("/api/system/cleanup")
def api_cleanup():
    busy = JobManager().is_running() or _fetching.is_set() or _unleveller.running
    return maintenance.cleanup(DEFAULT_OUTPUT, busy=busy)


_space = space.Space()


@app.get("/api/system/space")
def api_space(again: bool = False):
    """How much space the songs and the rest use, and what is free on their disk."""
    return _space.look(DEFAULT_OUTPUT, again)


@app.get("/api/system/removed")
def api_removed():
    return removed.summary(StateStore(DEFAULT_OUTPUT))


@app.post("/api/system/empty-removed")
def api_empty_removed(body: EmptyRemoved):
    with _starting:             # so that no run starts meanwhile
        _refuse_while_running()
        return removed.empty(StateStore(DEFAULT_OUTPUT), body.days, logging.getLogger("multi-mp3"))


@app.get("/api/system/levelling")
def api_levelling():
    return {"enabled": loudness.enabled(), "songs": levelled(StateStore(DEFAULT_OUTPUT)), **_unleveller.status()}


@app.post("/api/system/remove-levelling")
def api_remove_levelling():
    with _starting:
        _refuse_while_running()
        if loudness.enabled():
            raise HTTPException(status_code=400, detail="Set LEVEL_VOLUME=0 and restart the app first, "
                                                        "or the next run levels every song again.")
        _unleveller.start(StateStore(DEFAULT_OUTPUT), logging.getLogger("multi-mp3"))
    return _unleveller.status()


@app.post("/api/system/test-notification")
def api_test_notification():
    if not configured():
        raise HTTPException(status_code=400, detail="Set NOTIFY_URL first")
    ok = notify("Multi-MP3", "Test notification — it works.", logging.getLogger("multi-mp3"), tries=1)
    return {"sent": ok}


# ── File Browser API ─────────────────────────────────────────────────

@app.get("/api/files")
def api_list_files(path: str = ""):
    """List playlist folders in output dir."""
    base = _library_path(path) if path else DEFAULT_OUTPUT
    if not base.is_dir():
        return []

    items: list[dict[str, Any]] = []
    for entry in sorted(base.iterdir()):
        if entry.name.startswith('.') or (base == DEFAULT_OUTPUT and entry.name == REMOVED_DIR):
            continue
        items.append({
            "name": entry.name,
            "is_dir": entry.is_dir(),
            "size_mb": round(entry.stat().st_size / (1024 * 1024), 1) if entry.is_file() else 0,
            "path": entry.relative_to(DEFAULT_OUTPUT).as_posix(),
            # Every song, .m4a too; the name is from when they were all MP3s.
            "mp3_count": maintenance.folder_stats(entry)[0] if entry.is_dir() else 0,
        })
    return items


@app.get("/api/files/{path:path}/tags")
def api_song_tags(path: str):
    """What the song's file says about itself, for its row on the playlist page (#43)."""
    file_path = _library_path(path)
    if not is_song(file_path) or not file_path.is_file():
        raise HTTPException(status_code=404, detail="That song’s file isn’t there any more. Reload the page.")
    return {"tags": playlist_page.tags(file_path)}


@app.get("/api/files/{path:path}/download")
def api_download_file(path: str):
    """Stream a song for playback/download."""
    file_path = _library_path(path)
    if not is_song(file_path) or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        str(file_path),
        media_type=MEDIA_TYPES[file_path.suffix.lower()],
        filename=file_path.name,
        content_disposition_type="inline",
        # Asked for again each time, or the browser goes on playing the song this one replaced (#41)
        headers={"Cache-Control": "no-cache"},
    )
