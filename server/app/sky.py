"""Celestial mechanics for the Night tab: Sun, Moon, planets, phase, horizontal coordinates, rise/set.

No external data or dependencies. Planets use simplified Keplerian elements (P. Schlyter), the Moon its main
perturbations: accuracy is about an arcminute, plenty for a 372 px map and times shown to the minute.
All functions are pure: time is passed explicitly, no time zone is needed (aware datetime -> UTC).
"""
import datetime as dt
import math

D2R = math.pi / 180.0
R2D = 180.0 / math.pi
PLANETS = ("mercury", "venus", "mars", "jupiter", "saturn")


def _sin(x): return math.sin(x * D2R)
def _cos(x): return math.cos(x * D2R)
def _rev(x): return x % 360.0


def jd(t: dt.datetime) -> float:
    return t.timestamp() / 86400.0 + 2440587.5


def _day(t: dt.datetime) -> float:
    """Days since 2000 Jan 0.0 (epoch of the elements)."""
    return jd(t) - 2451543.5


def _kepler(M: float, e: float) -> float:
    """Eccentric anomaly (degrees) from the mean anomaly."""
    E = M + e * R2D * _sin(M) * (1 + e * _cos(M))
    for _ in range(8):
        d = (E - e * R2D * _sin(E) - M) / (1 - e * _cos(E))
        E -= d
        if abs(d) < 1e-7:
            break
    return E


def _orbit(M: float, e: float, a: float):
    """(distance, true anomaly°) on the orbit."""
    E = _kepler(M, e)
    xv, yv = a * (_cos(E) - e), a * math.sqrt(1 - e * e) * _sin(E)
    return math.hypot(xv, yv), _rev(math.atan2(yv, xv) * R2D)


def _ecl(d: float) -> float:
    return 23.4393 - 3.563e-7 * d


def sun(t: dt.datetime) -> dict:
    d = _day(t)
    w = 282.9404 + 4.70935e-5 * d
    e = 0.016709 - 1.151e-9 * d
    M = _rev(356.0470 + 0.9856002585 * d)
    r, v = _orbit(M, e, 1.0)
    lon = _rev(v + w)
    return {"lon": lon, "r": r, "x": r * _cos(lon), "y": r * _sin(lon), "M": M, "L": _rev(M + w)}


def _equatorial(x, y, z, d):
    ec = _ecl(d)
    ye, ze = y * _cos(ec) - z * _sin(ec), y * _sin(ec) + z * _cos(ec)
    return _rev(math.atan2(ye, x) * R2D), math.atan2(ze, math.hypot(x, ye)) * R2D


_EL = {
    "mercury": lambda d: (48.3313 + 3.24587e-5 * d, 7.0047 + 5.00e-8 * d, 29.1241 + 1.01444e-5 * d, 0.387098,
                          0.205635 + 5.59e-10 * d, 168.6562 + 4.0923344368 * d),
    "venus": lambda d: (76.6799 + 2.46590e-5 * d, 3.3946 + 2.75e-8 * d, 54.8910 + 1.38374e-5 * d, 0.723330,
                        0.006773 - 1.302e-9 * d, 48.0052 + 1.6021302244 * d),
    "mars": lambda d: (49.5574 + 2.11081e-5 * d, 1.8497 - 1.78e-8 * d, 286.5016 + 2.92961e-5 * d, 1.523688,
                       0.093405 + 2.516e-9 * d, 18.6021 + 0.5240207766 * d),
    "jupiter": lambda d: (100.4542 + 2.76854e-5 * d, 1.3030 - 1.557e-7 * d, 273.8777 + 1.64505e-5 * d, 5.20256,
                          0.048498 + 4.469e-9 * d, 19.8950 + 0.0830853001 * d),
    "saturn": lambda d: (113.6634 + 2.38980e-5 * d, 2.4886 - 1.081e-7 * d, 339.3939 + 2.97661e-5 * d, 9.55475,
                         0.055546 - 9.499e-9 * d, 316.9670 + 0.0334442282 * d),
}
_MAG = {"mercury": (-0.36, 0.027), "venus": (-4.34, 0.013), "mars": (-1.51, 0.016),
        "jupiter": (-9.25, 0.014), "saturn": (-9.0, 0.044)}


