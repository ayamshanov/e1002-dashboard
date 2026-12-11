"""PWA icons (run by hand: python tools/make_icons.py). Draws the panel's 6 colours on a dark tile."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "app" / "static" / "icons"
INK, PAPER = (31, 35, 40), (233, 231, 226)


def draw(size: int, safe: float, rounded: bool) -> Image.Image:
    """safe: fraction of the side that holds the drawing (≈0.6 for maskable icons, so the mask does not cut it)."""
    k = 4                                              # draw larger and downscale for smooth edges
    S = size * k
    im = Image.new("RGBA", (S, S), INK + (255,))
    d = ImageDraw.Draw(im)
    w = S * safe
    x0, y0 = (S - w) / 2, (S - w * 0.64) / 2
    x1, y1 = x0 + w, y0 + w * 0.64
    d.rounded_rectangle((x0, y0, x1, y1), radius=w * 0.05, fill=(244, 242, 236))
    m = w * 0.07
    d.rectangle((x0 + m, y0 + m, x1 - m, y1 - m), fill=PAPER)
    ix0, iy0, ix1, iy1 = x0 + m, y0 + m, x1 - m, y1 - m
    cw, ch = ix1 - ix0, iy1 - iy0
    d.ellipse((ix0 + cw * 0.08, iy0 + ch * 0.12, ix0 + cw * 0.08 + ch * 0.42, iy0 + ch * 0.12 + ch * 0.42), fill=(255, 255, 0), outline=(0, 0, 0), width=max(2, int(w * 0.012)))
    for i, col in enumerate(((0, 0, 255), (255, 0, 0), (0, 255, 0), (0, 0, 0))):          # bars of the "chart"
        bx = ix0 + cw * (0.55 + 0.11 * i)
        bh = ch * (0.30 + 0.12 * ((i * 3) % 4))
        d.rectangle((bx, iy1 - bh - ch * 0.08, bx + cw * 0.08, iy1 - ch * 0.08), fill=col)
    d.rectangle((ix0 + cw * 0.06, iy1 - ch * 0.08, ix1 - cw * 0.06, iy1 - ch * 0.06), fill=(0, 0, 0))
    im = im.resize((size, size), Image.LANCZOS)
    if rounded:                                        # regular icon: rounded tile on a transparent background
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=size * 0.2, fill=255)
        im.putalpha(mask)
    return im


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    draw(192, 0.78, True).save(OUT / "icon-192.png", optimize=True)
    draw(512, 0.78, True).save(OUT / "icon-512.png", optimize=True)
    draw(512, 0.60, False).save(OUT / "icon-maskable-512.png", optimize=True)
    draw(180, 0.78, False).convert("RGB").save(OUT / "apple-touch-icon.png", optimize=True)    # iOS dislikes transparency
