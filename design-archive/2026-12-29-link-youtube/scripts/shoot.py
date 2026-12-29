"""Photographs every picture of the pick page from the real app on the demo library (port 8082), with the
option drawn in by mock.js. From the repo:
  uv run --extra web --extra browser python -X utf8 design-archive/2026-12-29-link-youtube/scripts/shoot.py
"""
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
KIT = HERE.parent / "kit"
LIVE = HERE.parents[2] / ".claude/skills/mmp-visual-redesign/demo/live.js"
BASE = "http://127.0.0.1:8082"
VIEWS = {"Q1": [("off-phone", "phone", "dark"), ("ask-phone", "phone", "dark"), ("wait-phone", "phone", "dark"),
                ("linked-phone", "phone", "dark"), ("broken-phone", "phone", "dark"), ("off-desk", "desk", "dark"),
                ("wait-desk", "desk", "dark"), ("off-light", "phone", "light")],
         "Q2": [("run-phone", "phone", "dark"), ("end-phone", "phone", "dark"), ("end-desk", "desk", "dark")],
         "Q3": [("linked-phone", "phone", "dark"), ("linked-desk", "desk", "dark")]}
SIZES = {"desk": {"viewport": {"width": 1280, "height": 800}},
         "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True,
                   "has_touch": True}}
STATUS = {"running": True, "current_job_id": "demo-live", "current_status": "running", "queue": [], "spotdl": True,
          "deno": True, "providers": ["spotify", "youtube", "soundcloud"], "speeds": ["careful", "balanced", "fast"],
          "default_speed": "balanced", "output_dir": "downloads", "notify_configured": False}


def answer(body):
    return lambda route: route.fulfill(json=body)


KIT.mkdir(exist_ok=True)
with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
    browser = p.chromium.launch(channel="msedge")
    for q, views in VIEWS.items():
        for view, dev, theme in views:
            for key in ("b",) if view.startswith("ask") else ("today", "a", "b"):
                # The page's own rules refuse a script from outside: this one is ours, for the picture
                context = browser.new_context(color_scheme=theme, bypass_csp=True, reduced_motion="reduce", **SIZES[dev])
                page = context.new_page()
                wrong: list[str] = []
                page.on("pageerror", lambda e, wrong=wrong: wrong.append(str(e)))
                state = view.split("-")[0]
                if q == "Q2":
                    now = dict(STATUS)
                    page.route("**/api/status", answer(now))
                    page.route("**/api/jobs/demo-live/events**", lambda r: r.fulfill(status=204, body=""))
                    page.goto(BASE + "/#live")
                    page.wait_for_function("attachedJobId === 'demo-live'")
                    page.add_script_tag(path=str(LIVE))
                else:
                    page.goto(BASE + "/#system")
                    page.wait_for_function("document.querySelectorAll('#sys-facts dt').length > 2")
                    page.wait_for_function("document.getElementById('place-library').value")
                    # No path of the computer this runs on: the repo is public
                    page.evaluate("""() => { $('place-library').value = 'D:\\\\Music\\\\Multi-MP3';
                        $('place-links').value = 'D:\\\\Music\\\\links.txt'; $('places-why').hidden = true; }""")
                page.add_style_tag(path=str(HERE / "mock.css"))
                page.add_script_tag(path=str(HERE / "mock.js"))
                if q == "Q2":
                    if state == "end":      # so the next poll doesn't say "Downloading" again
                        now.update(running=False, current_job_id=None, current_status=None)
                    page.evaluate("o => run(o)", state == "end")
                    page.wait_for_timeout(300)
                page.evaluate("([q, o, s]) => mock(q, o, s)", [q, key, state])
                if q != "Q2":               # the block, with the one above it still in sight
                    page.evaluate("d => scrollTo(0, document.getElementById('places').closest('.sys-block')"
                                  ".getBoundingClientRect().bottom + scrollY - d)", 330)
                page.wait_for_timeout(300)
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
