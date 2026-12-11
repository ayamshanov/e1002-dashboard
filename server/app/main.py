import asyncio
import base64
import calendar
import datetime as dt
import json
import logging
import math
import os
import random
import secrets
import threading
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import db, firmware, holidays, i18n, photoframe, render, settings, skyview, weather
from .battery import estimate, pct_from_voltage
from .chart import climate_svg, hourly_means, meteogram, month_svg
from .config import (API_TOKEN, BUTTONS, DEFAULT_DEVICE, DEV, PAGES, PUBLIC_URL, SAMPLE_INTERVAL_S, UPLOAD_EVERY_S)
from .i18n import T, U
from .render import indices_png, pack_native_rle, renderer, to_native_rle, to_palette
from .transit import transit

logging.basicConfig(level=logging.INFO)
BASE = Path(__file__).parent
templates = Jinja2Templates(directory=BASE / "templates")


def _warm_once():
    """Refreshes what would otherwise have to be fetched during a device request (which has a timeout).
    Each function decides itself whether it is time to go to the network: schedule once a day (304 if unchanged),
    forecast hourly, air quality every 3 hours; after an error the external service is left alone for 10 minutes."""
    for name, fn in (("gtfs-refresh", transit.refresh_zip), ("gtfs", transit.ensure_static),
                     ("weather", lambda: weather.forecast(max_age=weather.FORECAST_TTL)),
                     ("air", lambda: weather.air(max_age=weather.AIR_TTL))):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            logging.warning("warm-up %s failed: %s", name, e)
    try:
        today = dt.datetime.now(settings.tz()).date()
        for is_public in (False, True):                     # own collection, and the examples for site visitors
            with photoframe.public(is_public):
                for day in (today, today + dt.timedelta(days=1)):
                    photoframe.prefetch(day, settings.get()["chess_level"])
    except Exception as e:  # noqa: BLE001
        logging.warning("warm-up photo failed: %s", e)


PREPARE_LEAD_S = 75        # prepare the response this many seconds before a scheduled wake
REUSE_WINDOW_S = 90        # a prepared response is reused if its moment is at most this far from the requested one
_frames: dict = {}         # device -> {"n", "sig", "body", "sizes"}
_frames_lock = asyncio.Lock()


def _frames_signature(device: str):
    """Everything except time that changes the frames: fresh samples and battery from the device, settings."""
    d = db.device(device) or {}
    lat = db.latest(device)
    return (lat[0] if lat else None, round(d.get("battery_pct") or 0), d.get("fw"), (firmware.meta() or {}).get("sha"), repr(sorted(settings.get().items())))


async def _render_frames(device: str, n: dt.datetime, anon: bool):
    parts = []
    for p in PAGES:
        html = await run_in_threadpool(render_html, p, n, device, None, anon)
        raw = await renderer.png(html)
        parts.append(await run_in_threadpool(to_native_rle, raw, False))
    body = b"E6FR" + bytes([len(parts)]) + b"".join(len(d).to_bytes(4, "little") + d for d in parts)
    return body, ",".join(str(len(d)) for d in parts), home_page(n)


async def build_frames(device: str, n: dt.datetime, anon: bool = False):
    """The /frames.bin response for moment n. A prepared one is reused if nothing changed.
    Anonymous frames are built separately (anon_frames): they don't wait for _frames_lock and never delay the device."""
    if anon:
        return await anon_frames(n)
    async with _frames_lock:
        sig = _frames_signature(device)
        e = _frames.get(device)
        if e and e["sig"] == sig and abs((e["n"] - n).total_seconds()) <= REUSE_WINDOW_S:
            return e["body"], e["sizes"], e["home"]
        async with renderer.urgent_batch():
            body, sizes, home = await _render_frames(device, n, False)
        _frames[device] = {"n": n, "sig": sig, "body": body, "sizes": sizes, "home": home}
        return body, sizes, home


async def anon_frames(n: dt.datetime):
    """frames.bin without a token: n is already rounded (anon_now), cached by (settings, n); rendered in the shared anonymous queue."""
    key = (repr(sorted(settings.base().items())), n)
    hit = _anon_cache.get(("frames", key))
    if hit is None:
        async with anon_slot():
            hit = _anon_cache.get(("frames", key))             # another request may have built it while we waited
            if hit is None:
                hit = await _render_frames(DEFAULT_DEVICE, n, True)
                _anon_cache.put(("frames", key), hit)
    return hit


def home_page(n: dt.datetime) -> int:
    """Which tab to show after a scheduled refresh: Home by day, Night in the dark."""
    return PAGES.index("night") if weather.is_dark(n) else 0


def next_scheduled(now: dt.datetime) -> dt.datetime | None:
    for day in (0, 1):
        for h, mi, sec in wake_list():
            t = (now + dt.timedelta(days=day)).replace(hour=h, minute=mi, second=sec, microsecond=0)
            if t > now:
                return t
    return None


async def _prepare_due(prepared: set):
    now = dt.datetime.now(settings.tz())
    t = next_scheduled(now)
    if t and (t - now).total_seconds() <= PREPARE_LEAD_S and t not in prepared:
        prepared.add(t)
        if len(prepared) > 20:
            prepared.clear(); prepared.add(t)
        try:
            await build_frames(DEFAULT_DEVICE, t)
            if photo_seconds(t):
                await photo_image(t.date())
            logging.info("prepared frames for %s", t.isoformat())
        except Exception as e:  # noqa: BLE001
            logging.warning("prepare failed: %s", e)


async def _warmer():
    prepared: set = set()
    tick = 0
    while True:
        if tick % 12 == 0:                      # every ~4 minutes; the network is touched only when something expired
            await run_in_threadpool(_warm_once)
        await _prepare_due(prepared)
        tick += 1
        await asyncio.sleep(20)


@asynccontextmanager
async def lifespan(app):
    if not API_TOKEN and not DEV:
        logging.warning("!" * 72)
        logging.warning("API_TOKEN is not set: nobody is the owner — telemetry is rejected, home data is hidden, "
                        "settings and firmware are read-only. Set API_TOKEN (or DEV=1 for a local install).")
        logging.warning("!" * 72)
    await renderer.start()
    settings.invalidate()
    task = asyncio.create_task(_warmer()) if not os.getenv("NO_WARMUP") else None
    yield
    if task:
        task.cancel()
    await renderer.stop()


