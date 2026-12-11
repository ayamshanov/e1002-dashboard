# E1002 Dashboard

**A self-hosted, battery-powered colour e-ink dashboard for the [Seeed reTerminal E1002](https://www.seeedstudio.com/reTerminal-E1002-p-6533.html)** —
weather, air quality, live bus arrivals, indoor climate, a calendar with public holidays — drawn by **your own server**, shown on a 7.3″ six-colour
E Ink panel that sleeps almost all the time.

<p align="center"><img src="docs/screenshots/og.png" alt="E1002 dashboard" width="760"></p>

*For AI agents / contributors: [AGENTS.md](AGENTS.md) · Wire formats: [docs/PROTOCOL.md](docs/PROTOCOL.md) ·
Hardware notes: [docs/HARDWARE.md](docs/HARDWARE.md) · Firmware: [firmware/README.md](firmware/README.md)*

---

## Contents

- [Features](#features) · [Evening photo frame](#evening-photo-frame) · [Screens](#screens) · [How it works](#how-it-works)
- [Quick start (no hardware)](#quick-start-no-hardware) · [Full setup](#full-setup-server--device)
- [Deploying the server](#deploying-the-server) · [Building and flashing the firmware](#building-and-flashing-the-firmware)
- [Configuration reference](#configuration-reference) · [Using the device](#using-the-device) · [HTTP API](#http-api)
- [Adapting it to your city](#adapting-it-to-your-city) · [Translations](#translations) · [Testing](#testing) · [Troubleshooting](#troubleshooting)
- [Project layout](#project-layout) · [Security](#security-notes) · [Roadmap](#roadmap) · [Licenses / credits](#licenses--credits)

## Features

- **Public site, private home**: anyone can open the web UI, but it never shows your data — no sensor readings, battery, firmware state, or your city/stop. Visitors get a neutral public profile and can pick their own city, stop and units; those are saved in *their* browser only. Enter the access token to manage the real device. (Set `API_TOKEN`; configure the public profile with `PUBLIC_STOP`, `PUBLIC_LINES`, `PUBLIC_CITY/LAT/LON`.)
- **Installable web app (PWA)**: open the site on your phone → "Add to Home Screen" / "Install app". It starts full screen without browser chrome; on phones and tablets the screen picture fills the display proportionally (portrait and landscape, safe areas respected) with no frame, the menu slides in from the left behind the ☰ button, tabs change with a swipe over the picture and the three device buttons are tiny, unlabelled pills under it. The app follows the phone's light/dark theme (or your explicit choice) and opens even offline with the last screen it saw.
- **Seven tabs**, paged with the device's buttons (or by clicking the tabs on the screen in the emulator): Home, Buses, Forecast, Sensors, Trends, Calendar, Night.
- **Night sky** tab: a live map of the sky overhead (constellations, bright stars, planets, Moon), Moon phase and rise/set, planets visible tonight, an astro calendar (full/new Moon, meteor showers, eclipses, solstices) and a fact about something you can see right now. Computed locally from your coordinates (no data downloads; checked against JPL DE421 to <0.15°). After dusk the scheduled refresh opens this tab instead of Home (the server tells the device via `X-Home-Page`).
- **Weather** from Open-Meteo with a selectable model (ECMWF IFS by default): current conditions, 24-hour meteogram (temperature curve, 3-hour rain/snow bars, wind,
  day/night), 10-day forecast, sunrise/sunset, **air quality** (PM2.5/PM10, EU AQI) colour-coded from "fine" to "hazardous".
- **Live bus arrivals** from a GTFS + GTFS-Realtime feed (Sofia out of the box): next arrivals per line, live ones marked.
- **Indoor climate**: the device's SHT4x temperature/humidity, collected every 15 minutes, uploaded in batches, charted over 48 h, 7 days and 30 days.
- **Battery**: voltage → percentage, discharge-rate estimate, red warning pill under 20 %, extra beeps when you press a button on a low battery.
- **Bulgarian public holidays** computed locally (incl. Orthodox Easter and bridge days); month calendar with the upcoming days off.
- **English and Russian UI** (screen, web UI, sky names, holidays; [more languages are one file each](#translations)), units: °C/°F, m/s·km/h·kn, hPa·mmHg·inHg·kPa, any IANA time zone.
- **Browser emulator** with a settings form (validated), clickable on-screen tabs, firmware upload. Social-preview card (Open Graph) included.
- **Over-the-air firmware updates** — no cable after the first flash.
- **No-network feedback**: if you press a button and the refresh fails, the device gives two long beeps and shows the cached screen with a red “no Wi-Fi” / “service unreachable” label and the time.
- **Built for a battery**: deep sleep, Wi-Fi only when needed, all tabs cached in flash so paging costs nothing, batched uploads with retry, no redraw when nothing changed.
- **Tested**: ~170 automated tests, including a render test that fails if anything leaves the 800×480 frame.

## Evening photo frame

From 18:00 (configurable, can be switched off) until midnight the device shows **one** full-screen picture or card instead of the tabs:
space, nature, a painting, a chess puzzle (Lichess, difficulty is a setting, no solution shown), a Bulgarian grammar card, a curious
fact, or **your own photos**. The mode is picked at random without repeats until every mode has had its turn; any button returns to the
normal dashboard until the next evening. At 00:00 the night-sky tab takes over, at 08:00 the main one. One redraw per evening, so the
battery barely notices.

**The collections are yours.** The repository ships only a few examples (CC0 / public domain) in `server/app/content_examples/` — they
are also what anonymous visitors of the web UI see. Put your own files in `private-content/` (git-ignored) and send them to your server:

```bash
SERVICE_URL=https://e1002.example.com API_TOKEN=… ./scripts/upload-content.sh       # *.yaml and photos/*
```

| File | Content |
|---|---|
| `painting.yaml`, `nature.yaml`, `space.yaml` | list of `{id, url (https), credit}` |
| `painting.<lang>.yaml`, `nature.<lang>.yaml`, … | captions: `id: {title, text}`; a missing language falls back to English |
| `bulgarian.<lang>.yaml` | cards `{id, level, title, rule, examples: [[bg, translation]], note}` |
| `history.<lang>.yaml` | cards `{id, topic, title, text}` |
| `photos/*.jpg|png|webp` | your photos (also uploadable in the web UI: Settings → My photos). Shown only on your device; location and camera metadata are stripped; the file name becomes the caption; photos taken “on this day” come first |

A theme with at least one file of your own replaces the examples for that theme. Use only pictures you are allowed to show, and keep
the credit line. Pictures are downloaded by a background task (a couple per day at most), never while the device waits.

## Screens

| | | |
|---|---|---|
| ![Home](docs/screenshots/screen-main.png)<br>**Home** — weather, meteogram, sun, buses | ![Buses](docs/screenshots/screen-bus.png)<br>**Buses** — per-line arrivals | ![Forecast](docs/screenshots/screen-forecast.png)<br>**Forecast** — 10 days, wind, air quality |
| ![Sensors](docs/screenshots/screen-sensors.png)<br>**Sensors** — indoor climate + battery | ![Trends](docs/screenshots/screen-trends.png)<br>**Trends** — 7 and 30 days | ![Calendar](docs/screenshots/screen-calendar.png)<br>**Calendar** — month + upcoming days off |
| ![Night](docs/screenshots/screen-night.png)<br>**Night** — sky map, Moon, planets, astro events | | |

Same screen in Russian and with imperial units (a setting, no reflashing):

| | |
|---|---|
| ![Home, Russian](docs/screenshots/screen-main-ru.png) | ![Home, °F / knots / inHg](docs/screenshots/screen-main-en-imperial.png) |

The evening photo frame, one picture per evening (see [Evening photo frame](#evening-photo-frame)):

| | | |
|---|---|---|
| ![Painting](docs/screenshots/photo-painting.png)<br>**Painting** — Met Museum, CC0 | ![Nature](docs/screenshots/photo-nature.png)<br>**Nature** — CC0 photo | ![Space](docs/screenshots/photo-space.png)<br>**Space** — NASA |
| ![Chess](docs/screenshots/photo-chess.png)<br>**Chess** — Lichess daily puzzle | ![Bulgarian](docs/screenshots/photo-bulgarian.png)<br>**Bulgarian** — a grammar card | ![History](docs/screenshots/photo-history.png)<br>**History** — "did you know?" card |
| ![Family photo](docs/screenshots/photo-family.png)<br>**Your photos** — "on this day" first | | |

The browser emulator (left: side menu with **View / Settings / Firmware**; right: the device, always visible, tabs on the screen are clickable):

![Emulator](docs/screenshots/emulator-view.png)
![Emulator settings](docs/screenshots/emulator-settings.png)
![Emulator firmware upload](docs/screenshots/emulator-firmware.png)

> Screenshots use the "device-like" mode (muted colours approximating the real panel) and demo sensor data; the web UI ones show what
> an anonymous visitor sees (no home data). Weather and buses are live data for Sofia; the "family photo" is a CC0 nature picture.
> Regenerate with `make screenshots` (needs a running `make run` and internet).

## How it works

```
                 every 15 min / button / schedule
┌──────────────────────────┐   HTTPS (device always initiates)   ┌────────────────────────────────────┐
│  reTerminal E1002        │ ──── POST /api/telemetry ─────────▶ │  server  (FastAPI + Playwright)    │
│  ESP32-S3, ESPHome       │ ◀─── GET  /frames.bin (all tabs) ── │                                    │
│                          │ ◀─── GET  /firmware.bin (OTA) ───── │  Open-Meteo (weather, air, geocode) │
│  deep sleep ~always      │                                     │  GTFS + GTFS-RT (buses)            │
│  SHT4x · battery · RTC   │                                     │  SQLite (samples, battery, settings)│
│  flash cache of all tabs │                                     │  HTML templates → PNG → 6 colours   │
└──────────────────────────┘                                     └────────────────────────────────────┘
        ▲ buttons ◀ ▶ ⟳                                                       ▲
                                                               browser: emulator + settings form
```

**The server draws, the device displays.** Each tab is an HTML template; Playwright screenshots it at 800×480, the image is quantised to the panel's six colours
and packed into the controller's native 4-bit format with a tiny RLE (≈12–45 KB per tab). The device downloads *all* tabs in one request, writes them straight into a
flash partition, and from then on button presses page through the cache **without using Wi-Fi**.

A wake cycle takes ~3 s when only sampling (SHT4x + battery → RTC memory) and ~35 s when it has to refresh the screen (the panel itself needs ~30 s).
Details and failure handling: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Quick start (no hardware)

You can run the whole server and emulator without owning the device.

```bash
git clone <this repo> && cd <repo>
make setup          # Python venv + dependencies + Chromium (needs Python 3.12+)
make run            # → http://localhost:8000   (DEV=1: settings editable without a token)
```

Open <http://localhost:8000>: the side menu has **Settings** (try changing language, units, city, stop) and **Firmware**; click the tabs drawn on the screen.
Weather and buses are live; indoor values appear after a device (or `make screenshots`, which seeds demo data) posts telemetry.

The first start downloads the Sofia GTFS archive (~20 MB) in the background; until then the bus column is empty.

## Full setup (server + device)

You need: a **Seeed reTerminal E1002**, a USB-C cable, a Wi-Fi network (**2.4 GHz**), and a server that is reachable from the device over **public HTTPS**
(any small VPS or a home server behind a reverse proxy; the firmware verifies TLS certificates).

1. [Deploy the server](#deploying-the-server), set `API_TOKEN`, `PUBLIC_URL`, `LANGUAGE`, … (see `server/.env.example`).
2. [Build and flash the firmware](#building-and-flashing-the-firmware) once over USB.
3. The device syncs on first boot (you will see a refresh flash for ~30 s), then runs by itself. Use the emulator's **Settings** to adjust everything else.

## Deploying the server

Requirements: a host with Docker (or Python 3.12 + Chromium), ~1 GB RAM, outbound internet (Open-Meteo, GTFS), a persistent volume for `/data`.

### Docker / docker-compose

```bash
cd server
cp .env.example .env            # edit: API_TOKEN (long random string!), PUBLIC_URL=https://your-host, LANGUAGE, TIMEZONE, STOP, CITY …
docker compose up -d --build    # builds server/Dockerfile, volume e1002-data → /data
```

The container listens on port 8000 (HTTP). Put HTTPS in front of it, e.g. Caddy:

```
e1002.example.com {
    reverse_proxy localhost:8000
}
```

(`docker-compose.yml` is a convenience wrapper around the same `Dockerfile` that the author runs in production via Dokploy.)

### Dokploy (what the author uses)

1. Create a project and an **Application**: source *Git* (or *GitHub*) with your fork, branch `main`, build path `/server`,
   watch path `server/**`; build type *Dockerfile*; port **8000**.
2. Add a **volume** mounted at `/data`, a **domain** with HTTPS (Let's Encrypt), and the **environment** from `server/.env.example`.
3. For deploys on push, store the application's deploy webhook (*Deployments → Webhook URL*) as the repository secret
   `DOKPLOY_DEPLOY_HOOK`: the CI's last job forwards each push to `main` there once all checks pass (Dokploy must be reachable
   from GitHub at that URL). Without the secret the job does nothing.
4. To redeploy by hand and verify (runs tests, builds `origin/main`, waits, checks `/healthz` and the layout):

```bash
export DOKPLOY_URL=https://dokploy.example.com DOKPLOY_KEY=<api key> DOKPLOY_APP_ID=<application id> SERVICE_URL=https://e1002.example.com
./scripts/deploy-dokploy.sh          # optional: SKIP_TESTS=1, CHECK_DEVICE=<device id> for the layout check
```

Any other platform works the same way: build `server/Dockerfile`, mount `/data`, set env, expose 8000 behind HTTPS.

### Without Docker

```bash
make setup && cd server && DATA_DIR=./data API_TOKEN=… PUBLIC_URL=https://… ../server/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Chromium is required at runtime (Playwright installs it). Fonts: DejaVu Sans is embedded in the pages, so no system fonts are needed for identical rendering.

## Building and flashing the firmware

Firmware is an [ESPHome](https://esphome.io) project (tested with ESPHome 2026.11.3, Arduino framework on ESP-IDF 5.5;
CI validates the YAML with the same version). More firmware notes: [firmware/README.md](firmware/README.md).

```bash
pip install esphome==2026.11.3
cd firmware
cp secrets.example.yaml secrets.yaml     # wifi_ssid, wifi_password, api_token (same as the server's API_TOKEN), base_url (https://…, no trailing slash)
$EDITOR config.yaml                       # optional: sample period, beep, timeouts… (all commented)
esphome config e1002.yaml                 # validate
esphome run e1002.yaml --device /dev/cu.usbserial-110      # first flash over USB (Linux: /dev/ttyUSB0)
```

(or `make firmware-config`, `make firmware-build`, `make firmware-flash PORT_DEV=…`). The first build downloads the toolchain and takes ~10 minutes.

**First boot**: the device joins Wi-Fi, confirms the time via SNTP, uploads its first sample, downloads all tabs, shows the Home tab (≈30 s of flashing), then sleeps.
You can watch it: `esphome logs e1002.yaml --device …` (the USB bridge is on UART0, which the config already uses).

**Later updates are over the air:** build, then upload `firmware/.esphome/build/e1002/build/firmware.ota.bin` in the emulator's **Firmware** tab (or `curl -X PUT $BASE/api/firmware -H "X-Token: $API_TOKEN" --data-binary @firmware.ota.bin`)
and press the green button on the device — it downloads, verifies MD5, flashes itself and reboots in about a minute. A cable is needed again only after changing `partitions.csv`.

## Configuration reference

Three layers, weakest to strongest: **server ENV** (defaults) → **Settings form** in the emulator (saved in the database, validated; *Reset* returns to ENV) →
**firmware `config.yaml`** (device-only parameters). Everything is documented with examples in [`server/.env.example`](server/.env.example).

### Server settings (ENV and emulator form)

| Setting | ENV (default) | Accepts |
|---|---|---|
| Screen language | `LANGUAGE=en` | any language with a [locale file](#translations): `en`, `ru` |
| Time zone | `TIMEZONE=Europe/Sofia` | any IANA name (all 490 are listed in the form) |
| Wake-up times (data refresh) | `WAKE_TIMES="00:00:01, 08:00, 10:00, 12:00, 18:00"` | up to 12 × `HH:MM[:SS]`; `00:00:01` gives a fresh date at midnight |
| Transit stop | `STOP=1289` | stop code or a link containing it — verified against the GTFS feed |
| Lines | `LINES=94,72,204` | up to 3, must serve the stop; empty = the 3 busiest |
| City | `CITY=Sofia` | name · geoname ID · `lat, lon` · map link — resolved by the Open-Meteo geocoder; its time zone is adopted |
| Weather model | `WEATHER_MODEL=ecmwf_ifs025` | `ecmwf_ifs025`, `best_match`, `gfs_seamless`, `icon_seamless` |
| Temperature / wind / pressure | `TEMP_UNIT=c` `WIND_UNIT=ms` `PRESSURE_UNIT=hpa` | `c f` · `ms kmh kn` · `hpa mmhg inhg kpa` |
| Public holidays | `HOLIDAYS=bg` | `bg`, `none` |

Infrastructure ENV (not editable in the UI): `API_TOKEN` (device auth + permission to change settings/firmware), `PUBLIC_URL` (for the social preview), `DATA_DIR`,
`DEFAULT_DEVICE`, `BATTERY_MAH`, `GTFS_STATIC_URL`, `GTFS_TRIP_UPDATES_URL`, `SAMPLE_INTERVAL_S`, `UPLOAD_EVERY_S`, `DEV`.

Changes made on the server reach the device at its next sync (green button or scheduled wake) — it cannot listen while asleep.

### Firmware `firmware/config.yaml`

| Variable | Default | Meaning |
|---|---|---|
| `device_name` | `e1002` | host name and the `device=` id in the database |
| `base_url` | from `secrets.yaml` | server URL |
| `sleep_enabled` | `"true"` | `"false"` = stay awake (debug) |
| `sample_period_s` | `900` | wake interval for sampling |
| `upload_min_samples` | `4` | upload once this many samples are buffered (≈ hourly) |
| `wifi_timeout`, `http_timeout` | `12s`, `25s` | network timeouts |
| `debounce`, `linger` | `900ms`, `3500ms` | merge quick button presses; stay awake after the last press |
| `beep_enabled`, `beep_freq`, `beep_level` | `true`, `2700Hz`, `12%` | buzzer |
| `ota_enabled`, `ota_min_v` | `true`, `3.75` | over-the-air updates; refuse below this battery voltage |
| `low_battery_v` | `3.70` | extra warning beeps on button wake below this voltage |
| `battery_divider` | `2.0` | ADC divider factor (calibration) |
| `log_level` | `INFO` | `DEBUG` / `INFO` / `WARN` (`DEBUG` for USB debugging) |

## Using the device

| Button (left → right) | Action | Sound |
|---|---|---|
| White ◀ | previous tab | *N* short quiet beeps = number of the tab you land on |
| White ▶ | next tab | same |
| Green ⟳ | fetch fresh data for all tabs, redraw the current tab | one long beep |

- All three buttons **wake the device from deep sleep**; the press that woke it is not lost. Pressing several times quickly lands on the final tab with one screen refresh
  (the first press must boot the device, so very fast bursts may drop the 2nd–3rd press).
- Scheduled refreshes (`WAKE_TIMES`) show the Home tab (the Night tab after dusk, the photo frame in the evening). Pages with fast-changing data (buses) are re-downloaded when you page to them if their cache is stale.
- The panel **flashes colours for 20–30 s while refreshing** — that is normal for Spectra 6; the image then stays without power.
- Battery pill in the top right; below 20 % it turns red, and a button press adds three warning beeps below `low_battery_v`.
- The timestamp `upd. HH:MM` is when the server rendered the frame — if the network was down, you see the old frame with its old time.

## HTTP API

Anonymous image endpoints (no token, or `emu=1`) are limited to 60 requests/min per client IP (`429`) — see [PROTOCOL.md](docs/PROTOCOL.md).

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /` | – | emulator & settings UI |
| `GET /screen.png?page=main` | – / `X-Token` | palette PNG of a tab (`preview=1` muted, `lang/tu/wu/pu/lat/lon/tz/stop/lines` visitor overrides, `now=` time travel — anonymous: ±2 days, 10-minute steps); home data only with the token and without `emu=1` |
| `GET /frames.bin` | `X-Token` | all tabs for the device ([format](docs/PROTOCOL.md)); without the token: anonymous frames |
| `POST /api/telemetry` | `X-Token` | device uploads batched samples; idempotent |
| `GET /api/history`, `/api/battery`, `/api/state` | `X-Token` | measurements, battery estimate, device state |
| `GET /api/config` | – | tab list, schedule, language, next wake |
| `GET /api/settings` | optional | device settings with the token, otherwise the public profile |
| `POST /api/visitor/validate` | – | check a visitor's own city/stop (nothing is stored; the browser keeps them); 10/min per IP, 60/min total |
| `POST /api/settings/validate` · `PUT` · `DELETE /api/settings` | `X-Token` | check / save / reset settings |
| `GET /api/timezones`, `GET /api/tabs` | – | time-zone list, on-screen tab geometry (for clickable tabs) |
| `GET /api/firmware` · `PUT` · `DELETE` | device status and writes need `X-Token` | OTA store; state `none/pending/up_to_date` |
| `GET /firmware.bin` | token (Basic password or `X-Token`) | image download for the device |
| `PUT` / `DELETE /api/photo/today` | `X-Token` | pick tonight's photo-frame picture by hand: `{"mode": "space", "id": "…"}` |
| `GET /photo.bin` | `X-Token` | tonight's photo-frame picture (same RLE as `screen.bin`); without the token: from the examples |
| `GET/PUT/DELETE /api/content[/{file}]`, `/api/photos[/{name}]` | `X-Token` | your photo-frame collections and photos (an existing photo name gets `-2`, `-3`…; the reply has the stored name) |
| `POST /api/admin/purge` | `X-Token` | delete a device's samples (destructive) |
| `GET /og.png?page=&device=&lang=&tu=&wu=&pu=`, `/healthz` | – | social preview card showing the same screen the page opens with (the page forwards its own query string), liveness |

Interactive docs: `/docs` (FastAPI).

## Adapting it to your city

- **Weather, air quality, sun, geocoding** — worldwide, no key: set `CITY` (name or coordinates) and `TIMEZONE`.
- **Transit** is the one regional piece. The code speaks GTFS + GTFS-Realtime (`trip-updates`). Point `GTFS_STATIC_URL` and `GTFS_TRIP_UPDATES_URL` at your agency's feeds,
  then choose `STOP` (the *stop code* column of `stops.txt`) and `LINES`. The form validates the stop against the feed and lists the lines that serve it.
  Without a realtime feed, arrivals are scheduled times only. There is currently **no option to hide the transit column** (see [Roadmap](#roadmap)).
- **Public holidays** are implemented for Bulgaria only (`server/app/holidays.py`, ~60 lines — add your country there, or set `HOLIDAYS=none`).
- **Language**: add one locale file, see [Translations](#translations).
- **Weather model**: the default was chosen by checking 75 days of hourly forecasts for Sofia against the ERA5 reanalysis:

| Model | Temp. error, °C | Wind error, m/s | Rain: hits / false alarms / misses | Horizon |
|---|---|---|---|---|
| **ECMWF IFS 0.25°** | **1.16** | 0.76 | **235 / 110 / 124** | 10 days |
| ICON-EU | 1.28 | 0.81 | 171 / 48 / 188 | ~5 days |
| Open-Meteo `best_match` | 1.36 | 0.82 | 160 / 47 / 199 | 16 days |
| GFS | 1.75 | 0.73 | 179 / 85 / 180 | 16 days |

  (ERA5 is itself produced at ECMWF, which flatters that model slightly; treat the ranking as indicative. Re-run the comparison for your location before trusting it.)

## Translations

Every text the screen, the web UI and the social preview card show comes from locale files; the code contains no UI strings.

**Server.** One JSON file per language: `server/app/locales/<code>.json` (screen, web UI, sky catalogue names, holidays,
preview card). Languages are discovered from the files present, so a new file appears in the language picker without code changes.
English is the fallback for any missing key. To add a language, copy `en.json` to `<code>.json` and translate the values; the tests
check it, and the layout suite renders every tab in every language so a longer translation cannot overflow the 800×480 frame.

**Photo-frame texts** are per-language content files `*.<code>.yaml` (for example `painting.de.yaml`, `history.de.yaml`), both for the
examples in `server/app/content_examples/` and for your own collections; a missing language falls back to English.

**Firmware.** The few texts the device draws by itself (the “no Wi-Fi” / “service unreachable” label) live in
`firmware/locales/<code>.yaml`. The device uses the language the server reports in the `X-Language` header of `/frames.bin`
([protocol](docs/PROTOCOL.md)), with English as the fallback, so switching the language in the settings needs no reflashing.
See [firmware/README.md](firmware/README.md).

## Testing

```bash
make test-fast      # ~2 s: settings, i18n/units, holidays, battery, RLE/palette protocol, charts, transit logic, firmware-image store, API
make test           # + Chromium: rendering, frames.bin contract, OG image, tab geometry, and the layout suite (~30 s)
make check-layout URL=https://your-host DEVICE=e1002     # same layout check against a live service
```

- No test touches the internet: weather/air/GTFS are replaced by fixed data, time is frozen, the DB is temporary.
- **`test_layout.py`** renders all seven tabs in every language × three unit sets × a range of data scenarios (normal, low battery, no sensors, no weather,
  transit down/empty, extreme values, very long names) and fails if any element leaves the 800×480 frame. The screen is a picture — clipped text cannot be fixed on the device.
- **`test_protocol.py` / `test_render.py`** pin the device contract (`frames.bin` structure, colour codes, nibble order, RLE) with a reference decoder identical to the firmware's.
- CI (`.github/workflows/ci.yml`) runs the suite (also inside the production Docker image) and validates the firmware YAML on every push.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `esphome logs` shows nothing | The USB bridge is wired to **UART0**; keep `logger: hardware_uart: UART0`. A sleeping device prints nothing — press a button, or set `sleep_enabled: "false"`. |
| Screen shows "garbage" for ~30 s | Normal: Spectra 6 cycles colours while refreshing. |
| “no Wi-Fi” / “service unreachable” label, old screen stays | Wi-Fi must be **2.4 GHz**; the server must be reachable at a valid **HTTPS** URL (certificate is verified, so the clock must be right). Samples are kept and retried with 15/30/45/60 min back-off; a button press retries immediately. |
| Samples have wrong timestamps | The RTC is only trusted after an SNTP sync following power-up; check that UDP/123 is not blocked. |
| Buttons don't react | They wake from deep sleep only when the device is actually asleep; during a refresh presses are queued/ignored. |
| OTA doesn't apply | Battery below `ota_min_v`; the same build was tried 3 times; or the token in `secrets.yaml` ≠ server `API_TOKEN`. Check `GET /api/firmware` state. |
| Bus column empty | First start downloads the GTFS archive; or the stop/lines are invalid for the configured feed (the form validates them). |
| Tests fail only on layout | A string got longer or a block taller. Run `make test`, read which tab/language/unit set overflowed, shorten text or tighten the template. |

## Project layout

```
server/
  app/             FastAPI service: routes, data sources, rendering, templates/, static/ (web UI), locales/ (UI texts),
                   content_examples/ (freely licensed photo-frame examples)
  tests/           pytest suite (no network)
  tools/           check_layout.py (live layout check), make_screenshots.py, make_icons.py
  Dockerfile, docker-compose.yml, .env.example, requirements*.txt
firmware/          ESPHome config (e1002.yaml), C++ helpers (e1002.h), config.yaml, locales/, partitions.csv, secrets.example.yaml
docs/              PROTOCOL.md (device <-> server), HARDWARE.md, screenshots/
scripts/           deploy-dokploy.sh (Dokploy redeploy + checks), upload-content.sh (your photo-frame collections)
Makefile           setup / run / test / firmware / screenshots (`make help`)
AGENTS.md          guide for AI coding agents (build, test, deploy, conventions)
```

## Security notes

- `API_TOKEN` authenticates the device and authorises changing settings and uploading firmware. Use a long random value; rotate it by changing the server ENV and
  `secrets.yaml`, then reflash by cable once. **Without `API_TOKEN` the service fails closed**: nobody is the owner, home data is never shown, telemetry is
  rejected and settings are read-only (a warning is logged at startup). Only `DEV=1` (local development) treats every request as the owner's.
- The firmware image **contains your Wi-Fi password and token**; `/firmware.bin` therefore requires the token (HTTP Basic password or `X-Token`; never in the URL),
  and the stored image lives only in the server's `/data` volume.
- The web UI and screen images are public by design but anonymous: without the token they show the public profile and no home data.
  Anonymous rendering is rate limited per client IP (60/min), runs at most two at a time behind the device's renders, and is cached; behind a reverse proxy run
  uvicorn with `--proxy-headers` so the limit sees real client addresses.
- Uploads are capped before they are read (content files 1 MB, photos 15 MB, firmware 4 MB → `413`); pictures over 50 megapixels are rejected.
  The renderer's Chromium cannot reach the network: everything a page needs is inlined.
- Never commit `firmware/secrets.yaml` or `.env` (both are git-ignored). Check commit author metadata before publishing a repository.

## Roadmap

Ideas not done yet: Telegram alerts (device silent, low battery, bad air); "can you make it?" walking-time filter and service alerts for buses; Google Calendar via secret iCal URL;
option to hide/replace the transit column; holidays for more countries; per-tab enable/order; short-lived signed OTA links; measured power budget.

## Licenses / credits

The code is released under the [Apache License 2.0](LICENSE). Third-party components keep their own licences:

- **Font**: DejaVu Sans, embedded in the pages as a subset (Bitstream Vera / DejaVu licence, see
  [`server/app/static/DEJAVU-LICENSE.txt`](server/app/static/DEJAVU-LICENSE.txt)).
- **Photo-frame examples** (`server/app/content_examples/`): the repository holds only links, captions and cards, no pictures; the pictures
  are downloaded by your server at runtime. Each entry carries its own credit line, shown on screen:
  paintings from [The Metropolitan Museum of Art Open Access](https://www.metmuseum.org/about-the-met/policies-and-documents/open-access) (CC0),
  nature photos from rawpixel and StockSnap (CC0), space images from [NASA](https://www.nasa.gov/nasa-brand-center/images-and-media/)
  (public domain; NASA asks to be credited, which the credit line does). The example captions, grammar and history cards are CC0, as their
  file headers say.
- **Chess puzzles**: fetched at runtime from the [Lichess](https://lichess.org) API (the Lichess puzzle database is CC0).
- **Weather, air quality, geocoding**: [Open-Meteo](https://open-meteo.com) (data CC BY 4.0; free for non-commercial use, please attribute and mind
  their terms). Air quality is modelled (CAMS), not measured at stations.
- **Bus data**: Sofia Urban Mobility Center GTFS / GTFS-Realtime (`gtfs.sofiatraffic.bg`); check their terms before redistributing data.
- Orthodox Easter by Meeus' algorithm; Bulgarian holiday rules from the Labour Code (verify against the official calendar for legal purposes).
- Built with FastAPI, Playwright/Chromium, Pillow, astral, ESPHome.
