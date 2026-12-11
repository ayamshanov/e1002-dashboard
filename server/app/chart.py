"""SVG charts of temperature (red) and humidity (blue) in the Spectra 6 palette."""
import datetime as dt
import math

from . import settings

RED, BLUE = "#ff0000", "#0000ff"


def _axis(lo, hi):
    """Scale of 4 equal steps that fully contains [lo, hi]: (lower bound, step).
    The step is a "nice" value; the lower bound is a multiple of the step and not above lo."""
    for step in (1, 2, 5, 10, 20, 50, 100):
        low = math.floor(lo / step) * step
        if low + 4 * step >= hi:
            return int(low), step
    return int(math.floor(lo / 100) * 100), 100


def _nice_step(span):
    for st in (1, 2, 5, 10, 20):
        if span / 4 <= st:
            return st
    return 50


def climate_svg(rows, now_ts, U, T, hours=48, w=764, h=285):
    """Temperature (red, left axis) and humidity (blue, right axis, fixed 0–100 % scale)."""
    ml, mr, mt, mb = 50, 54, 22, 26
    pw, ph = w - ml - mr, h - mt - mb
    t0 = now_ts - hours * 3600
    pts = [(ts, t, hu) for ts, t, hu in rows if ts >= t0]
    font = 'font-family="E1002 Sans, DejaVu Sans, Arial, sans-serif"'
    if len(pts) < 2:
        return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" {font}><text x="{w/2}" y="{h/2}" '
                f'text-anchor="middle" font-size="26" fill="#000">{T.no_sensor}</text></svg>')
    tv = [U.tv(p[1]) for p in pts]
    tmin, step = _axis(min(tv), max(tv))
    tmax = tmin + 4 * step

    def x(ts):
        return ml + (ts - t0) / (hours * 3600) * pw

    def yt(v):
        return mt + (1 - (v - tmin) / (tmax - tmin)) * ph

    def yh(v):
        return mt + (1 - v / 100) * ph

    o = [f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" {font}>',
         f'<text x="{ml-6}" y="14" text-anchor="end" font-size="15" font-weight="bold" fill="{RED}">{U.tu}</text>',
         f'<text x="{w-mr+6}" y="14" font-size="15" font-weight="bold" fill="{BLUE}">%</text>']
    for i in range(5):
        y = mt + ph * i / 4
        o.append(f'<line x1="{ml}" x2="{w-mr}" y1="{y:.1f}" y2="{y:.1f}" stroke="#000" stroke-width="1" stroke-dasharray="2 6"/>')
        o.append(f'<text x="{ml-6}" y="{y+5:.1f}" text-anchor="end" font-size="16" font-weight="bold" fill="{RED}">{tmax - step * i}</text>')
        o.append(f'<text x="{w-mr+6}" y="{y+5:.1f}" font-size="16" font-weight="bold" fill="{BLUE}">{100 - 25 * i}</text>')
    step_h = 6 if hours <= 48 else 24
    k = dt.datetime.fromtimestamp(t0, settings.tz()).replace(minute=0, second=0, microsecond=0)
    k += dt.timedelta(hours=(-k.hour) % step_h)
    while k.timestamp() <= now_ts:
        if k.timestamp() >= t0:
            xx = x(k.timestamp())
            lab = k.strftime("%H:%M") if k.hour else k.strftime("%d.%m")
            o.append(f'<line x1="{xx:.1f}" x2="{xx:.1f}" y1="{mt+ph}" y2="{mt+ph+5}" stroke="#000" stroke-width="2"/>')
            o.append(f'<text x="{xx:.1f}" y="{h-5}" text-anchor="middle" font-size="15" fill="#000">{lab}</text>')
        k += dt.timedelta(hours=step_h)
    o.append(f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="none" stroke="#000" stroke-width="2"/>')

    def line(vals, fy, color):
        d = " ".join(f"{x(ts):.1f},{fy(v):.1f}" for ts, v in vals)
        return f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="4" stroke-linejoin="round" stroke-linecap="round"/>'

    o.append(line([(p[0], p[2]) for p in pts], yh, BLUE))
    o.append(line([(p[0], U.tv(p[1])) for p in pts], yt, RED))
    o.append("</svg>")
    return "".join(o)


def meteogram(hourly, now, U, w=488, h=100):
    """Next 24 hours: temperature (dotted line; maximum red, minimum blue), precipitation per 3-hour slot
    (rain is a solid blue bar, snow is hatched), day/night (yellow/black dashes at the bottom edge).
    Icons and wind for every 3 hours are returned as separate slots for the HTML."""
    from . import weather
    start = now.replace(minute=0, second=0, microsecond=0)
    pts = [p for p in hourly if start <= p["dt"] < start + dt.timedelta(hours=24)]
    if len(pts) < 24:
        return None
    ts = [U.tv(p["t"]) for p in pts]
    lo, hi = min(ts), max(ts)
    if hi - lo < 4:
        mid = (hi + lo) / 2
        lo, hi = mid - 2, mid + 2
    top, plot_h = 22, 30         # the curve lives in y=22…52: room above for the maximum label, below for the minimum label
    base = 93                    # baseline of the precipitation bars
    bar_max = 17

    def x(i):
        return (i + 0.5) / 24 * w

    def y(v):
        return top + (1 - (v - lo) / (hi - lo)) * plot_h

    o = [f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="E1002 Sans, DejaVu Sans, Arial, sans-serif">',
         '<defs><pattern id="snow" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
         '<rect width="2.5" height="5" fill="#00f"/></pattern></defs>']
    for i in range(1, 8):                      # 3-hour slot boundaries
        xx = i * 3 / 24 * w
        o.append(f'<line x1="{xx:.1f}" x2="{xx:.1f}" y1="0" y2="{h}" stroke="#000" stroke-width="1" stroke-dasharray="2 5"/>')
    zero = 32 if U.temp == "f" else 0
    if lo < zero < hi:
        o.append(f'<line x1="0" x2="{w}" y1="{y(zero):.1f}" y2="{y(zero):.1f}" stroke="#00f" stroke-width="2" stroke-dasharray="6 5"/>')
        o.append(f'<text x="3" y="{y(zero)-3:.1f}" font-size="13" font-weight="bold" fill="#00f">{zero}°</text>')

    # precipitation per 3-hour slot: 3-hour sum (rain in mm, snow in cm)
    def num(v):
        return f"{v:.0f}" if v >= 10 else f"{v:.1f}"

    for k in range(8):
        seg = pts[3 * k:3 * k + 3]
        liq, snow = sum(p["liq"] for p in seg), sum(p["snow"] for p in seg)
        x0 = k * 3 / 24 * w
        bars = []
        if liq >= 0.1:
            bars.append(("liq", liq, min(liq / 6, 1) * bar_max))
        if snow >= 0.1:
            bars.append(("snow", snow, min(snow / 4, 1) * bar_max))
        two = len(bars) == 2
        bw = 8 if two else 14
        for n, (kind_, val, hgt) in enumerate(bars):
            hgt = max(hgt, 3)
            bx = x0 + (3 + n * 10 if two else 4)
            fill = "#00f" if kind_ == "liq" else "url(#snow)"
            stroke = ' stroke="#00f" stroke-width="1.5"' if kind_ == "snow" else ""
            o.append(f'<rect x="{bx:.1f}" y="{base-hgt:.1f}" width="{bw}" height="{hgt:.1f}" fill="{fill}"{stroke}/>')
            label = num(val) + (U.cm if kind_ == "snow" else "")
            if two:                                   # both kinds at once: two lines right of both bars, rain above snow
                o.append(f'<text class="pl" x="{x0+23:.1f}" y="{base-13 if n == 0 else base-2:.1f}" font-size="10" font-weight="bold" fill="#00f">{label}</text>')
            else:                                     # one kind: label to the right of the bar ("9.9cm" must fit in the slot)
                o.append(f'<text class="pl" x="{bx+bw+3:.1f}" y="{base-2:.1f}" font-size="{11 if kind_ == "snow" else 12}" font-weight="bold" fill="#00f">{label}</text>')

    i = 0
    while i < 24:                              # day = yellow dashes, night = black, at the bottom edge
        night = weather.is_night(pts[i]["dt"] + dt.timedelta(minutes=30))
        j = i
        while j + 1 < 24 and weather.is_night(pts[j + 1]["dt"] + dt.timedelta(minutes=30)) == night:
            j += 1
        o.append(f'<line x1="{i/24*w+1:.1f}" x2="{(j+1)/24*w-1:.1f}" y1="{h-3}" y2="{h-3}" '
                 f'stroke="{"#000" if night else "#ff0"}" stroke-width="2.5" stroke-dasharray="8 4"/>')
        i = j + 1
    d = " ".join(f"{x(i):.1f},{y(ts[i]):.1f}" for i in range(len(pts)))
    o.append(f'<polyline points="{d}" fill="none" stroke="#f00" stroke-width="2.5" stroke-dasharray="8 4" stroke-linejoin="round"/>')
    # extremes: maximum in red (label above the point), coldest time in blue (label below)
    for idx, v, up in ((ts.index(max(ts)), max(ts), True), (ts.index(min(ts)), min(ts), False)):
        color = "#f00" if up else "#00f"
        yy = y(v) - 10 if up else y(v) + 22
        anchor = "start" if x(idx) < 30 else ("end" if x(idx) > w - 30 else "middle")
        o.append(f'<circle cx="{x(idx):.1f}" cy="{y(v):.1f}" r="4.5" fill="#fff" stroke="{color}" stroke-width="3"/>')
        o.append(f'<text x="{x(idx):.1f}" y="{yy:.1f}" text-anchor="{anchor}" font-size="16" font-weight="bold" fill="{color}">{v:.0f}°</text>')
    o.append("</svg>")
    slots = []
    for k in range(8):
        p = pts[3 * k + 1]
        slots.append({"time": p["dt"].strftime("%H"), "kind": p["kind"], "wind": U.w(p["wind"]), "wdir": p["wdir"], "wcss": p["wcss"],
                      "precip": p["precip"], "t": p["t"]})
    return {"svg": "".join(o), "slots": slots}


def hourly_means(rows, since_ts):
    """[(ts, t, h)] -> hourly means (for the weekly chart)."""
    buckets = {}
    for ts, t, h in rows:
        if ts >= since_ts:
            b = buckets.setdefault(ts // 3600, [0.0, 0.0, 0])
            b[0] += t; b[1] += h; b[2] += 1
    return [(k * 3600 + 1800, v[0] / v[2], v[1] / v[2]) for k, v in sorted(buckets.items())]


def month_svg(rows, now_ts, U, T, days=30, w=764, h=140):
    """Daily temperature ranges (red min–max bars) and mean humidity (blue line, 0–100 % scale)."""
    tz = settings.tz()
    ml, mr, mt, mb = 46, 46, 8, 22
    pw, ph = w - ml - mr, h - mt - mb
    font = 'font-family="E1002 Sans, DejaVu Sans, Arial, sans-serif"'
    start = (dt.datetime.fromtimestamp(now_ts, tz).replace(hour=0, minute=0, second=0, microsecond=0)
             - dt.timedelta(days=days - 1))
    byday = {}
    for ts, t, hu in rows:
        d = dt.datetime.fromtimestamp(ts, tz).date()
        if d >= start.date():
            b = byday.setdefault(d, [t, t, 0.0, 0])
            b[0], b[1] = min(b[0], t), max(b[1], t)
            b[2] += hu; b[3] += 1
    if len(byday) < 1 or sum(v[3] for v in byday.values()) < 3:
        return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" {font}><text x="{w/2}" y="{h/2}" text-anchor="middle" '
                f'font-size="22" fill="#000">{T.trend_wait}</text></svg>')
    lows = [U.tv(v[0]) for v in byday.values()]; highs = [U.tv(v[1]) for v in byday.values()]
    tmin, step = _axis(min(lows), max(highs))
    tmax = tmin + 4 * step
    slot = pw / days

    def xc(i):
        return ml + (i + 0.5) * slot

    def yt(v):
        return mt + (1 - (v - tmin) / (tmax - tmin)) * ph

    def yh(v):
        return mt + (1 - v / 100) * ph

    o = [f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" {font}>']
    for i in range(5):
        y = mt + ph * i / 4
        o.append(f'<line x1="{ml}" x2="{w-mr}" y1="{y:.1f}" y2="{y:.1f}" stroke="#000" stroke-width="1" stroke-dasharray="2 6"/>')
        o.append(f'<text x="{ml-5}" y="{y+5:.1f}" text-anchor="end" font-size="14" font-weight="bold" fill="{RED}">{tmax - step * i}</text>')
        o.append(f'<text x="{w-mr+5}" y="{y+5:.1f}" font-size="14" font-weight="bold" fill="{BLUE}">{100 - 25 * i}</text>')
    pts = []
    for i in range(days):
        d = (start + dt.timedelta(days=i)).date()
        if i % 5 == 0 or i == days - 1:
            o.append(f'<text x="{xc(i):.1f}" y="{h-5}" text-anchor="middle" font-size="13" fill="#000">{d.day:02d}.{d.month:02d}</text>')
        v = byday.get(d)
        if not v:
            continue
        lo, hi = yt(U.tv(v[1])), yt(U.tv(v[0]))
        o.append(f'<rect x="{xc(i)-min(slot*0.6, 9)/2:.1f}" y="{lo:.1f}" width="{min(slot*0.6, 9):.1f}" height="{max(hi-lo, 3):.1f}" fill="{RED}"/>')
        pts.append((xc(i), yh(v[2] / v[3])))
    if len(pts) > 1:
        o.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts)}" fill="none" stroke="{BLUE}" stroke-width="3" stroke-linejoin="round"/>')
    elif pts:
        o.append(f'<circle cx="{pts[0][0]:.1f}" cy="{pts[0][1]:.1f}" r="4" fill="{BLUE}"/>')
    o.append(f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="none" stroke="#000" stroke-width="2"/>')
    o.append("</svg>")
    return "".join(o)