app = FastAPI(title="E1002 helper", lifespan=lifespan)


# ---------- security headers ----------
# The owner's token is kept in localStorage (handy for the installed app), so the key is never letting a foreign script
# run: a nonce CSP for the "/" shell, no scripts at all for /page/* (screen HTML in an iframe), and neither scripts nor
# framing for everything else. HSTS is set by the proxy (TLS terminates there).
CSP_SHELL = ("default-src 'self'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
             "font-src 'self' data:; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
             "form-action 'self'; object-src 'none'; manifest-src 'self'; worker-src 'self'")
CSP_PAGE = ("default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; frame-ancestors 'self'; "
            "base-uri 'none'; form-action 'none'")
CSP_OTHER = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
CSP_WORKER = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"    # sw.js fetches from the network itself
PERMISSIONS = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=()"
_NO_CSP = ("/docs", "/redoc", "/openapi.json")       # Swagger loads its scripts from a CDN, leave it alone


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    h, path = resp.headers, request.url.path
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", PERMISSIONS)
    framable = path.startswith("/page/")
    h.setdefault("X-Frame-Options", "SAMEORIGIN" if framable else "DENY")
    if not path.startswith(_NO_CSP):                 # "/" sets its own nonce policy
        h.setdefault("Content-Security-Policy", CSP_PAGE if framable else CSP_WORKER if path == "/sw.js" else CSP_OTHER)
    return resp


# ---------- protection from anonymous load ----------
# The site is open to everyone and every anonymous picture costs Chromium time. So that a flood of requests (ours or
# anyone's) never leaves the device without frames (it has a 25 s timeout): at most ANON_RENDERS anonymous renders run
# at once, with their own lock and low browser priority (render.low_priority), time is rounded, results are cached and
# each address has a per-minute limit. The device and the owner (X-Token) are not subject to these limits.
ANON_RENDERS = 2
ANON_WAIT_S = 20                 # no longer wait in the queue: 503, the visitor's browser retries
ANON_NOW_STEP_S = 600            # an explicit ?now= is rounded down to 10 minutes…
ANON_NOW_RANGE = dt.timedelta(days=2)    # …and clamped to ±2 days from the real time
ANON_CACHE_TTL_S = 120
ANON_RENDERS_PER_MIN = 60        # per address: plenty for a person flipping through tabs
_anon_sem = asyncio.Semaphore(ANON_RENDERS)


class RateLimit:
    """Sliding window: at most per_window events per window seconds per key. The key table is capped at max_keys
    (the oldest are evicted), so a flood of requests from many addresses can't eat the memory."""

    def __init__(self, per_window: int, window: float = 60, max_keys: int = 4096):
        self.per, self.window, self.max_keys = per_window, window, max_keys
        self.hits: OrderedDict = OrderedDict()
        self.lock = threading.Lock()          # sync handlers run in the thread pool

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            q = self.hits.get(key)
            if q is None:
                q = self.hits[key] = deque()
                while len(self.hits) > self.max_keys:
                    self.hits.popitem(last=False)
            self.hits.move_to_end(key)
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.per:
                return False
            q.append(now)
            return True

    def clear(self):
        with self.lock:
            self.hits.clear()


class TTLCache:
    """Small size-limited (LRU) cache with an entry lifetime."""

    def __init__(self, size: int = 64, ttl: float = ANON_CACHE_TTL_S):
        self.size, self.ttl, self.items = size, ttl, OrderedDict()

    def get(self, key):
        hit = self.items.get(key)
        if hit is None or time.monotonic() - hit[0] > self.ttl:
            self.items.pop(key, None)
            return None
        self.items.move_to_end(key)
        return hit[1]

    def put(self, key, value):
        self.items[key] = (time.monotonic(), value)
        self.items.move_to_end(key)
        while len(self.items) > self.size:
            self.items.popitem(last=False)

    def clear(self):
        self.items.clear()


_render_limit = RateLimit(ANON_RENDERS_PER_MIN)
_anon_cache = TTLCache()


def client_ip(request: Request) -> str:
    """Client address. Behind a reverse proxy it is the real address when uvicorn runs with --proxy-headers."""
    return request.client.host if request.client else "unknown"


def limit_anon(request: Request):
    if not _render_limit.allow(client_ip(request)):
        raise HTTPException(429, "too many requests, try again in a minute", headers={"Retry-After": "60"})


@asynccontextmanager
async def anon_slot():
    """A slot in the anonymous Chromium queue: at most ANON_RENDERS at once, at low browser priority."""
    try:
        async with asyncio.timeout(ANON_WAIT_S):
            await _anon_sem.acquire()
    except TimeoutError:
        raise HTTPException(503, "busy, try again", headers={"Retry-After": "5"}) from None
    token = render.low_priority.set(True)
    try:
        yield
    finally:
        render.low_priority.reset(token)
        _anon_sem.release()


def anon_now(s: str | None) -> dt.datetime:
    """Moment for an anonymous picture: an explicit ?now= is clamped to ±2 days and rounded down to 10 minutes (otherwise
    every new now is a fresh render past the cache); without now, the current time to the minute (the screen clock is right)."""
    real = dt.datetime.now(settings.tz())
    n, step = real, 60
    if s:
        n = min(max(parse_now(s), real - ANON_NOW_RANGE), real + ANON_NOW_RANGE)
        step = ANON_NOW_STEP_S
    ts = int(n.timestamp())
    return dt.datetime.fromtimestamp(ts - ts % step, n.tzinfo)


def _visitor_key(q: dict | None) -> str:
    """Everything in the query that affects an anonymous picture, normalised (junk parameters
    such as _=<time> from the emulator don't defeat the cache)."""
    return repr(sorted(settings.visitor_override(q).items()))


# ---------- helpers ----------
def parse_now(s: str | None) -> dt.datetime:
    tz = settings.tz()
    if s:
        try:
            d = dt.datetime.fromisoformat(s)
            return d if d.tzinfo else d.replace(tzinfo=tz)
        except ValueError:
            pass
    return dt.datetime.now(tz)


