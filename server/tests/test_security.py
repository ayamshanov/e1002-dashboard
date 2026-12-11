"""Service protection: anonymous load never hinders the device, no API_TOKEN means no owner, no token in URLs,
large bodies and decompression bombs are refused, same-name photos are not overwritten, the render Chromium stays offline."""
import asyncio
import datetime as dt
import io
import socketserver
import threading
from http.server import BaseHTTPRequestHandler

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import firmware, main, photoframe, render, settings
from tests.test_firmware_store import make_image
from tests.test_photoframe import jpeg

client = TestClient(main.app)             # no lifespan: Chromium doesn't start; rendering is faked where needed
TOKEN = "s3cret"
AUTH = {"X-Token": TOKEN}


def _png(color=(255, 255, 255)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (800, 480), color).save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def fake_chromium(monkeypatch):
    """Rendering without a browser: a white frame; counts calls and how many ran at once."""
    stats = {"calls": 0, "active": 0, "max_active": 0, "sleep": 0.01}

    async def png(html, width=800, height=480):
        stats["calls"] += 1
        stats["active"] += 1
        stats["max_active"] = max(stats["max_active"], stats["active"])
        await asyncio.sleep(stats["sleep"])
        stats["active"] -= 1
        return _png()

    monkeypatch.setattr(main.renderer, "png", png)
    monkeypatch.setattr(main, "_anon_sem", asyncio.Semaphore(main.ANON_RENDERS))     # locks bound to this test's event loop
    monkeypatch.setattr(main, "_frames_lock", asyncio.Lock())
    return stats