def planet(name: str, t: dt.datetime) -> dict:
    """Planet position: ra/dec (degrees, equator of date), distances, phase, magnitude (rough)."""
    d = _day(t)
    N, i, w, a, e, M = _EL[name](d)
    M = _rev(M)
    r, v = _orbit(M, e, a)
    vw = v + w
    xh = r * (_cos(N) * _cos(vw) - _sin(N) * _sin(vw) * _cos(i))
    yh = r * (_sin(N) * _cos(vw) + _cos(N) * _sin(vw) * _cos(i))
    zh = r * _sin(vw) * _sin(i)
    lon, lat = _rev(math.atan2(yh, xh) * R2D), math.atan2(zh, math.hypot(xh, yh)) * R2D
    if name in ("jupiter", "saturn"):                     # mutual perturbations of the giants
        Mj, Ms = _rev(19.8950 + 0.0830853001 * d), _rev(316.9670 + 0.0334442282 * d)
        if name == "jupiter":
            lon += (-0.332 * _sin(2 * Mj - 5 * Ms - 67.6) - 0.056 * _sin(2 * Mj - 2 * Ms + 21) + 0.042 * _sin(3 * Mj - 5 * Ms + 21)
                    - 0.036 * _sin(Mj - 2 * Ms) + 0.022 * _cos(Mj - Ms) + 0.023 * _sin(2 * Mj - 3 * Ms + 52) - 0.016 * _sin(Mj - 5 * Ms - 69))
        else:
            lon += (0.812 * _sin(2 * Mj - 5 * Ms - 67.6) - 0.229 * _cos(2 * Mj - 4 * Ms - 2) + 0.119 * _sin(Mj - 2 * Ms - 3)
                    + 0.046 * _sin(2 * Mj - 6 * Ms - 69) + 0.014 * _sin(Mj - 3 * Ms + 32))
            lat += -0.020 * _cos(2 * Mj - 4 * Ms - 2) + 0.018 * _sin(2 * Mj - 6 * Ms - 49)
    xh, yh, zh = r * _cos(lat) * _cos(lon), r * _cos(lat) * _sin(lon), r * _sin(lat)
    s = sun(t)
    xg, yg, zg = xh + s["x"], yh + s["y"], zh
    R = math.sqrt(xg * xg + yg * yg + zg * zg)
    ra, dec = _equatorial(xg, yg, zg, d)
    fv = math.acos(max(-1, min(1, (r * r + R * R - s["r"] ** 2) / (2 * r * R)))) * R2D
    elong = math.acos(max(-1, min(1, (s["r"] ** 2 + R * R - r * r) / (2 * s["r"] * R)))) * R2D
    m0, k = _MAG[name]
    return {"ra": ra, "dec": dec, "dist": R, "elong": elong, "phase_angle": fv,
            "mag": m0 + 5 * math.log10(r * R) + k * fv, "ecl_lon": _rev(math.atan2(yg, xg) * R2D)}


def moon(t: dt.datetime) -> dict:
    d = _day(t)
    N = _rev(125.1228 - 0.0529538083 * d)
    i = 5.1454
    w = _rev(318.0634 + 0.1643573223 * d)
    a, e = 60.2666, 0.054900
    M = _rev(115.3654 + 13.0649929509 * d)
    r, v = _orbit(M, e, a)
    vw = v + w
    xh = r * (_cos(N) * _cos(vw) - _sin(N) * _sin(vw) * _cos(i))
    yh = r * (_sin(N) * _cos(vw) + _cos(N) * _sin(vw) * _cos(i))
    zh = r * _sin(vw) * _sin(i)
    lon, lat = _rev(math.atan2(yh, xh) * R2D), math.atan2(zh, math.hypot(xh, yh)) * R2D
    s = sun(t)
    Ms, Mm = s["M"], M
    Lm = N + w + M
    D = Lm - s["L"]
    F = Lm - N
    lon += (-1.274 * _sin(Mm - 2 * D) + 0.658 * _sin(2 * D) - 0.186 * _sin(Ms) - 0.059 * _sin(2 * Mm - 2 * D)
            - 0.057 * _sin(Mm - 2 * D + Ms) + 0.053 * _sin(Mm + 2 * D) + 0.046 * _sin(2 * D - Ms) + 0.041 * _sin(Mm - Ms)
            - 0.035 * _sin(D) - 0.031 * _sin(Mm + Ms) - 0.015 * _sin(2 * F - 2 * D) + 0.011 * _sin(Mm - 4 * D))
    lat += (-0.173 * _sin(F - 2 * D) - 0.055 * _sin(Mm - F - 2 * D) - 0.046 * _sin(Mm + F - 2 * D)
            + 0.033 * _sin(F + 2 * D) + 0.017 * _sin(2 * Mm + F))
    r += -0.58 * _cos(Mm - 2 * D) - 0.46 * _cos(2 * D)
    lon = _rev(lon)
    x, y, z = r * _cos(lat) * _cos(lon), r * _cos(lat) * _sin(lon), r * _sin(lat)
    ra, dec = _equatorial(x, y, z, d)
    diff = _rev(lon - s["lon"])
    elong = math.acos(_cos(diff) * _cos(lat)) * R2D
    return {"ra": ra, "dec": dec, "dist_er": r, "ecl_lon": lon, "elong": elong,
            "illum": (1 - math.cos(elong * D2R)) / 2, "waxing": diff < 180.0, "age_angle": diff}


# ---------- horizontal coordinates ----------
def lst(t: dt.datetime, lon: float) -> float:
    """Local sidereal time (degrees)."""
    return _rev(280.46061837 + 360.98564736629 * (jd(t) - 2451545.0) + lon)


