"""The site is open to everyone: it must show nothing from home (sensors, battery, firmware, the owner's stop and city).
The device (knows API_TOKEN) gets the real data."""
import pytest
from fastapi.testclient import TestClient

from app import db, main, settings, transit as transit_mod, weather
from tests.conftest import NOW

TOKEN = "s3cret"
client = TestClient(main.app)
AUTH = {"X-Token": TOKEN}
REAL_FOR_REQUEST = transit_mod.Transit.for_request          # the conftest fixture replaces this method during a test


@pytest.fixture(autouse=True)
def locked(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)


def test_anonymous_context_has_nothing_from_home(seeded_device):
    for page in main.PAGES:
        ctx = main.build_context(page, NOW, seeded_device, None, True)
        assert ctx["indoor"] is None and ctx["device"] == {} and not ctx["fw_label"], page
        assert ctx["stop_code"] != settings.base()["stop"], page
    assert "No sensor data" in main.build_context("sensors", NOW, seeded_device, None, True)["chart"]
    ctx = main.build_context("trends", NOW, seeded_device, None, True)
    assert "stats" not in ctx
    own = main.build_context("main", NOW, seeded_device)                      # the device has its data
    assert own["indoor"] and own["device"]["battery_pct"] == 88.0 and own["stop_code"] == settings.base()["stop"]


@pytest.mark.parametrize("page", ["sensors", "trends"])
def test_anonymous_sensor_pages_say_no_data(page, seeded_device):
    html = main.render_html(page, NOW, seeded_device, {"lang": "en"}, True)
    assert "21.0°" not in html and ("No data" in html or "No sensor data" in html or "Collecting data" in html)


@pytest.mark.parametrize("url", ["/api/state?device=t1", "/api/history?device=t1", "/api/battery?device=t1"])
def test_device_data_apis_need_the_token(url):
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"X-Token": "wrong"}).status_code == 401
    assert client.get(url, headers=AUTH).status_code == 200


def test_public_settings_are_not_the_owners(monkeypatch):
    db.set_settings({"city": "Secretville", "city_name": "Secretville", "lat": 10.0, "lon": 20.0, "stop": "328", "wake_times": "03:33"})
    settings.invalidate()
    public = client.get("/api/settings").json()
    text = str(public) + str(client.get("/api/config").json())
    assert public["owner"] is False and public["can_write"] is False
    assert "Secretville" not in text and "328" not in str(public["settings"]) and "03:33" not in text
    mine = client.get("/api/settings", headers=AUTH).json()
    assert mine["owner"] is True and mine["settings"]["city"] == "Secretville"


def test_visitor_override_is_sanitised_and_does_not_touch_device_settings():
    before = dict(settings.base())
    o = settings.visitor_override({"lang": "ru", "tu": "f", "lat": "51.5074", "lon": "-0.1278", "cn": "<b>London</b>", "tz": "Europe/London",
                                   "stop": "1700", "lines": "5,11,<x>", "hol": "none", "wm": "gfs_seamless"})
    assert o["language"] == "ru" and o["temp_unit"] == "f" and (o["lat"], o["lon"]) == (51.51, -0.13)
    assert o["city_name"] == "bLondon/b" and o["tz_name"] == "Europe/London" and o["stop"] == "1700" and o["lines"] == ["5", "11"]
    bad = settings.visitor_override({"lat": "999", "lon": "0", "tz": "Nope/Nope", "stop": "../etc", "lang": "xx"})
    assert bad["lat"] == 42.6977 and bad["tz_name"] == "Europe/Sofia" and bad["stop"] == "1111" and bad["language"] == "en"
    with settings.override(o):
        assert settings.get()["tz_name"] == "Europe/London" and settings.base() == before
    assert settings.get() == before


def test_visitor_place_has_its_own_weather_cache_and_a_budget(monkeypatch):
    monkeypatch.undo()                                                       # the real weather.forecast
    calls = []

    def fake(max_age, st):
        calls.append(settings.get()["lat"])
        st.update(at=__import__("time").time(), data={"place": settings.get()["lat"]})
        return st["data"]

    monkeypatch.setattr(weather, "_forecast", fake)
    monkeypatch.setattr(weather, "_visitor", {})
    monkeypatch.setattr(weather, "_visitor_fetches", [])
    monkeypatch.setattr(weather, "VISITOR_FETCHES_PER_HOUR", 2)
    seen = []
    for lat in ("1", "1", "2", "3"):
        with settings.override(settings.visitor_override({"lat": lat, "lon": "5"})):
            seen.append(weather.forecast())
    assert calls == [1.0, 2.0]                                               # repeat from cache; the third place exceeds the budget
    assert seen[1] == {"place": 1.0} and seen[3] is None


def test_visitor_stop_gets_a_separate_timetable():
    own = transit_mod.Transit()
    assert REAL_FOR_REQUEST(own) is own                                      # without an override: the device's schedule
    with settings.override(settings.visitor_override({"stop": "1700", "lines": "5"})):
        other = REAL_FOR_REQUEST(own)
        assert other is not own and other.pinned == ("1700", ("5",)) and REAL_FOR_REQUEST(own) is other
    for n in range(20):
        with settings.override(settings.visitor_override({"stop": str(2000 + n), "lines": "5"})):
            REAL_FOR_REQUEST(own)
    assert len(own.visitors) == transit_mod.MAX_VISITOR_STOPS
