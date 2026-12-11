"""Contract with the firmware: frame format (RLE, 4 bits/pixel in native Spectra 6 codes) and the frames.bin container.
The decoder below mirrors firmware/e1002.h (frame_decode_raw): change one, change the other."""
import io
import os
import random

import pytest
from PIL import Image

from app import render

FRAME_BYTES = 800 * 480 // 2


def firmware_decode(buf: bytes) -> bytes:
    """Exact copy of the firmware's frame_decode_raw() logic."""
    out, i = bytearray(), 0
    while i < len(buf) and len(out) < FRAME_BYTES:
        c = buf[i]; i += 1
        if c < 128:
            n = c + 1
            assert i + n <= len(buf) and len(out) + n <= FRAME_BYTES
            out += buf[i:i + n]; i += n
        else:
            n = c - 128 + 2
            assert i < len(buf) and len(out) + n <= FRAME_BYTES
            out += bytes([buf[i]]) * n; i += 1
    return bytes(out)


@pytest.mark.parametrize("seed", range(5))
def test_rle_roundtrip_random(seed):
    rnd = random.Random(seed)
    data = bytes(rnd.choice([0x11, 0x11, 0x11, 0x00, 0x33, 0x56]) if rnd.random() < .7 else rnd.randrange(256) for _ in range(FRAME_BYTES))
    enc = render.rle_encode(data)
    assert firmware_decode(enc) == data


def test_rle_edge_cases():
    for data in (b"", b"\x01", b"\x01" * 129, b"\x01" * 130, b"\x01" * 1000, bytes(range(200)), b"\x00\x00\x01\x01\x01\x02"):
        enc = render.rle_encode(data)
        out, i = bytearray(), 0
        while i < len(enc):                                      # decoder without the 192000 limit
            c = enc[i]; i += 1
            if c < 128:
                out += enc[i:i + c + 1]; i += c + 1
            else:
                out += bytes([enc[i]]) * (c - 128 + 2); i += 1
        assert bytes(out) == data


def _png(color_rows):
    im = Image.new("RGB", (800, 480), (255, 255, 255))
    px = im.load()
    for y, rgb in color_rows:
        for x in range(800):
            px[x, y] = rgb
    buf = io.BytesIO(); im.save(buf, "PNG")
    return buf.getvalue()


def test_native_color_codes():
    """black 0, white 1, yellow 2, red 3, blue 5, green 6: the Spectra 6 code order."""
    png = _png([(0, (0, 0, 0)), (1, (255, 255, 0)), (2, (255, 0, 0)), (3, (0, 0, 255)), (4, (0, 255, 0)), (5, (255, 255, 255))])
    raw = firmware_decode(render.to_native_rle(png))
    assert len(raw) == FRAME_BYTES
    first_pixel = lambda row: raw[row * 800 // 2] >> 4           # noqa: E731
    assert [first_pixel(r) for r in range(6)] == [0, 2, 3, 5, 6, 1]


def test_nibble_order_even_pixel_is_high_nibble():
    im = Image.new("RGB", (800, 480), (255, 255, 255)); im.putpixel((0, 0), (0, 0, 0)); im.putpixel((1, 0), (255, 0, 0))
    buf = io.BytesIO(); im.save(buf, "PNG")
    assert firmware_decode(render.to_native_rle(buf.getvalue()))[0] == 0x03     # black in the high nibble, red in the low


def test_quantize_only_palette_colors():
    noisy = Image.effect_noise((800, 480), 80).convert("RGB")
    buf = io.BytesIO(); noisy.save(buf, "PNG")
    out = Image.open(io.BytesIO(render.to_palette(buf.getvalue()))).convert("RGB")
    colors = {c for _, c in out.getcolors(maxcolors=10)}
    assert colors <= set(render.PALETTE)


def test_preview_palette_is_muted_not_pure():
    out = Image.open(io.BytesIO(render.to_palette(_png([(0, (255, 0, 0))]), preview=True))).convert("RGB")
    assert out.getpixel((10, 0)) == render.MUTED[2] != render.PALETTE[2]

