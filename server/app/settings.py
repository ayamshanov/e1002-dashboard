"""Service settings.

Layers (weakest first):
  1. defaults from environment variables (ENV), the configuration of the service itself;
  2. overrides saved from the web UI (SQLite), applied with the "Save" button.
Every value is validated: the stop against the schedule, the city through the Open-Meteo geocoder,
the time zone against the IANA database.
"""
import contextlib
import contextvars
import datetime as dt
import json
import os
import re
import threading
from zoneinfo import ZoneInfo, available_timezones

import httpx

from . import db, i18n


def __getattr__(name):
    """settings.LANGS is the list of locale files present (app/locales/*.json), re-read on i18n.reload()."""
    if name == "LANGS":
        return i18n.languages()
    raise AttributeError(name)


TEMP_UNITS = ["c", "f"]
WIND_UNITS = ["ms", "kmh", "kn"]
PRESS_UNITS = ["hpa", "mmhg", "inhg", "kpa"]
HOLIDAY_SETS = ["bg", "none"]
# Open-Meteo forecast models with a horizon of at least 7 days. ecmwf_ifs025 is the default (see README: comparison for Sofia).
WEATHER_MODELS = ["ecmwf_ifs025", "best_match", "gfs_seamless", "icon_seamless"]
PHOTO_FRAME = ["on", "off"]
CHESS_LEVELS = ["easiest", "easier", "normal", "harder", "hardest"]
MAX_WAKE_TIMES = 12
MAX_LINES = 3

_lock = threading.RLock()
_cache = {"eff": None}


def env_defaults() -> dict:
    """Defaults from ENV (what the service starts with when nothing is saved)."""
    return {
        "language": os.getenv("LANGUAGE", "en").lower(),
        "timezone": os.getenv("TIMEZONE", os.getenv("TZ_NAME", "Europe/Sofia")),
        "wake_times": os.getenv("WAKE_TIMES", "00:00:01, 08:00, 10:00, 12:00, 18:00"),
        "stop": os.getenv("STOP", os.getenv("STOP_CODE", "1289")),
        "lines": os.getenv("LINES", "94,72,204"),
        "city": os.getenv("CITY", "Sofia"),
        "temp_unit": os.getenv("TEMP_UNIT", "c").lower(),
        "wind_unit": os.getenv("WIND_UNIT", "ms").lower(),
        "pressure_unit": os.getenv("PRESSURE_UNIT", "hpa").lower(),
        "holidays": os.getenv("HOLIDAYS", "bg").lower(),
        "weather_model": os.getenv("WEATHER_MODEL", "ecmwf_ifs025").lower(),
        "photo_frame": os.getenv("PHOTO_FRAME", "on").lower(),
        "photo_start": os.getenv("PHOTO_START", "18:00"),
        "chess_level": os.getenv("CHESS_LEVEL", "easiest").lower(),
        "alarm": os.getenv("ALARM", "").strip(),          # HH:MM of the daily alarm melody; empty = off
        # already resolved values (when set in ENV, the default needs no geocoder)
        "lat": float(os.getenv("LAT", "42.6977")),
        "lon": float(os.getenv("LON", "23.3219")),
        "city_name": os.getenv("CITY_NAME", "Sofia"),
    }


# ---------------------------------------------------------------- parsing
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def parse_wake_times(raw: str):
    """'00:00:01, 08:00 10:00' → ([(h, m, s)...], error | None)."""
    parts = [p for p in re.split(r"[,;\s]+", (raw or "").strip()) if p]
    if not parts:
        return [], "err_wake_empty"
    if len(parts) > MAX_WAKE_TIMES:
        return [], "err_wake_many"
    out = set()
    for p in parts:
        m = _TIME_RE.match(p)
        if not m:
            return [], "err_wake_format"
        h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if h > 23 or mi > 59 or s > 59:
            return [], "err_wake_range"
        out.add((h, mi, s))
    return sorted(out), None


def parse_alarm(raw) -> tuple | None:
    """(hour, minute) of the daily alarm, or None when it is off or malformed."""
    times, err = parse_wake_times(str(raw or ""))
    return times[0][:2] if str(raw or "").strip() and not err and len(times) == 1 else None


def fmt_wake_times(times) -> str:
    return ", ".join(f"{h:02d}:{m:02d}" + (f":{s:02d}" if s else "") for h, m, s in times)


