import datetime as dt

from app import holidays, i18n
from app.i18n import T

D = dt.date


def test_orthodox_easter_known_dates():
    assert holidays.orthodox_easter(2026) == D(2026, 4, 12)
    assert holidays.orthodox_easter(2027) == D(2027, 5, 2)
    assert holidays.orthodox_easter(2025) == D(2025, 4, 20)


def test_easter_days_off_and_names():
    h = holidays.holidays(2026)
    assert h[D(2026, 4, 10)]["name"] == "good_friday" and h[D(2026, 4, 13)]["off"]
    assert all(h[D(2026, 4, d)]["off"] for d in (10, 11, 12, 13))


def test_fixed_holidays_and_non_off_days():
    h = holidays.holidays(2026)
    assert h[D(2026, 3, 3)]["off"] and h[D(2026, 12, 25)]["off"]
    assert h[D(2026, 5, 24)]["off"] is False                  # a holiday, but not a day off
    assert h[D(2026, 11, 1)]["off"] is False


def test_weekend_holiday_gives_next_working_day_off():
    h = holidays.holidays(2026)                                 # 26.12.2026 is a Saturday -> Monday 28.12 is a day off
    assert h[D(2026, 12, 28)] == {"name": "off_for", "off": True, "arg": "26.12"}
    h2 = holidays.holidays(2027)                                # 1 January 2027 is a Friday: nothing moves
    assert D(2027, 1, 4) not in h2


def test_region_none_disables():
    assert holidays.all_holidays(D(2026, 12, 1), "none") == {}


def test_upcoming_merges_ranges_and_localises():
    ev = holidays.upcoming(D(2026, 12, 1), T("en"))
    assert ev[0]["name"] == "Weekend" and ev[0]["in_days"] == 4
    xmas = next(e for e in ev if e["name"] == "Christmas")
    assert xmas["date"] == "Dec 25–26" and xmas["wd"] == "Fri–Sat"
    ru = holidays.upcoming(D(2026, 12, 1), T("ru"))
    loc = i18n.locales()["ru"]
    xmas_ru = next(e for e in ru if e["name"] == loc["holidays"]["xmas"])
    assert xmas_ru["date"] == f"25–26 {loc['dates']['months_short'][11]}"                  # day first in Russian


def test_upcoming_hides_weekend_that_is_inside_a_holiday():
    ev = holidays.upcoming(D(2026, 12, 25), T("en"))           # 26–27.12 already belong to a holiday
    assert not any(e["name"] == "Weekend" for e in ev)
