"""Photographs every picture of the pick page from the real app on the demo library (port 8082), with the
option drawn in by mock.js. From the repo:
  uv run --extra web --extra browser python -X utf8 design-archive/2026-12-27-listen/scripts/shoot.py
"""
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
KIT = HERE.parent / "kit"
BASE = "http://127.0.0.1:8082"
PAGES = {"Q1": ("listen", "/#library"), "Q2": ("player", "/playlist/GYM%20ROTATION")}
VIEWS = {"Q1": [("start-phone", "phone", "dark"), ("search-phone", "phone", "dark"), ("start-desk", "desk", "dark"),
                ("start-light", "phone", "light")],
         "Q2": [("x-phone", "phone", "dark"), ("x-desk", "desk", "dark"), ("x-light", "phone", "light")]}
SIZES = {"desk": {"viewport": {"width": 1280, "height": 800}},
         "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True,
                   "has_touch": True}}

KIT.mkdir(exist_ok=True)
with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
    browser = p.chromium.launch(channel="msedge")
    for q, (name, address) in PAGES.items():
        for view, dev, theme in VIEWS[q]:
            for key in ("today", "a", "b"):
                # The page's own rules refuse a script from outside: this one is ours, for the picture
                context = browser.new_context(color_scheme=theme, bypass_csp=True, **SIZES[dev])
                page = context.new_page()
                wrong: list[str] = []
                page.on("pageerror", lambda e, wrong=wrong: wrong.append(str(e)))
                page.goto(BASE + address)
                page.wait_for_selector("#file-list .lib-row, #songs .song")
                page.wait_for_timeout(500)
                page.add_style_tag(path=str(HERE / "mock.css"))
                page.add_script_tag(path=str(HERE / "mock.js"))
                page.evaluate("([o, s]) => mock(o, s)", [f"{name}-{key}", view.split("-")[0]])
                page.wait_for_timeout(200)
                shot = Path(tmp) / f"{q}-{key}-{view}.png"
                page.screenshot(path=str(shot))
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(shot), "-c:v", "libwebp",
                                "-quality", "82", str(KIT / f"{shot.stem}.webp")], check=True)
                if wrong:
                    print(q, key, view, wrong)
                context.close()
    browser.close()
print("pictures:", len(list(KIT.glob("*.webp"))))