def wake_list() -> list:
    """Wake schedule + the photo frame start time (if enabled and not already a wake time)."""
    cfg = settings.get()
    times = list(cfg["wake_times"])
    start = tuple(cfg["photo_start"])
    if cfg["photo_frame"] == "on" and not any((h, mi) == start for h, mi, _ in times):
        times.append((*start, 0))
    alarm = cfg.get("alarm")
    if alarm and not any((h, mi) == tuple(alarm) for h, mi, _ in times):
        times.append((*alarm, 0))
    return sorted(times)


ALARM_WINDOW_S = 120     # a scheduled wake this close to the alarm time plays the melody


def alarm_due(now: dt.datetime, wake: str | None) -> bool:
    """True when this is the scheduled wake for the daily alarm (button presses never ring it)."""
    alarm = settings.get().get("alarm")
    if not alarm or (wake or "").startswith("button"):
        return False
    at = now.replace(hour=alarm[0], minute=alarm[1], second=0, microsecond=0)
    return abs((now - at).total_seconds()) <= ALARM_WINDOW_S


def photo_seconds(now: dt.datetime) -> int:
    """Seconds left in the evening photo frame window; 0 when it is not the time.

    The window opens at photo_start and lasts until the next scheduled refresh of the same evening (for example 22:00,
    when the Night tab takes over), or until midnight when no refresh is scheduled after the start."""
    cfg = settings.get()
    t = now + dt.timedelta(seconds=60)                      # the device may come slightly early
    start = tuple(cfg["photo_start"])
    if cfg["photo_frame"] != "on" or (t.hour, t.minute) < start:
        return 0
    end = t.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
    later = sorted((h, mi, sec) for h, mi, sec in cfg["wake_times"] if (h, mi) > start)
    if later:
        end = t.replace(hour=later[0][0], minute=later[0][1], second=later[0][2], microsecond=0)
    left = int((end - now).total_seconds())
    return left if t < end else 0


_photos: dict = {}


async def photo_image(day: dt.date, public: bool = False):
    """Photo frame picture for this day with the effective settings (language, puzzle level); cached for 10 minutes."""
    cfg = settings.get()
    key = (day, cfg["language"], cfg["chess_level"], public)
    hit = _photos.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    with photoframe.public(public):
        img = await photoframe.render(day, T(cfg["language"]), cfg["chess_level"], templates, renderer)
    if len(_photos) > 16:
        _photos.clear()
    _photos[key] = (time.time(), img)
    return img


def next_wake_seconds(now: dt.datetime) -> int:
    for day in (0, 1):
        for h, mi, sec in wake_list():
            t = (now + dt.timedelta(days=day)).replace(hour=h, minute=mi, second=sec, microsecond=0)
            if t > now + dt.timedelta(seconds=30):
                return int((t - now).total_seconds())
    return 3600


def month_grid(today: dt.date, T_: T, region: str) -> dict:
    y, m = today.year, today.month
    hol = holidays.all_holidays(today, region)
    weeks = []
    for week in calendar.Calendar(0).monthdatescalendar(y, m):
        weeks.append({"num": week[0].isocalendar()[1],
                      "days": [{"n": d.day if d.month == m else "", "today": d == today,
                                "weekend": d.weekday() >= 5,
                                "off": d.month == m and d in hol and hol[d]["off"] and d.weekday() < 5,
                                "hol": d.month == m and d in hol and not hol[d]["off"]} for d in week]})
    return {"title": T_.months[m - 1], "year": y, "weeks": weeks}


def effective(ovr: dict | None = None) -> dict:
    """Settings + optional overrides from the request (preview in the emulator without saving)."""
    c = dict(settings.get())
    o = ovr or {}
    if o.get("lang") in settings.LANGS:
        c["language"] = o["lang"]
    if o.get("tu") in settings.TEMP_UNITS:
        c["temp_unit"] = o["tu"]
    if o.get("wu") in settings.WIND_UNITS:
        c["wind_unit"] = o["wu"]
    if o.get("pu") in settings.PRESS_UNITS:
        c["pressure_unit"] = o["pu"]
    return c


def build_context(page: str, now: dt.datetime, device: str, ovr: dict | None = None, anon: bool = False) -> dict:
    """anon=True: the page for a site visitor: the public profile + their settings, no home data
    (sensors, battery, firmware show "no data"); the device's stop and city are not used."""
    if not anon:
        return _context(page, now, device, ovr, False)
    with settings.override(settings.visitor_override(ovr)):
        return _context(page, now.astimezone(settings.tz()), device, None, True)


def _context(page: str, now: dt.datetime, device: str, ovr: dict | None, anon: bool) -> dict:
    cfg = effective(ovr)
    T_ = T(cfg["language"])
    U_ = U(cfg["language"], cfg["temp_unit"], cfg["wind_unit"], cfg["pressure_unit"])
    ctx = {"now": now, "page": page, "T": T_, "U": U_, "lang": cfg["language"],
           "stop_name": "" if anon else (transit.stop_name or "").title(), "stop_code": cfg["stop"],
           "date_str": T_.date_long(now), "time_str": now.strftime("%H:%M"),
           "tabs": [{"name": p, "label": T_["tab_" + p], "active": p == page} for p in PAGES]}
    try:
        per = 3 if page == "main" else 7
        src = transit.for_request()
        arr = src.arrivals(now, hours=5, limit=200)
        lines = cfg["lines"] or (src.pinned[1] if src.pinned else [])
        ctx["lines"] = [{"line": ln, "items": [a for a in arr if a["line"] == ln][:per]} for ln in lines]
        ctx["bus_error"] = False
        ctx["stop_name"] = (src.stop_name or "").title()
    except Exception as e:  # noqa: BLE001
        logging.warning("transit failed: %s", e)
        ctx["lines"], ctx["bus_error"] = [{"line": ln, "items": []} for ln in cfg["lines"]], True
    ctx["sun"] = weather.sun_times(now.date())
    ctx["air"] = weather.air()
    w = weather.forecast()
    full_hourly = w.get("hourly") if w else None
    if w:
        ctx["meteo"] = meteogram(w["hourly"], now, U_)
        w = dict(w)
        w["hourly"] = [h for h in w["hourly"] if h["dt"] > now][0:12:2][:6]
        w["today"] = w["daily"][0] if w.get("daily") else None
    ctx["weather"] = w
    last = None if anon else db.latest(device)
    ctx["indoor"] = {"t": last[1], "h": last[2], "age_min": max(0, int((now.timestamp() - last[0]) / 60))} if last else None
    ctx["device"] = {} if anon else db.device(device) or {}
    ctx["fw_label"] = firmware.label(ctx["device"].get("fw"))
    if page == "sensors":
        rows = [] if anon else db.history(device, int(now.timestamp()) - 48 * 3600)
        span_h = (rows[-1][0] - rows[0][0]) / 3600 if len(rows) > 1 else 0
        ctx["chart"] = climate_svg(rows, now.timestamp(), U_, T_, 24 if span_h <= 26 else 48, h=308)
        ctx["bat"] = estimate([] if anon else db.battery_history(device, int(now.timestamp()) - 14 * 86400))
    if page == "trends":
        rows = [] if anon else db.history(device, int(now.timestamp()) - 30 * 86400)
        wk = hourly_means(rows, int(now.timestamp()) - 7 * 86400)
        ctx["week"] = climate_svg(wk, now.timestamp(), U_, T_, 168, w=764, h=150)
        ctx["month"] = month_svg(rows, now.timestamp(), U_, T_)
        week_rows = [r for r in rows if r[0] >= now.timestamp() - 7 * 86400]
        if week_rows:
            ts_ = [r[1] for r in week_rows]
            ctx["stats"] = {"tmin": min(ts_), "tmax": max(ts_), "tavg": sum(ts_) / len(ts_),
                            "havg": sum(r[2] for r in week_rows) / len(week_rows)}
    if page == "forecast" and ctx["weather"]:
        ctx["days"] = ctx["weather"]["daily"][:10]
        ctx["air_daily"] = (ctx["air"] or {}).get("daily", {})
    if page == "night":
        ctx["sky"] = skyview.build(now, cfg["lat"], cfg["lon"], T_, full_hourly)
    if page == "calendar":
        ctx["month"] = month_grid(now.date(), T_, cfg["holidays"])
        ctx["events"] = holidays.upcoming(now.date(), T_, cfg["holidays"])
    return ctx