# ---------- no API_TOKEN, no owner ----------
def test_no_token_means_nobody_is_owner_outside_dev(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", "")
    monkeypatch.setattr(main, "DEV", False)
    assert not main.is_owner(None) and not main.is_owner("") and not main.is_owner("anything")
    assert client.get("/api/settings").json()["owner"] is False
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/telemetry", json={"device": "t1", "samples": []}).status_code == 401
    assert client.put("/api/settings", json={"language": "ru"}).status_code == 403          # read-only, as before
    assert client.put("/api/firmware", content=make_image()).status_code == 403
    assert client.get("/firmware.bin").status_code == 403
    monkeypatch.setattr(main, "DEV", True)                                                  # local development: as before
    assert main.is_owner(None) and client.get("/api/settings").json()["owner"] is True


def test_with_token_only_the_token_is_owner_even_in_dev(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    monkeypatch.setattr(main, "DEV", True)
    assert main.is_owner(TOKEN) and not main.is_owner(None) and not main.is_owner(TOKEN + "x") and not main.is_owner("")
    assert client.put("/api/settings", json={"language": "ru"}, headers={"X-Token": "nope"}).status_code == 401
    assert client.post("/api/admin/purge?device=t1", headers={"X-Token": "nope"}).status_code == 401
    assert client.post("/api/admin/purge?device=t1", headers=AUTH).status_code == 200


def test_purge_needs_a_real_token_even_in_dev(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", "")
    assert main.DEV and client.post("/api/admin/purge?device=t1").status_code == 401


def test_startup_warns_loudly_without_token(monkeypatch, caplog):
    monkeypatch.setattr(main, "API_TOKEN", "")
    monkeypatch.setattr(main, "DEV", False)
    monkeypatch.setenv("NO_WARMUP", "1")

    async def nothing():
        return None
    monkeypatch.setattr(main.renderer, "start", nothing)
    monkeypatch.setattr(main.renderer, "stop", nothing)
    with TestClient(main.app):
        pass
    assert "API_TOKEN is not set" in caplog.text


# ---------- a token in the URL is not accepted ----------
def test_firmware_download_ignores_token_in_query(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    client.put("/api/firmware", content=make_image(), headers=AUTH)
    try:
        assert client.get(f"/firmware.bin?token={TOKEN}").status_code == 401
        assert client.get("/firmware.bin", headers=AUTH).status_code == 200
    finally:
        firmware.delete()


# ---------- anonymous load ----------
def test_anonymous_frames_do_not_wait_for_the_device_lock(fake_chromium):
    async def go():
        await main._frames_lock.acquire()                     # the device is 'building frames'
        try:
            body, sizes, home = await asyncio.wait_for(main.build_frames("e1002", main.anon_now(None), anon=True), 10)
        finally:
            main._frames_lock.release()
        return body
    assert asyncio.run(go())[:4] == b"E6FR"
    assert fake_chromium["calls"] == len(main.PAGES)


def test_anonymous_renders_run_at_most_two_at_a_time(fake_chromium):
    fake_chromium["sleep"] = 0.05                             # rendering takes longer than preparing HTML: without the queue they would overlap

    async def go():
        base = main.anon_now(None)
        await asyncio.gather(*(main.build_frames("e1002", base - dt.timedelta(minutes=10 * k), anon=True) for k in range(4)))
    asyncio.run(go())
    assert fake_chromium["calls"] == 4 * len(main.PAGES) and fake_chromium["max_active"] == main.ANON_RENDERS


def test_device_render_goes_ahead_of_queued_anonymous_ones():
    r = render.Renderer()
    order = []

    async def job(name, low, hold=0.0):
        token = render.low_priority.set(low)
        try:
            async with r._turn():                             # noqa: SLF001
                order.append(name)
                await asyncio.sleep(hold)
        finally:
            render.low_priority.reset(token)

    async def go():
        first = asyncio.create_task(job("anon1", True, 0.05))
        await asyncio.sleep(0.01)                             # anon1 holds the browser
        rest = [asyncio.create_task(job(f"anon{k}", True)) for k in (2, 3)]
        await asyncio.sleep(0.01)                             # anon2, anon3 are queued
        rest.append(asyncio.create_task(job("device", False)))
        await asyncio.gather(first, *rest)
    asyncio.run(go())
    assert order[0] == "anon1" and order[1] == "device" and sorted(order[2:]) == ["anon2", "anon3"]
    assert r.urgent == 0 and not r.lock.locked()


def test_device_keeps_priority_between_its_pages():
    """While the device prepares the next tab's HTML (browser idle), no anonymous render squeezes in."""
    r = render.Renderer()
    order = []

    async def page(name, low):
        token = render.low_priority.set(low)
        try:
            async with r._turn():                             # noqa: SLF001
                order.append(name)
        finally:
            render.low_priority.reset(token)

    async def device():
        async with r.urgent_batch():
            for k in range(3):
                await page(f"dev{k}", False)
                await asyncio.sleep(0.05)                     # 'preparing HTML': the browser is idle meanwhile

    async def go():
        dev = asyncio.create_task(device())
        await asyncio.sleep(0.01)
        await asyncio.gather(dev, page("anon", True))
    asyncio.run(go())
    assert order == ["dev0", "dev1", "dev2", "anon"]
    assert r.urgent == 0 and not r.lock.locked()


def test_anonymous_now_is_clamped_and_rounded():
    real = dt.datetime.now(settings.tz())
    far = main.anon_now((real + dt.timedelta(days=30)).isoformat())
    assert far <= real + main.ANON_NOW_RANGE and far > real + main.ANON_NOW_RANGE - dt.timedelta(minutes=10)
    past = main.anon_now((real - dt.timedelta(days=365)).isoformat())
    assert past >= real - main.ANON_NOW_RANGE - dt.timedelta(minutes=10)
    a = main.anon_now((real + dt.timedelta(hours=1)).replace(minute=31, second=7).isoformat())
    b = main.anon_now((real + dt.timedelta(hours=1)).replace(minute=38, second=59).isoformat())
    assert a == b and a.minute == 30 and a.second == 0                       # one ten-minute slot, one frame
    cur = main.anon_now(None)
    assert cur.second == 0 and real - dt.timedelta(minutes=1) < cur <= real        # without now the clock is right to the minute
    junk = main.anon_now("garbage")                                                # an unparsable now -> current time, rounded
    assert junk.second == 0 and junk.minute % 10 == 0 and abs(junk - real) < dt.timedelta(minutes=10)


def test_anonymous_screen_png_is_cached_and_cache_busters_do_not_help(fake_chromium):
    t = (dt.datetime.now(settings.tz()) + dt.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    urls = [f"/screen.png?page=main&emu=1&_={k}&now={(t + dt.timedelta(minutes=k)).isoformat()}&junk={k}" for k in range(5)]
    assert all(client.get(u).status_code == 200 for u in urls)
    assert fake_chromium["calls"] == 1
    client.get(f"/screen.png?page=main&emu=1&lang=ru&now={t.isoformat()}")           # another language, another picture
    assert fake_chromium["calls"] == 2
    assert len(main._anon_cache.items) <= main._anon_cache.size


def test_anonymous_render_endpoints_are_rate_limited(monkeypatch, fake_chromium):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    monkeypatch.setattr(main, "_render_limit", main.RateLimit(3))
    main._og.clear()
    assert [client.get("/page/main").status_code for _ in range(3)] == [200] * 3
    r = client.get("/screen.png?page=main&emu=1")
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    for url in ("/frames.bin", "/screen.bin", "/photo.bin", "/og.png?page=bus"):
        assert client.get(url, headers={"X-Token": "wrong"} if url != "/og.png?page=bus" else {}).status_code == 429, url


def test_owner_is_not_rate_limited(monkeypatch, fake_chromium):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    monkeypatch.setattr(main, "_render_limit", main.RateLimit(1))
    assert [client.get("/screen.png?page=main", headers=AUTH).status_code for _ in range(4)] == [200] * 4
    assert client.get("/screen.png?page=main").status_code == 200 and client.get("/screen.png?page=main").status_code == 429


def test_rate_limit_table_is_bounded():
    rl = main.RateLimit(1, max_keys=3)
    assert all(rl.allow(ip) for ip in ("a", "b", "c", "d")) and len(rl.hits) == 3
    assert not rl.allow("d") and rl.allow("a")                     # 'a' was evicted as the oldest, so it is allowed again


def test_visitor_validate_is_limited_per_ip_and_in_total(monkeypatch):
    ok = [client.post("/api/visitor/validate", json={"language": "en"}).status_code for _ in range(11)]
    assert ok[:10] == [200] * 10 and ok[10] == 429
    monkeypatch.setattr(main, "_validate_per_ip", main.RateLimit(100))
    monkeypatch.setattr(main, "_validate_total", main.RateLimit(2, max_keys=1))
    ok = [client.post("/api/visitor/validate", json={"language": "en"}).status_code for _ in range(3)]
    assert ok == [200, 200, 429]


# ---------- uploads ----------
def test_oversized_uploads_are_rejected_by_content_length(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    monkeypatch.setattr(photoframe, "MAX_PHOTO_BYTES", 1000)
    monkeypatch.setattr(photoframe, "MAX_CONTENT", 1000)
    monkeypatch.setattr(firmware, "MAX_SIZE", 1000)
    for url in ("/api/photos/a.jpg", "/api/content/history.en.yaml", "/api/firmware"):
        r = client.put(url, content=b"x" * 1001, headers=AUTH)
        assert r.status_code == 413, url
    assert client.put("/api/photos/a.jpg", content=b"x" * 1001).status_code == 401             # without a token the body is never read


def test_body_is_rejected_by_content_length_before_reading():
    from starlette.requests import Request

    async def receive():
        raise AssertionError("the body must not be read")
    req = Request({"type": "http", "method": "PUT", "headers": [(b"content-length", b"999999999")]}, receive)
    with pytest.raises(main.HTTPException) as e:
        asyncio.run(main.read_body(req, 1000))
    assert e.value.status_code == 413


def test_oversized_streamed_upload_without_length_is_cut_off(monkeypatch):
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    monkeypatch.setattr(photoframe, "MAX_PHOTO_BYTES", 1000)
    def chunks():                                              # no Content-Length (chunked)
        for _ in range(100):
            yield b"x" * 100
    r = client.put("/api/photos/a.jpg", content=chunks(), headers=AUTH)
    assert r.status_code == 413


def test_same_photo_name_is_not_overwritten(monkeypatch, tmp_path):
    monkeypatch.setattr(photoframe, "PHOTOS", tmp_path / "photos")
    monkeypatch.setattr(main, "API_TOKEN", TOKEN)
    names = [client.put("/api/photos/Sea view.jpg", content=jpeg(color=c), headers=AUTH).json()["name"]
             for c in ((10, 10, 10), (200, 10, 10), (10, 200, 10))]
    assert names == ["Sea view.jpg", "Sea view-2.jpg", "Sea view-3.jpg"]
    assert len(photoframe.photos()) == 3
    first = Image.open(tmp_path / "photos" / "Sea view.jpg").convert("RGB").getpixel((5, 5))
    assert first[0] < 60                                       # the first photo is still dark: not overwritten


def test_decompression_bombs_are_rejected(monkeypatch, tmp_path):
    assert Image.MAX_IMAGE_PIXELS == photoframe.MAX_PIXELS == 50_000_000
    monkeypatch.setattr(photoframe, "PHOTOS", tmp_path / "photos")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    for w, h in ((40, 40), (100, 100)):                        # above the limit (Pillow warning) and above twice the limit (error)
        with pytest.raises(ValueError, match="too large"):
            photoframe.store_photo("big.jpg", jpeg(w, h))
        with pytest.raises(ValueError):
            photoframe._check_image(jpeg(w, h))                # noqa: SLF001  same for downloaded pictures
    assert photoframe.store_photo("ok.jpg", jpeg(20, 20)) == "ok.jpg"


# ---------- the render Chromium stays offline ----------
@pytest.mark.browser
def test_renderer_cannot_reach_the_network():
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):                                      # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), H)          # not HTTPServer: it does a DNS lookup on start (getfqdn)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    red = io.BytesIO()
    Image.new("RGB", (10, 10), (255, 0, 0)).save(red, "PNG")
    import base64
    inline = "data:image/png;base64," + base64.b64encode(red.getvalue()).decode()
    html = (f'<html><head><link rel="stylesheet" href="{base}/a.css"><style>@import url("{base}/b.css");</style></head>'
            f'<body style="margin:0"><img src="{inline}" style="width:100px;height:100px;display:block">'
            f'<img src="{base}/c.png"><script src="{base}/d.js"></script><iframe src="{base}/e"></iframe>'
            f'<script>fetch("{base}/f").catch(() => 0)</script></body></html>')

    async def go():
        r = render.Renderer()
        try:
            await r.start()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"Chromium unavailable: {e}")
        try:
            return await r.png(html)
        finally:
            await r.stop()
    try:
        shot = asyncio.run(go())
    finally:
        srv.shutdown()
    assert hits == []                                          # not a single outbound request
    assert Image.open(io.BytesIO(shot)).convert("RGB").getpixel((50, 50)) == (255, 0, 0)    # inlined (data:) content is drawn
