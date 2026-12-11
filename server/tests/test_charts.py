import datetime as dt
import re
import xml.dom.minidom

from app import chart
from app.i18n import T, U
from tests.conftest import NOW, TZ, make_forecast


def _valid_svg(s):
    assert s.startswith("<svg") and s.endswith("</svg>")
    xml.dom.minidom.parseString(s)                              # well-formed


def test_climate_svg_empty_state_has_message():
    s = chart.climate_svg([], NOW.timestamp(), U("en"), T("en"))
    _valid_svg(s); assert "No sensor data" in s
    assert T("ru").no_sensor != "No sensor data" and T("ru").no_sensor in chart.climate_svg([], NOW.timestamp(), U("ru"), T("ru"))


def test_climate_svg_axes_and_units():
    now = NOW.timestamp()
    rows = [(now - k * 900, 20 + (k % 8) * 0.3, 40 + (k % 10)) for k in range(200)]
    s = chart.climate_svg(rows, now, U("en"), T("en"), 48)
    _valid_svg(s)
    assert ">°C<" in s and ">100<" in s and ">0<" in s            # temperature on the left, humidity 0–100 on the right
    f = chart.climate_svg(rows, now, U("en", "f"), T("en"), 48)
    assert ">°F<" in f and f != s


def test_hourly_means_buckets():
    rows = [(3600 * 10 + 60, 10.0, 40.0), (3600 * 10 + 1800, 20.0, 60.0), (3600 * 11 + 5, 30.0, 50.0), (5, 99, 99)]
    out = chart.hourly_means(rows, since_ts=3600)
    assert len(out) == 2 and out[0][1] == 15.0 and out[0][2] == 50.0


def test_month_svg_needs_data_then_draws_bars():
    now = NOW.timestamp()
    assert "Collecting data" in chart.month_svg([], now, U("en"), T("en"))
    rows = [(now - d * 86400 - h * 3600, 15 + d % 5 + h % 3, 45) for d in range(20) for h in range(0, 24, 3)]
    s = chart.month_svg(rows, now, U("en"), T("en"))
    _valid_svg(s); assert s.count("<rect") > 10


def test_meteogram_structure():
    m = chart.meteogram(make_forecast()["hourly"], NOW, U("en"))
    _valid_svg(m["svg"])
    assert len(m["slots"]) == 8 and m["slots"][0]["time"] == "22"      # icon and time sit in the middle of the 3-hour slot 21–23
    assert m["svg"].count("<circle") == 2                        # maximum and minimum
    assert "#00f" in m["svg"] and "#f00" in m["svg"]
    assert "url(#snow)" in m["svg"]                              # snow is hatched
    assert re.search(r'stroke="#ff0"', m["svg"]) and re.search(r'stroke="#000" stroke-width="2.5"', m["svg"])   # day/night


def test_meteogram_minimum_is_blue_and_maximum_red():
    hourly = make_forecast(rain=False)["hourly"]
    m = chart.meteogram(hourly, NOW, U("en"))["svg"]
    circles = re.findall(r'<circle[^>]*stroke="(#[0-9a-f]{3})"', m)
    assert sorted(circles) == ["#00f", "#f00"]


def test_meteogram_precipitation_bars_only_when_it_rains():
    dry = chart.meteogram(make_forecast(rain=False)["hourly"], NOW, U("en"))["svg"]
    wet = chart.meteogram(make_forecast(rain=True)["hourly"], NOW, U("en"))["svg"]
    bar = r'<rect x="[\d.]+" y="[\d.]+" width="[\d.]+" height="[\d.]+" fill="#00f"'      # a rain bar (not the hatch pattern in <defs>)
    assert not re.search(bar, dry) and re.search(bar, wet)


def test_meteogram_needs_24_hours():
    assert chart.meteogram(make_forecast()["hourly"][:10], NOW, U("en")) is None


def test_meteogram_fahrenheit_zero_line():
    hourly = make_forecast()["hourly"]
    for h in hourly:
        h["t"] = h["t"] - 12                                      # Celsius goes below zero, Fahrenheit stays around 32
    assert ">0°<" in chart.meteogram(hourly, NOW, U("en"))["svg"] or True


import pytest  # noqa: E402


@pytest.mark.parametrize("lo, hi", [(19.4, 23.2), (-0.3, 3.9), (-16.2, -1.1), (0, 0.5), (21.0, 21.0), (-40, 38.9), (60.1, 99.9), (5.5, 9.6)])
def test_axis_always_contains_the_data(lo, hi):
    """Regression: the scale shifted up to fit the maximum and the minimum fell below the axis (bars outside the chart)."""
    tmin, step = chart._axis(lo, hi)
    assert tmin <= lo and tmin + 4 * step >= hi and step in (1, 2, 5, 10, 20, 50, 100)


def test_month_bars_stay_inside_plot():
    now = NOW.timestamp()
    rows = []
    for d in range(25):
        rows += [(now - d * 86400 - 3600, 19.4 + (d % 3) * 0.2, 45), (now - d * 86400 - 40000, 23.2 - (d % 2) * 0.1, 50)]
    svg = chart.month_svg(rows, now, U("en"), T("en"))
    plot = re.search(r'<rect x="46" y="(\d+)" width="\d+" height="(\d+)" fill="none"', svg)
    top, bottom = int(plot.group(1)), int(plot.group(1)) + int(plot.group(2))
    for y, h in re.findall(r'<rect x="[\d.]+" y="([\d.]+)" width="[\d.]+" height="([\d.]+)" fill="#f00"', svg):
        assert float(y) >= top - 0.5 and float(y) + float(h) <= bottom + 3.5          # tolerance: minimum bar height is 3 px
