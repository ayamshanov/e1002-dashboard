"""Weather (Open-Meteo, no key needed) and sunrise/sunset (astral, computed locally)."""
import datetime as dt
import logging
import threading
import time

import httpx
from astral import LocationInfo
from astral.sun import sun

from . import settings

log = logging.getLogger("weather")
_cache = {"at": 0.0, "data": None, "key": None, "fail": 0.0}


def _loc():
    c = settings.get()
    return c["lat"], c["lon"], c["tz"]


def _model():
    return settings.get()["weather_model"]


def reset_caches():
    """Called when the city or time zone changes."""
    _cache.update(at=0.0, data=None, key=None)
    _air.update(at=0.0, data=None, key=None)


def kind(code: int) -> str:
    if code == 0:
        return "clear"
    if code in (1, 2):
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "cloud"


def wind_css(speed, gust=0):
    """Wind scale (gusts included): no colour -> green -> red -> black."""
    eff = max(speed or 0, 0.7 * (gust or 0))
    if eff < 4:
        return ""
    if eff < 8:
        return "background:#0a0; color:#fff;"
    if eff < 14:
        return "background:#f00; color:#fff;"
    return "background:#000; color:#fff;"


def compass(deg):
    """Compass point index 0–7 (N, NE, E, SE, S, SW, W, NW) the wind blows from; names are in the locale (screen.compass)."""
    if deg is None:
        return None
    return int((deg + 22.5) // 45) % 8


def _liquid(h, i):
    """Liquid precipitation per hour, mm (rain + showers); if the model doesn't split them, everything that is not snow."""
    liq = (h["rain"][i] or 0) + (h["showers"][i] or 0)
    if liq == 0 and (h["snowfall"][i] or 0) == 0:
        liq = h["precipitation"][i] or 0
    return liq


FORECAST_TTL = 3600       # models update every few hours; forecast resolution is 3 hours
AIR_TTL = 3 * 3600
RETRY_AFTER_FAIL = 600    # after an error, leave the external service alone for at least this many seconds


def _forecast(max_age, _cache):
    """max_age=None is the device request path: return what we have without touching the network (the background task refreshes)."""
    lat, lon, tz = _loc()
    key = (lat, lon, str(tz), _model())
    have = _cache["data"] and _cache["key"] == key
    age = time.time() - _cache["at"]
    if have and (max_age is None or age < max_age):
        return _cache["data"]
    if time.time() - _cache["fail"] < (RETRY_AFTER_FAIL if have else 60):    # with no data, retry sooner, but not in a storm
        return _cache["data"] if have else None
    try:
        r = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
            "latitude": lat, "longitude": lon, "timezone": str(tz), "models": _model(),
            "current": ("temperature_2m,apparent_temperature,weather_code,precipitation,relative_humidity_2m,"
                        "pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover"),
            "hourly": ("temperature_2m,weather_code,precipitation_probability,precipitation,rain,showers,snowfall,"
                       "wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover"),
            "daily": ("temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max,precipitation_sum,"
                      "snowfall_sum,wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,"
                      "uv_index_max,sunshine_duration"),
            "wind_speed_unit": "ms", "forecast_days": 10})
        r.raise_for_status()
        j = r.json()
        cur = j["current"]
        hourly = []
        for i, t in enumerate(j["hourly"]["time"]):
            hourly.append({"dt": dt.datetime.fromisoformat(t).replace(tzinfo=tz),
                           "t": j["hourly"]["temperature_2m"][i],
                           "kind": kind(j["hourly"]["weather_code"][i]),
                           "precip": j["hourly"]["precipitation_probability"][i],
                           "mm": j["hourly"]["precipitation"][i] or 0,
                           "snow": j["hourly"]["snowfall"][i] or 0,
                           "liq": _liquid(j["hourly"], i),
                           "wind": j["hourly"]["wind_speed_10m"][i] or 0,
                           "wdir": j["hourly"]["wind_direction_10m"][i],
                           "cloud": j["hourly"].get("cloud_cover", [None] * (i + 1))[i],
                           "wcss": wind_css(j["hourly"]["wind_speed_10m"][i], j["hourly"]["wind_gusts_10m"][i])})
        d = j["daily"]
        data = {"t": cur["temperature_2m"], "feels": cur["apparent_temperature"],
                "hum": cur["relative_humidity_2m"], "pressure": cur["pressure_msl"],
                "wind": cur["wind_speed_10m"], "gust": cur["wind_gusts_10m"], "wdir": cur["wind_direction_10m"],
                "widx": compass(cur["wind_direction_10m"]), "cloud": cur["cloud_cover"],
                "wcss": wind_css(cur["wind_speed_10m"], cur["wind_gusts_10m"]),
                "kind": kind(cur["weather_code"]), "hourly": hourly,
                "tmax": d["temperature_2m_max"][0], "tmin": d["temperature_2m_min"][0],
                "precip": d["precipitation_probability_max"][0]}
        uv = d.get("uv_index_max") or []
        if not any(x is not None for x in uv):
            uv = _uv_fallback(lat, lon, tz) or []
        data["daily"] = [{"date": dt.date.fromisoformat(day), "kind": kind(d["weather_code"][i]),
                          "tmax": d["temperature_2m_max"][i], "tmin": d["temperature_2m_min"][i],
                          "prob": d["precipitation_probability_max"][i] or 0,
                          "mm": d["precipitation_sum"][i] or 0,
                          "snow": d["snowfall_sum"][i] or 0,
                          "wind": d["wind_speed_10m_max"][i] or 0, "gust": d["wind_gusts_10m_max"][i] or 0,
                          "wcss": wind_css(d["wind_speed_10m_max"][i], d["wind_gusts_10m_max"][i]),
                          "wdir": d["wind_direction_10m_dominant"][i], "widx": compass(d["wind_direction_10m_dominant"][i]),
                          "uv": (uv[i] if i < len(uv) else 0) or 0,
                          "sun_h": (d["sunshine_duration"][i] or 0) / 3600}
                         for i, day in enumerate(d["time"]) if d["temperature_2m_max"][i] is not None]
        _cache.update(at=time.time(), data=data, key=key)
        return data
    except Exception as e:  # noqa: BLE001
        log.warning("weather failed: %s", e)
        _cache["fail"] = time.time()
        return _cache["data"] if _cache["key"] == key else None  # may be None -> the template shows 'no data'


