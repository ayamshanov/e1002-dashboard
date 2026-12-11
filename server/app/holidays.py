"""Bulgarian public holidays, computed without external data: fixed dates plus Orthodox Easter."""
import datetime as dt

D = dt.date

# Holiday names live in the locale files (group "holidays", keyed like the names below).

# (month, day, name key, day off)
FIXED = [
    (1, 1, "new_year", True),
    (3, 3, "liberation", True),
    (5, 1, "labour", True),
    (5, 6, "george", True),
    (5, 24, "letters", False),
    (9, 6, "unification", True),
    (9, 22, "independence", True),
    (11, 1, "revival", False),
    (12, 24, "xmas_eve", True),
    (12, 25, "xmas", True),
    (12, 26, "xmas", True),
]


def orthodox_easter(year: int) -> dt.date:
    """Meeus algorithm (Julian calendar) + 13 days, valid for 1900–2099."""
    a, b, c = year % 4, year % 7, year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return D(year, month, day + 1) + dt.timedelta(days=13)


def holidays(year: int) -> dict:
    """date -> {"name", "off"}; off=True means a non-working day."""
    out = {D(year, m, d): {"name": n, "off": off} for m, d, n, off in FIXED}
    e = orthodox_easter(year)
    for delta, name in ((-2, "good_friday"), (-1, "holy_saturday"), (0, "easter"), (1, "easter_monday")):
        out[e + dt.timedelta(days=delta)] = {"name": name, "off": True}
    # a holiday on Sat/Sun makes the next working day a day off too (except the Easter days)
    for day, h in sorted(out.items()):
        if h["off"] and day.weekday() >= 5 and h["name"] not in ("good_friday", "holy_saturday", "easter", "easter_monday"):
            nxt = day + dt.timedelta(days=1)
            while nxt.weekday() >= 5 or (nxt in out and out[nxt]["off"]):
                nxt += dt.timedelta(days=1)
            out.setdefault(nxt, {"name": "off_for", "off": True, "arg": f"{day.day}.{day.month:02d}"})
    return out


def all_holidays(today: dt.date, region: str = "bg") -> dict:
    out = {}
    if region == "none":
        return out
    for y in (today.year, today.year + 1):
        out.update(holidays(y))
    return out


def display_name(h: dict, T) -> str:
    """Holiday name in the interface language."""
    if h["name"] == "off_for":
        return T.get("holidays.off_for").format(d=h["arg"])
    return T.get("holidays." + h["name"], h["name"])


def upcoming(today: dt.date, T, region: str = "bg", limit: int = 6, horizon: int = 120) -> list:
    """The coming weekend and holidays; consecutive days with the same name merge into one range."""
    hol = all_holidays(today, region)
    items = []
    if today.weekday() == 6:
        sat, sun_ = today, today
    else:
        sat = today + dt.timedelta(days=(5 - today.weekday()) % 7)
        sun_ = sat + dt.timedelta(days=1)
    items.append({"start": sat, "end": sun_, "name": "weekend", "off": True, "weekend": True})
    for i in range(horizon):
        d = today + dt.timedelta(days=i)
        h = hol.get(d)
        if not h:
            continue
        label = (h["name"], h.get("arg"))
        if items[-1].get("label") == label and not items[-1].get("weekend") and (d - items[-1]["end"]).days == 1:
            items[-1]["end"] = d
        else:
            items.append({"start": d, "end": d, "name": h["name"], "off": h["off"], "label": label, "h": h})
    # skip the weekend entry when those days are already part of a holiday
    hol_items = [i for i in items if not i.get("weekend")]
    items = [i for i in items if not i.get("weekend") or not any(h["start"] <= i["end"] and h["end"] >= i["start"] for h in hol_items)]
    items.sort(key=lambda x: x["start"])
    out = []
    for it in items[:limit]:
        s, e = it["start"], it["end"]
        date = T.date_span(s, e)
        name = T.weekend if it.get("weekend") else display_name(it["h"], T)
        wds = T.weekdays_short
        out.append({"date": date, "name": name, "off": it["off"], "weekend": it.get("weekend", False),
                    "wd": wds[s.weekday()] if s == e else f"{wds[s.weekday()]}–{wds[e.weekday()]}",
                    "in_days": max((s - today).days, 0)})
    return out
