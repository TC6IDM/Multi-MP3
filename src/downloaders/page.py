"""Reading what a service's public web page says a playlist has."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.request import Request, urlopen

from src.utils import BROWSER_UA

MAX_BYTES = 20_000_000


class PageError(Exception):
    """The page doesn't have this playlist, or looks different from before."""


def fetch(url: str) -> str:
    """Raises OSError when it can't be read ("HTTP Error 404: …" is one)."""
    with urlopen(Request(url, headers={"User-Agent": BROWSER_UA}), timeout=30) as resp:
        return str(resp.read(MAX_BYTES).decode("utf-8", "replace"))


def script_json(page: str, attribute: str) -> Any:
    """The JSON in the page's <script> with this attribute. ValueError if there is none."""
    m = re.search(rf"<script[^>]*{re.escape(attribute)}[^>]*>(.*?)</script>", page, re.S)
    if m is None:
        raise ValueError(f"no {attribute}")
    return json.loads(m[1])
