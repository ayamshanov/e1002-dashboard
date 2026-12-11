"""Night tab: sky map (SVG) and template data. Computed locally without network (cloud cover comes from the cached forecast)."""
import datetime as dt
import math

from astral import LocationInfo
from astral.sun import sun as astral_sun

from . import sky
from . import skydata as D

S = 372                    # side of the square map, px
CX = CY = S / 2
R = 166                    # horizon radius


def _proj(alt: float, az: float):
    """Azimuthal equidistant projection: zenith in the centre, north up, east on the left (looking up)."""
    r = R * (90.0 - alt) / 90.0
    a = math.radians(az)
    return CX - r * math.sin(a), CY - r * math.cos(a)


def view_time(now: dt.datetime, lat: float, lon: float):
    """(map time, end of night, is it night now). During the day the evening sky of the same day is shown."""
    try:
        s = astral_sun(LocationInfo(latitude=lat, longitude=lon).observer, date=now.date(), tzinfo=now.tzinfo)
        tomorrow = astral_sun(LocationInfo(latitude=lat, longitude=lon).observer, date=now.date() + dt.timedelta(days=1), tzinfo=now.tzinfo)
    except ValueError:                       # polar day/night: use 'now'
        return now, now + dt.timedelta(hours=8), True
    if now <= s["dawn"]:
        return now, s["dawn"], True
    if now >= s["dusk"]:
        return now, tomorrow["dawn"], True
    return s["dusk"] + dt.timedelta(minutes=40), tomorrow["dawn"], False


def moon_icon(cx, cy, r, illum, waxing, stroke="#000", dark="#000", lit="#fff", sw=2.0) -> str:
    """Moon disc with its lit part. Northern hemisphere: a waxing Moon is lit on the right."""
    k = abs(1 - 2 * illum) * r
    sweep = 0 if illum < 0.5 else 1
    path = f"M{cx:.1f} {cy - r:.1f} A{r} {r} 0 0 1 {cx:.1f} {cy + r:.1f} A{k:.2f} {r} 0 0 {sweep} {cx:.1f} {cy - r:.1f} Z"
    g = f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" fill="{dark}" stroke="{stroke}" stroke-width="{sw}"/>'
    if illum > 0.02:
        g += f'<path d="{path}" fill="{lit}"/>'
    if not waxing:
        g = f'<g transform="translate({2 * cx:.1f} 0) scale(-1 1)">{g}</g>'
    return g


def phase_key(illum: float, waxing: bool) -> str:
    if illum < 0.03:
        return "moon_new"
    if illum > 0.97:
        return "moon_full"
    if 0.4 <= illum <= 0.6:
        return "moon_first_q" if waxing else "moon_last_q"
    if illum < 0.5:
        return "moon_wax_cres" if waxing else "moon_wan_cres"
    return "moon_wax_gib" if waxing else "moon_wan_gib"


class _Labels:
    """Places labels without overlaps by trying positions around the point."""

    def __init__(self):
        self.boxes = []
        self.out = []

    def put(self, x, y, text, color, size=11, weight=700, prefer="r", bold_halo=True):
        w, h = 0.62 * size * len(text), size + 1
        spots = {"r": (7, 4), "l": (-7 - w, 4), "u": (-w / 2, -8), "d": (-w / 2, size + 5)}
        order = [prefer] + [k for k in "rldu" if k != prefer]
        for k in order:
            for shift in (0, -12, 12, -24, 24, -36, 36):
                dx, dy = spots[k]
                bx, by = x + dx + shift, y + dy - h + 3
                if any(math.hypot(cx_ - CX, cy_ - CY) > R - 5 for cx_ in (bx, bx + w) for cy_ in (by, by + h)):
                    continue
                if any(bx < b[0] + b[2] and bx + w > b[0] and by < b[1] + b[3] and by + h > b[1] for b in self.boxes):
                    continue
                self.boxes.append((bx, by, w, h))
                self.out.append(f'<text x="{bx:.1f}" y="{by + h - 3:.1f}" fill="{color}" font-size="{size}" font-weight="{weight}" '
                                f'stroke="#000" stroke-width="3" paint-order="stroke">{text}</text>')
                return True
        return False


