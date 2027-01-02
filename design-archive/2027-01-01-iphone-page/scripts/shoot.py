"""Photographs every picture of the pick page from the real app on the demo library (port 8082), with the
option drawn in by mock.js. From the repo:
  uv run --extra web --extra browser python -X utf8 design-archive/2027-01-01-iphone-page/scripts/shoot.py
With "d" after it: only Q1's option d, the owner's pick.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
KIT = HERE.parent / "kit"
VIEWS = {"Q1": (sys.argv[1:] or "abcd", [("plan-phone", "phone", "dark"), ("plan-desk", "desk", "dark"), ("sync-phone", "phone", "dark"),
                        ("sync-desk", "desk", "dark"), ("off-phone", "phone", "dark"), ("plan-light", "desk", "light")]),
         "Q2": ("ab", [("songs-phone", "phone", "dark"), ("songs-desk", "desk", "dark")]),
         "Q3": ("ab", [("plain-phone", "phone", "dark"), ("ask-phone", "phone", "dark"), ("ask-desk", "desk", "dark")])}
SIZES = {"desk": {"viewport": {"width": 1280, "height": 860}},
         "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True, "has_touch": True}}

KIT.mkdir(exist_ok=True)
with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
    browser = p.chromium.launch(channel="msedge")
    for q, (keys, views) in VIEWS.items():
        if sys.argv[1:] and q != "Q1":
            continue
        for view, dev, theme in views:
            for key in keys:
                # The page's own rules refuse a script from outside: this one is ours, for the picture
                context = browser.new_context(color_scheme=theme, bypass_csp=True, reduced_motion="reduce", **SIZES[dev])
                page = context.new_page()
                wrong: list[str] = []
                page.on("pageerror", lambda e, wrong=wrong: wrong.append(str(e)))
                page.goto("http://127.0.0.1:8082/#library")
                page.wait_for_selector("#file-list .lib-row")
                page.add_style_tag(path=str(HERE / "mock.css"))
                page.add_script_tag(path=str(HERE / "mock.js"))
                page.evaluate("([q, o, s]) => mock(q, o, s)", [q, key, view.split("-")[0]])
                page.wait_for_function("[...document.querySelectorAll('.ip img')].every(i => i.complete && i.naturalWidth)")
                page.wait_for_timeout(250)
                wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                shot = Path(tmp) / f"{q}-{key}-{view}.png"
                page.screenshot(path=str(shot))
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(shot), "-c:v", "libwebp",
                                "-quality", "82", str(KIT / f"{shot.stem}.webp")], check=True)
                if wrong or wide > 0:
                    print(q, key, view, wrong, "too wide:", wide)
                context.close()
    browser.close()
print("pictures:", len(list(KIT.glob("*.webp"))))
