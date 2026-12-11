"""Sofia buses: static GTFS schedule + GTFS-Realtime predictions (trip updates)."""
import csv
import datetime as dt
import io
import logging
import threading
import time
import zipfile

import httpx
from google.transit import gtfs_realtime_pb2

from . import settings
from .config import DATA_DIR, GTFS_STATIC_URL, GTFS_TRIP_UPDATES_URL

log = logging.getLogger("transit")

STATIC_URL = GTFS_STATIC_URL
TU_URL = GTFS_TRIP_UPDATES_URL


# Sofia GTFS headsigns are Bulgarian: "Metrostantsiya X" (metro station) is shortened to "Metro X".
# Written as escapes to keep the source ASCII; this is feed data, not interface text.
_METRO_LONG, _METRO_SHORT = "\u041c\u0435\u0442\u0440\u043e\u0441\u0442\u0430\u043d\u0446\u0438\u044f", "\u041c\u0435\u0442\u0440\u043e"


def _short_headsign(s: str) -> str:
    return s.strip().title().replace(_METRO_LONG, _METRO_SHORT)


MAX_VISITOR_STOPS = 8
_raw_feed = {"at": 0.0, "body": None}          # shared by all instances: at most one request to the city server per 30 s
_feed_lock = threading.Lock()


def _fetch_feed() -> bytes:
    with _feed_lock:
        if _raw_feed["body"] is None or time.time() - _raw_feed["at"] >= 30:
            r = httpx.get(TU_URL, timeout=15)
            r.raise_for_status()
            _raw_feed.update(at=time.time(), body=r.content)
        return _raw_feed["body"]


