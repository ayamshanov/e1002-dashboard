"""HTML -> PNG 800×480 -> Spectra 6 palette (optionally dithered)."""
import asyncio
import contextlib
import contextvars
import io

from PIL import Image
from playwright.async_api import async_playwright

# ideal colours the display driver expects
PALETTE = [(0, 0, 0), (255, 255, 255), (255, 0, 0), (255, 255, 0), (0, 0, 255), (0, 255, 0)]
# approximate look of the real panel (for the browser preview)
MUTED = [(25, 30, 33), (200, 203, 200), (178, 19, 24), (239, 222, 68), (21, 64, 125), (18, 95, 32)]


def _pal_image(colors):
    flat = [c for rgb in colors for c in rgb]
    flat += list(colors[-1]) * (256 - len(colors))
    im = Image.new("P", (1, 1))
    im.putpalette(flat)
    return im


def to_palette(png: bytes, dither: bool = False, preview: bool = False) -> bytes:
    img = Image.open(io.BytesIO(png)).convert("RGB")
    q = img.quantize(palette=_pal_image(PALETTE),
                     dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE)
    if preview:
        q.putpalette([c for rgb in MUTED for c in rgb] + list(MUTED[-1]) * (256 - len(MUTED)))
    out = io.BytesIO()
    q.save(out, format="PNG", optimize=True)
    return out.getvalue()


# Anonymous renders (the website) run at low priority: they give way when the device/owner is waiting.
low_priority: contextvars.ContextVar = contextvars.ContextVar("render_low_priority", default=False)
# Pages are built entirely from templates: fonts and images are inlined as data:, so Chromium never touches the network.
_INLINE = ("data:", "about:")


async def _offline(route):
    """Everything not inlined in the page is refused, so a URL injected into a template can't turn a render into a network request."""
    if route.request.url.startswith(_INLINE):
        await route.continue_()
    else:
        await route.abort("blockedbyclient")


class Renderer:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.urgent = 0             # number of normal-priority renders waiting or running
        self.pw = self.browser = None

    @contextlib.asynccontextmanager
    async def _turn(self):
        """Queue for the browser (one page at a time). A low-priority render that gets the lock while an urgent one waits
        hands it over and requeues: asyncio.Lock is fair (FIFO), so the urgent render goes ahead of all anonymous ones."""
        low = low_priority.get()
        if not low:
            self.urgent += 1
        try:
            while True:
                await self.lock.acquire()
                if not low or not self.urgent:
                    break
                self.lock.release()
                await asyncio.sleep(0.02)       # don't spin while the device holds priority (urgent_batch)
            try:
                yield
            finally:
                self.lock.release()
        finally:
            if not low:
                self.urgent -= 1

    @contextlib.asynccontextmanager
    async def urgent_batch(self):
        """A series of urgent renders (7 tabs for the device): priority is held for the whole series, otherwise anonymous renders
        could grab the browser in the gaps between pages (while the next HTML is being prepared)."""
        self.urgent += 1
        try:
            yield
        finally:
            self.urgent -= 1

    async def _page(self, width: int, height: int):
        page = await self.browser.new_page(viewport={"width": width, "height": height})
        try:
            await page.route("**/*", _offline)
        except BaseException:
            await page.close()
            raise
        return page

    async def start(self):
        self.pw = await async_playwright().start()
        self.browser = await self.pw.chromium.launch(args=["--no-sandbox", "--font-render-hinting=none"])

    async def stop(self):
        if self.browser:
            await self.browser.close()
        if self.pw:
            await self.pw.stop()

    async def evaluate(self, html: str, js: str):
        async with self._turn():
            page = await self._page(800, 480)
            try:
                await page.set_content(html, wait_until="load")
                return await page.evaluate(js)
            finally:
                await page.close()

    async def png(self, html: str, width: int = 800, height: int = 480) -> bytes:
        async with self._turn():
            page = await self._page(width, height)
            try:
                await page.set_content(html, wait_until="load")
                return await page.screenshot(type="png")
            finally:
                await page.close()


renderer = Renderer()


# Spectra 6 controller colour codes: black 0, white 1, yellow 2, red 3, blue 5, green 6
_NATIVE = {0: 0, 1: 1, 2: 3, 3: 2, 4: 5, 5: 6}   # PALETTE index -> panel code
_XLAT = bytes(_NATIVE.get(i, 1) for i in range(256))


def rle_encode(data: bytes) -> bytes:
    """PackBits-like RLE: c<128 -> c+1 literal bytes follow; c>=128 -> repeat the next byte (c-128)+2 times."""
    out = bytearray()
    i, n = 0, len(data)
    lit = bytearray()

    def flush():
        while lit:
            chunk = lit[:128]
            out.append(len(chunk) - 1)
            out.extend(chunk)
            del lit[:128]

    while i < n:
        b = data[i]
        j = i + 1
        while j < n and data[j] == b and j - i < 129:
            j += 1
        run = j - i
        if run >= 3:
            flush()
            out.append(128 + run - 2)
            out.append(b)
            i = j
        else:
            lit.extend(data[i:j])
            i = j
    flush()
    return bytes(out)


_CLAMP = bytes(min(i, 5) for i in range(256))


def indices(img, colors=None, dither: bool = False):
    """RGB -> mode P image with panel colour indices (PALETTE order), whichever palette was used for matching."""
    q = img.convert("RGB").quantize(palette=_pal_image(colors or PALETTE),
                                    dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE)
    q = Image.frombytes("P", q.size, q.tobytes().translate(_CLAMP))      # the palette tail repeats the last colour
    q.putpalette([c for rgb in PALETTE for c in rgb] + list(PALETTE[-1]) * (256 - len(PALETTE)))
    return q


def pack_native_rle(q) -> bytes:
    idx = q.tobytes().translate(_XLAT)
    packed = bytes((a << 4) | b for a, b in zip(idx[0::2], idx[1::2]))   # even pixel = high nibble
    return rle_encode(packed)


def indices_png(q, preview: bool = False) -> bytes:
    q = q.copy()
    colors = MUTED if preview else PALETTE
    q.putpalette([c for rgb in colors for c in rgb] + list(colors[-1]) * (256 - len(colors)))
    out = io.BytesIO()
    q.save(out, format="PNG", optimize=True)
    return out.getvalue()


def to_native_rle(png: bytes, dither: bool = False) -> bytes:
    return pack_native_rle(indices(Image.open(io.BytesIO(png)), dither=dither))
