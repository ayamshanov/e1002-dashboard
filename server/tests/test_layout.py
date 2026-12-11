"""The project's main rule: nothing on the 800×480 screen may overflow, for any language, units or data.
The screen is a picture; what is cut off can't be fixed on the device (Home was once clipped by a different font in Docker).
The font is embedded in the pages, so the metrics are the same as in production."""
import pytest

from app import db, i18n, main, weather
from app.transit import transit
from tests.conftest import NOW, make_air, make_forecast

pytestmark = pytest.mark.browser

JS = """() => {
  const out = [], W = 800, H = 480;
  for (const el of document.querySelectorAll('.screen *')) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.bottom > H + 0.5 || r.right > W + 0.5 || r.left < -0.5 || r.top < -0.5)
      out.push([el.tagName.toLowerCase(), Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom), (el.innerText || '').trim().slice(0, 24)]);
  }
  const s = document.querySelector('.screen');
  return {docH: document.documentElement.scrollHeight, screenH: s.scrollHeight, screenW: s.scrollWidth, out: out.slice(0, 5)};
}"""

PAGES = main.PAGES
LANGS = i18n.languages()
UNITS = [{}, {"tu": "f", "wu": "kn", "pu": "mmhg"}, {"tu": "c", "wu": "kmh", "pu": "inhg"}]


@pytest.fixture(scope="module")
def browser_page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--no-sandbox"])
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"Chromium unavailable: {e}")
        page = b.new_page(viewport={"width": 800, "height": 480})
        yield page
        b.close()


def _check(browser_page, device):
    problems = []
    for page in PAGES:
        for lang in LANGS:
            for units in UNITS:
                html = main.render_html(page, NOW, device, {"lang": lang, **units})
                browser_page.set_content(html)
                r = browser_page.evaluate(JS)
                if r["docH"] > 480 or r["screenH"] > 480 or r["screenW"] > 800 or r["out"]:
                    problems.append(f"{page}/{lang}/{units or 'default'}: {r}")
    assert not problems, "\n".join(problems)


def test_normal_data(browser_page, seeded_device):
    _check(browser_page, seeded_device)


def test_low_battery_pill_fits_russian_worst_case(browser_page, seeded_device):
    db.touch_device(seeded_device, battery_v=3.6, battery_pct=6.0)
    _check(browser_page, seeded_device)


def test_no_sensor_data(browser_page):
    _check(browser_page, "nobody")


def test_no_weather_no_air(browser_page, seeded_device, monkeypatch):
    monkeypatch.setattr(weather, "forecast", lambda: None)
    monkeypatch.setattr(weather, "air", lambda: None)
    _check(browser_page, seeded_device)


def test_transit_down_or_empty(browser_page, seeded_device, monkeypatch):
    monkeypatch.setattr(transit, "arrivals", lambda *a, **k: [])
    _check(browser_page, seeded_device)

    def boom(*a, **k):
        raise RuntimeError("GTFS down")
    monkeypatch.setattr(transit, "arrivals", boom)
    _check(browser_page, seeded_device)


def test_extreme_weather_values(browser_page, seeded_device, monkeypatch):
    f = make_forecast()
    f.update(t=-31.7, feels=-44.0, hum=100, pressure=1049.9, wind=28.0, gust=41.0)
    for h in f["hourly"]:
        h["wind"], h["wcss"], h["liq"], h["snow"] = 27.5, weather.wind_css(27.5, 40), 9.9, 6.0
    for d in f["daily"]:
        d.update(tmax=38.9, tmin=-29.9, wind=22.0, gust=35.0, mm=48.2, snow=12.5, prob=100, uv=11)
    a = make_air(); a.update(pm25=412.0, pm10=655.0, aqi=180, level=weather.aqi_level(180))
    monkeypatch.setattr(weather, "forecast", lambda: f)
    monkeypatch.setattr(weather, "air", lambda: a)
    _check(browser_page, seeded_device)


def test_long_stop_name_and_four_digit_lines(browser_page, seeded_device, monkeypatch):
    # a real long Sofia stop name (Bulgarian, as escapes): BULEVARD TSARIGRADSKO SHOSE / PLOSHTAD VAZRAZHDANE ZAPAD
    monkeypatch.setattr(transit, "stop_name", "\u0411\u0423\u041b\u0415\u0412\u0410\u0420\u0414 \u0426\u0410\u0420\u0418\u0413\u0420\u0410\u0414\u0421\u041a\u041e \u0428\u041e\u0421\u0415 / \u041f\u041b\u041e\u0429\u0410\u0414 \u0412\u042a\u0417\u0420\u0410\u0416\u0414\u0410\u041d\u0415 \u0417\u0410\u041f\u0410\u0414")
    from app import settings
    monkeypatch.setitem(settings.get(), "lines", ["310", "X43", "1004"])
    _check(browser_page, seeded_device)