def is_owner(token: str | None) -> bool:
    """Owner/device: knows API_TOKEN (constant-time comparison). No token configured -> no owners
    (home data for nobody), except in development mode DEV=1 where everyone is the owner for convenience."""
    if not API_TOKEN:
        return DEV
    return bool(token) and secrets.compare_digest(token.encode(), API_TOKEN.encode())


def require_owner(token: str | None):
    if not is_owner(token):
        raise HTTPException(401, "bad token")


def record_battery(device: str, v: float | None, now: dt.datetime):
    """The voltage comes with the frame request itself, so the screen shows the battery even before any telemetry upload."""
    if v and 2.5 < v < 4.5:
        pct = pct_from_voltage(v)
        db.add_battery(device, [(int(now.timestamp()), v, pct)])
        db.touch_device(device, battery_v=v, battery_pct=pct)


def render_html(page: str, now: dt.datetime, device: str, ovr: dict | None = None, anon: bool = False) -> str:
    if page not in PAGES:
        raise HTTPException(404, "unknown page")
    ctx = build_context(page, now, device, ovr, anon)
    return templates.get_template(f"{page}.html").render(**ctx)


# ---------- screen ----------
@app.get("/page/{name}", response_class=HTMLResponse)
async def page_html(request: Request, name: str, now: str | None = None, device: str = DEFAULT_DEVICE):
    """Screen HTML for the website; always anonymous."""
    limit_anon(request)
    return await run_in_threadpool(render_html, name, anon_now(now), device, dict(request.query_params), True)


@app.get("/screen.png")
async def screen_png(request: Request, page: str = "main", device: str = DEFAULT_DEVICE, now: str | None = None,
                     dither: int = 0, preview: int = 0, wake: str | None = None, emu: int = 0,
                     bv: float | None = None, x_token: str | None = Header(default=None)):
    """Screen picture. Anonymous for the website (emu=1) and for anyone without a token; with a token and no emu, the device's screen."""
    q = dict(request.query_params)
    anon = bool(emu) or not is_owner(x_token)
    if anon:
        limit_anon(request)
    n = anon_now(now) if anon else parse_now(now)
    if page == "photo":                                        # the evening photo frame is not a tab but a separate picture
        with settings.override(settings.visitor_override(q) if anon else None):
            if anon:
                async with anon_slot():
                    img = await photo_image(n.date(), True)
            else:
                img = await photo_image(n.date(), False)
        return Response(indices_png(img, bool(preview)), media_type="image/png", headers={"Cache-Control": "no-store"})
    headers = {"Cache-Control": "no-store", "X-Next-Wake": str(next_wake_seconds(n))}
    if anon:
        if page not in PAGES:
            raise HTTPException(404, "unknown page")
        key = ("screen", page, n, bool(dither), bool(preview), _visitor_key(q))
        png = _anon_cache.get(key)
        if png is None:
            async with anon_slot():
                png = _anon_cache.get(key)
                if png is None:
                    html = await run_in_threadpool(render_html, page, n, device, q, True)
                    png = await run_in_threadpool(to_palette, await renderer.png(html), bool(dither), bool(preview))
                    _anon_cache.put(key, png)
        return Response(png, media_type="image/png", headers=headers)
    record_battery(device, bv, n)
    html = await run_in_threadpool(render_html, page, n, device, {k: q.get(k) for k in ("lang", "tu", "wu", "pu")}, False)
    raw = await renderer.png(html)
    png = await run_in_threadpool(to_palette, raw, bool(dither), bool(preview))
    db.touch_device(device, last_page=page, last_wake=wake or "")
    return Response(png, media_type="image/png", headers=headers)


