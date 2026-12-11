"""Night tab: astronomy checked against JPL DE421 (Skyfield); reference numbers were computed once and stored here, no network needed."""
import datetime as dt

import pytest

from app import i18n, main, sky, skydata, skyview, weather
from app.i18n import T
from tests.conftest import NOW

U = dt.timezone.utc
LAT, LON = 42.6977, 23.3219
T0 = dt.datetime(2026, 12, 2, 20, 0, tzinfo=U)

# (body, altitude°, azimuth°) in Sofia at T0 per Skyfield/DE421
REF = [("moon", -39.37, 49.08), ("mars", -12.33, 59.40), ("jupiter", -7.97, 63.52), ("saturn", 41.78, 216.96),
       ("venus", -56.25, 13.17), ("mercury", -60.78, 323.56), ("sun", -54.97, 295.26)]


@pytest.mark.parametrize("body,alt,az", REF)
def test_positions_match_jpl_ephemeris(body, alt, az):
    a, z = sky.body_alt_az(body, T0, LAT, LON)
    assert abs(a - alt) < 0.15 and abs(z - az) < 0.15


def test_moon_phase_dates_match_ephemeris():
    start = dt.datetime(2026, 12, 2, 12, tzinfo=U)
    full, new = sky.next_phase(start, 180), sky.next_phase(start, 0)
    assert abs((full - dt.datetime(2026, 12, 24, 1, 28, tzinfo=U)).total_seconds()) < 20 * 60
    assert abs((new - dt.datetime(2026, 12, 9, 0, 52, tzinfo=U)).total_seconds()) < 20 * 60
    assert abs((sky.next_sun_lon(start, 270) - dt.datetime(2026, 12, 21, 20, 50, tzinfo=U)).total_seconds()) < 20 * 60


def test_moon_illumination_and_direction():
    m = sky.moon(dt.datetime(2026, 12, 24, 1, 28, tzinfo=U))
    assert m["illum"] > 0.99
    m = sky.moon(dt.datetime(2026, 12, 2, 20, tzinfo=U))
    assert not m["waxing"] and 0.25 < m["illum"] < 0.45          # waning towards the new moon of December 9


def test_sunrise_agrees_with_astral():
    rise, set_ = sky.rise_set("sun", dt.datetime(2026, 12, 2, 0, tzinfo=weather._loc()[2]), LAT, LON, hours=24)
    s = weather.sun_times(dt.date(2026, 12, 2))
    assert rise.astimezone(weather._loc()[2]).strftime("%H:%M") in (s["rise"], _shift(s["rise"], 1), _shift(s["rise"], -1))
    assert set_.astimezone(weather._loc()[2]).strftime("%H:%M") in (s["set"], _shift(s["set"], 1), _shift(s["set"], -1))


def _shift(hm, m):
    h, mi = map(int, hm.split(":"))
    t = h * 60 + mi + m
    return f"{t // 60:02d}:{t % 60:02d}"


def test_polaris_height_equals_latitude():
    s = skydata.STARS["polaris"]
    ra, dec = sky.precess_star(s["ra"], s["dec"], T0)
    alt, _ = sky.horizontal(ra, dec, T0, LAT, LON)
    assert abs(alt - LAT) < 1.2


@pytest.mark.parametrize("lang", i18n.languages())
def test_catalog_is_complete_and_named_in_every_language(lang):
    names = i18n.locales()[lang]["sky"]
    for k, s in skydata.STARS.items():
        assert names["stars"][k], k
        assert 0 <= s["ra"] < 360 and -90 <= s["dec"] <= 90, k
    for cid, chains in skydata.CONSTELLATIONS.items():
        assert names["constellations"][cid]
        assert all(i in skydata.STARS for ch in chains for i in ch), cid
    assert set(names["deep_sky"]) == set(skydata.DSO) and set(names["planets"]) == set(skydata.PLANET_COLOR)
    assert set(names["meteor_showers"]) == {s[0] for s in skydata.SHOWERS}
    assert set(names["eclipses"]) == {e[3] for e in skydata.ECLIPSES}
    subjects = set(skydata.STARS) | set(skydata.DSO) | set(skydata.PLANET_COLOR) | {"moon", "cassiopeia"}
    assert set(skydata.FACT_SUBJECTS) <= subjects and len(set(skydata.FACT_SUBJECTS)) == len(skydata.FACT_SUBJECTS)
    assert set(names["facts"]) == set(skydata.FACT_SUBJECTS) and all(len(t) > 40 for t in names["facts"].values())
    assert {z for _, z in sky.ZODIAC} == set(names["zodiac"]) and all(names["zodiac"].values())


def test_zodiac_boundaries():
    assert sky.zodiac(100, dt.datetime(2000, 1, 1, tzinfo=U)) == "gemini"
    assert sky.zodiac(5, dt.datetime(2000, 1, 1, tzinfo=U)) == "pisces"
    assert sky.zodiac(300, dt.datetime(2000, 1, 1, tzinfo=U)) == "capricornus"


@pytest.mark.parametrize("lang", i18n.languages())
def test_sky_view_content(lang):
    cfg = main.effective({"lang": lang})
    v = skyview.build(NOW, cfg["lat"], cfg["lon"], T(lang), main.weather.forecast()["hourly"])
    assert v["tonight"] and v["view"] == "21:30"
    assert "<svg" in v["svg"] and v["moon"]["pct"] in range(0, 101) and v["moon"]["phase"]
    assert v["events"] and all(e["title"] and e["date"] for e in v["events"])
    assert v["fact"]["text"] and v["fact"]["subject"] and v["cloud"] is not None
    assert all(p["name"] and p["when"] for p in v["planets"])
    sky_names = i18n.locales()[lang]["sky"]
    assert v["moon"]["phase"] in i18n.locales()[lang]["screen"].values() and v["fact"]["text"] in sky_names["facts"].values()


def test_daytime_shows_the_evening_sky():
    day = NOW.replace(hour=12)
    v = skyview.build(day, 42.6977, 23.3219, T("en"))
    assert not v["tonight"] and v["view"] > "16:00"


def test_moon_icon_orientation():
    waxing = skyview.moon_icon(30, 30, 20, 0.3, True)
    waning = skyview.moon_icon(30, 30, 20, 0.3, False)
    assert "scale(-1 1)" in waning and "scale(-1 1)" not in waxing
    assert "<path" not in skyview.moon_icon(30, 30, 20, 0.0, True)          # new moon: dark disc only


def test_home_page_follows_darkness():
    night = main.PAGES.index("night")
    assert main.home_page(NOW) == night                                      # 21:30 in winter is dark
    assert main.home_page(NOW.replace(hour=12)) == 0
    assert main.home_page(NOW.replace(hour=0, minute=0, second=1)) == night
    assert main.home_page(NOW.replace(hour=8)) == 0                          # at 8:00 in December it is already light
