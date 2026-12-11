"""Battery charge from LiPo voltage, and discharge rate."""
from .config import BATTERY_MAH

_CURVE = [(4.20, 100), (4.15, 95), (4.11, 90), (4.08, 85), (4.02, 80), (3.98, 75), (3.95, 70), (3.91, 65),
          (3.87, 60), (3.85, 55), (3.84, 50), (3.82, 45), (3.80, 40), (3.79, 35), (3.77, 30), (3.75, 25),
          (3.73, 20), (3.71, 15), (3.69, 10), (3.61, 5), (3.27, 0)]


def pct_from_voltage(v):
    if v is None:
        return None
    if v >= _CURVE[0][0]:
        return 100.0
    for (v1, p1), (v2, p2) in zip(_CURVE, _CURVE[1:]):
        if v >= v2:
            return round(p2 + (p1 - p2) * (v - v2) / (v1 - v2), 1)
    return 0.0


def estimate(rows):
    """rows: [(ts, v, pct)]. Takes the points after the last charge and fits a linear trend of the percentage."""
    pts = [(ts, pct if pct is not None else pct_from_voltage(v), v) for ts, v, pct in rows]
    pts = [p for p in pts if p[1] is not None]
    if not pts:
        return None
    start = 0
    for i in range(1, len(pts)):          # charging: a clear rise of the percentage
        if pts[i][1] - pts[i - 1][1] > 4:
            start = i
    seg = pts[start:]
    now_pct, now_v = seg[-1][1], seg[-1][2]
    res = {"pct": now_pct, "v": now_v, "since": seg[0][0], "rate_pct_per_day": None,
           "days_left": None, "avg_ma": None, "span_h": round((seg[-1][0] - seg[0][0]) / 3600, 1)}
    if len(seg) >= 4 and seg[-1][0] - seg[0][0] >= 6 * 3600:
        n = len(seg)
        mx = sum(p[0] for p in seg) / n
        my = sum(p[1] for p in seg) / n
        den = sum((p[0] - mx) ** 2 for p in seg)
        slope = sum((p[0] - mx) * (p[1] - my) for p in seg) / den if den else 0   # % per second
        rate = -slope * 86400
        if rate > 0.05:
            res["rate_pct_per_day"] = round(rate, 2)
            res["days_left"] = round(now_pct / rate, 1)
            res["avg_ma"] = round(BATTERY_MAH * rate / 100 / 24, 2)
    return res