def horizontal(ra: float, dec: float, t: dt.datetime, lat: float, lon: float):
    """(altitude°, azimuth° from north towards east) without refraction."""
    ha = lst(t, lon) - ra
    alt = math.asin(_sin(dec) * _sin(lat) + _cos(dec) * _cos(lat) * _cos(ha)) * R2D
    az = _rev(math.atan2(-_cos(dec) * _sin(ha), _sin(dec) * _cos(lat) - _cos(dec) * _sin(lat) * _cos(ha)) * R2D)
    return alt, az


def precess_star(ra: float, dec: float, t: dt.datetime):
    """Star coordinates J2000 -> epoch of date (simplified, good for decades)."""
    yrs = (jd(t) - 2451545.0) / 365.25
    m, n = 3.07496 * 15 / 3600.0, 1.33621 * 15 / 3600.0     # °/year
    ra_ = ra + (m + n * _sin(ra) * math.tan(dec * D2R)) * yrs
    dec_ = dec + n * _cos(ra) * yrs
    return ra_, dec_


def moon_horizontal(t: dt.datetime, lat: float, lon: float):
    """Moon altitude corrected for diurnal parallax (about 1°; otherwise moonrise comes late)."""
    m = moon(t)
    alt, az = horizontal(m["ra"], m["dec"], t, lat, lon)
    par = math.asin(1 / m["dist_er"]) * R2D
    return alt - par * _cos(alt), az, m


def body_alt_az(name: str, t: dt.datetime, lat: float, lon: float):
    if name == "moon":
        a, z, _ = moon_horizontal(t, lat, lon)
        return a, z
    if name == "sun":
        s = sun(t)
        ra, dec = _equatorial(s["x"], s["y"], 0.0, _day(t))
        return horizontal(ra, dec, t, lat, lon)
    p = planet(name, t)
    return horizontal(p["ra"], p["dec"], t, lat, lon)


def rise_set(name: str, t0: dt.datetime, lat: float, lon: float, hours: float = 24, step_min: int = 6):
    """Next rise and set of a body within [t0, t0+hours] (datetime or None)."""
    thr = -0.83 if name in ("moon", "sun") else -0.57
    rise = set_ = None
    prev_t, prev_a = t0, body_alt_az(name, t0, lat, lon)[0] - thr
    n = int(hours * 60 / step_min)
    for k in range(1, n + 1):
        t = t0 + dt.timedelta(minutes=step_min * k)
        a = body_alt_az(name, t, lat, lon)[0] - thr
        if prev_a < 0 <= a and rise is None:
            rise = prev_t + (t - prev_t) * (-prev_a / (a - prev_a))
        if prev_a >= 0 > a and set_ is None:
            set_ = prev_t + (t - prev_t) * (prev_a / (prev_a - a))
        prev_t, prev_a = t, a
        if rise and set_:
            break
    return rise, set_


# ---------- phases and zodiac constellations ----------
def next_phase(t: dt.datetime, target: float):
    """Time of the next new moon (target=0) or full moon (180) after t: 1 h steps, then refinement."""
    def diff(x):
        m, s = moon(x)["ecl_lon"], sun(x)["lon"]
        return _rev(m - s - target + 180) - 180        # (-180, 180]; crossing 0 upwards
    a, da = t, diff(t)
    for _ in range(24 * 40):
        b = a + dt.timedelta(hours=1)
        db_ = diff(b)
        if da < 0 <= db_ and abs(da) < 90:
            lo, hi = a, b
            for _ in range(20):
                mid = lo + (hi - lo) / 2
                lo, hi = (mid, hi) if diff(mid) < 0 else (lo, mid)
            return hi
        a, da = b, db_
    return None


# constellation boundary -> start, J2000 ecliptic longitude (°)
ZODIAC = [(28.7, "aries"), (53.5, "taurus"), (90.4, "gemini"), (117.5, "cancer"), (138.2, "leo"), (173.9, "virgo"),
          (217.8, "libra"), (241.1, "scorpius"), (247.7, "ophiuchus"), (266.6, "sagittarius"), (299.7, "capricornus"),
          (327.9, "aquarius"), (351.6, "pisces")]


def zodiac(ecl_lon: float, t: dt.datetime) -> str:
    """Constellation containing the ecliptic longitude of date (approximate, ±0.5° at the boundaries)."""
    lon = _rev(ecl_lon - 0.01397 * (jd(t) - 2451545.0) / 365.25)   # precession ≈ 0.01397°/year
    name = "pisces"
    for start, n in ZODIAC:
        if lon >= start:
            name = n
    return name


def next_sun_lon(t: dt.datetime, target: float):
    """Next moment the Sun's longitude equals target (0 = March equinox, 90 = June solstice…)."""
    def diff(x):
        return _rev(sun(x)["lon"] - target + 180) - 180
    a, da = t, diff(t)
    for _ in range(400):
        b = a + dt.timedelta(days=1)
        db_ = diff(b)
        if da < 0 <= db_ and abs(da) < 90:
            lo, hi = a, b
            for _ in range(20):
                mid = lo + (hi - lo) / 2
                lo, hi = (mid, hi) if diff(mid) < 0 else (lo, mid)
            return hi
        a, da = b, db_
    return None
