"""Photographs every picture of the pick page from the real app on the demo library (port 8082), with the
option drawn in by mock.js. From the repo:
  uv run --extra web --extra browser python -X utf8 design-archive/2026-12-28-failed-songs/scripts/shoot.py
"""
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
KIT = HERE.parent / "kit"
LIVE = HERE.parents[2] / ".claude/skills/mmp-visual-redesign/demo/live.js"
BASE = "http://127.0.0.1:8082"
VIEWS = {"Q1": [("open-phone", "phone", "dark"), ("open-desk", "desk", "dark"), ("busy-phone", "phone", "dark"),
                ("after-phone", "phone", "dark"), ("none-phone", "phone", "dark"), ("open-light", "phone", "light")],
         "Q2": [("x-phone", "phone", "dark"), ("on-phone", "phone", "dark"), ("x-desk", "desk", "dark")],
         "Q3": [("x-phone", "phone", "dark"), ("x-desk", "desk", "dark")]}
SIZES = {"desk": {"viewport": {"width": 1280, "height": 960}},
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
        over = q != "Q3"
        for view, dev, theme in views:
            for key in ("b",) if view.startswith("on") else ("today", "a", "b"):
                # The page's own rules refuse a script from outside: this one is ours, for the picture
                context = browser.new_context(color_scheme=theme, bypass_csp=True, reduced_motion="reduce", **SIZES[dev])
                page = context.new_page()
                wrong: list[str] = []
                page.on("pageerror", lambda e, wrong=wrong: wrong.append(str(e)))
                now = dict(STATUS)
                page.route("**/api/status", answer(now))
                page.route("**/api/jobs/demo-live/events**", lambda r: r.fulfill(status=204, body=""))
                page.goto(BASE + "/#live")
                page.wait_for_function("attachedJobId === 'demo-live'")
                page.add_style_tag(path=str(HERE / "mock.css"))
                page.add_script_tag(path=str(LIVE))
                page.add_script_tag(path=str(HERE / "mock.js"))
                if over:            # so the next poll doesn't say "Downloading" again
                    now.update(running=False, current_job_id=None, current_status=None)
                page.evaluate("([o, c]) => mockRun(o, c)", [over, key != "today" and view.startswith("after")])
                page.wait_for_timeout(300)
                page.evaluate("([q, o, s]) => mock(q, o, s)", [q, key, view.split("-")[0]])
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