# ---------- photo frame: every card and caption must fit ----------
def photo_pages(lang):
    """(name, html, height) for every text card, picture caption and the chess puzzle from the active collections."""
    from app import photoframe
    from app.i18n import T
    T_ = T(lang)
    base = {"T": T_, "lang": lang, "date_str": T_.date_long(NOW.date().replace(month=9, day=30))}
    tpl = main.templates.get_template
    for mode in photoframe.TEXT_MODES:
        for d in photoframe.cards(mode, lang):
            yield f"{mode}/{d['id']}", tpl("photo_card.html").render(mode=mode, d=d, **base), 480
    for mode in photoframe.IMAGE_MODES:
        for it in photoframe.catalog(mode):
            d = {**it, **photoframe.caption(mode, it["id"], lang)}
            yield f"{mode}/{it['id']}", tpl("photo_caption.html").render(mode=mode, d=d, **base), 64
    for fen, themes in (("r1bq1rk1/pppp1ppp/2n2n2/2b1p3/2B1P3/2NP1N2/PPP2PPP/R1BQK2R b KQ - 0 6", ["mateIn5"]), ("8/R7/p2pkpp1/8/4KPP1/7r/8/8 w - - 0 1", [])):
        d = {"id": "XXXXX", "rating": 2999, "fen": fen, "themes": themes}
        yield "chess", tpl("photo_chess.html").render(mode="chess", d=d, board=photoframe.board(fen), mate=photoframe.mate_in(themes), **base), 480


CAPTION_JS = """() => { const t = document.querySelector('.screen > div:last-child');       // the caption text must not be clipped
  return t && t.scrollHeight > t.clientHeight + 1 ? t.innerText : ''; }"""


def check_photo_pages(browser_page, lang):
    problems = []
    for name, html, h in photo_pages(lang):
        browser_page.set_viewport_size({"width": 800, "height": h})
        browser_page.set_content(html)
        r = browser_page.evaluate(JS.replace("H = 480", f"H = {h}"))
        cut = browser_page.evaluate(CAPTION_JS) if h == 64 else ""
        if r["docH"] > h or r["screenH"] > h or r["screenW"] > 800 or r["out"] or cut:
            problems.append(f"{name}/{lang}: {r} {cut}")
    browser_page.set_viewport_size({"width": 800, "height": 480})
    assert not problems, "\n".join(problems[:15])


@pytest.mark.parametrize("lang", LANGS)
def test_photo_frame_pages_fit(browser_page, lang):
    check_photo_pages(browser_page, lang)


PRECIP_JS = """() => {
  const svg = [...document.querySelectorAll('svg')].find(s => s.querySelector('text.pl'));
  if (!svg) return ['no precipitation labels'];
  const box = svg.getBoundingClientRect(), slot = box.width / 8, bad = [];
  const labels = [...svg.querySelectorAll('text.pl')].map(t => [t.textContent, t.getBoundingClientRect()]);
  const bars = [...svg.querySelectorAll('rect')].filter(r => r.getAttribute('width') !== '2.5').map(r => r.getBoundingClientRect());
  const cross = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  labels.forEach(([s, r], i) => {
    const k = Math.floor((r.left - box.left + 0.5) / slot);
    if (r.right - box.left > (k + 1) * slot + 0.5) bad.push(s + ' crosses into the next 3-hour slot');
    labels.slice(i + 1).forEach(([s2, r2]) => { if (cross(r, r2)) bad.push(s + ' overlaps ' + s2); });
    bars.forEach(b => { if (cross(r, b)) bad.push(s + ' overlaps a bar'); });
  });
  return bad;
}"""


@pytest.mark.parametrize("liq, snow", [(3.3, 3.3), (0.4, 3.3), (3.3, 0.05), (0.05, 3.3), (9.9, 6.0), (3.3, 0), (0, 3.3)])
def test_precipitation_labels_never_overlap(browser_page, seeded_device, monkeypatch, liq, snow):
    """Rain and snow in the same 3-hour slot: two bars and two labels in 61 px (once they were drawn on top of each other)."""
    f = make_forecast()
    for h in f["hourly"]:
        h["liq"], h["snow"] = liq, snow
    monkeypatch.setattr(weather, "forecast", lambda: f)
    problems = []
    for lang in LANGS:
        browser_page.set_content(main.render_html("main", NOW, seeded_device, {"lang": lang}))
        problems += [f"{lang}: {p}" for p in browser_page.evaluate(PRECIP_JS)]
    assert not problems, "\n".join(problems[:10])
