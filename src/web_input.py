"""What a request to the web server may send: its size, and the shape of each JSON body.

A body of the wrong shape used to end in a 500 with a traceback, and one of any
size was read into memory and, on the Links tab, written to disk (#157).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.links import entries as link_entries
from src.models import PROVIDERS

# The owner's links.txt is about 2 KB.
MAX_BODY = 1_000_000            # bytes
MAX_TEXT = 500_000              # characters of links
MAX_ENTRIES = 5_000
MAX_LINE = 4_000                # a link, or its label


def _too_large(limit: int) -> str:
    return f"That is too much for one request: {limit // 1_000_000} MB is the most."


class LinksText(BaseModel):
    text: str = Field("", max_length=MAX_TEXT)


class LinkEdit(BaseModel):
    """One row of the Links tab. The page sends back more than this, which is left out."""
    line: int | None = None         # None: a new one
    url: str = Field(max_length=MAX_LINE)
    label: str = Field("", max_length=MAX_LINE)
    enabled: bool = True
    markdown: bool = False
    moved: bool = False             # dragged to where it is in the list (#301)


class LinksSave(BaseModel):
    version: str | None = None
    text: str | None = Field(None, max_length=MAX_TEXT)
    entries: list[LinkEdit] | None = Field(None, max_length=MAX_ENTRIES)

    @model_validator(mode="after")
    def _something_to_save(self) -> LinksSave:
        # With neither, the file was saved empty.
        if self.text is None and self.entries is None:
            raise ValueError("send text or entries")
        return self


class RemovedLink(BaseModel):
    """A line a save took out of links.txt, as its answer gave it: to put it back (#299)."""
    raw: str = Field(max_length=MAX_LINE)
    line: int = Field(ge=0)
    before: str | None = Field(None, max_length=MAX_TEXT)
    after: str | None = Field(None, max_length=MAX_TEXT)
    others: int = Field(0, ge=0)

    @field_validator("raw")
    @classmethod
    def _one_link(cls, raw: str) -> str:
        if "\n" in raw or "\r" in raw or len(link_entries(raw)) != 1:
            raise ValueError("raw is one line of links.txt, with a link in it")
        return raw


class JobRequest(BaseModel):
    """Every field can be left out: then it's all of links.txt, at the usual speed."""
    links: str = Field("", max_length=MAX_TEXT)
    providers: list[str] = Field(list(PROVIDERS), max_length=20)
    speed: str | None = None
    quality: str | None = None
    format: str | None = None
    parallel: bool | None = None    # what older pages sent instead of a speed


class Target(BaseModel):
    provider: str
    key: str


class Pin(Target):
    """A playlist to keep at the top, or not any more (#291)."""
    pinned: bool


class Group(BaseModel):
    """A group of playlists to keep (#292). `was`: the name it had, for one that is there already."""
    name: str = Field(max_length=40)
    was: str | None = Field(None, max_length=MAX_LINE)
    playlists: list[Target] = Field(max_length=MAX_ENTRIES)


class Combination(BaseModel):
    """Playlists that become one, in this order (#387). `was`: the name it had, for one that is there already."""
    name: str = Field(max_length=100)
    was: str | None = Field(None, max_length=MAX_LINE)
    playlists: list[Target] = Field(max_length=MAX_ENTRIES)


class Together(BaseModel):
    """Playlists to count before they are combined."""
    playlists: list[Target] = Field(max_length=MAX_ENTRIES)


class Targets(BaseModel):
    """Which playlists. None at all means every one, so a misspelled name mustn't pass for that."""
    model_config = ConfigDict(extra="forbid")

    targets: list[Target] | None = Field(None, max_length=MAX_ENTRIES)

    def pairs(self) -> list[tuple[str, str]] | None:
        return None if self.targets is None else [(t.provider, t.key) for t in self.targets]


class SongChoice(BaseModel):
    """What to do with one song that isn't there, from its row on the playlist's page (#40)."""
    folder: str = Field(max_length=MAX_LINE)
    provider: str
    key: str
    do: Literal["ignore", "again", "none"]      # none: of the videos in the Library's list (src/to_check.py)


class OneSong(BaseModel):
    """One song to download by itself (#293)."""
    folder: str = Field(max_length=MAX_LINE)
    provider: str
    key: str
    quality: str | None = None      # as for a run
    format: str | None = None


class SongLink(OneSong):
    """Another place to get one song from (#41)."""
    url: str = Field(max_length=MAX_LINE)


class LiveSong(BaseModel):
    """One missing song of the Live tab, which knows its playlist by the link (#356)."""
    provider: str
    link: str = Field(max_length=MAX_LINE)
    key: str
    again: bool = False             # search, also when its record has something to pick from


class LivePick(LiveSong):
    """The video to get it from instead."""
    url: str = Field(max_length=MAX_LINE)
    title: str = Field("", max_length=500)      # what the video is called; empty for a pasted link
    job: str = ""                   # the run the page shows
    quality: str | None = None      # as for a run
    format: str | None = None


class SongName(OneSong):
    """What a song is called and by whom, as somebody typed it (#295). Empty: as the source says."""
    title: str = Field("", max_length=200)
    artist: str = Field("", max_length=200)


class EmptyRemoved(BaseModel):
    days: Literal[30, 90, 365]      # src/removed.py AGES: never "all" by a slip


async def say_what_is_wrong(_request: Request, exc: Exception) -> JSONResponse:
    """A 422 the page can show: one sentence, where FastAPI's own is a list of objects."""
    found = exc.errors() if isinstance(exc, RequestValidationError) else []
    first: dict[str, Any] = dict(found[0]) if found else {}
    where = ".".join(str(p) for p in first.get("loc", ())[1:])
    if first.get("type") == "json_invalid":
        detail = "The request isn't valid JSON."
    else:
        detail = f"The request isn't right: {where + ': ' if where else ''}{first.get('msg', 'unknown')}"
    return JSONResponse(status_code=422, content={"detail": detail})


class Places(BaseModel):
    """Where the songs and the links file are to be from now on (#348)."""
    library: str = Field(max_length=1_000)
    links: str = Field(max_length=1_000)
    sure: bool = False              # "yes, an empty folder"


class CookieFile(BaseModel):
    """A cookies.txt with a YouTube sign-in (#367)."""
    text: str = Field(max_length=900_000)


class PickPlace(BaseModel):
    what: Literal["library", "links"]


class PhoneLook(BaseModel):
    """The playlist to put on the iPhone, by its folder (#384)."""
    folder: str = Field(max_length=MAX_LINE)


class PhoneSend(BaseModel):
    """What a look at the iPhone found is to be done; `delete`: with the songs that left the playlist."""
    look: str = Field(max_length=40)
    delete: bool = False


class PhoneSwitch(BaseModel):
    """Is this iPhone updated by itself when it is plugged in (#390)?"""
    id: str = Field(max_length=40)
    on: bool


class PhoneLeft(BaseModel):
    """What is to happen to the songs on it that left their playlists meanwhile."""
    id: str = Field(max_length=40)
    delete: bool


class Switch(BaseModel):
    """Something on System that is on or off."""
    on: bool


class BodyLimit:
    """Refuses a body over MAX_BODY, or what `larger` allows this address.
    Pure ASGI, like the others: @app.middleware would stall the event stream."""

    def __init__(self, app: Any, larger: dict[str, int] | None = None) -> None:
        self.app = app
        self.larger = larger or {}

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.larger.get(scope["path"], MAX_BODY)
        length = dict(scope.get("headers", [])).get(b"content-length", b"")
        if length.isdigit() and int(length) > limit:
            await JSONResponse(status_code=413, content={"detail": _too_large(limit)})(scope, receive, send)
            return
        got = 0

        async def counted() -> Any:
            # A body sent in chunks doesn't say its length first
            nonlocal got
            message = await receive()
            got += len(message.get("body", b""))
            if got > limit:
                raise HTTPException(status_code=413, detail=_too_large(limit))
            return message

        await self.app(scope, counted, send)
