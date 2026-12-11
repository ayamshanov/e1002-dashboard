from app.battery import estimate, pct_from_voltage


def test_voltage_to_percent_curve():
    assert pct_from_voltage(4.20) == 100 and pct_from_voltage(4.5) == 100
    assert pct_from_voltage(3.27) == 0 and pct_from_voltage(3.0) == 0
    assert 48 <= pct_from_voltage(3.84) <= 52
    assert pct_from_voltage(None) is None
    vs = [4.2, 4.1, 4.0, 3.9, 3.8, 3.7, 3.6]
    ps = [pct_from_voltage(v) for v in vs]
    assert ps == sorted(ps, reverse=True)                      # monotonic


def test_estimate_needs_data():
    assert estimate([]) is None
    e = estimate([(1000, 4.0, None)])
    assert e["rate_pct_per_day"] is None and e["days_left"] is None


def test_estimate_discharge_rate():
    day = 86400
    rows = [(i * 3600, None, 90.0 - i * (10.0 / 24)) for i in range(0, 49)]       # -10 %/day
    e = estimate(rows)
    assert 9.5 <= e["rate_pct_per_day"] <= 10.5
    assert 6.5 <= e["days_left"] <= 7.5 and e["span_h"] == 48.0         # 70 % left at 10 %/day -> 7 days


def test_estimate_resets_after_charging():
    rows = [(i * 3600, None, 80.0 - i) for i in range(0, 20)] + [(20 * 3600, None, 100.0)] + \
           [((21 + i) * 3600, None, 100.0 - i * 0.5) for i in range(0, 14)]
    e = estimate(rows)
    assert e["since"] == 20 * 3600                              # counted from the last charge
    assert 11 <= e["rate_pct_per_day"] <= 13
