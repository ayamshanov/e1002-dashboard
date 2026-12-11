# Device ↔ server protocol

Everything is plain HTTPS. The device always initiates (it sleeps and cannot receive). The contract is covered by
`server/tests/test_protocol.py` and `test_render.py`; the device side lives in `firmware/e1002.h` and `firmware/e1002.yaml`.

## Frames

A frame is the exact buffer the e-ink driver (`epaper_spi`, model `Seeed-reTerminal-E1002`) expects: 800×480 pixels,
**4 bits per pixel, row-major, two pixels per byte, even pixel in the HIGH nibble** = 192 000 bytes.
Native colour codes of the Spectra 6 controller:

| code | colour | server palette RGB |
|---|---|---|
| 0 | black | 000000 |
| 1 | white | FFFFFF |
| 2 | yellow | FFFF00 |
| 3 | red | FF0000 |
| 5 | blue | 0000FF |
| 6 | green | 00FF00 (CSS uses #0a0 for text; quantised to green) |

Rendering: HTML → Chromium screenshot (800×480) → nearest palette colour (no dithering) → pack to nibbles → RLE.

### RLE (PackBits-like)

Control byte `c`: `c < 128` → the next `c+1` bytes are literal; `c ≥ 128` → repeat the next byte `(c-128)+2` times. Typical size 12–45 KB.
Reference decoder: `firmware_decode()` in `tests/test_protocol.py` (mirror of `frame_decode_raw()` in `e1002.h`).

## `GET /frames.bin?device=<id>&wake=<reason>&bv=<volts>&fw=<build-id>` — all tabs in one response

```
"E6FR"                    4 bytes magic
u8   N                    number of frames (1..7; the cache partition has 7 slots of 64 KB)
N × { u32 LE length, RLE data }
```

Response headers:

| Header | Meaning |
|---|---|
| `X-Next-Wake` | seconds from the *start of this request* to the next scheduled refresh (server computes it from the `wake_times` setting) |
| `X-Home-Page` | index of the tab to open after a *scheduled* refresh: the main tab (0) by day, the `night` tab after civil dusk until dawn |
| `X-Photo` | only with `X-Token`, during the evening photo-frame window: seconds until the window ends. After a *scheduled* sync the device fetches `GET /photo.bin` (one RLE frame, ≤ 200 000 bytes, not cached in flash) and shows it instead of a tab, once per evening; any button dismisses it until the window ends |
| `X-Language` | ASCII code of the device's configured screen language (`en`, `ru`, …: the `language` setting). The device uses it to pick its built-in texts (`firmware/locales/<code>.yaml`, e.g. the “no Wi-Fi” label), falling back to English for a language it does not know. The device remembers the last value, so the texts stay right without network |
| `X-Alarm` | `1` only on the scheduled wake at the daily `alarm` time (never for button presses or without a token). The device plays its alarm melody (`alarm_melody` in `firmware/config.yaml`) right after the new screen is drawn. The alarm time is also added to the wake schedule |
| `X-Frame-Sizes` | comma-separated sizes (debug) |
| `X-Firmware-Sha` / `X-Firmware-Md5` / `X-Firmware-Size` | only when an OTA image is stored: 8-hex build-id, 32-hex MD5, bytes |

**Auth:** the device sends `X-Token: <API_TOKEN>`. Without it the service answers with *anonymous* frames (public profile, no sensor/battery
data) and records nothing — the same applies to `screen.bin` / `screen.png` (and `emu=1`, `/page/*`, `og.png` are always anonymous).

Request parameters: `bv` battery volts (recorded, shown in the tab-bar pill), `fw` the build-id the device is running, `wake` reason
(`boot`, `timer`, `button1..3`).

**Anonymous requests are throttled** so that the web UI can never starve the device (whose request times out after 25 s):
without a valid `X-Token` (or with `emu=1`) `frames.bin`, `screen.bin`, `screen.png`, `photo.bin`, `/page/*` and `og.png` are limited to
60 requests per minute per client IP (`429` + `Retry-After`), at most two anonymous renders run at a time (`503` after waiting 20 s), and they
yield the browser to the device's renders. Their `now=` is clamped to ±2 days from the real time and rounded down to 10 minutes (without
`now=`: the current minute), and the results are cached for 2 minutes. The device path (`X-Token`) is unaffected.