@app.get("/screen.bin")
async def screen_bin(request: Request, page: str = "main", device: str = DEFAULT_DEVICE, now: str | None = None,
                     dither: int = 0, wake: str | None = None, bv: float | None = None,
                     x_token: str | None = Header(default=None)):
    """A frame in the panel's native format (4 bits/pixel), RLE-compressed: ~10 KB instead of 192 KB."""
    anon = not is_owner(x_token)
    if anon:
        limit_anon(request)
        if page not in PAGES:
            raise HTTPException(404, "unknown page")
    n = anon_now(now) if anon else parse_now(now)
    if anon:
        key = ("bin", page, n, bool(dither), _visitor_key(None))
        data = _anon_cache.get(key)
        if data is None:
            async with anon_slot():
                data = _anon_cache.get(key)
                if data is None:
                    html = await run_in_threadpool(render_html, page, n, device, None, True)
                    data = await run_in_threadpool(to_native_rle, await renderer.png(html), bool(dither))
                    _anon_cache.put(key, data)
    else:
        record_battery(device, bv, n)
        html = await run_in_threadpool(render_html, page, n, device, None, False)
        raw = await renderer.png(html)
        data = await run_in_threadpool(to_native_rle, raw, bool(dither))
        db.touch_device(device, last_page=page, last_wake=wake or "")
    return Response(data, media_type="application/octet-stream", headers={
        "Cache-Control": "no-store", "X-Next-Wake": str(next_wake_seconds(n)),
        "X-Frame-Raw-Size": "192000"})


@app.get("/frames.bin")
async def frames_bin(request: Request, device: str = DEFAULT_DEVICE, now: str | None = None, wake: str | None = None,
                     bv: float | None = None, fw: str | None = None, x_token: str | None = Header(default=None)):
    """All tabs in one request, for the device's cache.
    Format: "E6FR", u8 frame count, then for each frame: u32 LE length + RLE data.
    Home data only with X-Token; without it the frames are anonymous and nothing is recorded.
    """
    anon = not is_owner(x_token)
    if anon:
        limit_anon(request)
    n = anon_now(now) if anon else parse_now(now)
    if not anon:
        record_battery(device, bv, n)
        extra = {"fw": fw, "fw_at": int(time.time())} if fw and len(fw) <= 16 else {}
        db.touch_device(device, last_wake=wake or "", **extra)    # before rendering, so the version shows on the frames
    body, sizes, home = await build_frames(DEFAULT_DEVICE if anon else device, n, anon)
    # X-Language: ASCII code of the language the frames are drawn in (the device's configured language; for anonymous
    # requests the public one). The firmware uses it to pick its own compiled-in messages (e.g. "no network").
    lang = (settings.visitor_override(None) if anon else settings.get())["language"]
    headers = {"Cache-Control": "no-store", "X-Next-Wake": str(next_wake_seconds(n)),
               "X-Frame-Sizes": sizes, "X-Home-Page": str(home), "X-Language": lang}
    if not anon and photo_seconds(n):
        headers["X-Photo"] = str(photo_seconds(n))          # the evening lasts this long: time for the device to fetch /photo.bin
    if not anon and alarm_due(n, wake):
        headers["X-Alarm"] = "1"                            # the device plays its alarm melody after drawing the screen
    fwm = firmware.meta()
    if fwm:                      # firmware is uploaded: the device compares the build-id with its own
        headers.update({"X-Firmware-Sha": fwm["sha"], "X-Firmware-Md5": fwm["md5"], "X-Firmware-Size": str(fwm["size"])})
    return Response(body, media_type="application/octet-stream", headers=headers)


@app.get("/photo.bin")
async def photo_bin(request: Request, now: str | None = None, x_token: str | None = Header(default=None)):
    """Today's photo frame in the panel's native format (RLE). Without a token, from the repository examples."""
    anon = not is_owner(x_token)
    if anon:
        limit_anon(request)
        with settings.override(settings.visitor_override(None)):
            async with anon_slot():
                img = await photo_image(anon_now(now).date(), True)
    else:
        img = await photo_image(parse_now(now).date(), False)
    data = await run_in_threadpool(pack_native_rle, img)
    return Response(data, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@app.put("/api/photo/today")
async def photo_today(body: dict, x_token: str | None = Header(default=None)):
    """Pick today's frame by hand: {"mode": "space", "id": "…"} (id is optional). The picture is downloaded right away."""
    _auth(x_token)
    day = dt.datetime.now(settings.tz()).date()
    try:
        item = await run_in_threadpool(photoframe.set_override, day, str(body.get("mode", "")), str(body.get("id") or ""))
    except ValueError as e:
        raise HTTPException(422, {"error": str(e)}) from e
    _photos.clear()
    return {"ok": True, "date": day.isoformat(), **item}


@app.delete("/api/photo/today")
def photo_today_reset(x_token: str | None = Header(default=None)):
    _auth(x_token)
    photoframe.OVERRIDE.unlink(missing_ok=True)
    _photos.clear()
    return {"ok": True}


# ---------- own photo frame collections ----------
@app.get("/api/content")
def content_list(x_token: str | None = Header(default=None)):
    _auth(x_token)
    d = photoframe.USER_CONTENT
    return {"files": [{"name": p.name, "size": p.stat().st_size} for p in sorted(d.glob("*.yaml"))],
            "themes": list(photoframe.THEMES)}


async def read_body(request: Request, limit: int) -> bytes:
    """Request body of at most limit bytes: a too-large body is refused by Content-Length before reading, and while
    streaming as soon as it crosses the limit (413), so a huge body never sits in memory whole."""
    cl = request.headers.get("content-length", "")
    if cl.isdigit() and int(cl) > limit:
        raise HTTPException(413, f"body is larger than {limit} bytes")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, f"body is larger than {limit} bytes")
    return bytes(buf)


@app.put("/api/content/{name}")
async def content_put(name: str, request: Request, x_token: str | None = Header(default=None)):
    _auth(x_token)
    body = await read_body(request, photoframe.MAX_CONTENT)
    err = photoframe.validate_content(name, body)
    if err:
        raise HTTPException(422, {"error": err})
    photoframe._store(photoframe.USER_CONTENT / name, body)
    _photos.clear()
    return {"ok": True, "name": name}


@app.delete("/api/content/{name}")
def content_delete(name: str, x_token: str | None = Header(default=None)):
    _auth(x_token)
    if not photoframe.FILE_RE.fullmatch(name):
        raise HTTPException(404, "no such file")
    p = photoframe.USER_CONTENT / name
    existed = p.exists()
    p.unlink(missing_ok=True)
    _photos.clear()
    return {"deleted": existed}


# ---------- personal photos ----------
@app.get("/api/photos")
def photos_list(x_token: str | None = Header(default=None)):
    _auth(x_token)
    return {"photos": [{"name": p.name, "size": p.stat().st_size, "taken": str(photoframe.photo_taken(p) or "")} for p in photoframe.photos()]}