def parse_stop(raw: str):
    """Stop code or link -> a string of 3–5 digits."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{1,6}", raw):
        return raw.lstrip("0") or "0"
    m = re.search(r"(?:stop[_-]?(?:code|id)?|code|id)[=/:](\d{1,6})", raw, re.I)
    if m:
        return m.group(1).lstrip("0") or "0"
    nums = re.findall(r"(?<!\d)(\d{3,6})(?!\d)", raw)
    return nums[-1].lstrip("0") if nums else None


def parse_lines(raw: str):
    parts = [p for p in re.split(r"[,;\s]+", (raw or "").strip()) if p]
    return parts


def get_tz(name: str):
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- city (Open-Meteo Geocoding)
GEOCODE = "https://geocoding-api.open-meteo.com/v1"


def resolve_city(raw: str, lang: str = "en") -> dict:
    """Name / geoname id / 'lat,lon' / link with coordinates -> {name, country, lat, lon, timezone}."""
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("err_city_empty")
    num = r"(-?\d{1,3}(?:\.\d+)?)"
    coords = re.fullmatch(rf"\s*{num}\s*[,; ]\s*{num}\s*", raw)
    if not coords:
        coords = (re.search(rf"@{num},{num}", raw) or re.search(rf"latitude={num}.*?longitude={num}", raw)
                  or re.search(rf"lat={num}.*?(?:lon|lng)={num}", raw) or re.search(rf"!3d{num}!4d{num}", raw))
    if coords:
        lat, lon = float(coords.group(1)), float(coords.group(2))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("err_city_coords")
        try:
            j = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=10,
                          params={"latitude": lat, "longitude": lon, "current": "temperature_2m", "timezone": "auto"}).json()
            return {"name": f"{lat:.3f}, {lon:.3f}", "country": "", "lat": lat, "lon": lon, "timezone": j.get("timezone", "UTC")}
        except Exception as e:  # noqa: BLE001
            raise ValueError("err_city_network") from e
    ident = re.fullmatch(r"\d{4,9}", raw) or re.search(r"geonames\.org/(\d{4,9})", raw)
    try:
        if ident:
            gid = ident.group(1) if ident.re.groups else ident.group(0)
            r = httpx.get(f"{GEOCODE}/get", params={"id": gid, "language": lang}, timeout=10)
            if r.status_code != 200:
                raise ValueError("err_city_notfound")
            res = r.json()
        else:
            q = raw
            if raw.startswith("http"):                       # link without coordinates -> the last word-like path segment
                words = [w for w in re.split(r"[/?&=#]", raw) if re.search(r"[^\W\d_]{3,}", w) and "." not in w]
                q = re.sub(r"[-_+]", " ", words[-1]) if words else raw
            r = httpx.get(f"{GEOCODE}/search", params={"name": q, "count": 1, "language": lang}, timeout=10)
            results = (r.json() or {}).get("results") or []
            if not results:
                raise ValueError("err_city_notfound")
            res = results[0]
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError("err_city_network") from e
    return {"name": res.get("name", raw), "country": res.get("country", ""), "lat": float(res["latitude"]),
            "lon": float(res["longitude"]), "timezone": res.get("timezone") or "UTC", "admin": res.get("admin1", "")}


# ---------------------------------------------------------------- validation
def validate(raw: dict, current: dict | None = None) -> dict:
    """Checks the submitted fields (a subset is fine). Returns {ok, errors, clean, info}.
    errors holds message codes (translated via the locale "errors" group), clean the normalised values to save."""
    from .transit import transit   # deferred import: transit depends on settings

    cur = current or load_raw()
    errors, clean, info = {}, {}, {}
    lang = raw.get("language", cur.get("language", "en"))
    if lang not in i18n.languages():
        errors["language"] = "err_choice"
    clean["language"] = lang if lang in i18n.languages() else cur.get("language", "en")

    for key, options in (("temp_unit", TEMP_UNITS), ("wind_unit", WIND_UNITS), ("pressure_unit", PRESS_UNITS),
                         ("holidays", HOLIDAY_SETS), ("weather_model", WEATHER_MODELS),
                         ("photo_frame", PHOTO_FRAME), ("chess_level", CHESS_LEVELS)):
        v = str(raw.get(key, cur.get(key))).lower()
        if v not in options:
            errors[key] = "err_choice"
        clean[key] = v if v in options else cur.get(key)

    if "wake_times" in raw:
        times, err = parse_wake_times(raw["wake_times"])
        if err:
            errors["wake_times"] = err
        else:
            clean["wake_times"] = fmt_wake_times(times)
            info["wake_times"] = [f"{h:02d}:{m:02d}:{s:02d}" for h, m, s in times]
    else:
        clean["wake_times"] = cur["wake_times"]

    start_times, start_err = parse_wake_times(str(raw.get("photo_start", cur.get("photo_start"))))
    if start_err or len(start_times) != 1:
        errors["photo_start"] = start_err or "err_wake_format"
        clean["photo_start"] = cur.get("photo_start")
    else:
        clean["photo_start"] = f"{start_times[0][0]:02d}:{start_times[0][1]:02d}"

    alarm = str(raw.get("alarm", cur.get("alarm", "")) or "").strip()
    if alarm.lower() in ("", "off", "none"):
        clean["alarm"] = ""
    else:
        alarm_times, alarm_err = parse_wake_times(alarm)
        if alarm_err or len(alarm_times) != 1:
            errors["alarm"] = alarm_err or "err_wake_format"
            clean["alarm"] = cur.get("alarm", "")
        else:
            clean["alarm"] = f"{alarm_times[0][0]:02d}:{alarm_times[0][1]:02d}"

    tz_name = raw.get("timezone", cur.get("timezone"))
    if "city" in raw and raw["city"] != cur.get("city"):
        try:
            place = resolve_city(raw["city"], clean["language"])
            clean.update(city=raw["city"].strip(), lat=place["lat"], lon=place["lon"], city_name=place["name"])
            info["city"] = place
            if not raw.get("timezone") or raw.get("timezone") == cur.get("timezone"):
                tz_name = place["timezone"]                    # the city changed -> take its time zone
        except ValueError as e:
            errors["city"] = str(e)
    else:
        for k in ("city", "lat", "lon", "city_name"):
            clean[k] = cur.get(k)
        info["city"] = {"name": cur.get("city_name"), "lat": cur.get("lat"), "lon": cur.get("lon")}
    if not tz_name or get_tz(tz_name) is None:
        errors["timezone"] = "err_tz"
    else:
        clean["timezone"] = tz_name

    stop_raw = raw.get("stop", cur.get("stop"))
    code = parse_stop(str(stop_raw)) if stop_raw not in (None, "") else None
    lines_raw = raw.get("lines", cur.get("lines"))
    if not code:
        errors["stop"] = "err_stop_format"
    else:
        try:
            st = transit.inspect_stop(code)
        except Exception:  # noqa: BLE001
            st = None
            errors["stop"] = "err_stop_unverified"
        else:
            if not st:
                errors["stop"] = "err_stop_notfound"
            else:
                clean["stop"] = code
                info["stop"] = {"code": code, "name": st["name"], "lines": st["lines"]}
                wanted = parse_lines(lines_raw)
                avail = [ln for ln, _ in st["lines"]]
                if not wanted:
                    wanted = avail[:MAX_LINES]
                if len(wanted) > MAX_LINES:
                    errors["lines"] = "err_lines_many"
                else:
                    unknown = [ln for ln in wanted if ln not in avail]
                    if unknown:
                        errors["lines"] = "err_lines_unknown"
                        info["lines_unknown"] = unknown
                    else:
                        clean["lines"] = ", ".join(wanted)
    return {"ok": not errors, "errors": errors, "clean": clean, "info": info}


# ---------------------------------------------------------------- storage
def load_raw() -> dict:
    """Effective raw values: ENV + saved overrides."""
    d = env_defaults()
    saved = db.get_settings()
    d.update({k: v for k, v in saved.items() if k in d})
    return d


def _norm(key, v):
    """Normalises a value so that '94,72' and '94, 72' count as the same."""
    if key == "wake_times":
        times, _ = parse_wake_times(str(v))
        return fmt_wake_times(times)
    if key == "lines":
        return ", ".join(parse_lines(str(v)))
    if key == "stop":
        return parse_stop(str(v)) or str(v)
    return str(v).strip()


def overridden_keys() -> list:
    d = env_defaults()
    return [k for k, v in db.get_settings().items() if k in d and _norm(k, d[k]) != _norm(k, v)]


def save(clean: dict) -> None:
    keep = {k: v for k, v in clean.items() if k in env_defaults()}
    db.set_settings(keep)
    invalidate()


def reset() -> None:
    db.set_settings({})
    invalidate()


def invalidate():
    with _lock:
        _cache["eff"] = None
    from . import weather
    from .transit import transit
    weather.reset_caches()
    transit.configure()


def _parse_raw(raw: dict) -> dict:
    times, _ = parse_wake_times(raw["wake_times"])
    tz_ = get_tz(raw["timezone"]) or ZoneInfo("UTC")
    return {
        "language": raw["language"] if raw["language"] in i18n.languages() else "en",
        "tz": tz_, "tz_name": raw["timezone"],
        "wake_times": times or [(8, 0, 0)],
        "stop": str(raw["stop"]), "lines": parse_lines(raw["lines"]),
        "lat": float(raw["lat"]), "lon": float(raw["lon"]), "city_name": raw["city_name"],
        "temp_unit": raw["temp_unit"] if raw["temp_unit"] in TEMP_UNITS else "c",
        "wind_unit": raw["wind_unit"] if raw["wind_unit"] in WIND_UNITS else "ms",
        "pressure_unit": raw["pressure_unit"] if raw["pressure_unit"] in PRESS_UNITS else "hpa",
        "holidays": raw["holidays"] if raw["holidays"] in HOLIDAY_SETS else "bg",
        "weather_model": raw["weather_model"] if raw["weather_model"] in WEATHER_MODELS else "ecmwf_ifs025",
        "photo_frame": raw["photo_frame"] if raw["photo_frame"] in PHOTO_FRAME else "on",
        "photo_start": (parse_wake_times(str(raw["photo_start"]))[0] or [(18, 0, 0)])[0][:2],
        "chess_level": raw["chess_level"] if raw["chess_level"] in CHESS_LEVELS else "easiest",
        "alarm": parse_alarm(raw.get("alarm", "")),
    }


def base() -> dict:
    """Device settings (ENV + saved on the server), cached until the next save."""
    with _lock:
        if _cache["eff"] is None:
            _cache["eff"] = _parse_raw(load_raw())
        return _cache["eff"]


_override: contextvars.ContextVar = contextvars.ContextVar("settings_override", default=None)


def get() -> dict:
    """Effective settings: the device's, or inside override() the site visitor's."""
    o = _override.get()
    return {**base(), **o} if o else base()


@contextlib.contextmanager
def override(values: dict | None):
    token = _override.set(values or None)
    try:
        yield
    finally:
        _override.reset(token)


# ---------------------------------------------------------------- public (anonymous) site profile
def public_raw() -> dict:
    """What a site visitor sees by default. Independent of the device's saved settings: city, stop and
    schedule are neutral (central Sofia) so the site doesn't reveal where the owner lives."""
    d = env_defaults()
    d.update(city=os.getenv("PUBLIC_CITY", "Sofia"), city_name=os.getenv("PUBLIC_CITY", "Sofia"),
             lat=float(os.getenv("PUBLIC_LAT", "42.6977")), lon=float(os.getenv("PUBLIC_LON", "23.3219")),
             timezone=os.getenv("PUBLIC_TIMEZONE", "Europe/Sofia"), stop=os.getenv("PUBLIC_STOP", "1289"),
             lines=os.getenv("PUBLIC_LINES", "94,72,204"), wake_times="00:00:01, 08:00, 10:00, 12:00, 18:00", alarm="")
    return d


