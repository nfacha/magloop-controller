#!/usr/bin/env python3
"""Render UI screenshots of a freshly started (mock) controller with Playwright.

    python scripts/screenshot.py http://127.0.0.1:8080 docs/ [--chrome /usr/bin/google-chrome]

Start the server just before running this: the first shots show the "not zeroed"
state every service start begins in; then it presses Set zero, adds presets and
takes docs/ui-zeroed.png.
"""
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
out = Path(sys.argv[2] if len(sys.argv) > 2 else "docs")
chrome = sys.argv[sys.argv.index("--chrome") + 1] if "--chrome" in sys.argv else None
out.mkdir(parents=True, exist_ok=True)

c = httpx.Client(base_url=base, timeout=10)


def idle():
    while c.get("/api/status").json()["busy"]:
        time.sleep(0.1)


if c.get("/api/status").json()["zeroed"]:
    sys.exit("restart the server first: screenshots start from the fresh, not-zeroed state")
c.patch("/api/settings", json={"limits_enabled": True, "min_steps": 0, "max_steps": 16384, "backlash": 6})
c.post("/api/goto", json={"position": 1530})
idle()


def shoot(page, name):
    c.post("/api/jog", json={"steps": 900})
    time.sleep(0.9)  # capture mid-move: target marker + "Moving" state
    page.wait_for_timeout(200)
    page.screenshot(path=str(out / name), full_page=True)
    c.post("/api/stop")
    idle()


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=chrome) if chrome else pw.chromium.launch()
    desk = {"viewport": {"width": 1280, "height": 900}, "device_scale_factor": 1}
    mob = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2}

    page = browser.new_page(**desk)
    page.goto(base + "/")
    page.wait_for_selector("#pill-conn.ok")
    page.click("#settings-details summary")
    shoot(page, "ui.png")                      # not zeroed: banner, limits inactive
    page.close()

    page = browser.new_page(**mob)
    page.goto(base + "/")
    page.wait_for_selector("#pill-conn.ok")
    shoot(page, "ui-mobile.png")
    page.close()

    # zero, record a few band presets, show the normal state
    c.post("/api/goto", json={"position": 0})
    idle()
    c.post("/api/zero", json={"position": 0})
    for name, pos in [("80m SSB", 1210), ("40m FT8", 5320), ("30m CW", 7745), ("20m FT8", 9870)]:
        c.post("/api/presets", json={"name": name, "position": pos})
    c.post("/api/goto", json={"position": 5320})
    idle()
    page = browser.new_page(**desk)
    page.goto(base + "/")
    page.wait_for_selector("#pill-conn.ok")
    shoot(page, "ui-zeroed.png")
    page.close()
    browser.close()
print("saved", out / "ui.png", out / "ui-mobile.png", out / "ui-zeroed.png")