@app.put("/api/photos/{name}")
async def photos_put(name: str, request: Request, x_token: str | None = Header(default=None)):
    _auth(x_token)
    try:
        saved = await run_in_threadpool(photoframe.store_photo, name, await read_body(request, photoframe.MAX_PHOTO_BYTES))
    except ValueError as e:
        raise HTTPException(422, {"error": str(e)}) from e
    _photos.clear()
    return {"ok": True, "name": saved}


@app.delete("/api/photos/{name}")
def photos_delete(name: str, x_token: str | None = Header(default=None)):
    _auth(x_token)
    hit = next((p for p in photoframe.photos() if p.name == name), None)
    if hit:
        hit.unlink()
        _photos.clear()
    return {"deleted": bool(hit)}


# ---------- config for the device and the emulator ----------
@app.get("/api/config")
def config(now: str | None = None, x_token: str | None = Header(default=None)):
    n = parse_now(now)
    cfg = settings.get() if is_owner(x_token) else settings.visitor_override(None)
    return {"buttons": BUTTONS, "pages": PAGES, "language": cfg["language"],
            "wake_times": [f"{h:02d}:{mi:02d}:{s:02d}" for h, mi, s in cfg["wake_times"]],
            "next_wake_s": next_wake_seconds(n), "sample_interval_s": SAMPLE_INTERVAL_S,
            "upload_every_s": UPLOAD_EVERY_S, "server_time": int(time.time())}


# ---------- telemetry ----------
class Sample(BaseModel):
    ts: int
    t: float
    h: float
    v: float | None = None   # battery voltage at sample time, V


class Telemetry(BaseModel):
    device: str = DEFAULT_DEVICE
    samples: list[Sample] = []
    battery_v: float | None = None
    battery_pct: float | None = None
    wake_reason: str | None = None


@app.post("/api/telemetry")
def telemetry(body: Telemetry, x_token: str | None = Header(default=None)):
    """The device uploads its accumulated batch. ok:true + ack are returned only after the DB write.
    Until it gets ok:true the device keeps the samples and resends them (the write is idempotent)."""
    require_owner(x_token)
    now = int(time.time())
    good = [(s.ts, s.t, s.h) for s in body.samples
            if 1_700_000_000 < s.ts <= now + 600 and -40 <= s.t <= 85 and 0 <= s.h <= 100]
    db.add_samples(body.device, good)
    bat = [(s.ts, s.v, pct_from_voltage(s.v)) for s in body.samples if s.v and 2.5 < s.v < 4.5 and 1_700_000_000 < s.ts <= now + 600]
    if body.battery_v or body.battery_pct is not None:  # current value at upload time
        v = body.battery_v
        bat.append((now, v, body.battery_pct if body.battery_pct is not None else pct_from_voltage(v)))
    db.add_battery(body.device, bat)
    extra = {}
    if bat:
        _, v, pct = max(bat)
        extra = {k: x for k, x in (("battery_v", v), ("battery_pct", pct)) if x is not None}
    db.touch_device(body.device, **extra)
    return {"ok": True, "received": len(body.samples), "stored": len(good),
            "rejected": len(body.samples) - len(good),
            "ack": max((s.ts for s in body.samples), default=0), "server_time": now}


@app.get("/api/history")
def history(device: str = DEFAULT_DEVICE, hours: int = Query(48, le=24 * 30), x_token: str | None = Header(default=None)):
    require_owner(x_token)
    rows = db.history(device, int(time.time()) - hours * 3600)
    return {"device": device, "samples": [{"ts": r[0], "t": r[1], "h": r[2]} for r in rows]}


@app.get("/api/battery")
def battery(device: str = DEFAULT_DEVICE, days: int = Query(14, le=365), x_token: str | None = Header(default=None)):
    require_owner(x_token)
    rows = db.battery_history(device, int(time.time()) - days * 86400)
    return {"device": device, "estimate": estimate(rows),
            "samples": [{"ts": r[0], "v": r[1], "pct": r[2]} for r in rows]}


@app.get("/api/state")
def state(device: str = DEFAULT_DEVICE, x_token: str | None = Header(default=None)):
    require_owner(x_token)
    return {"device": db.device(device), "latest": db.latest(device)}


@app.post("/api/dev/seed")
def seed(device: str = "demo", hours: int = 48):
    """DEV=1 only: fills the DB with plausible samples to check the charts."""
    if not DEV:
        raise HTTPException(404)
    now = int(time.time())
    rows = []
    for ts in range(now - hours * 3600, now, SAMPLE_INTERVAL_S):
        phase = (ts % 86400) / 86400 * 2 * math.pi
        rows.append((ts, round(21 + 1.8 * math.sin(phase - 2) + random.uniform(-.2, .2), 2),
                     round(46 + 6 * math.sin(phase + 1) + random.uniform(-.8, .8), 1)))
    db.add_samples(device, [r[:3] for r in rows])
    db.add_battery(device, [(r[0], round(4.15 - 0.5 * (r[0] - rows[0][0]) / (hours * 3600) * 0.4, 3), None) for r in rows[::4]])
    return {"seeded": len(rows)}


@app.post("/api/admin/purge")
def purge(device: str, before_ts: int | None = None, future: int = 0, x_token: str | None = Header(default=None)):
    """Deletes a device's samples/battery up to a timestamp (all by default). Needs X-Token."""
    if not API_TOKEN or not is_owner(x_token):              # deleting needs a real token, even with DEV=1
        raise HTTPException(401, "bad token")
    if future:                                   # only timestamps in the future (device clock was wrong)
        a, b = db.purge_future(device, int(time.time()))
        return {"deleted_samples": a, "deleted_battery": b}
    a, b = db.purge(device, before_ts or int(time.time()) + 86400)
    return {"deleted_samples": a, "deleted_battery": b}


_og: dict = {}


_OG_KEYS = ("page", "device", "lang", "tu", "wu", "pu")


def _og_query(params) -> str:
    """Page parameters that choose which screen opens; the preview image gets the same ones."""
    import re
    from urllib.parse import urlencode
    q = {k: params[k] for k in _OG_KEYS if params.get(k) and re.fullmatch(r"[\w.-]{1,32}", params[k])}
    return ("?" + urlencode(q)) if q else ""


