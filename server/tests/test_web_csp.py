"""Web UI: the owner's token lives in localStorage, so the page must never let a foreign script run.
Checks the headers (a nonce CSP on every response, no framing) and that data from external sources (line names from
GTFS, the firmware version string from the device, names from the API) is shown as text, not markup."""
import io
import json
import re
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import main

client = TestClient(main.app)            # no lifespan: the render Chromium doesn't start


def _csp(r) -> dict:
    out = {}
    for part in r.headers["content-security-policy"].split(";"):
        name, *vals = part.split()
        out[name] = vals
    return out


def test_shell_has_nonce_csp_and_no_framing():
    r = client.get("/")
    assert r.status_code == 200
    csp = _csp(r)
    nonce = [v for v in csp["script-src"] if v.startswith("'nonce-")]
    assert len(nonce) == 1 and "'unsafe-inline'" not in csp["script-src"] and "'unsafe-eval'" not in csp["script-src"]
    n = nonce[0][len("'nonce-"):-1]
    assert len(n) >= 16
    scripts = re.findall(r"<script\b[^>]*>", r.text)
    assert scripts and all(s == f'<script nonce="{n}">' for s in scripts)       # every inline script carries the response's nonce
    assert csp["default-src"] == ["'self'"] and csp["object-src"] == ["'none'"] and csp["base-uri"] == ["'none'"]
    assert csp["frame-ancestors"] == ["'none'"] and csp["connect-src"] == ["'self'"] and csp["frame-src"] == ["'self'"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in r.headers["permissions-policy"] and "geolocation=()" in r.headers["permissions-policy"]
    assert "strict-transport-security" not in r.headers                         # HSTS is the proxy's job


def test_nonce_differs_between_requests():
    a, b = client.get("/"), client.get("/?page=bus")
    na = re.search(r"'nonce-([^']+)'", a.headers["content-security-policy"]).group(1)
    nb = re.search(r"'nonce-([^']+)'", b.headers["content-security-policy"]).group(1)
    assert na != nb and f'nonce="{nb}"' in b.text and f'nonce="{na}"' not in b.text


def test_shell_has_no_inline_event_handlers():
    """Handlers in attributes (onclick=…) don't run under a nonce CSP, so there must be none."""
    html = client.get("/").text
    assert not re.search(r"<[^>]+\son[a-z]+\s*=", html, re.I)
    assert "javascript:" not in html


def test_screen_page_allows_no_scripts_and_only_same_origin_framing():
    r = client.get("/page/main")
    assert r.status_code == 200
    csp = _csp(r)
    assert csp["default-src"] == ["'none'"] and "script-src" not in csp            # templates have no scripts and never will
    assert csp["frame-ancestors"] == ["'self'"]
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "<script" not in r.text.lower()


@pytest.mark.parametrize("path", ["/api/config", "/api/settings", "/healthz", "/manifest.webmanifest"])
def test_other_responses_cannot_run_scripts_or_be_framed(path):
    r = client.get(path)
    assert r.status_code == 200
    csp = _csp(r)
    assert csp["default-src"] == ["'none'"] and csp["frame-ancestors"] == ["'none'"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_service_worker_may_fetch_same_origin():
    """The CSP of sw.js applies to the worker itself: with default-src 'none' it couldn't fetch anything."""
    r = client.get("/sw.js")
    assert _csp(r)["default-src"] == ["'self'"]
    assert re.search(r'const CACHE = "e1002-pwa-v(\d+)"', r.text) and "e1002-pwa-v1\"" not in r.text


# ---------- in the browser: external strings are shown as text ----------
EVIL = '<img src=x onerror="window.__pwned=1">'
BASE = "http://e1002.test"


TABS = {"width": 800, "height": 480, "items": [
    {"kind": "prev", "x": 0, "y": 0, "w": 20, "h": 30}, {"kind": "tab", "page": "main", "x": 20, "y": 0, "w": 60, "h": 30},
    {"kind": "tab", "page": EVIL, "x": 80, "y": 0, "w": 60, "h": 30}, {"kind": "next", "x": 140, "y": 0, "w": 20, "h": 30}]}


def _png() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (800, 480), "white").save(b, "PNG")
    return b.getvalue()


def _patch(path: str, data: dict) -> dict:
    """Fakes API responses as if GTFS, the geocoder and the device had sent markup."""
    if path == "/api/settings":
        data["resolved"]["stop"] = {"code": "1289", "name": EVIL, "lines": [[EVIL, 7], ["94", 50]]}
        data["resolved"]["city_name"] = EVIL
    elif path == "/api/firmware":
        data = {"state": "pending", "uploaded": {"sha": EVIL, "size": 2048, "uploaded_at": 0}, "device": {"running": EVIL, "seen_at": 0}}
    elif path == "/api/timezones":
        data["timezones"].append({"region": EVIL, "name": "Evil/" + EVIL, "offset": "+00:00"})
    return data


@pytest.mark.browser
def test_external_strings_are_rendered_as_text():
    from playwright.sync_api import sync_playwright

    png = _png()

    def handle(route):
        req = route.request
        u = urlsplit(req.url)
        if u.path == "/screen.png":
            return route.fulfill(status=200, body=png, content_type="image/png")
        if u.path == "/api/tabs":                  # tab geometry is measured by the render Chromium, which isn't running here
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(TABS))
        r = client.request(req.method, u.path + ("?" + u.query if u.query else ""), content=req.post_data_buffer,
                           headers={k: v for k, v in req.headers.items() if k.lower() in ("content-type", "x-token")})
        body = r.content
        if u.path in ("/api/settings", "/api/firmware", "/api/tabs", "/api/timezones") and req.method == "GET":
            body = json.dumps(_patch(u.path, r.json())).encode()
        headers = {k: v for k, v in r.headers.items() if k.lower() not in ("content-length", "content-encoding")}
        route.fulfill(status=r.status_code, headers=headers, body=body)

    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(service_workers="block", viewport={"width": 1400, "height": 900})
        ctx.add_init_script("window.__csp=[];document.addEventListener('securitypolicyviolation',"
                            "e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI))")
        ctx.route(f"{BASE}/**", handle)
        page = ctx.new_page()
        problems = []
        page.on("console", lambda m: m.type == "error" and problems.append(m.text))
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.goto(BASE + "/", wait_until="networkidle")
        page.click(".menu button[data-tab=settings]")
        page.click(".menu button[data-tab=firmware]")
        page.wait_for_timeout(500)
        state = page.evaluate("""() => ({
            chips: [...document.querySelectorAll('#lineChips .chip')].map(c => [c.textContent, c.dataset.l]),
            chipKids: document.querySelectorAll('#lineChips *:not(.chip)').length,
            stop: document.getElementById('m_stop').textContent,
            fw: [...document.querySelectorAll('#fwInfo dd')].map(d => d.textContent),
            fwKids: document.querySelectorAll('#fwInfo dd *').length,
            hitTitles: [...document.querySelectorAll('#hits a')].map(a => a.title),
            hitKids: document.querySelectorAll('#hits *:not(a)').length,
            tzGroup: [...document.querySelectorAll('#f_timezone optgroup')].some(g => g.label === %s),
            injectedImgs: document.querySelectorAll('aside img, #hits img').length,
            pwned: window.__pwned === 1,
            csp: window.__csp,
        })""" % json.dumps(EVIL))
        b.close()
    assert [EVIL, EVIL] in state["chips"] and ["94", "94"] in state["chips"] and state["chipKids"] == 0
    assert EVIL in state["stop"]
    assert state["fw"][0] == EVIL and state["fw"][1] == EVIL and state["fwKids"] == 0
    assert EVIL in state["hitTitles"] and state["hitKids"] == 0
    assert state["tzGroup"]
    assert state["injectedImgs"] == 0 and not state["pwned"]
    assert state["csp"] == [] and problems == []          # the whole page works under its CSP without violations