**No `API_TOKEN` on the server = no owner:** every request is anonymous and telemetry is rejected (401); only `DEV=1` treats everyone as the
owner (local development).

Also available for single frames/debugging: `GET /screen.bin?page=` (same RLE), `GET /screen.png?page=` (palette PNG;
`preview=1` muted colours, `emu=1` don't record device state, `lang/tu/wu/pu` preview overrides).

## `POST /api/telemetry` — batched samples with safe retry

```json
{"device":"e1002","battery_v":4.08,"wake_reason":"timer",
 "samples":[{"ts":1796146200,"t":22.23,"h":44.9,"v":4.081}, …]}
→ {"ok":true,"received":4,"stored":4,"rejected":0,"ack":1796147100,"server_time":…}
```

Header `X-Token: <API_TOKEN>`. The device clears its buffer **only** after `ok:true`. Writes are idempotent (`device+ts` is unique), so a
lost response just causes a harmless re-send. Invalid rows (timestamp in the future by > 10 min or before 2023, t ∉ [-40,85], h ∉ [0,100]) are counted in
`rejected` but acknowledged so the buffer cannot get stuck.

## Device wake cycle (what `e1002.yaml` does)

1. Wake: timer (every `sample_period_s`, default 900 s, aligned to the grid) or ext1 button (GPIO3 green, GPIO4 right, GPIO5 left).
2. Read time from the PCF8563; after a power-up confirm it via SNTP (`g_time_ok`), otherwise samples are not recorded.
3. Sample SHT4x + battery ADC → append to the RTC buffer (160 entries ≈ 40 h; oldest dropped).
4. Decide:
   - scheduled refresh due (`g_next_screen`, from `X-Next-Wake`) → sync + draw the tab named by `X-Home-Page` (main by day, night tab in the dark);
   - button ←/→ → draw neighbouring tab **from the flash cache** (no Wi-Fi) unless that tab's cache is older than `page_max_age()`
     (main 10 min, bus 5 min, forecast 2 h, sensors 30 min, trends 1 h, calendar 12 h, night 1 h);
   - green → force sync + redraw current tab;
   - telemetry due (≥ `upload_min_samples` samples and retry backoff elapsed) → upload.
5. Sync = one `frames.bin` request streamed straight into flash (`cache` partition @0x3A0000, slot 0 = index, slots 1..N = frames).
6. If the server advertises a different build-id and battery ≥ `ota_min_v` → OTA (after the screen finished).
7. Sleep until the next sample slot or the scheduled refresh (whichever is first).

Failure handling: no Wi-Fi/HTTP → keep old screen, keep samples, retry with 15/30/45/60 min back-off; a user button press ignores back-off.
The screen is never redrawn without new data (E-ink wear, battery).

## OTA

`PUT /api/firmware` (token, body ≤ 4 MB, larger → `413` before it is read) stores `*.ota.bin`; the server parses the ESP-IDF app descriptor at file offset 32
(`magic 0xABCD5432`, ELF SHA-256 at +144) → **build-id = first 8 hex of that SHA-256**. The running firmware computes the same from `esp_app_get_description()`.
`GET /firmware.bin` serves the image (token required — the image contains the Wi-Fi password and token). The firmware sends it as HTTP
Basic auth (password = `API_TOKEN`) so it never appears in URLs or logs; `X-Token` works too. A `?token=` query parameter is **not**
accepted: URLs end up in proxy logs.
ESPHome's `ota.http_request.flash` downloads it, verifies the MD5 from `X-Firmware-Md5`, writes the inactive app slot and reboots.

## Settings API

`GET /api/settings` (with `X-Token`: the device settings; without: the public profile), `POST /api/visitor/validate` (open, stores nothing;
10 checks per minute per IP and 60 per minute in total, then `429`), `POST /api/settings/validate`, `PUT /api/settings`, `DELETE /api/settings` (token, header `X-Token`).
`PUT` returns 422 with `detail.errors` (field → code) and `detail.messages` (localised) when validation fails.