@app.get("/og.png")
async def og_image(request: Request, page: str = "main", device: str = DEFAULT_DEVICE, lang: str | None = None,
                   tu: str | None = None, wu: str | None = None, pu: str | None = None):
    """1200×630 preview for Telegram/X/Slack: a device mock-up with the very screen the page opens with
    (tab page, device device, language/units from the link, otherwise from the settings)."""
    import base64
    import re
    if page not in PAGES or not re.fullmatch(r"[\w.-]{1,32}", device):
        raise HTTPException(404)
    ovr = {k: v for k, v in (("lang", lang), ("tu", tu), ("wu", wu), ("pu", pu)) if v}
    public = settings.visitor_override(ovr)                       # link previews show anonymous data only
    key = (page, repr(sorted(public.items())))                  # normalised: junk in lang/tu/… doesn't defeat the cache
    headers = {"Cache-Control": "public, max-age=300"}
    hit = _og.get(key)
    if hit and time.time() - hit[0] < 300:
        return Response(hit[1], media_type="image/png", headers=headers)
    limit_anon(request)
    async with anon_slot():
        hit = _og.get(key)
        if hit and time.time() - hit[0] < 300:
            return Response(hit[1], media_type="image/png", headers=headers)
        n = dt.datetime.now(public["tz"])
        html = await run_in_threadpool(render_html, page, n, device, ovr, True)
        shot = await run_in_threadpool(to_palette, await renderer.png(html), False, True)
        txt = T(public["language"]).get("og")
        card = templates.get_template("og.html").render(
            screen="data:image/png;base64," + base64.b64encode(shot).decode(), host=PUBLIC_URL.split("//")[-1], t=txt, lang=public["language"])
        png = await renderer.png(card, 1200, 630)
    if len(_og) > 32:
        _og.clear()
    _og[key] = (time.time(), png)
    return Response(png, media_type="image/png", headers=headers)


# ---------- settings (read: everyone; write/validate: with the token) ----------
def _auth(x_token: str | None):
    if not API_TOKEN and not DEV:
        raise HTTPException(403, "settings are read-only: set API_TOKEN to enable editing")
    if not is_owner(x_token):
        raise HTTPException(401, "bad token")


def _settings_view(owner: bool = True) -> dict:
    raw = settings.load_raw() if owner else settings.public_raw()
    cfg = settings.get() if owner else settings.visitor_override(None)
    st = None
    try:
        st = transit.inspect_stop(cfg["stop"])
    except Exception:  # noqa: BLE001
        pass
    return {
        "settings": {k: raw[k] for k in ("language", "timezone", "wake_times", "stop", "lines", "city", "temp_unit", "wind_unit",
                                         "pressure_unit", "holidays", "weather_model", "photo_frame", "photo_start", "chess_level", "alarm")},
        "defaults": {k: v for k, v in (settings.env_defaults() if owner else raw).items() if k in raw},
        "overridden": settings.overridden_keys() if owner else [],
        "resolved": {"city_name": cfg["city_name"], "lat": cfg["lat"], "lon": cfg["lon"], "timezone": cfg["tz_name"],
                     "stop": {"code": cfg["stop"], "name": (st or {}).get("name"), "lines": (st or {}).get("lines", [])}},
        "options": {"language": settings.LANGS, "temp_unit": settings.TEMP_UNITS, "wind_unit": settings.WIND_UNITS,
                    "pressure_unit": settings.PRESS_UNITS, "holidays": settings.HOLIDAY_SETS, "weather_model": settings.WEATHER_MODELS,
                    "max_wake_times": settings.MAX_WAKE_TIMES, "max_lines": settings.MAX_LINES},
        "can_write": owner and (bool(API_TOKEN) or DEV),
        "owner": owner,
        "token_required": bool(API_TOKEN),
    }


def _errors_text(res: dict) -> dict:
    t = T(res["clean"].get("language", "en"))
    return {k: t.error(v) for k, v in res["errors"].items()}


@app.get("/api/settings")
def get_settings(x_token: str | None = Header(default=None)):
    """With a token, the device settings; without it, the public site profile."""
    return _settings_view(is_owner(x_token))


# validation calls the geocoder; don't let anyone use us as a pump: a per-address limit and a global cap
_validate_per_ip = RateLimit(10)
_validate_total = RateLimit(60, max_keys=1)


@app.post("/api/visitor/validate")
def visitor_validate(body: dict, request: Request):
    """Validates a visitor's settings (city -> coordinates, stop -> lines). Saves nothing: the browser keeps them."""
    if not _validate_per_ip.allow(client_ip(request)) or not _validate_total.allow("*"):
        raise HTTPException(429, "too many checks, try again in a minute", headers={"Retry-After": "60"})
    known = ("language", "timezone", "wake_times", "stop", "lines", "city", "temp_unit", "wind_unit", "pressure_unit", "holidays",
             "weather_model", "photo_frame", "photo_start", "chess_level")
    res = settings.validate({k: str(v)[:200] for k, v in body.items() if k in known}, current=settings.public_raw())
    res["messages"] = _errors_text(res)
    return res


@app.post("/api/settings/validate")
def validate_settings(body: dict, x_token: str | None = Header(default=None)):
    """Validates values without saving; returns the normalised values and the resolved stop/city."""
    _auth(x_token)
    res = settings.validate(body)
    res["messages"] = _errors_text(res)
    return res


@app.put("/api/settings")
def put_settings(body: dict, x_token: str | None = Header(default=None)):
    _auth(x_token)
    res = settings.validate(body)
    res["messages"] = _errors_text(res)
    if not res["ok"]:
        raise HTTPException(422, res)
    settings.save(res["clean"])
    _og.clear()
    return {"ok": True, **_settings_view(), "info": res["info"]}


@app.delete("/api/settings")
def reset_settings(x_token: str | None = Header(default=None)):
    """Resets saved overrides: the ENV defaults remain."""
    _auth(x_token)
    settings.reset()
    _og.clear()
    return {"ok": True, **_settings_view()}


# ---------- tab geometry on the screen (clickable tabs in the emulator) and time zones ----------
_tabs_cache: dict = {}
_TABS_JS = """() => [...document.querySelectorAll('nav.tabs > .tab')].map(el => {
  const r = el.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; })"""


