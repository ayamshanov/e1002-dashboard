"""Regenerates the README screenshots: python tools/make_screenshots.py http://localhost:8000 ../docs/screenshots
Needs a running server with DEV=1 (for demo sensor data) and internet (weather and transit are live, as on the device).
Demo device "demo": 3 weeks of plausible samples and a slow battery discharge; no personal data.
The evening photo frame (one picture per mode) is rendered in this process from the repository examples only, in a temporary
data directory: the server's own collections and photos are never read."""
import asyncio
import datetime as dt
import math
import os
import random
import shutil
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
OUT = sys.argv[2] if len(sys.argv) > 2 else "../docs/screenshots"
PAGES = ["main", "bus", "forecast", "sensors", "trends", "calendar", "night"]


def seed_demo():
    rnd = random.Random(42)
    now = int(time.time()) // 900 * 900
    n = 21 * 96
    samples = []
    for k in range(n):
        ts = now - (n - 1 - k) * 900
        hr = ((ts + 7200) % 86400) / 3600
        day = (ts // 86400) % 7
        t = 21.2 + 1.4 * math.sin((hr - 9) / 24 * 2 * math.pi) + 0.35 * math.sin(day) + rnd.uniform(-.15, .15)
        h = 46 - 5.5 * math.sin((hr - 9) / 24 * 2 * math.pi) + 2 * math.cos(day) + rnd.uniform(-.8, .8)
        v = 4.18 - 0.13 * k / n + rnd.uniform(-.004, .004)                 # ≈0.6 % charge per day
        samples.append({"ts": ts, "t": round(t, 2), "h": round(h, 1), "v": round(v, 3)})
    for i in range(0, n, 800):
        r = httpx.post(f"{BASE}/api/telemetry", json={"device": "demo", "samples": samples[i:i + 800],
                                                        "battery_v": samples[-1]["v"]}, timeout=60)
        r.raise_for_status()


def photo_frames():
    """One screenshot per photo-frame mode. The "family photo" is one of the CC0 nature examples with a made-up EXIF date."""
    tmp = tempfile.mkdtemp(prefix="e1002-shots-")
    os.environ.update(DATA_DIR=tmp, NO_WARMUP="1")
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from PIL import Image

    from app import main as app_main
    from app import photoframe
    from app.i18n import T
    from app.render import indices_png, renderer

    day, level = dt.date.today(), "easiest"
    names = {"painting": "painting", "nature": "nature", "space": "space", "chess": "chess",
             "bulgarian": "bulgarian", "history": "history", "photos": "family"}

    async def run():
        await renderer.start()
        try:
            for mode, name in names.items():
                photoframe.mode_order = lambda _day, m=mode: [m]             # this evening shows exactly this mode
                if mode == "photos":
                    nature = next((photoframe.CACHE / "nature").glob("*.img"))
                    exif = Image.Exif()
                    exif[306] = day.replace(year=day.year - 7).strftime("%Y:%m:%d 10:00:00")
                    photoframe.PHOTOS.mkdir(parents=True, exist_ok=True)
                    Image.open(nature).convert("RGB").save(photoframe.PHOTOS / "IMG_0001.jpg", exif=exif)
                photoframe.prefetch(day, level)
                img = await photoframe.render(day, T("en"), level, app_main.templates, renderer)
                with open(f"{OUT}/photo-{name}.png", "wb") as f:
                    f.write(indices_png(img, True))
        finally:
            await renderer.stop()

    try:
        asyncio.run(run())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    seed_demo()
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        # device screens as on the panel (muted Spectra 6 colours)
        for name in PAGES:
            r = httpx.get(f"{BASE}/screen.png", params={"page": name, "device": "demo", "preview": 1, "lang": "en"}, timeout=60)
            open(f"{OUT}/screen-{name}.png", "wb").write(r.content)
        for lang, extra in (("ru", {}), ("en", {"tu": "f", "wu": "kn", "pu": "inhg"})):
            r = httpx.get(f"{BASE}/screen.png", params={"page": "main", "device": "demo", "preview": 1, "lang": lang, **extra}, timeout=60)
            open(f"{OUT}/screen-main-{lang}{'-imperial' if extra else ''}.png", "wb").write(r.content)
        open(f"{OUT}/og.png", "wb").write(httpx.get(f"{BASE}/og.png", timeout=60).content)
        # emulator: view, settings, firmware
        page.goto(f"{BASE}/?device=demo", wait_until="networkidle")
        page.evaluate("localStorage.clear()")
        page.reload(wait_until="networkidle"); page.wait_for_timeout(1500)
        page.screenshot(path=f"{OUT}/emulator-view.png")
        page.click('.menu button[data-tab="settings"]'); page.wait_for_timeout(400)
        page.screenshot(path=f"{OUT}/emulator-settings.png")
        page.click('.menu button[data-tab="firmware"]'); page.wait_for_timeout(800)
        page.screenshot(path=f"{OUT}/emulator-firmware.png")
        b.close()
    photo_frames()
    print("done:", OUT)


if __name__ == "__main__":
    main()
