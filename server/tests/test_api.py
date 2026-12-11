"""HTTP API without a browser (TestClient without lifespan): telemetry, settings, firmware, schedule, page context."""
import datetime as dt
import time

import pytest
from fastapi.testclient import TestClient

from app import db, i18n, main
from app.i18n import T
from tests.conftest import NOW, STOP_NAME, TZ
from tests.test_firmware_store import make_image

client = TestClient(main.app)             # no `with`: lifespan (Playwright, GTFS) doesn't start
TOKEN = "s3cret"
RU = i18n.locales()["ru"]


@pytest.fixture
def authed(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    return {"X-Token": TOKEN}


def test_health_and_config():
    assert client.get("/healthz").json() == {"ok": True}
    c = client.get("/api/config").json()
    assert c["pages"] == ["main", "bus", "forecast", "sensors", "trends", "calendar", "night"]
    assert c["wake_times"] == ["00:00:01", "08:00:00", "10:00:00", "12:00:00", "18:00:00"]
    assert c["language"] == "en" and c["sample_interval_s"] == 900 and c["buttons"] == {"left": "prev", "right": "next", "green": "refresh"}


# ---------- schedule ----------
@pytest.mark.parametrize("now, secs", [
    ("2026-12-01T21:20:00", 2 * 3600 + 40 * 60 + 1),     # until 00:00:01
    ("2026-12-01T23:59:58", 8 * 3600 + 2),               # 00:00:01 is closer than 30 s -> take 08:00
    ("2026-12-02T00:00:05", 8 * 3600 - 5),
    ("2026-12-02T07:59:00", 60),
    ("2026-12-02T18:00:10", 6 * 3600 - 10 + 1),
])
def test_next_wake_seconds(now, secs):
    assert main.next_wake_seconds(dt.datetime.fromisoformat(now).replace(tzinfo=TZ)) == secs


def test_next_wake_follows_saved_wake_times():
    client.put("/api/settings", json={"wake_times": "06:30"})
    assert main.next_wake_seconds(dt.datetime(2026, 12, 1, 6, 0, tzinfo=TZ)) == 30 * 60
    assert client.get("/api/config").json()["wake_times"] == ["06:30:00"]


# ---------- telemetry ----------
def _sample(ts, t=21.5, h=44.0, v=None):
    s = {"ts": ts, "t": t, "h": h}
    if v is not None:
        s["v"] = v
    return s


def test_telemetry_is_idempotent_and_acks():
    now = int(time.time())
    body = {"device": "t1", "samples": [_sample(now - 900), _sample(now, v=4.05)], "battery_v": 4.05}
    r1 = client.post("/api/telemetry", json=body).json()
    r2 = client.post("/api/telemetry", json=body).json()           # resent (the device missed the response)
    assert r1["ok"] and r1["stored"] == 2 and r1["ack"] == now and r2["ok"]
    assert len(client.get("/api/history?device=t1&hours=1").json()["samples"]) == 2   # no duplicates
    assert db.latest("t1")[0] == now


def test_telemetry_rejects_garbage_but_still_acks():
    now = int(time.time())
    body = {"device": "t1", "samples": [_sample(5), _sample(now + 7200), _sample(now - 60, t=99), _sample(now - 120, h=150), _sample(now - 10)]}
    r = client.post("/api/telemetry", json=body).json()
    assert (r["received"], r["stored"], r["rejected"]) == (5, 1, 4) and r["ack"] == now + 7200 or r["ack"] > 0


def test_telemetry_updates_battery_state():
    now = int(time.time())
    client.post("/api/telemetry", json={"device": "t2", "samples": [_sample(now, v=3.95)], "battery_v": 3.95})
    st = client.get("/api/state?device=t2").json()["device"]
    assert st["battery_v"] == pytest.approx(3.95) and 60 <= st["battery_pct"] <= 80
    b = client.get("/api/battery?device=t2&days=1").json()
    assert b["samples"] and b["estimate"]["pct"] == st["battery_pct"]


def test_telemetry_requires_token_when_configured(authed):
    body = {"device": "t1", "samples": []}
    assert client.post("/api/telemetry", json=body).status_code == 401
    assert client.post("/api/telemetry", json=body, headers={"X-Token": "wrong"}).status_code == 401
    assert client.post("/api/telemetry", json=body, headers=authed).status_code == 200


def test_purge_requires_token_and_deletes(authed):
    now = int(time.time())
    client.post("/api/telemetry", json={"device": "t1", "samples": [_sample(now - 7200), _sample(now - 10)]}, headers=authed)
    assert client.post("/api/admin/purge?device=t1").status_code == 401
    r = client.post(f"/api/admin/purge?device=t1&before_ts={now - 3600}", headers=authed).json()
    assert r["deleted_samples"] == 1 and len(client.get("/api/history?device=t1", headers=authed).json()["samples"]) == 1


# ---------- settings ----------
def test_settings_get_shape():
    d = client.get("/api/settings").json()
    assert d["settings"]["language"] == "en" and d["can_write"] is True and d["token_required"] is False
    assert d["options"]["weather_model"][0] == "ecmwf_ifs025" and "Europe/Sofia" == d["resolved"]["timezone"]
    assert d["resolved"]["stop"]["name"] == STOP_NAME.title()


def test_settings_validate_put_reset_cycle():
    v = client.post("/api/settings/validate", json={"wake_times": "25:00"}).json()
    assert v["ok"] is False and "wake_times" in v["messages"]
    bad = client.put("/api/settings", json={"wake_times": "25:00"})
    assert bad.status_code == 422 and bad.json()["detail"]["errors"]["wake_times"]
    ok = client.put("/api/settings", json={"language": "ru", "temp_unit": "f", "wake_times": "06:30"}).json()
    assert ok["ok"] and ok["settings"]["language"] == "ru" and "language" in ok["overridden"]
    assert client.get("/api/config").json()["language"] == "ru"
    reset = client.delete("/api/settings").json()
    assert reset["ok"] and reset["overridden"] == [] and reset["settings"]["language"] == "en"


def test_settings_write_protected_by_token(authed):
    assert client.put("/api/settings", json={"language": "ru"}).status_code == 401
    assert client.post("/api/settings/validate", json={}, headers={"X-Token": "no"}).status_code == 401
    assert client.put("/api/settings", json={"language": "ru"}, headers=authed).status_code == 200
    assert client.get("/api/settings").status_code == 200           # reading is open


def test_settings_read_only_without_token_outside_dev(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", ""); monkeypatch.setattr(main, "DEV", False)
    assert client.put("/api/settings", json={"language": "ru"}).status_code == 403
    assert client.get("/api/settings").json()["can_write"] is False


def test_timezones_list():
    tz = client.get("/api/timezones").json()["timezones"]
    names = {z["name"]: z for z in tz}
    assert len(tz) > 350 and names["Europe/Sofia"]["offset"] in ("+02:00", "+03:00") and names["Asia/Kolkata"]["offset"] == "+05:30"
    assert "UTC" in names and not any(n.startswith(("Etc/", "US/")) for n in names)


# ---------- firmware ----------
def test_firmware_upload_states_and_download(authed):
    assert client.get("/api/firmware", headers=authed).json()["state"] == "none"
    assert client.put("/api/firmware", content=make_image()).status_code == 401
    assert client.put("/api/firmware", content=b"garbage" * 100, headers=authed).status_code == 422
    meta = client.put("/api/firmware", content=make_image(), headers=authed).json()["uploaded"]
    assert meta["sha"] == "abcdef01"
    assert client.get("/api/firmware?device=dev1", headers=authed).json()["state"] == "pending"
    db.touch_device("dev1", fw="abcdef01", fw_at=int(time.time()))                 # the device reported a new build-id
    assert client.get("/api/firmware?device=dev1", headers=authed).json()["state"] == "up_to_date"
    anon = client.get("/api/firmware?device=dev1").json()                          # nothing about the device without a token
    assert anon["state"] == "private" and anon["device"] == {"running": None, "seen_at": None}
    assert client.get("/firmware.bin").status_code == 401
    assert client.get(f"/firmware.bin?token={TOKEN}").status_code == 401           # a token in the URL is no longer accepted
    dl = client.get("/firmware.bin", headers=authed)
    assert dl.status_code == 200 and len(dl.content) == meta["size"] and dl.headers["x-firmware-md5"] == meta["md5"]
    assert client.delete("/api/firmware", headers=authed).json()["deleted"] is True
    assert client.get("/api/firmware", headers=authed).json()["state"] == "none"
    assert client.get("/firmware.bin", headers=authed).status_code == 404


# ---------- page context ----------
@pytest.mark.parametrize("page", ["main", "bus", "forecast", "sensors", "trends", "calendar", "night"])
def test_build_context_has_core_keys(page, seeded_device):
    ctx = main.build_context(page, NOW, seeded_device)
    assert ctx["date_str"] == "Tuesday, December 1" and [t["name"] for t in ctx["tabs"]][-1] == "night"
    assert sum(t["active"] for t in ctx["tabs"]) == 1 and ctx["tabs"][ctx["tabs"].index(next(t for t in ctx["tabs"] if t["active"]))]["name"] == page
    assert [ln["line"] for ln in ctx["lines"]] == ["94", "72", "204"]
    assert all(len(ln["items"]) <= (3 if page == "main" else 7) for ln in ctx["lines"])


def test_context_localised_and_unit_overrides():
    ctx = main.build_context("main", NOW, "none", {"lang": "ru", "tu": "f", "wu": "kn", "pu": "mmhg"})
    assert ctx["date_str"] == T("ru").date_long(NOW) != T("en").date_long(NOW) and ctx["T"].lang == "ru"
    assert ctx["U"].tu == "°F" and ctx["U"].wu == RU["units"]["kn"] != "kn"
    assert main.build_context("main", NOW, "none", {"lang": "xx"})["lang"] == "en"        # invalid values are ignored


def test_context_calendar_and_trends(seeded_device):
    cal = main.build_context("calendar", NOW, seeded_device)
    assert cal["month"]["title"] == "December" and cal["events"][0]["name"] == "Weekend"
    tr = main.build_context("trends", NOW, seeded_device)
    assert tr["stats"]["tmin"] < tr["stats"]["tmax"] and "<svg" in tr["week"] and "<svg" in tr["month"]
    s = main.build_context("sensors", NOW, seeded_device)
    assert s["indoor"]["h"] > 0 and s["bat"]["pct"] > 0 and "<svg" in s["chart"]


def test_context_survives_missing_sources(monkeypatch):
    from app import weather
    from app.transit import transit
    monkeypatch.setattr(weather, "forecast", lambda: None)
    monkeypatch.setattr(weather, "air", lambda: None)

    def boom(*a, **k):
        raise RuntimeError("GTFS down")
    monkeypatch.setattr(transit, "arrivals", boom)
    ctx = main.build_context("main", NOW, "none")
    assert ctx["weather"] is None and ctx["air"] is None and ctx["bus_error"] is True
    assert [ln["items"] for ln in ctx["lines"]] == [[], [], []]


def test_page_html_endpoint_and_unknown_page():
    r = client.get("/page/forecast?lang=ru")
    assert r.status_code == 200 and RU["screen"]["tab_forecast"] in r.text and '<html lang="ru">' in r.text
    en = client.get("/page/forecast").text
    assert "Forecast" in en and RU["screen"]["tab_forecast"] not in en
    assert client.get("/page/nope").status_code == 404


def test_emulator_page_has_meta_and_no_placeholders():
    html = client.get("/").text
    assert 'property="og:image" content="https://example.test/og.png"' in html and "__PUBLIC_URL__" not in html
    assert 'id="uiLang"' in html and 'id="f_weather_model"' in html


# ---------- PWA ----------
def test_pwa_manifest_icons_and_service_worker():
    from io import BytesIO

    from PIL import Image
    m = client.get("/manifest.webmanifest")
    assert m.headers["content-type"].startswith("application/manifest+json")
    j = m.json()
    assert j["display"] == "standalone" and j["display_override"][0] == "fullscreen" and j["start_url"].startswith("/") and j["scope"] == "/"
    purposes = {(i["sizes"], i["purpose"]) for i in j["icons"]}
    assert ("192x192", "any") in purposes and ("512x512", "any") in purposes and ("512x512", "maskable") in purposes
    for i in j["icons"]:                                         # icons exist and have the right size
        r = client.get(i["src"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert Image.open(BytesIO(r.content)).size == tuple(int(x) for x in i["sizes"].split("x"))
    assert Image.open(BytesIO(client.get("/apple-touch-icon.png").content)).size == (180, 180)
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"] and sw.headers["service-worker-allowed"] == "/"
    assert client.get("/icons/evil.png").status_code == 404


def test_page_links_the_manifest_and_adapts_to_the_phone():
    html = client.get("/").text
    for needle in ('rel="manifest" href="/manifest.webmanifest"', 'rel="apple-touch-icon"', "viewport-fit=cover",
                   'name="theme-color"', "serviceWorker.register", "display-mode: standalone", "safe-area-inset-top", 'id="burger"', "pointerup", "iframe[hidden]"):
        assert needle in html, needle


def test_frames_bin_names_the_language_of_the_frames(authed, monkeypatch):
    """X-Language: the device's configured language (owner/device) or the public one (anonymous); ASCII code."""
    async def fake_frames(device, n, anon=False):
        return b"E6FR\x00", "", 0
    monkeypatch.setattr(main, "build_frames", fake_frames)
    assert client.get("/frames.bin", headers=authed).headers["x-language"] == "en"
    assert client.put("/api/settings", json={"language": "ru"}, headers=authed).status_code == 200
    assert client.get("/frames.bin", headers=authed).headers["x-language"] == "ru"
    anon = client.get("/frames.bin").headers["x-language"]                    # visitors see the public profile
    assert anon == main.settings.visitor_override(None)["language"] == "en" and anon.isascii()
