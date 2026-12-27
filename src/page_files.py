"""The page's own scripts and stylesheet, as they were when the server started (#312).

The pages are read once as well (web_app.py), so an update under a running server changes
neither. Their addresses carry a fingerprint of what is in them: a browser may keep them
for good, and asks for new ones as soon as there are any. A page from before an update
that asks for its old script gets none, not the new one, and loads itself again
(templates/_head.html).
"""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePath
from typing import Any
from urllib.parse import parse_qs

from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

_KINDS = {".js": "text/javascript", ".css": "text/css"}


class PageFiles(StaticFiles):
    """/static: these from memory, and the fonts and icons as any other file."""

    def __init__(self, folder: Path) -> None:
        super().__init__(directory=str(folder))
        self._kept = {p.relative_to(folder).as_posix(): p.read_bytes()
                      for p in [folder / "style.css", *sorted((folder / "js").glob("*.js"))]}

    def _version(self, name: str) -> str:
        return hashlib.sha256(self._kept[name]).hexdigest()[:16]

    def own(self, name: str) -> str:
        """The address of one of them, for a template."""
        return f"/static/{name}?v={self._version(name)}"

    async def get_response(self, path: str, scope: Any) -> Response:
        name = PurePath(path).as_posix()
        if name not in self._kept:
            return await super().get_response(path, scope)
        asked = parse_qs(scope["query_string"].decode("latin-1")).get("v")
        now = asked == [self._version(name)]
        if asked and not now and name.endswith(".js"):
            return PlainTextResponse("This script is from another version. Load the page again.", 404,
                                     headers={"Cache-Control": "no-store"})
        return Response(self._kept[name], media_type=_KINDS[PurePath(name).suffix],
                        headers={"Cache-Control": "private, max-age=31536000, immutable" if now else "no-cache"})
