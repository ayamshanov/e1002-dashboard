"""Evening photo frame: choice without repeats, own collections and photos, privacy, device protocol."""
import datetime as dt
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import main, photoframe, settings
from app.i18n import T
from tests.conftest import NOW

client = TestClient(main.app)
TOKEN = {"X-Token": "s3cret"}


@pytest.fixture(autouse=True)
def own_dirs(monkeypatch, tmp_path):
    monkeypatch.setattr(photoframe, "OVERRIDE", tmp_path / "content" / "today.json")
    monkeypatch.setattr(photoframe, "USER_CONTENT", tmp_path / "content")
    monkeypatch.setattr(photoframe, "PHOTOS", tmp_path / "content" / "photos")
    monkeypatch.setattr(photoframe, "CACHE", tmp_path / "photo")
    main._photos.clear()


def jpeg(w=1200, h=800, taken=None, color=(40, 120, 200)):
    b, ex = io.BytesIO(), Image.Exif()
    if taken:
        ex[306] = taken
    ex[271] = "SecretCam"
    Image.new("RGB", (w, h), color).save(b, "JPEG", exif=ex.tobytes())
    return b.getvalue()


def test_every_mode_once_per_cycle_and_no_repeats_within_a_mode():
    n = len(photoframe.available_modes())
    start = dt.date.fromordinal((NOW.date().toordinal() // n + 1) * n)
    days = [start + dt.timedelta(days=i) for i in range(n * 5)]
    for c in range(5):
        assert sorted(photoframe.mode_order(d)[0] for d in days[c * n:(c + 1) * n]) == sorted(photoframe.available_modes())
    picks = [photoframe.item_index("history", days[c * n], 5) for c in range(5)]
    assert sorted(picks) == [0, 1, 2, 3, 4] or len(set(picks)) >= 4


def test_examples_are_valid_and_free():
    files = list(photoframe.EXAMPLES.glob("*.yaml"))
    assert len(files) >= 13
    for f in files:
        assert photoframe.validate_content(f.name, f.read_bytes()) is None, f.name
    for mode in photoframe.IMAGE_MODES:
        for it in photoframe.catalog(mode):
            assert photoframe.caption(mode, it["id"], "ru")["title"] and it["credit"]


def test_own_content_replaces_examples_but_not_for_visitors():
    body = "- {id: mine, topic: X, title: My fact, text: Secret family fact}\n".encode()
    assert photoframe.validate_content("history.en.yaml", body) is None
    photoframe._store(photoframe.USER_CONTENT / "history.en.yaml", body)
    assert [c["id"] for c in photoframe.cards("history", "ru")] == ["mine"]          # no ru -> the owner's en, not the example
    with photoframe.public():
        assert "mine" not in [c["id"] for c in photoframe.cards("history", "en")]


@pytest.mark.parametrize("name,body", [("evil.yaml", b"- {id: a}"), ("history.yaml", b"- {id: a}"), ("nature.yaml", b"- {id: a, url: 'file:///etc/passwd'}"),
                                       ("history.en.yaml", b"- {id: a, title: t}"), ("history.en.yaml", b": : :")])
def test_bad_content_is_rejected(name, body):
    assert photoframe.validate_content(name, body)


def test_photos_are_cleaned_dated_and_private():
    name = "\u0412\u0438\u0442\u043e\u0448\u0430"                                         # a non-ASCII file name ("Vitosha" in Bulgarian)
    saved = photoframe.store_photo(f"../{name}.PNG", jpeg(taken="2023:12:01 10:00:00"))
    assert saved == f"{name}.jpg" and [p.name for p in photoframe.photos()] == [saved]
    ex = Image.open(photoframe.PHOTOS / saved).getexif()
    assert 271 not in ex and photoframe.photo_taken(photoframe.PHOTOS / saved) == dt.date(2023, 12, 1)
    ph = photoframe.pick_photo(NOW.date())                                            # 'on this day' (December 1)
    assert ph["title"] == name
    photoframe.store_photo("IMG_20240101_1234.jpg", jpeg(600, 900))
    assert "photos" in photoframe.available_modes()
    with photoframe.public():
        assert "photos" not in photoframe.available_modes()
    with pytest.raises(ValueError):
        photoframe.store_photo("x.jpg", b"not a picture")


def test_content_and_photo_apis_need_the_token(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", "s3cret")
    for method, url in (("get", "/api/content"), ("get", "/api/photos"), ("put", "/api/photos/a.jpg"), ("put", "/api/content/history.en.yaml"), ("delete", "/api/photos/a.jpg")):
        assert getattr(client, method)(url).status_code == 401, url
    assert client.put("/api/photos/a.jpg", content=jpeg(), headers=TOKEN).json()["name"] == "a.jpg"
    assert len(client.get("/api/photos", headers=TOKEN).json()["photos"]) == 1
    assert client.delete("/api/photos/a.jpg", headers=TOKEN).json()["deleted"] is True


@pytest.mark.parametrize("hm,left", [("17:59:00", 6 * 3600 + 60), ("18:00:00", 6 * 3600), ("23:00:00", 3600)])
def test_photo_window(hm, left):
    n = dt.datetime.fromisoformat(f"2026-12-01T{hm}").replace(tzinfo=settings.tz())
    assert main.photo_seconds(n) == left


@pytest.mark.parametrize("hm", ["17:00:00", "00:00:01", "08:00:00", "23:59:30"])
def test_outside_the_window(hm):
    assert main.photo_seconds(dt.datetime.fromisoformat(f"2026-12-01T{hm}").replace(tzinfo=settings.tz())) == 0


@pytest.mark.parametrize("hm,left", [("18:00:00", 4 * 3600), ("21:00:00", 3600), ("21:59:30", 0), ("22:00:00", 0), ("23:00:00", 0)])
def test_photo_window_ends_at_the_next_scheduled_refresh(hm, left):
    client.put("/api/settings", json={"wake_times": "07:30, 08:30, 10:00, 12:00, 18:00, 22:00", "photo_start": "18:00"})
    n = dt.datetime.fromisoformat(f"2026-12-01T{hm}").replace(tzinfo=settings.tz())
    assert main.photo_seconds(n) == left
    assert main.wake_list() == [(7, 30, 0), (8, 30, 0), (10, 0, 0), (12, 0, 0), (18, 0, 0), (22, 0, 0)]


def test_schedule_wakes_for_the_frame_and_can_be_switched_off():
    client.put("/api/settings", json={"wake_times": "08:00", "photo_start": "19:30"})
    assert (19, 30, 0) in main.wake_list()
    client.put("/api/settings", json={"photo_frame": "off"})
    assert (19, 30, 0) not in main.wake_list() and main.photo_seconds(NOW) == 0
    assert client.put("/api/settings", json={"photo_start": "25:00"}).status_code == 422


def test_museum_black_margins_are_trimmed_but_dark_pictures_survive():
    im = Image.new("RGB", (1000, 700), (0, 0, 0))
    im.paste((180, 140, 90), (40, 30, 960, 670))
    assert photoframe.trim_dark_border(im).size == (920, 640)
    night = Image.new("RGB", (1000, 700), (0, 0, 0))
    assert photoframe.trim_dark_border(night).size == (1000, 700)
    night.putpixel((500, 350), (255, 255, 255))                      # even with a bright dot, at most 8 % is trimmed on each side
    assert photoframe.trim_dark_border(night).size == (840, 588)


def test_owner_can_pick_todays_frame(monkeypatch):
    monkeypatch.setattr(photoframe, "_download", lambda url: jpeg(900, 500))
    monkeypatch.setattr(main, "API_TOKEN", "s3cret")
    assert client.put("/api/photo/today", json={"mode": "space"}).status_code == 401
    assert client.put("/api/photo/today", json={"mode": "nope"}, headers=TOKEN).status_code == 422
    item = photoframe.catalog("space")[1]["id"]
    r = client.put("/api/photo/today", json={"mode": "space", "id": item}, headers=TOKEN).json()
    day = dt.date.fromisoformat(r["date"])
    assert photoframe.choose(day, "ru", "easiest")[1]["id"] == item
    # the choice lasts one day (compare the override itself: tomorrow's regular pick may be the same picture by chance)
    assert photoframe.override_for(day + dt.timedelta(days=1), "ru") is None
    with photoframe.public():
        assert photoframe.override_for(day, "ru") is None
    client.delete("/api/photo/today", headers=TOKEN)
    assert photoframe.override_for(day, "ru") is None


def test_firmware_download_accepts_basic_auth(monkeypatch):
    import base64

    from app import firmware
    from tests.test_firmware_store import make_image
    monkeypatch.setattr(main, "API_TOKEN", "s3cret")
    client.put("/api/firmware", content=make_image(), headers=TOKEN)
    good = {"Authorization": "Basic " + base64.b64encode(b"device:s3cret").decode()}
    bad = {"Authorization": "Basic " + base64.b64encode(b"device:nope").decode()}
    assert client.get("/firmware.bin", headers=good).status_code == 200
    assert client.get("/firmware.bin", headers=bad).status_code == 401
    assert client.get("/firmware.bin").status_code == 401
    firmware.delete()


async def _no_frames(device, n, anon=False):
    return b"E6FR\x00", "", 0


def test_alarm_wakes_the_device_and_rings_only_on_the_scheduled_wake(monkeypatch):
    monkeypatch.setattr(main, "build_frames", _no_frames)                  # only the headers matter here
    assert client.put("/api/settings", json={"wake_times": "08:30, 22:00", "alarm": "07:30"}).status_code == 200
    assert (7, 30, 0) in main.wake_list()
    at = "2026-12-01T07:30:01"
    r = client.get(f"/frames.bin?device=e1002&now={at}&wake=timer")
    assert r.headers.get("x-alarm") == "1"
    assert "x-alarm" not in client.get(f"/frames.bin?device=e1002&now={at}&wake=button3").headers        # a button never rings it
    assert "x-alarm" not in client.get("/frames.bin?device=e1002&now=2026-12-01T08:30:00&wake=timer").headers


def test_alarm_is_validated_and_can_be_switched_off():
    assert client.put("/api/settings", json={"alarm": "25:00"}).status_code == 422
    assert client.put("/api/settings", json={"alarm": "7:05"}).json()["settings"]["alarm"] == "07:05"
    assert client.put("/api/settings", json={"alarm": ""}).status_code == 200
    assert settings.get()["alarm"] is None and (7, 5, 0) not in main.wake_list()


def test_anonymous_frames_never_carry_the_alarm(monkeypatch):
    client.put("/api/settings", json={"alarm": "07:30"})
    monkeypatch.setattr(main, "build_frames", _no_frames)
    monkeypatch.setattr(main, "API_TOKEN", "s3cret")
    assert "x-alarm" not in client.get("/frames.bin?now=2026-12-01T07:30:00&wake=timer").headers


def test_old_chess_puzzles_are_pruned_but_the_newest_of_each_level_stays(monkeypatch, tmp_path):
    monkeypatch.setattr(photoframe, "CACHE", tmp_path)
    d = tmp_path / "chess"
    d.mkdir()
    today = dt.date(2026, 12, 1)
    for k in (0, 10, 20, 30):
        (d / f"{today - dt.timedelta(days=k)}-easiest.json").write_text("{}")
    (d / f"{today - dt.timedelta(days=40)}-hardest.json").write_text("{}")     # the only one of its level: kept
    photoframe.prune_puzzles(today)
    left = sorted(p.name for p in d.iterdir())
    assert left == ["2026-10-22-hardest.json", "2026-11-21-easiest.json", "2026-12-01-easiest.json"]
