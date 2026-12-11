"""Shared fixtures. Tests never touch the network: weather, air quality and the schedule are replaced with fixed data,
the database is temporary and the time is fixed, so results are reproducible."""
import datetime as dt
import math
import os
import pathlib
import sys
import tempfile

# The environment is set BEFORE importing the app: config.py reads ENV at import time.
_TMP = tempfile.mkdtemp(prefix="e1002-test-")
os.environ.update(NO_WARMUP="1", DATA_DIR=_TMP, DEV="1", API_TOKEN="", LANGUAGE="en", TIMEZONE="Europe/Sofia",
                  WAKE_TIMES="00:00:01, 08:00, 10:00, 12:00, 18:00", STOP="1289", LINES="94,72,204", CITY="Sofia",
                  TEMP_UNIT="c", WIND_UNIT="ms", PRESSURE_UNIT="hpa", HOLIDAYS="bg", WEATHER_MODEL="ecmwf_ifs025",
                  PUBLIC_URL="https://example.test", PUBLIC_STOP="1111")    # the public profile differs from the owner's
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import db, main, settings, weather  # noqa: E402
from app.transit import transit  # noqa: E402

TZ = settings.tz()
NOW = dt.datetime(2026, 12, 1, 21, 30, tzinfo=TZ)          # a Tuesday, the fixed 'now'


def make_forecast(now=NOW, rain=True):
    """Same structure as weather.forecast(): 10 days, 240 hours."""
    hourly = []
    start = now.replace(minute=0, second=0, microsecond=0)
    for i in range(240):
        t = start + dt.timedelta(hours=i)
        h = t.hour
        liq = 1.2 if (rain and i in (4, 5, 6)) else 0.0
        snow = 0.9 if (rain and i in (13, 14)) else 0.0
        hourly.append({"dt": t, "t": -1 + 5 * math.sin((h - 9) / 24 * 2 * math.pi),
                       "kind": "rain" if liq else ("snow" if snow else "cloud"), "precip": 60 if liq or snow else 5,
                       "mm": liq + snow * 0.8, "snow": snow, "liq": liq, "wind": 3.2 + (i % 5), "wdir": (i * 40) % 360,
                       "cloud": (20 + i * 7) % 90, "wcss": weather.wind_css(3.2 + (i % 5), 9)})
    daily = []
    for d in range(10):
        day = (now + dt.timedelta(days=d)).date()
        daily.append({"date": day, "kind": ["clear", "partly", "cloud", "rain", "snow", "fog", "storm"][d % 7],
                      "tmax": 4 + d, "tmin": -6 + d, "prob": 20 * (d % 4), "mm": 1.5 * (d % 3), "snow": 0.5 * (d % 2),
                      "wind": 2 + d, "gust": 6 + 2 * d, "wcss": weather.wind_css(2 + d, 6 + 2 * d), "wdir": 45 * d % 360,
                      "widx": weather.compass(45 * d % 360), "uv": d % 4, "sun_h": 6.5})
    return {"t": -3.4, "feels": -7.8, "hum": 88, "pressure": 1021.0, "wind": 4.2, "gust": 9.5, "wdir": 200, "widx": 4,
            "cloud": 70, "wcss": weather.wind_css(4.2, 9.5), "kind": "partly", "hourly": hourly,
            "tmax": 1.2, "tmin": -6.5, "precip": 40, "daily": daily}


def make_air():
    daily = {}
    for d in range(5):
        day = (NOW + dt.timedelta(days=d)).date()
        aqi, pm = [30, 55, 75, 95, 120][d], [12, 28, 45, 70, 130][d]
        daily[day] = {"pm25": pm, "aqi": aqi, "level": weather.aqi_level(aqi)}
    return {"aqi": 67, "pm25": 41.0, "pm10": 60.0, "no2": 20.0, "o3": 30.0, "so2": 3.0,
            "level": weather.aqi_level(67), "daily": daily}


# Sofia GTFS feed data is Bulgarian Cyrillic; written as escapes to keep the source ASCII:
# STUDENTSKI GRAD, ZH.K. ZAPADEN PARK, ZH.K. GOTSE DELCHEV, PL. ORLOV MOST.
HEADSIGNS = {"94": "\u0421\u0422\u0423\u0414\u0415\u041d\u0422\u0421\u041a\u0418 \u0413\u0420\u0410\u0414", "72": "\u0416.\u041a. \u0417\u0410\u041f\u0410\u0414\u0415\u041d \u041f\u0410\u0420\u041a", "204": "\u0416.\u041a. \u0413\u041e\u0426\u0415 \u0414\u0415\u041b\u0427\u0415\u0412"}
STOP_NAME = "\u041f\u041b. \u041e\u0420\u041b\u041e\u0412 \u041c\u041e\u0421\u0422"


def make_arrivals(now=NOW):
    out = []
    for n, (line, head) in enumerate(HEADSIGNS.items()):
        for k in range(6):
            ts = now.timestamp() + (n * 3 + k * 17) * 60 + 120
            out.append({"line": line, "headsign": head.title(), "ts": ts, "sched": ts - 60, "live": k % 2 == 0,
                        "variant": k == 3, "time": dt.datetime.fromtimestamp(ts, TZ).strftime("%H:%M"),
                        "in_min": round((ts - now.timestamp()) / 60)})
    return sorted(out, key=lambda a: a["ts"])


@pytest.fixture(autouse=True)
def fresh_db_and_world(monkeypatch):
    """Clean settings/samples and fake external sources for every test."""
    db.set_settings({})
    settings.invalidate()
    with db._lock:                                              # noqa: SLF001
        for table in ("samples", "battery", "devices"):
            db._conn.execute(f"DELETE FROM {table}")            # noqa: SLF001
        db._conn.commit()                                       # noqa: SLF001
    for state in (main._render_limit, main._validate_per_ip, main._validate_total, main._anon_cache):   # noqa: SLF001
        state.clear()                                           # rate limits and the anonymous cache are per test
    monkeypatch.setattr(weather, "forecast", lambda: make_forecast())
    monkeypatch.setattr(weather, "air", lambda: make_air())
    monkeypatch.setattr(transit, "arrivals", lambda now, hours=5, limit=12: make_arrivals(now))
    monkeypatch.setattr(transit, "stop_name", STOP_NAME)
    monkeypatch.setattr(transit, "ensure_static", lambda **k: None)
    monkeypatch.setattr(type(transit), "for_request", lambda self: transit)      # visitors get the same fake schedule
    fake_stop = {"name": STOP_NAME.title(), "lines": [("204", 134), ("84", 107), ("94", 105), ("72", 102)]}   # like inspect_stop(): by number of trips, descending
    monkeypatch.setattr(transit, "inspect_stop", lambda code: fake_stop if code in ("1289", "328") else None)
    yield


@pytest.fixture
def seeded_device():
    """Plausible samples for device 't1' (three days): needed by the Sensors and Trends pages."""
    now = int(NOW.timestamp())
    rows = [(now - k * 900, round(21 + math.sin(k / 12), 2), round(45 + 3 * math.cos(k / 9), 1)) for k in range(96 * 3)]
    db.add_samples("t1", rows)
    db.add_battery("t1", [(now - k * 3600, 4.10 - 0.0004 * (72 - k), None) for k in range(72)])
    db.touch_device("t1", battery_v=4.08, battery_pct=88.0, fw="e663c4bf")
    return "t1"