def visitor_override(q: dict | None) -> dict:
    """Settings for a visitor's request: the public profile + what the browser passed in the URL. Anything unknown or malformed is dropped."""
    q = q or {}
    o = _parse_raw(public_raw())
    for key, name, options in (("lang", "language", i18n.languages()), ("tu", "temp_unit", TEMP_UNITS), ("wu", "wind_unit", WIND_UNITS),
                               ("pu", "pressure_unit", PRESS_UNITS), ("hol", "holidays", HOLIDAY_SETS), ("wm", "weather_model", WEATHER_MODELS)):
        if q.get(key) in options:
            o[name] = q[key]
    try:
        lat, lon = float(q["lat"]), float(q["lon"])
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            o["lat"], o["lon"] = round(lat, 2), round(lon, 2)              # ≈1 km: fewer distinct points in the weather cache
            o["city_name"] = re.sub(r"[<>&\"']", "", str(q.get("cn") or ""))[:40]
    except (KeyError, ValueError, TypeError):
        pass
    name = str(q.get("tz") or "")
    if name and re.fullmatch(r"[A-Za-z_+\-/0-9]{1,48}", name) and get_tz(name):
        o["tz"], o["tz_name"] = get_tz(name), name
    stop = str(q.get("stop") or "")
    if re.fullmatch(r"\d{1,6}", stop):
        o["stop"] = stop
        o["lines"] = []                                                     # lines of the previous stop don't carry over
    lines = [x for x in parse_lines(str(q.get("lines") or "")) if re.fullmatch(r"\w{1,6}", x)][:MAX_LINES]
    if lines:
        o["lines"] = lines
    return o


def tz() -> dt.tzinfo:
    return get()["tz"]


def timezone_suggestions() -> list:
    common = ["Europe/Sofia", "Europe/London", "Europe/Berlin", "Europe/Moscow", "America/New_York",
              "America/Los_Angeles", "Asia/Dubai", "Asia/Tokyo", "Australia/Sydney", "UTC"]
    try:
        return sorted(available_timezones())
    except Exception:  # noqa: BLE001
        return common