@app.get("/api/tabs")
async def tabs_geometry(lang: str | None = None):
    """Rectangles of the tabs in 800×480 screen pixels: the web UI puts clickable areas over them."""
    cfg = effective({"lang": lang})
    key = (cfg["language"], tuple(PAGES))
    if key not in _tabs_cache:
        html = await run_in_threadpool(render_html, "main", dt.datetime.now(settings.tz()), "geometry-probe",
                                       {"lang": cfg["language"]})
        raw = await renderer.evaluate(html, _TABS_JS)
        _tabs_cache[key] = [{"kind": "tab", "page": page, **box} for page, box in zip(PAGES, raw)]
    return {"items": _tabs_cache[key], "width": 800, "height": 480}


_tz_cache: dict = {}


@app.get("/api/timezones")
def timezones():
    """All IANA time zones of the form Region/City with their current UTC offset (for one drop-down)."""
    if "v" not in _tz_cache:
        from zoneinfo import ZoneInfo
        now = dt.datetime.now(dt.timezone.utc)
        skip = ("Etc/", "posix/", "right/", "SystemV/", "US/", "Brazil/", "Canada/", "Chile/", "Mexico/")
        out = [{"name": "UTC", "offset": "+00:00", "region": "UTC"}]
        for name in sorted(settings.timezone_suggestions()):
            if "/" not in name or name.startswith(skip):
                continue
            try:
                off = ZoneInfo(name).utcoffset(now)
            except Exception:  # noqa: BLE001
                continue
            mins = int(off.total_seconds() // 60)
            sign = "+" if mins >= 0 else "-"
            out.append({"name": name, "offset": f"{sign}{abs(mins) // 60:02d}:{abs(mins) % 60:02d}",
                        "region": name.split("/", 1)[0]})
        _tz_cache["v"] = out
    return {"timezones": _tz_cache["v"]}


# ---------- over-the-air firmware ----------
@app.get("/api/firmware")
def firmware_info(device: str = DEFAULT_DEVICE, x_token: str | None = Header(default=None)):
    """What is uploaded to the service and which firmware the device runs (by the build-id it reports when syncing)."""
    meta = firmware.meta()
    owner = is_owner(x_token)
    dev = (db.device(device) or {}) if owner else {}          # when the device last called in is private
    running = dev.get("fw")
    if not owner:
        state = "private"
    elif not meta:
        state = "none"
    elif running and running == meta["sha"]:
        state = "up_to_date"
    else:
        state = "pending"
    return {"uploaded": meta, "device": {"running": running, "seen_at": dev.get("fw_at")}, "state": state,
            "can_write": bool(API_TOKEN) or DEV}


@app.put("/api/firmware")
async def firmware_upload(request: Request, x_token: str | None = Header(default=None)):
    """Uploads an image (*.ota.bin from ESPHome) as the raw request body. The device applies it on its next sync."""
    _auth(x_token)
    data = await read_body(request, firmware.MAX_SIZE)
    try:
        meta = await run_in_threadpool(firmware.save, data)
    except ValueError as e:
        raise HTTPException(422, {"error": str(e)}) from e
    return {"ok": True, "uploaded": meta}


@app.delete("/api/firmware")
def firmware_delete(x_token: str | None = Header(default=None)):
    _auth(x_token)
    return {"ok": True, "deleted": firmware.delete()}


def basic_password(header: str | None) -> str | None:
    """Password from 'Authorization: Basic …': how the firmware sends the token without putting it in the URL (URLs end up in logs)."""
    try:
        kind, value = (header or "").split(" ", 1)
        return base64.b64decode(value).decode().split(":", 1)[1] if kind.lower() == "basic" else None
    except Exception:  # noqa: BLE001
        return None


@app.get("/firmware.bin")
def firmware_download(x_token: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    """Image download by the device. The image contains the Wi-Fi password and the token, so access needs the token:
    the Basic auth password or X-Token. A token in the URL (?token=) is not accepted, since URLs end up in logs."""
    if not API_TOKEN and not DEV:
        raise HTTPException(403, "disabled")
    if not is_owner(basic_password(authorization) or x_token):
        raise HTTPException(401, "bad token")
    meta = firmware.meta()
    if not meta:
        raise HTTPException(404, "no firmware uploaded")
    return FileResponse(firmware.BIN, media_type="application/octet-stream",
                        headers={"X-Firmware-Md5": meta["md5"], "Cache-Control": "no-store"})


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ---------- PWA: manifest, service worker, icons ----------
STATIC = BASE / "static"
_ICONS = {"icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"}


@app.get("/manifest.webmanifest")
def manifest():
    return JSONResponse({
        "name": "E1002 Dashboard", "short_name": "E1002", "id": "/", "start_url": "/?source=pwa", "scope": "/",
        "description": "Weather, buses, sensors and the night sky from your Seeed reTerminal E1002",
        "display": "standalone", "display_override": ["fullscreen", "standalone"], "orientation": "any",
        "background_color": "#e9e7e2", "theme_color": "#e9e7e2", "categories": ["utilities", "weather"],
        "icons": [{"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                  {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                  {"src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]},
        media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/icons/{name}")
def icon(name: str):
    if name not in _ICONS:
        raise HTTPException(404, "no such icon")
    return FileResponse(STATIC / "icons" / name, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/apple-touch-icon.png")
def apple_icon():
    return icon("apple-touch-icon.png")


def web_strings_js() -> str:
    """Strings of the browser UI for every available language, as a JS literal for the shell's inline script.
    '<', '>' and '&' are escaped so locale text can never close the <script> element."""
    s = json.dumps(i18n.web_bundle(), ensure_ascii=False, separators=(",", ":"))
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


@app.get("/")
def emulator(request: Request):
    html = (BASE / "static" / "index.html").read_text(encoding="utf-8")
    html = html.replace("__OG_IMAGE__", f"{PUBLIC_URL}/og.png{_og_query(request.query_params)}").replace("__PUBLIC_URL__", PUBLIC_URL)
    # a fresh nonce per response: only our own inline <script> runs, an injected one doesn't.
    # The service worker caches the whole response (body + headers), so offline the nonce in the CSP and the body still match.
    nonce = secrets.token_urlsafe(18)
    html = html.replace("<script>", f'<script nonce="{nonce}">').replace("/*I18N*/null", web_strings_js())
    return HTMLResponse(html, headers={"Content-Security-Policy": CSP_SHELL.format(nonce=nonce), "X-Frame-Options": "DENY"})
