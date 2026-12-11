"""External services are not hammered and the device never waits for the network: the background refreshes data, prepared responses are reused."""
import asyncio
import datetime as dt

import httpx
import pytest

from app import main, weather

real_forecast = weather.forecast        # before the fixture replaces it


def test_weather_request_path_uses_cache_without_network(monkeypatch):
    weather._cache.update(at=1.0, data={"x": 1}, key=weather._cache["key"])   # a 'very old' cache
    monkeypatch.setattr(weather, "_loc", lambda: (1, 2, dt.timezone.utc))
    monkeypatch.setattr(weather, "_model", lambda: "m")
    weather._cache["key"] = (1, 2, "UTC", "m")
    monkeypatch.setattr(httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network during a request")))
    assert real_forecast() == {"x": 1}


def test_weather_failure_backs_off(monkeypatch):
    calls = []
    monkeypatch.setattr(weather, "_loc", lambda: (1, 2, dt.timezone.utc))
    monkeypatch.setattr(weather, "_model", lambda: "m")
    weather._cache.update(at=1.0, data={"x": 1}, key=(1, 2, "UTC", "m"), fail=0.0)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: (calls.append(1), (_ for _ in ()).throw(RuntimeError("down")))[1])
    for _ in range(5):
        assert real_forecast(max_age=3600) == {"x": 1}
    assert len(calls) == 1                                   # after an error: a pause, not a retry every 4 minutes


def test_prepared_frames_are_reused_until_data_changes(monkeypatch):
    built = []

    async def fake_png(html):
        built.append(1)
        return b""

    monkeypatch.setattr(main.renderer, "png", fake_png)
    monkeypatch.setattr(main, "render_html", lambda *a: "<html>")
    monkeypatch.setattr(main, "to_native_rle", lambda raw, dither: b"\x00")
    main._frames.clear()
    n = dt.datetime(2026, 12, 2, 8, 0, tzinfo=main.settings.tz())

    async def go():
        await main.build_frames("t1", n)
        k = len(built)
        await main.build_frames("t1", n - dt.timedelta(seconds=5))     # the device came slightly early
        assert len(built) == k                                       # the prepared one was used
        await main.build_frames("t1", n + dt.timedelta(minutes=10))  # too far in time
        assert len(built) == 2 * k
        main.db.add_samples("t1", [(1_800_000_000, 20.0, 40.0)])     # new samples arrived
        await main.build_frames("t1", n + dt.timedelta(minutes=10))
        assert len(built) == 3 * k

    asyncio.run(go())


def test_next_scheduled_wake():
    tz = main.settings.tz()
    t = main.next_scheduled(dt.datetime(2026, 12, 2, 7, 58, tzinfo=tz))
    assert (t.hour, t.minute) == (8, 0)


def test_concurrent_cold_requests_hit_upstream_once(monkeypatch):
    """Regression: with an empty cache, N concurrent requests made N identical calls to Open-Meteo."""
    import threading
    import time
    weather._cache.update(at=0.0, data=None, key=None, fail=0.0)
    monkeypatch.setattr(weather, "_loc", lambda: (1, 2, dt.timezone.utc))
    monkeypatch.setattr(weather, "_model", lambda: "m")
    n = []

    def slow(*a, **k):
        n.append(1)
        time.sleep(0.2)
        raise RuntimeError("down")                      # no data -> every next call would go to the network again
    monkeypatch.setattr(httpx, "get", slow)
    ts = [threading.Thread(target=lambda: real_forecast()) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(n) <= 2                                  # the main call (+ a possible fallback for UV), not 5×
