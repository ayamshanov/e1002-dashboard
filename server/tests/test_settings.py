"""Parsing and validation of user settings (times, stop, lines, city, time zone, units)."""
import pytest

from app import settings
from tests.conftest import STOP_NAME

# ---------- wake times ----------
@pytest.mark.parametrize("raw, expected", [
    ("08:00", [(8, 0, 0)]),
    ("00:00:01, 08:00 10:00; 18:00", [(0, 0, 1), (8, 0, 0), (10, 0, 0), (18, 0, 0)]),
    ("18:00, 08:00, 08:00", [(8, 0, 0), (18, 0, 0)]),                 # sorted, no duplicates
    ("7:5x", None),
])
def test_wake_times_parse(raw, expected):
    times, err = settings.parse_wake_times(raw)
    if expected is None:
        assert err and times == []
    else:
        assert err is None and times == expected


@pytest.mark.parametrize("raw, code", [("", "err_wake_empty"), ("abc", "err_wake_format"), ("25:00", "err_wake_range"),
                                       ("08:60", "err_wake_range"), (",".join(f"{h:02d}:00" for h in range(13)), "err_wake_many")])
def test_wake_times_errors(raw, code):
    assert settings.parse_wake_times(raw)[1] == code


def test_wake_times_roundtrip_formatting():
    times, _ = settings.parse_wake_times("00:00:01, 08:00, 18:30")
    assert settings.fmt_wake_times(times) == "00:00:01, 08:00, 18:30"


# ---------- stop and lines ----------
@pytest.mark.parametrize("raw, code", [
    ("1289", "1289"), ("0328", "328"), (" 1289 ", "1289"),
    ("https://www.sofiatraffic.bg/bg/transport/stop?code=1289", "1289"),
    ("https://example.com/stops/0328", "328"),
    ("stop_id=77", "77"),
])
def test_parse_stop(raw, code):
    assert settings.parse_stop(raw) == code


@pytest.mark.parametrize("raw", ["", "abc", None.__class__.__name__])
def test_parse_stop_garbage(raw):
    assert settings.parse_stop(raw) is None


def test_parse_lines():
    assert settings.parse_lines("94, 72;204") == ["94", "72", "204"]
    assert settings.parse_lines("") == []


# ---------- validate(): everything ----------
def test_validate_defaults_are_valid():
    res = settings.validate({})
    assert res["ok"], res["errors"]
    assert res["info"]["stop"]["name"] == STOP_NAME.title()


def test_validate_reports_each_bad_field():
    res = settings.validate({"wake_times": "99:99", "stop": "99999", "timezone": "Mars/Olympus",
                             "temp_unit": "k", "wind_unit": "mph", "language": "de"})
    assert set(res["errors"]) >= {"wake_times", "stop", "timezone", "temp_unit", "wind_unit", "language"}


def test_validate_lines_must_serve_the_stop():
    assert settings.validate({"lines": "94, 72"})["ok"]
    res = settings.validate({"lines": "94, 999"})
    assert res["errors"]["lines"] == "err_lines_unknown" and res["info"]["lines_unknown"] == ["999"]
    assert settings.validate({"lines": "94,72,204,84"})["errors"]["lines"] == "err_lines_many"


def test_validate_empty_lines_picks_most_frequent():
    res = settings.validate({"lines": ""})
    assert res["ok"] and res["clean"]["lines"] == "204, 84, 94"


def test_validate_stop_from_link():
    res = settings.validate({"stop": "https://x.test/?code=0328", "lines": "94"})
    assert res["ok"] and res["clean"]["stop"] == "328"


def test_validate_weather_model_options():
    assert settings.validate({"weather_model": "best_match"})["ok"]
    assert "weather_model" in settings.validate({"weather_model": "wrf-custom"})["errors"]


# ---------- city (geocoder is faked) ----------
class _Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        return self._d


def _fake_geo(monkeypatch):
    def fake_get(url, params=None, timeout=None, **kw):
        if url.endswith("/search"):
            if params["name"].lower() == "plovdiv":
                return _Resp({"results": [{"name": "Plovdiv", "country": "Bulgaria", "latitude": 42.15, "longitude": 24.75,
                                           "timezone": "Europe/Sofia"}]})
            return _Resp({})
        if url.endswith("/get"):
            return _Resp({"name": "Sofia", "country": "Bulgaria", "latitude": 42.69, "longitude": 23.32, "timezone": "Europe/Sofia"})
        if "forecast" in url:
            return _Resp({"timezone": "America/New_York" if params["latitude"] > 40 else "UTC"})
        raise AssertionError(url)
    monkeypatch.setattr(settings.httpx, "get", fake_get)


def test_city_by_name(monkeypatch):
    _fake_geo(monkeypatch)
    p = settings.resolve_city("Plovdiv")
    assert (p["name"], p["timezone"]) == ("Plovdiv", "Europe/Sofia") and p["lat"] == 42.15


def test_city_by_coordinates_and_map_link(monkeypatch):
    _fake_geo(monkeypatch)
    assert settings.resolve_city("40.7128, -74.0060")["timezone"] == "America/New_York"
    assert settings.resolve_city("https://www.google.com/maps/@40.7128,-74.0060,12z")["lon"] == -74.006


def test_city_by_geoname_id(monkeypatch):
    _fake_geo(monkeypatch)
    assert settings.resolve_city("727011")["name"] == "Sofia"


@pytest.mark.parametrize("raw, code", [("", "err_city_empty"), ("Nowhereville", "err_city_notfound"), ("95.0, 10", "err_city_coords")])
def test_city_errors(monkeypatch, raw, code):
    _fake_geo(monkeypatch)
    with pytest.raises(ValueError, match=code):
        settings.resolve_city(raw)


def test_changing_city_adopts_its_timezone(monkeypatch):
    _fake_geo(monkeypatch)
    res = settings.validate({"city": "40.7128, -74.0060"})
    assert res["ok"] and res["clean"]["timezone"] == "America/New_York"
    # an explicitly set time zone wins
    res = settings.validate({"city": "40.7128, -74.0060", "timezone": "Europe/London"})
    assert res["clean"]["timezone"] == "Europe/London"


# ---------- storage: ENV -> overrides -> reset ----------
def test_env_defaults_override_save_and_reset():
    assert settings.get()["language"] == "en" and settings.overridden_keys() == []
    res = settings.validate({"language": "ru", "temp_unit": "f", "wake_times": "06:30"})
    settings.save(res["clean"])
    cfg = settings.get()
    assert (cfg["language"], cfg["temp_unit"], cfg["wake_times"]) == ("ru", "f", [(6, 30, 0)])
    assert {"language", "temp_unit", "wake_times"} <= set(settings.overridden_keys())
    settings.reset()
    assert settings.get()["language"] == "en" and settings.overridden_keys() == []


def test_equivalent_formatting_is_not_an_override():
    settings.save(settings.validate({"lines": "94, 72, 204"})["clean"])        # ENV: "94,72,204"
    assert "lines" not in settings.overridden_keys()