def _compass(az: float, T_) -> str:
    return T_.compass[int(((az + 22.5) % 360) // 45)]


def _fmt(t: dt.datetime) -> str:
    return t.strftime("%H:%M")


def build(now: dt.datetime, lat: float, lon: float, T_, hourly=None) -> dict:
    def name(group: str, key: str) -> str:
        return T_.get(f"sky.{group}.{key}", key)

    vt, dawn, tonight = view_time(now, lat, lon)
    hours = max(1.0, (dawn - vt).total_seconds() / 3600)

    # ---- positions ----
    stars = {}
    for k, s in D.STARS.items():
        ra, dec = sky.precess_star(s["ra"], s["dec"], vt)
        alt, az = sky.horizontal(ra, dec, vt, lat, lon)
        stars[k] = (alt, az)
    dso = {}
    for k, (h, m, dec) in D.DSO.items():
        ra, dec2 = sky.precess_star((h + m / 60) * 15, dec, vt)
        dso[k] = sky.horizontal(ra, dec2, vt, lat, lon)
    malt, maz, mo = sky.moon_horizontal(vt, lat, lon)
    planets = []
    for n in sky.PLANETS:
        p = sky.planet(n, vt)
        alt, az = sky.horizontal(p["ra"], p["dec"], vt, lat, lon)
        planets.append({"id": n, "alt": alt, "az": az, "p": p})

    # ---- SVG ----
    g = [f'<clipPath id="sk"><circle cx="{CX}" cy="{CY}" r="{R}"/></clipPath>',
         f'<circle cx="{CX}" cy="{CY}" r="{R}" fill="#000"/><g clip-path="url(#sk)">']
    for alt in (30, 60):
        g.append(f'<circle cx="{CX}" cy="{CY}" r="{R * (90 - alt) / 90:.1f}" fill="none" stroke="#00f" stroke-width="1.5" stroke-dasharray="2 6"/>')
    lab = _Labels()
    for c in sky.PLANETS:       # reserve room for the bodies so star labels don't cover them
        pl = next(x for x in planets if x["id"] == c)
        if pl["alt"] > 0:
            x, y = _proj(pl["alt"], pl["az"])
            lab.boxes.append((x - 8, y - 8, 16, 16))
    if malt > -1:
        x, y = _proj(malt, maz)
        lab.boxes.append((x - 11, y - 11, 22, 22))
    # constellation lines
    for chains in D.CONSTELLATIONS.values():
        for chain in chains:
            for a, b in zip(chain, chain[1:]):
                (aa, za), (ab, zb) = stars[a], stars[b]
                if aa > 0 and ab > 0:
                    (x1, y1), (x2, y2) = _proj(aa, za), _proj(ab, zb)
                    g.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#00f" stroke-width="2"/>')
    # stars
    for k, s in D.STARS.items():
        alt, az = stars[k]
        if alt <= 0:
            continue
        x, y = _proj(alt, az)
        r = 1.5 + max(0.0, 2.6 - s["mag"]) * 0.85
        g.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{D.STAR_COLOR.get(k, "#fff")}"/>')
    # deep-sky objects
    for k in D.DSO:
        alt, az = dso[k]
        if alt <= 3:
            continue
        x, y = _proj(alt, az)
        g.append(f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="6" ry="{3.5 if k == "m31" else 6}" fill="none" stroke="#fff" stroke-width="1.5" '
                 f'transform="rotate({-35 if k == "m31" else 0} {x:.1f} {y:.1f})"/>')
        lab.put(x, y, name("deep_sky", k), "#fff", 10, 700, "d")
    # labels of bright stars
    for k, s in sorted(D.STARS.items(), key=lambda kv: kv[1]["mag"]):
        if s["mag"] <= 1.7 and stars[k][0] > 6:
            x, y = _proj(*stars[k])
            lab.put(x, y, name("stars", k), D.STAR_COLOR.get(k, "#fff"), 10, 700)
    # planets and the Moon
    for pl in planets:
        if pl["alt"] > 0 and pl["p"]["elong"] > 8:
            x, y = _proj(pl["alt"], pl["az"])
            col = D.PLANET_COLOR[pl["id"]]
            g.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.5" fill="{col}" stroke="#000" stroke-width="1.5"/>')
            g.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8.5" fill="none" stroke="{col}" stroke-width="1.5"/>')
            lab.put(x, y, name("planets", pl["id"]), col, 12, 800, "r")
    if malt > -1:
        x, y = _proj(malt, maz)
        g.append(moon_icon(x, y, 9, mo["illum"], mo["waxing"], stroke="#ff0", dark="#000", lit="#ff0", sw=1.5))
        lab.put(x, y, T_.moon, "#ff0", 12, 800, "r")
    g.extend(lab.out)
    g.append("</g>")
    g.append(f'<circle cx="{CX}" cy="{CY}" r="{R}" fill="none" stroke="#000" stroke-width="3"/>')
    for txt, x, y in ((T_.compass[0], CX, 15), (T_.compass[4], CX, S - 4), (T_.compass[2], 8, CY + 6), (T_.compass[6], S - 8, CY + 6)):
        g.append(f'<text x="{x}" y="{y}" text-anchor="middle" font-size="16" font-weight="800" fill="#000">{txt}</text>')
    svg = f'<svg width="{S}" height="{S}" viewBox="0 0 {S} {S}" font-family="E1002 Sans, DejaVu Sans, sans-serif">{"".join(g)}</svg>'

    # ---- Moon ----
    mrise, mset = sky.rise_set("moon", vt - dt.timedelta(hours=2), lat, lon, hours=26)
    moon = {"icon": moon_icon(28, 28, 25, mo["illum"], mo["waxing"], sw=3), "pct": round(mo["illum"] * 100),
            "phase": T_[phase_key(mo["illum"], mo["waxing"])], "rise": _fmt(mrise.astimezone(now.tzinfo)) if mrise else None,
            "set": _fmt(mset.astimezone(now.tzinfo)) if mset else None, "up": malt > 0,
            "const": name("zodiac", sky.zodiac(mo["ecl_lon"], vt))}

    # ---- planets ----
    rows = []
    for pl in planets:
        p = pl["p"]
        if p["elong"] < 12:
            continue
        rise, set_ = sky.rise_set(pl["id"], vt, lat, lon, hours=hours)
        if pl["alt"] > 3:
            when = ("till", _fmt(set_.astimezone(now.tzinfo))) if set_ else ("all", "")
            az = pl["az"]
        elif rise and (dawn - rise).total_seconds() > 2400:
            when, az = ("from", _fmt(rise.astimezone(now.tzinfo))), sky.body_alt_az(pl["id"], rise, lat, lon)[1]
        else:
            continue
        rows.append({"id": pl["id"], "up": pl["alt"] > 3, "name": name("planets", pl["id"]), "color": D.PLANET_COLOR[pl["id"]], "mag": p["mag"],
                     "const": name("zodiac", sky.zodiac(p["ecl_lon"], vt)), "dir": _compass(az, T_),
                     "when": ({"till": T_.msg("sky_till", t=when[1]), "from": T_.msg("sky_from", t=when[1]), "all": T_.sky_all_night})[when[0]]})
    rows.sort(key=lambda r: (not r["up"], r["mag"]))

    # ---- events ----
    today = now.date()
    tz = now.tzinfo
    ev = []
    for key, target in (("ev_full", 180), ("ev_new", 0)):
        t = sky.next_phase(vt, target)
        if t:
            ev.append((t.astimezone(tz).date(), T_[key], ""))
    for sid, mo_, d_, zhr in D.SHOWERS:
        for y in (today.year, today.year + 1):
            day = dt.date(y, mo_, d_)
            if day >= today:
                if (day - today).days <= 45:
                    ev.append((day, name("meteor_showers", sid), T_.msg("ev_zhr", n=zhr)))
                break
    for y, m, d_, kind in D.ECLIPSES:
        day = dt.date(y, m, d_)
        if 0 <= (day - today).days <= 120:
            ev.append((day, name("eclipses", kind), ""))
    for target, key in ((0, "ev_spring"), (90, "ev_summer"), (180, "ev_autumn"), (270, "ev_winter")):
        t = sky.next_sun_lon(vt, target)
        if t and (t.astimezone(tz).date() - today).days <= 60:
            ev.append((t.astimezone(tz).date(), T_[key], ""))
    ev.sort(key=lambda e: e[0])
    events = [{"date": T_.date_short(d), "title": t, "note": n, "in_days": (d - today).days} for d, t, n in ev[:3]]

    # ---- cloud cover tonight ----
    cloud = None
    vals = [h.get("cloud") for h in (hourly or []) if vt - dt.timedelta(hours=1) <= h["dt"] <= dawn and h.get("cloud") is not None]
    if vals:
        cloud = round(sum(vals) / len(vals))

    # ---- fact ----
    up = {k: v[0] for k, v in stars.items()}
    up.update({k: v[0] for k, v in dso.items()})
    up["moon"] = malt
    up.update({pl["id"]: pl["alt"] for pl in planets if pl["p"]["elong"] > 12})
    up["cassiopeia"] = stars["schedar"][0]
    cand = [f for f in D.FACT_SUBJECTS if up.get(f, -90) > 10]
    pool = cand or D.FACT_SUBJECTS
    f = pool[vt.timetuple().tm_yday % len(pool)]
    group = ("stars" if f in D.STARS else "deep_sky" if f in D.DSO else "planets" if f in D.PLANET_COLOR
             else "constellations" if f in D.CONSTELLATIONS else None)
    subject = T_.moon if f == "moon" else name(group, f) if group else ""
    fact = {"subject": subject, "text": name("facts", f)}

    return {"svg": svg, "view": _fmt(vt), "tonight": tonight, "moon": moon, "planets": rows[:4], "events": events,
            "cloud": cloud, "fact": fact}
