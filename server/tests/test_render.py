"""Browser rendering: PNG, binary frames for the firmware, frames.bin, previews, tab geometry. Needs Chromium."""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db, main, render
from app.transit import transit
from tests.conftest import NOW, make_arrivals
from tests.test_firmware_store import make_image
from tests.test_protocol import FRAME_BYTES, firmware_decode

pytestmark = pytest.mark.browser
VALID_CODES = {0, 1, 2, 3, 5, 6}


@pytest.fixture(scope="module")
def client():
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch(args=["--no-sandbox"]).close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Chromium unavailable: {e}")
    with TestClient(main.app) as c:                             # lifespan starts Playwright
        yield c


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(transit, "ensure_static", lambda **k: None)


def _frame_pixels(raw):
    return {n for b in raw for n in (b >> 4, b & 15)}


def test_screen_png_is_800x480_palette(client):
    r = client.get("/screen.png?page=main&emu=1")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and int(r.headers["x-next-wake"]) > 0
    im = Image.open(io.BytesIO(r.content))
    assert im.size == (800, 480)
    assert {c for _, c in im.convert("RGB").getcolors(maxcolors=64)} <= set(render.PALETTE)


def test_preview_uses_muted_colors(client):
    im = Image.open(io.BytesIO(client.get("/screen.png?page=main&emu=1&preview=1").content)).convert("RGB")
    assert {c for _, c in im.getcolors(maxcolors=64)} <= set(render.MUTED)


@pytest.mark.parametrize("page", main.PAGES)
def test_screen_bin_decodes_to_valid_frame(client, page):
    r = client.get(f"/screen.bin?page={page}")
    raw = firmware_decode(r.content)
    assert len(raw) == FRAME_BYTES and _frame_pixels(raw) <= VALID_CODES and len(r.content) < 80_000


def test_frames_bin_contract(client):
    r = client.get("/frames.bin?device=dev1&wake=timer&bv=4.05&fw=deadbeef")
    body = r.content
    assert body[:4] == b"E6FR" and body[4] == len(main.PAGES) <= 7
    off, sizes = 5, []
    for _ in range(body[4]):
        n = int.from_bytes(body[off:off + 4], "little"); off += 4
        assert 0 < n <= 0x10000                                 # a cache slot on the device is 64 KB
        raw = firmware_decode(body[off:off + n]); off += n
        assert len(raw) == FRAME_BYTES and _frame_pixels(raw) <= VALID_CODES
        sizes.append(n)
    assert off == len(body)                                      # no trailing bytes
    assert r.headers["x-frame-sizes"] == ",".join(map(str, sizes)) and int(r.headers["x-next-wake"]) > 0
    st = db.device("dev1")
    assert st["fw"] == "deadbeef" and st["last_wake"] == "timer" and st["battery_v"] == pytest.approx(4.05)


def test_frames_bin_advertises_uploaded_firmware(client, monkeypatch):
    from app import firmware
    monkeypatch.setattr(main, "API_TOKEN", "")
    assert "x-firmware-sha" not in client.get("/frames.bin?device=dev1").headers
    meta = firmware.save(make_image())
    try:
        h = client.get("/frames.bin?device=dev1").headers
        assert (h["x-firmware-sha"], h["x-firmware-md5"], int(h["x-firmware-size"])) == (meta["sha"], meta["md5"], meta["size"])
        assert len(h["x-firmware-md5"]) == 32 and len(h["x-firmware-sha"]) == 8
    finally:
        firmware.delete()


def test_emulator_requests_do_not_touch_device_state(client):
    client.get("/screen.png?page=bus&device=dev9&emu=1")
    assert db.device("dev9") is None
    client.get("/screen.png?page=bus&device=dev9&wake=button2")
    assert db.device("dev9")["last_page"] == "bus"