def _uv_fallback(lat, lon, tz):
    """Not every model provides the UV index (ECMWF doesn't), so take it from Open-Meteo's best match."""
    try:
        r = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
            "latitude": lat, "longitude": lon, "timezone": str(tz), "models": "best_match",
            "daily": "uv_index_max", "forecast_days": 10})
        return r.json()["daily"]["uv_index_max"]
    except Exception as e:  # noqa: BLE001
        log.warning("uv fallback failed: %s", e)
        return None


def sun_times(day: dt.date):
    lat, lon, tz = _loc()
    s = sun(LocationInfo(latitude=lat, longitude=lon).observer, date=day, tzinfo=tz)
    length = s["sunset"] - s["sunrise"]
    return {"rise": s["sunrise"].strftime("%H:%M"), "set": s["sunset"].strftime("%H:%M"),
            "minutes": int(length.total_seconds() // 60)}


def is_dark(ts: dt.datetime) -> bool:
    """Civil twilight is over (Sun below -6°) and not yet begun: the night screen. Polar day/night falls back to sunrise/sunset."""
    lat, lon, tz = _loc()
    try:
        s = sun(LocationInfo(latitude=lat, longitude=lon).observer, date=ts.date(), tzinfo=tz)
        return ts < s["dawn"] or ts > s["dusk"]
    except ValueError:
        return is_night(ts)


def is_night(ts: dt.datetime) -> bool:
    lat, lon, tz = _loc()
    s = sun(LocationInfo(latitude=lat, longitude=lon).observer, date=ts.date(), tzinfo=tz)
    return ts < s["sunrise"] or ts > s["sunset"]


# ---------- air quality (Open-Meteo Air Quality, CAMS model) ----------
_air = {"at": 0.0, "data": None, "key": None}
# EAQI -> label style: good = plain text; worse = yellow badge; poor = red text on light;
# very poor = white on red; hazardous = white on black.
LEVELS = [(40, "aq_good", "transparent", "#000", "transparent"),
          (60, "aq_moderate", "#ff0", "#000", "#000"),
          (80, "aq_poor", "#fff", "#f00", "#f00"),
          (100, "aq_vpoor", "#f00", "#fff", "#f00"),
          (10_000, "aq_xpoor", "#000", "#fff", "#000")]


def aqi_level(aqi):
    for top, key, bg, fg, bd in LEVELS:
        if aqi <= top:
            return {"key": key, "bg": bg, "fg": fg, "bd": bd, "css": f"background:{bg}; color:{fg}; border:2px solid {bd};"}


def _air_fetch(max_age, _air):
    lat, lon, tz = _loc()
    key = (lat, lon, str(tz))
    have = _air["data"] and _air["key"] == key
    if have and (max_age is None or time.time() - _air["at"] < max_age):
        return _air["data"]
    if time.time() - _air.get("fail", 0.0) < (RETRY_AFTER_FAIL if have else 60):
        return _air["data"] if have else None
    try:
        r = httpx.get("https://air-quality-api.open-meteo.com/v1/air-quality", timeout=15, params={
            "latitude": lat, "longitude": lon, "timezone": str(tz), "forecast_days": 5,
            "current": "european_aqi,pm10,pm2_5,nitrogen_dioxide,ozone,sulphur_dioxide",
            "hourly": "pm2_5,european_aqi"})
        r.raise_for_status()
        j = r.json()
        c = j["current"]
        daily = {}
        for i, t in enumerate(j["hourly"]["time"]):
            day = dt.date.fromisoformat(t[:10])
            v, a = j["hourly"]["pm2_5"][i], j["hourly"]["european_aqi"][i]
            if v is None:
                continue
            d = daily.setdefault(day, {"pm25": 0, "aqi": 0})
            d["pm25"], d["aqi"] = max(d["pm25"], v), max(d["aqi"], a or 0)
        for d in daily.values():
            d["level"] = aqi_level(d["aqi"])
        data = {"aqi": c["european_aqi"], "pm25": c["pm2_5"], "pm10": c["pm10"], "no2": c["nitrogen_dioxide"],
                "o3": c["ozone"], "so2": c["sulphur_dioxide"], "level": aqi_level(c["european_aqi"] or 0), "daily": daily}
        _air.update(at=time.time(), data=data, key=key)
        return data
    except Exception as e:  # noqa: BLE001
        log.warning("air quality failed: %s", e)
        _air["fail"] = time.time()
        return _air["data"] if _air["key"] == key else None


_fetch_lock = threading.Lock()

# site visitors with their own city: separate caches (device settings untouched), limited in number and in rate
MAX_VISITOR_PLACES = 40
VISITOR_FETCHES_PER_HOUR = 60
_visitor: dict = {}
_visitor_fetches: list = []


def _visitor_state(kind: str):
    """None if the request is for the device's location; otherwise the cache for the visitor's location."""
    c, own = settings.get(), settings.base()
    fields = ("lat", "lon", "tz_name", "weather_model")
    if all(c[f] == own[f] for f in fields):
        return None
    key = (kind, *(c[f] for f in fields))
    st = _visitor.pop(key, None) or {"at": 0.0, "data": None, "key": None, "fail": 0.0}
    _visitor[key] = st
    while len(_visitor) > MAX_VISITOR_PLACES:
        _visitor.pop(next(iter(_visitor)))
    return st


def _for_visitor(fn, st, ttl):
    if st["data"] is not None and time.time() - st["at"] < ttl:
        return st["data"]
    now = time.time()
    _visitor_fetches[:] = [t for t in _visitor_fetches if now - t < 3600]
    if len(_visitor_fetches) >= VISITOR_FETCHES_PER_HOUR:      # budget used up: return what we have, don't go out
        return st["data"]
    _visitor_fetches.append(now)
    return fn(ttl, st)


def forecast(max_age: float | None = None):
    """One network trip at a time: concurrent requests wait for the first and take its result from the cache."""
    with _fetch_lock:
        st = _visitor_state("forecast")
        return _forecast(max_age, _cache) if st is None else _for_visitor(_forecast, st, FORECAST_TTL)


def air(max_age: float | None = None):
    with _fetch_lock:
        st = _visitor_state("air")
        return _air_fetch(max_age, _air) if st is None else _for_visitor(_air_fetch, st, AIR_TTL)
