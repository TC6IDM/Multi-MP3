"""Photographs every picture of the pick page from the real app on the demo library (port 8082), with the
option drawn in by mock.js, and the iPhone page by the last round's. From the repo:
  uv run --extra web --extra browser python -X utf8 design-archive/2027-01-02-phone-and-combine/scripts/shoot.py [C1 C2 ...]
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
KIT = HERE.parent / "kit"
LAST = HERE.parents[1] / "2027-01-01-iphone-page/scripts"
BASE = "http://127.0.0.1:8082"
BOTH = [("x-desk", "desk"), ("x-phone", "phone")]
VIEWS = {"P1": BOTH, "P2": [("done-desk", "desk"), ("ask-desk", "desk")], "C1": BOTH, "C2": BOTH, "C3": BOTH, "D1": BOTH}
PAGES = {"P1a": "/#library", "P1b": "/#system", "P2": "/#library", "C1": "/#links", "C2": "/#links",
         "C3": "/playlist/Caf%C3%A9%20%C3%89lectrique", "D1": "/#library"}
READY = {"library": "#file-list .lib-row", "system": "#sys-facts dt:nth-of-type(3)", "links": "#link-list .link-row"}
SIZES = {"desk": {"viewport": {"width": 1280, "height": 860}},
         "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True, "has_touch": True}}

KIT.mkdir(exist_ok=True)
with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
    browser = p.chromium.launch(channel="msedge")
    first = browser.new_page()
    first.goto(BASE + "/#links")
    first.wait_for_selector(READY["links"])
    brands = first.evaluate("PROVIDER_BRANDS")          # the playlist page has no logos of its own
    for q, views in VIEWS.items():
        if sys.argv[1:] and q not in sys.argv[1:]:
            continue
        for view, dev in views:
            for key in "ab":
                # The page's own rules refuse a script from outside: this one is ours, for the picture
                context = browser.new_context(color_scheme="dark", bypass_csp=True, reduced_motion="reduce", **SIZES[dev])
                page = context.new_page()
                wrong: list[str] = []
                page.on("pageerror", lambda e, wrong=wrong: wrong.append(str(e)))
                where = PAGES.get(q + key) or PAGES[q]
                page.goto(BASE + where)
                page.wait_for_selector(READY.get(where.split("#")[-1], ".song"))
                if "system" in where:       # no path of the computer this runs on: the repo is public
                    page.wait_for_function("document.getElementById('place-library').value")
                    page.evaluate("""() => { $('place-library').value = 'D:\\\\Music\\\\Multi-MP3';
                        $('place-links').value = 'D:\\\\Music\\\\links.txt'; $('places-why').hidden = true; }""")
                page.evaluate("b => { window.BRANDS = b; }", brands)
                for folder in (LAST, HERE):
                    page.add_style_tag(path=str(folder / "mock.css"))
                    if folder is HERE or "library" in where:
                        page.add_script_tag(path=str(folder / "mock.js"))
                page.evaluate("([q, o, s]) => draw(q, o, s)", [q, key, view.split("-")[0]])
                page.wait_for_timeout(400)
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
