import datetime as dt

from app.transit import Transit
from tests.conftest import NOW, TZ


def _transit(rt=None):
    t = Transit()
    t.stop_code, t.lines = "1", ["7"]
    t.trips = {"A": ("7", "CENTRE", "S1"), "B": ("7", "STATION", "S1"), "C": ("7", "CENTRE", "S2")}
    d = NOW.date()
    t.times = {"A": [21 * 3600 + 45 * 60], "B": [22 * 3600 + 10 * 60], "C": [22 * 3600]}
    t.service_dates = {"S1": {d}, "S2": {d + dt.timedelta(days=1)}}   # C has no trip today
    t.main_head = {"7": "CENTRE"}
    t.loaded_at = 10 ** 12
    t.ensure_static = lambda **k: None
    t.realtime = lambda: rt or {}
    return t


def test_arrivals_sorted_filtered_by_service_day():
    got = _transit().arrivals(NOW, hours=5)
    assert [a["time"] for a in got] == ["21:45", "22:10"]       # trip C doesn't run today
    assert not any(a["live"] for a in got)


def test_realtime_overrides_schedule_and_marks_live():
    sched = dt.datetime.combine(NOW.date(), dt.time(21, 45), TZ).timestamp()
    got = _transit({"A": sched + 7 * 60}).arrivals(NOW, hours=5)
    a = next(x for x in got if x["time"] == "21:52")
    assert a["live"] and a["sched"] == sched and a["in_min"] == 22


def test_trip_outside_window_is_dropped():
    assert [a["time"] for a in _transit().arrivals(NOW, hours=0.5)] == ["21:45"]


def test_unusual_terminus_is_flagged_variant():
    got = _transit().arrivals(NOW, hours=5)
    assert [a["variant"] for a in got] == [False, True]
    assert got[1]["headsign"].startswith("Station")


def test_after_midnight_times_over_24h():
    t = _transit()
    t.times["A"] = [24 * 3600 + 30 * 60]                         # 00:30 the next day (GTFS format)
    t.service_dates["S1"] = {NOW.date()}
    got = t.arrivals(NOW, hours=5)
    assert any(a["time"] == "00:30" for a in got)


def test_timetable_is_parsed_only_when_the_file_changed(tmp_path, monkeypatch):
    """Regression: every 6 h the schedule was rebuilt (and with an old file, downloaded) during a device request;
    that hit the timeout and the 08:00 screen didn't update."""
    import os
    import app.transit as tr
    monkeypatch.setattr(tr, "DATA_DIR", tmp_path)
    (tmp_path / "gtfs.zip").write_bytes(b"x")
    t = tr.Transit()
    monkeypatch.setattr(t, "configure", lambda: None)
    calls = []
    monkeypatch.setattr(t, "_parse", lambda p: (calls.append(1), setattr(t, "trips", {"a": 1})))
    t.ensure_static(); t.ensure_static(); t.ensure_static()
    assert len(calls) == 1                                    # same file: not parsed again, no network
    os.utime(tmp_path / "gtfs.zip", (1, 1))                   # the file was replaced
    t.ensure_static()
    assert len(calls) == 2


def _fake_now(monkeypatch, tr, y, m, d, h):
    import datetime as dt
    monkeypatch.setattr(tr.dt, "datetime", type("D", (dt.datetime,), {"now": classmethod(
        lambda cls, tz=None: dt.datetime(y, m, d, h, 0, tzinfo=tz))}))


def test_zip_is_checked_once_a_day_and_304_downloads_nothing(tmp_path, monkeypatch):
    import json
    import app.transit as tr
    monkeypatch.setattr(tr, "DATA_DIR", tmp_path)
    (tmp_path / "gtfs.zip").write_bytes(b"old")
    (tmp_path / "gtfs.meta.json").write_text(json.dumps({"etag": "E1", "last_modified": "Mon", "checked": "2026-11-30"}))
    seen = []

    class R:
        status_code = 304
        headers = {}

    monkeypatch.setattr(tr.httpx, "get", lambda url, **k: (seen.append(k["headers"]), R())[1])
    _fake_now(monkeypatch, tr, 2026, 12, 1, 9)
    t = tr.Transit()
    assert t.refresh_zip() is True
    assert seen == [{"If-None-Match": "E1", "If-Modified-Since": "Mon"}]
    assert (tmp_path / "gtfs.zip").read_bytes() == b"old"     # 304: file untouched
    assert t.refresh_zip() is False and len(seen) == 1        # already checked today


def test_zip_not_checked_at_night(tmp_path, monkeypatch):
    import app.transit as tr
    monkeypatch.setattr(tr, "DATA_DIR", tmp_path)
    (tmp_path / "gtfs.zip").write_bytes(b"old")
    monkeypatch.setattr(tr.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network at night")))
    _fake_now(monkeypatch, tr, 2026, 12, 1, 3)
    assert tr.Transit().refresh_zip() is False