class Transit:
    def __init__(self, pinned: tuple | None = None):
        self.pinned = pinned          # (stop, lines) for a site visitor; None = the device settings
        self.visitors: dict = {}
        self.lock = threading.Lock()
        self.loaded_at = 0.0
        self.loaded_sig = None
        self.stop_code = None     # settings are applied by configure()
        self.lines = []
        self._inspect = {}
        self.stop_id = None
        self.stop_name = ""
        self.trips = {}          # trip_id -> (line, headsign, service_id)
        self.times = {}          # trip_id -> [seconds since midnight]
        self.service_dates = {}  # service_id -> set(date)
        self.main_head = {}      # line -> usual terminus
        self._tu_at = 0.0
        self._tu = {}

    # ---------- settings ----------
    def configure(self):
        """Picks up the stop and lines from settings; re-reads the schedule when they change."""
        cfg = {"stop": self.pinned[0], "lines": list(self.pinned[1])} if self.pinned else settings.base()
        with self.lock:
            if cfg["stop"] != self.stop_code or cfg["lines"] != self.lines:
                self.stop_code, self.lines = cfg["stop"], list(cfg["lines"])
                self.loaded_at, self.loaded_sig = 0.0, None
                self.trips, self.times, self._tu, self._tu_at = {}, {}, {}, 0.0

    def _zip_file(self):
        """The schedule file. Never downloads here if the file exists: downloading is refresh_zip()'s job (once a day)."""
        p = DATA_DIR / "gtfs.zip"
        if not p.exists():
            self.refresh_zip(force=True)
        return p

    def refresh_zip(self, force: bool = False, today: dt.date | None = None):
        """Once a day after 04:00 local time, asks the city whether the file changed (If-None-Match /
        If-Modified-Since). Unchanged (304): nothing is downloaded. Changed: downloads to a temporary file and swaps it in."""
        import json
        p, meta_p = DATA_DIR / "gtfs.zip", DATA_DIR / "gtfs.meta.json"
        now = dt.datetime.now(settings.tz())
        today = today or now.date()
        try:
            meta = json.loads(meta_p.read_text())
        except Exception:  # noqa: BLE001
            meta = {}
        if not force and p.exists() and (now.hour < 4 or meta.get("checked") == today.isoformat()):
            return False
        headers = {}
        if p.exists() and not force:
            if meta.get("etag"):
                headers["If-None-Match"] = meta["etag"]
            if meta.get("last_modified"):
                headers["If-Modified-Since"] = meta["last_modified"]
        try:
            r = httpx.get(STATIC_URL, timeout=180, follow_redirects=True, headers=headers)
            if r.status_code == 304:
                log.info("GTFS not modified")
            else:
                r.raise_for_status()
                tmp = p.with_suffix(".tmp")
                tmp.write_bytes(r.content)
                tmp.replace(p)
                meta.update(etag=r.headers.get("etag"), last_modified=r.headers.get("last-modified"))
                log.info("GTFS downloaded: %d bytes", len(r.content))
            meta["checked"] = today.isoformat()
            meta_p.write_text(json.dumps(meta))
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("GTFS refresh failed: %s", e)
            if not p.exists():
                raise
            return False

    def inspect_stop(self, code: str):
        """For validation: the stop name and the lines serving it ([(line, number of trips)])."""
        if code in self._inspect:
            return self._inspect[code]
        with zipfile.ZipFile(self._zip_file()) as z:
            def rows(name):
                with z.open(name) as f:
                    yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))
            norm = code.lstrip("0")
            stop = next((r for r in rows("stops.txt")
                         if r["stop_code"].lstrip("0") == norm and r.get("location_type") in ("", "0")), None)
            if not stop:
                self._inspect[code] = None
                return None
            needle = f",{stop['stop_id']},"
            tids = set()
            with z.open("stop_times.txt") as f:
                for raw in io.TextIOWrapper(f, encoding="utf-8"):
                    if needle in raw:
                        tids.add(raw.split(",", 1)[0])
            routes = {r["route_id"]: r["route_short_name"] for r in rows("routes.txt")}
            cnt = {}
            for r in rows("trips.txt"):
                if r["trip_id"] in tids:
                    ln = routes.get(r["route_id"])
                    if ln:
                        cnt[ln] = cnt.get(ln, 0) + 1
        res = {"name": stop["stop_name"].title(), "lines": sorted(cnt.items(), key=lambda x: -x[1])}
        self._inspect[code] = res
        return res

    def for_request(self) -> "Transit":
        """Schedule for the current request: a site visitor may have their own stop, served by a separate instance
        (at most MAX_VISITOR_STOPS); the device settings are left alone."""
        cfg, own = settings.get(), settings.base()
        if cfg["stop"] == own["stop"] and cfg["lines"] == own["lines"]:
            return self
        key = (cfg["stop"], tuple(cfg["lines"]))
        if not key[1]:                                           # stop without lines -> its most frequent lines
            info = self.inspect_stop(cfg["stop"])
            key = (cfg["stop"], tuple(ln for ln, _ in (info or {}).get("lines", [])[:settings.MAX_LINES]))
        t = self.visitors.pop(key, None) or Transit(pinned=key)
        self.visitors[key] = t                                   # most recently used goes last
        while len(self.visitors) > MAX_VISITOR_STOPS:
            self.visitors.pop(next(iter(self.visitors)))
        return t

    # ---------- static ----------
    def ensure_static(self):
        """Parses the file only if it is newer than the parsed one (or nothing is parsed yet). No network."""
        self.configure()
        with self.lock:
            p = self._zip_file()
            sig = p.stat().st_mtime
            if self.trips and self.loaded_sig == sig:
                return
            self._parse(p)
            self.loaded_at, self.loaded_sig = time.time(), sig

    def _parse(self, path):
        t0 = time.time()
        with zipfile.ZipFile(path) as z:
            def rows(name):
                with z.open(name) as f:
                    yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))

            code = (self.stop_code or "").lstrip("0")
            stop = next((r for r in rows("stops.txt")
                         if r["stop_code"].lstrip("0") == code and r.get("location_type") in ("", "0")), None)
            if not stop:
                raise RuntimeError(f"stop {self.stop_code} not found in GTFS")
            self.stop_id, self.stop_name = stop["stop_id"], stop["stop_name"]

            routes = {r["route_id"]: r["route_short_name"] for r in rows("routes.txt")
                      if r["route_short_name"] in self.lines}
            trips = {}
            for r in rows("trips.txt"):
                if r["route_id"] in routes:
                    trips[r["trip_id"]] = (routes[r["route_id"]], r["trip_headsign"], r["service_id"])

            needle = f",{self.stop_id},"
            times = {}
            with z.open("stop_times.txt") as f:
                for raw in io.TextIOWrapper(f, encoding="utf-8"):
                    if needle in raw:
                        parts = raw.split(",")
                        if parts[0] in trips:
                            h, m, s = (int(x) for x in parts[2].split(":"))
                            times.setdefault(parts[0], []).append(h * 3600 + m * 60 + s)

            used = {trips[t][2] for t in times}
            dates = {}
            names = z.namelist()
            if "calendar.txt" in names:
                for r in rows("calendar.txt"):
                    if r["service_id"] not in used:
                        continue
                    d0 = dt.datetime.strptime(r["start_date"], "%Y%m%d").date()
                    d1 = dt.datetime.strptime(r["end_date"], "%Y%m%d").date()
                    wd = [r[k] == "1" for k in ("monday", "tuesday", "wednesday", "thursday",
                                                "friday", "saturday", "sunday")]
                    d = d0
                    s = dates.setdefault(r["service_id"], set())
                    while d <= d1:
                        if wd[d.weekday()]:
                            s.add(d)
                        d += dt.timedelta(days=1)
            if "calendar_dates.txt" in names:
                for r in rows("calendar_dates.txt"):
                    if r["service_id"] in used:
                        d = dt.datetime.strptime(r["date"], "%Y%m%d").date()
                        s = dates.setdefault(r["service_id"], set())
                        (s.add if r["exception_type"] == "1" else s.discard)(d)

        self.trips = {t: v for t, v in trips.items() if t in times}
        cnt = {}
        for line, head, _ in self.trips.values():
            cnt.setdefault(line, {}).setdefault(head, 0)
            cnt[line][head] += 1
        self.main_head = {line: max(h, key=h.get) for line, h in cnt.items()}
        self.times, self.service_dates = times, dates
        log.info("GTFS loaded for stop %s (%s): %d trips in %.1fs",
                 self.stop_id, self.stop_name, len(self.trips), time.time() - t0)

    # ---------- realtime ----------
    def realtime(self):
        if time.time() - self._tu_at < 30:
            return self._tu
        try:
            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(_fetch_feed())
            out = {}
            for e in feed.entity:
                tid = e.trip_update.trip.trip_id
                if tid not in self.trips:
                    continue
                for s in e.trip_update.stop_time_update:
                    if s.stop_id == self.stop_id:
                        t = s.arrival.time or s.departure.time
                        if t:
                            out[tid] = t
            self._tu, self._tu_at = out, time.time()
        except Exception as e:  # noqa: BLE001
            log.warning("trip-updates failed: %s", e)
            self._tu_at = time.time() - 20  # retry in ~10 s
        return self._tu

    # ---------- public ----------
    def arrivals(self, now: dt.datetime, hours: float = 5, limit: int = 12):
        self.ensure_static()
        rt = self.realtime()
        now_ts = now.timestamp()
        end = now_ts + hours * 3600
        first = (now - dt.timedelta(days=1)).date()
        last = (now + dt.timedelta(hours=hours)).date()
        days = [first + dt.timedelta(days=i) for i in range((last - first).days + 1)]
        out = []
        for tid, (line, head, sid) in self.trips.items():
            active = self.service_dates.get(sid, ())
            for d in days:
                if d not in active:
                    continue
                base = dt.datetime.combine(d, dt.time(0), settings.tz())
                for secs in self.times[tid]:
                    sched = (base + dt.timedelta(seconds=secs)).timestamp()
                    t, live = sched, False
                    r = rt.get(tid)
                    if r and abs(r - sched) < 4 * 3600:
                        t, live = float(r), True
                    if now_ts - 60 <= t <= end:
                        out.append({"line": line, "headsign": _short_headsign(head), "ts": t,
                                    "variant": head != self.main_head.get(line),
                                    "sched": sched, "live": live,
                                    "time": dt.datetime.fromtimestamp(t, settings.tz()).strftime("%H:%M"),
                                    "in_min": max(0, round((t - now_ts) / 60))})
        out.sort(key=lambda a: a["ts"])
        return out[:limit]


transit = Transit()