def test_og_image_shows_the_screen_the_page_opens_with(client, monkeypatch):
    seen = []
    real = main.render_html
    monkeypatch.setattr(main, "render_html", lambda page, now, device, ovr=None, anon=False: (seen.append((page, device, ovr, anon)), real(page, now, device, ovr, anon))[1])
    client.put("/api/settings", json={"language": "ru", "temp_unit": "f"})
    main._og.clear()
    r = client.get("/og.png")                                   # no parameters: Home, public profile, anonymous
    assert Image.open(io.BytesIO(r.content)).size == (1200, 630)
    assert seen[-1] == ("main", main.DEFAULT_DEVICE, {}, True)
    client.get("/og.png?page=bus&lang=en&device=t1")            # like a link to the page ?page=bus&lang=en&device=t1
    assert seen[-1] == ("bus", "t1", {"lang": "en"}, True)
    assert client.get("/og.png?page=nope").status_code == 404
    assert client.get("/og.png?device=../x").status_code == 404


def test_og_meta_in_page_carries_the_opening_parameters(client):
    html = client.get("/?page=trends&device=t1&lang=ru&evil=1").text
    assert 'property="og:image" content="https://example.test/og.png?page=trends&device=t1&lang=ru"' in html
    assert "evil" not in html


def test_tabs_geometry_for_clickable_tabs(client):
    j = client.get("/api/tabs").json()
    kinds = [i["kind"] for i in j["items"]]
    assert kinds == ["tab"] * 7 and [i["page"] for i in j["items"]] == main.PAGES
    assert all(0 <= i["x"] and i["x"] + i["w"] <= 800 and i["y"] + i["h"] <= 60 for i in j["items"])
    xs = [i["x"] for i in j["items"]]
    assert xs == sorted(xs)                                      # left to right without overlaps
    assert client.get("/api/tabs?lang=ru").json() != j           # Russian tabs have different widths


def test_changing_language_changes_rendered_frame(client):
    en = client.get("/screen.bin?page=calendar").content
    client.put("/api/settings", json={"language": "ru"})
    ru = client.get("/screen.bin?page=calendar").content
    assert en != ru


def test_frames_bin_tells_the_device_which_tab_to_open(client):
    r = client.get("/frames.bin?device=t1&now=2026-12-01T21:30:00")
    assert r.headers["X-Home-Page"] == str(main.PAGES.index("night"))
    r = client.get("/frames.bin?device=t1&now=2026-12-01T12:00:00")
    assert r.headers["X-Home-Page"] == "0"


# ---------- evening photo frame ----------
def test_photo_frame_protocol(client, monkeypatch, tmp_path):
    import json

    from app import photoframe
    monkeypatch.setattr(photoframe, "CACHE", tmp_path / "photo")
    monkeypatch.setattr(photoframe, "USER_CONTENT", tmp_path / "content")
    monkeypatch.setattr(photoframe, "PHOTOS", tmp_path / "content" / "photos")
    for mode in photoframe.IMAGE_MODES:                                       # a 'downloaded' picture of each kind
        for it in photoframe.catalog(mode):
            p = photoframe.image_path(mode, it["id"])
            p.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (900, 600), (30, 140, 90)).save(p, "JPEG")
    puzzle = {"id": "t", "rating": 900, "fen": "8/R7/p2pkpp1/8/4KPP1/7r/8/8 w - - 0 1", "themes": ["mateIn2"]}
    evening, noon = "2026-12-01T18:00:00", "2026-12-01T12:00:00"
    assert client.get(f"/frames.bin?device=t1&now={evening}").headers["x-photo"] == str(6 * 3600)
    assert "x-photo" not in client.get(f"/frames.bin?device=t1&now={noon}").headers
    seen = set()
    for k in range(7):                                                         # every mode in turn yields a whole frame
        day = f"2026-12-{10 + k}T19:00:00"
        photoframe.puzzle_path(__import__("datetime").date(2026, 12, 10 + k), "easiest").parent.mkdir(parents=True, exist_ok=True)
        photoframe.puzzle_path(__import__("datetime").date(2026, 12, 10 + k), "easiest").write_text(json.dumps(puzzle))
        main._photos.clear()
        body = client.get(f"/photo.bin?now={day}").content
        px = firmware_decode(body)
        assert len(px) == FRAME_BYTES and {b >> 4 for b in px} | {b & 15 for b in px} <= VALID_CODES
        seen.add(photoframe.mode_order(__import__("datetime").date(2026, 12, 10 + k))[0])
    assert len(seen) >= 5
    r = client.get(f"/screen.png?page=photo&emu=1&preview=1&now={evening}")
    assert Image.open(io.BytesIO(r.content)).size == (800, 480)
