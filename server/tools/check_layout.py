import asyncio, sys
from playwright.async_api import async_playwright
BASE = sys.argv[1]; DEVICE = sys.argv[2]
NOWS = sys.argv[3:] or [""]
# setting combinations that must fit too (Russian is longer than English; knots/mmHg have long labels)
VARIANTS = ["", "lang=ru", "lang=en&tu=f&wu=kmh&pu=inhg", "lang=ru&tu=f&wu=kn&pu=mmhg"]
JS = """() => {
  const out = [];
  const W = 800, H = 480;
  for (const el of document.querySelectorAll('.screen *')) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.bottom > H + 0.5 || r.right > W + 0.5)
      out.push([el.tagName.toLowerCase(), (el.className && el.className.baseVal === undefined ? el.className : '') , Math.round(r.right), Math.round(r.bottom), (el.innerText||'').trim().slice(0,30)]);
  }
  const s = document.querySelector('.screen');
  return {scrollH: document.documentElement.scrollHeight, screenScrollH: s.scrollHeight, out: out.slice(0,6)};
}"""
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--no-sandbox"])
        bad = 0
        for page_name in ["main","bus","forecast","sensors","trends","calendar"]:
            for now, var in [(n, v) for n in NOWS for v in VARIANTS]:
                pg = await b.new_page(viewport={"width":800,"height":480})
                q = f"?device={DEVICE}" + (f"&now={now}" if now else "") + (f"&{var}" if var else "")
                await pg.goto(f"{BASE}/page/{page_name}{q}", wait_until="load")
                r = await pg.evaluate(JS)
                flag = "OVERFLOW" if (r["scrollH"] > 480 or r["screenScrollH"] > 480 or r["out"]) else "ok"
                bad += flag != "ok"
                print(f"{page_name:9} {now or 'now':17} {var or 'default':30} scrollH={r['scrollH']} screenH={r['screenScrollH']} {flag}", r["out"] if r["out"] else "")
                await pg.close()
        await b.close()
        sys.exit(1 if bad else 0)
asyncio.run(main())
