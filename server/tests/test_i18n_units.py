import datetime as dt

import pytest

from app import i18n
from app.i18n import T, U

RU = i18n.locales()["ru"]


def test_translator_fallbacks():
    assert T("en").feels == "feels like" and T("ru").feels == RU["screen"]["feels"]
    assert T("xx").feels == "feels like"                      # unknown language -> English
    assert T("en").no_such_key == "no_such_key"                # unknown key -> the key itself
    assert T("en").msg("in_min", n=5) == "in 5 min"


def test_dates_follow_the_locale_patterns():
    d = dt.date(2026, 12, 1)
    assert T("en").date_long(d) == "Tuesday, December 1"
    assert T("en").date_short(d) == "Dec 1"
    assert T("en").date_span(d, d + dt.timedelta(days=1)) == "Dec 1–2"
    rd = RU["dates"]
    assert T("ru").date_long(d) == f"{rd['weekdays'][1]}, 1 {rd['months_in_date'][11]}"      # genitive month after the day
    assert rd["months_in_date"][11] != rd["months"][11]
    assert T("ru").date_short(d) == f"1 {rd['months_short'][11]}"
    assert T("ru").date_span(d, d + dt.timedelta(days=1)) == f"1–2 {rd['months_short'][11]}"
    assert T("en").hm(556) == "9 h 16 m"


@pytest.mark.parametrize("rule, n, cat", [("one_other", 1, "one"), ("one_other", 0, "other"), ("one_other", 21, "other"),
                                          ("east_slavic", 1, "one"), ("east_slavic", 21, "one"), ("east_slavic", 11, "many"),
                                          ("east_slavic", 3, "few"), ("east_slavic", 13, "many"), ("east_slavic", 25, "many"),
                                          ("french", 0, "one"), ("none", 1, "other")])
def test_plural_rules(rule, n, cat):
    assert i18n.plural_category(rule, n) == cat


def test_plural_forms_come_from_the_locale():
    assert T("en").plural("trips", 1) == "1 trip" and T("en").plural("trips", 5) == "5 trips"
    forms = RU["plurals"]["trips"]
    assert [T("ru").plural("trips", n) for n in (1, 3, 5)] == [forms["one"].format(n=1), forms["few"].format(n=3), forms["many"].format(n=5)]


@pytest.mark.parametrize("unit, c, expected", [("c", -9.4, "-9°"), ("f", 0, "32°"), ("f", -40, "-40°"), ("c", 0.4, "0°")])
def test_temperature(unit, c, expected):
    assert U("en", temp=unit).t(c) == expected


def test_temperature_units_labels_and_one_decimal():
    assert U("en", "f").tu == "°F" and U("en").tu == "°C"
    assert U("en").t1(21.84) == "21.8°"


@pytest.mark.parametrize("unit, ms, shown", [("ms", 5, "5"), ("kmh", 5, "18"), ("kn", 5, "10")])
def test_wind(unit, ms, shown):
    assert U("en", wind=unit).w(ms) == shown


def test_wind_labels_localised():
    assert U("en", wind="kmh").wu == "km/h" and U("ru", wind="kmh").wu == RU["units"]["kmh"] != "km/h"
    assert U("ru", wind="ms").wu == RU["units"]["ms"] and U("ru", wind="kn").wu == RU["units"]["kn"]
    assert U("xx", wind="kn").wu == "kn"                                 # unknown language -> English labels


@pytest.mark.parametrize("unit, hpa, shown", [("hpa", 1013.4, "1013"), ("mmhg", 1013.25, "760"), ("inhg", 1013.25, "29.92"), ("kpa", 1013.25, "101.3")])
def test_pressure(unit, hpa, shown):
    assert U("en", pressure=unit).p(hpa) == shown
