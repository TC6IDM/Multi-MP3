"""Who may talk to the web server: this app's own page, not any page you visit.

A web page on another site can make your browser send requests to a server on
your own network. Two ways in, two checks:

  * A plain cross-site POST. Reset, update and clean-up take no body, so any
    page could fire them. A browser says where such a request comes from
    (Origin, Sec-Fetch-Site), so one from elsewhere is refused. curl and
    scripts send neither, and still work.
  * DNS rebinding: a page's own domain name is pointed at this PC, and then
    everything here counts as that page's own site, the library and the files
    included. The browser still sends the name it was asked for (Host), so only
    names that can't be somebody else's are answered: an address, a name with no
    dot, one ending in .local, this PC's own, and ALLOWED_HOSTS.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from typing import Any
from urllib.parse import urlsplit

_READ_ONLY = {"GET", "HEAD", "OPTIONS"}


def allowed_hosts() -> set[str]:
    """ALLOWED_HOSTS: names separated by commas. "*" allows any."""
    return {h.strip().lower().rstrip(".") for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()}


def _split(netloc: str) -> tuple[str, str] | None:
    """"Name:8080" → ("name", "name:8080"). None when it isn't a host at all."""
    try:
        parts = urlsplit(f"//{netloc}")
        name, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not name or parts.netloc != netloc or parts.username is not None:
        return None
    name = name.rstrip(".")
    return name, f"{name}:{port or ''}"


class SafeHeaders:
    """Headers that tell a browser what no other site may do with a page of ours.

    Shown inside another site's page, ours could have its Stop and Reset buttons
    clicked by somebody who thinks they click something else (#158). The two pages
    bring their own Content-Security-Policy (web_app.render_template).
    """
    HEADERS = (
        (b"x-frame-options", b"DENY"),
        (b"content-security-policy", b"frame-ancestors 'none'"),
        (b"x-content-type-options", b"nosniff"),
        # Nothing for the sites the page links to. Not no-referrer: with that, some
        # requests of our own page say Origin: null, which SiteGuard refuses.
        (b"referrer-policy", b"same-origin"),
    )

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                has = {name.lower() for name, _ in message.get("headers", [])}
                message = {**message, "headers": [
                    *message.get("headers", []), *(h for h in self.HEADERS if h[0] not in has)]}
            await send(message)

        await self.app(scope, receive, with_headers if scope["type"] == "http" else send)


class SiteGuard:
    """Pure ASGI, like BasicAuth: @app.middleware would stall the event stream."""

    def __init__(self, app: Any, allowed: set[str] | None = None) -> None:
        self.app = app
        self.allowed = allowed_hosts() if allowed is None else allowed
        self.own = socket.gethostname().lower()

    def _ours(self, name: str) -> bool:
        if "*" in self.allowed or name in self.allowed or name == self.own:
            return True
        if "." not in name and ":" not in name or name.endswith(".local"):
            return True             # no public domain looks like that
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True

    def problem(self, method: str, headers: dict[str, str]) -> str:
        """Why this request is refused, or "" when it's fine."""
        host = _split(headers.get("host", ""))
        if host is None:
            return "This request doesn't say which site it is for."
        if not self._ours(host[0]):
            return (f"Multi-MP3 doesn't know the name {host[0]}. If it is yours, add "
                    f"ALLOWED_HOSTS={host[0]} to .env and restart the server.")
        if method in _READ_ONLY:
            return ""
        refused = "Refused: this request came from another website."
        if headers.get("sec-fetch-site") == "cross-site":
            return refused
        if "origin" in headers:
            scheme, _, netloc = headers["origin"].partition("://")
            origin = _split(netloc)
            default = {"http": "80", "https": "443"}.get(scheme, "")
            if origin is None or not ({origin[1], origin[1] + default} & {host[1], host[1] + default}
                                      or origin[0] in self.allowed):
                return refused
        return ""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            if problem := self.problem(scope["method"], headers):
                await send({"type": "http.response.start", "status": 403, "headers": [
                    (b"content-type", b"text/plain; charset=utf-8")]})
                await send({"type": "http.response.body", "body": problem.encode("utf-8")})
                return
        await self.app(scope, receive, send)
